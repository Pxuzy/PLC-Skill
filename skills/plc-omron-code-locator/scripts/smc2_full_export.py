"""One-command structured export of a whole SMC2 project to a directory.

Weak-agent contract: run once, then read ``manifest.json`` in the new
directory and follow it to per-category files. Every archive member gets
exactly one disposition in the manifest (exported / empty / encrypted /
redacted / not parsed with reason), so nothing is silently dropped.
Reuses the existing payload parsers; no new parsing is introduced here.
"""

from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET

from smc2_export import ExportError, _is_bare_repository, landing_info
from smc2_index import MAX_READ_BYTES, Project
from smc2_payload import DeclarationIssue, _redact, draw_segment, parse_payload, safe_xml
from smc2_query import (DRIVE_EXT, PAYLOADS, POUS, error_reason, guid, identity,
                        path_references, structured_outline)

# Category key -> (directory or file, human label). Manifest points weak
# agents at these without making them guess the layout.
CATEGORIES = {
    "entities": ("entities.json", "全部实体清单与类型计数"),
    "pou": ("pou/", "Program/Function/FunctionBlock：声明、正文(ST/梯形图+logic)"),
    "config": ("config/", "任务/设备/IO/EtherCAT/事件表/数据类型/库引用等配置实体载荷"),
    "members": ("members/", "文本/XML/DAT 成员原文与结构化大纲"),
}

MAX_FILE_BYTES = 400_000


def _json_len(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _approx_len(value, cap=700_000):
    """Cheap serialized-size estimate with early stop (never O(n^2))."""
    if isinstance(value, str):
        return min(cap, len(value) + 2)
    if isinstance(value, (int, float, bool)) or value is None:
        return 8
    total = 2
    items = value.items() if isinstance(value, dict) else enumerate(value)
    for key, item in items:
        total += len(str(key)) + 4 + _approx_len(item, cap)
        if total >= cap:
            return cap
    return total


def _largest_field(value, path=()):
    """Largest list/string field worth chunking, as (approx size, path)."""
    best = (0, None)
    if isinstance(value, dict):
        for key, item in value.items():
            # A one-item list cannot shrink by chunking; split inside it.
            if isinstance(item, str) or (isinstance(item, list) and len(item) >= 2):
                size = _approx_len(item)
                if size > best[0]:
                    best = (size, path + (key,))
            sub = _largest_field(item, path + (key,))
            if sub[0] > best[0]:
                best = sub
    elif isinstance(value, list):
        for index, item in enumerate(value[:50]):
            sub = _largest_field(item, path + (index,))
            if sub[0] > best[0]:
                best = sub
    return best


def _get_path(value, path):
    for part in path:
        value = value[part]
    return value


def _chunks(field):
    """Split a list or string into pieces under the file budget."""
    if isinstance(field, str):
        step = 200_000
        return [field[i:i + step] for i in range(0, len(field), step)] or [""]
    chunks, current, size = [], [], 0
    for item in field:
        item_size = _approx_len(item) + 2
        if current and size + item_size > 260_000:
            chunks.append(current)
            current, size = [], 0
        current.append(item)
        size += item_size
    if current or not chunks:
        chunks.append(current)
    return chunks


_SENSITIVE_LINE = re.compile(
    r"(?im)^([^\n=:]*(?:password|token|secret|密码|口令)[^\n=:]*[=:]\s*).*$")


def _safe_name(name, fallback="item"):
    cleaned = re.sub(r"[^\w.-]+", "_", str(name), flags=re.UNICODE).strip("._- ")
    cleaned = cleaned[:80].strip("._- ")
    if not cleaned or PureWindowsPath(cleaned).is_reserved():
        cleaned = fallback
    return cleaned


def _target_dir(args, filename):
    """Validate the new export directory like single-file exports do."""
    win = PureWindowsPath(filename)
    if (win.drive.startswith("\\\\") or win.is_reserved()
            or any(":" in part for part in win.parts if part != win.anchor)):
        raise ExportError("请使用普通本地目录名导出")
    path = Path(filename)
    if not path.name or path.name.endswith(".git"):
        raise ExportError("请指定仓库外的新目录名（不要以 .git 结尾）")
    parent = path.parent.resolve(strict=True)
    if parent.as_posix().startswith("//"):
        raise ExportError("请将结果导出到本地目录")
    target = parent / path.name
    for source in (args.archive, getattr(args, "authorized_copy", None)):
        if source is not None and source.is_dir() and target.is_relative_to(source.resolve()):
            raise ExportError("导出目录必须位于解包工程目录之外")
    if any((p / ".git").exists() or _is_bare_repository(p)
           for p in (target, *target.parents)):
        raise ExportError(
            "拒绝将全量导出目录建在 Git 仓库内：导出含工程源码与配置，"
            "写进仓库有误提交风险；请改到仓库外已有本地目录下的新目录名，"
            "如 ../exports/project-export")
    if os.path.lexists(target):
        raise FileExistsError
    return target


def _write_json(root, relative, value):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=1)
            + "\n").encode("utf-8")
    with path.open("xb") as stream:
        stream.write(data)
    return len(data), sha256(data).hexdigest()


def _issue_list(warnings):
    return [{"code": w.code if isinstance(w, DeclarationIssue) else "partial_parse",
             "message": str(w)[:500]} for w in warnings]


class _Exporter:
    def __init__(self, args, project):
        self.args = args
        self.project = project
        self.gaps = []            # manifest gap entries, one per problem member
        self.member_index = []    # every member, exactly one disposition
        self.files = {}           # relative path -> {bytes, sha256, records}
        self.pou_files = {}       # pou entity index -> payload dict
        self.config = defaultdict(list)   # entity type -> payload entries
        self.member_files = {}    # member name -> payload dict (members/)
        self.counts = Counter()

    # -- ownership ------------------------------------------------------
    def prepare(self):
        project = self.project
        self.entities = project.entities
        self.children = defaultdict(list)
        by_id = defaultdict(list)
        for i, entity in enumerate(self.entities):
            by_id[guid(entity["id"]) or entity["id"]].append(i)
            self.children[entity["parent"]].append(i)
        self.owner = {}
        for key, ids in by_id.items():
            if len(ids) == 1 and guid(self.entities[ids[0]]["id"]):
                self.owner[key] = ids[0]
        # Members named by explicit SourcePath/FilePath/URI references.
        self.referenced = {}
        for i, node in enumerate(project.nodes):
            for ref in path_references(node):
                path = PurePosixPath(ref)
                if path.is_absolute() or ".." in path.parts or ":" in ref:
                    continue
                for candidate in (str(path),
                                  str(PurePosixPath(project.oem).parent / path)):
                    if candidate in project.members:
                        self.referenced.setdefault(candidate, set()).add(i)
        oems = [n for n in project.members if n.casefold().endswith(".oem")]
        self.in_scope = set(project.members)
        if len(oems) > 1:
            root = PurePosixPath(project.oem).parent
            others = {PurePosixPath(n).parent for n in oems if n != project.oem}
            self.in_scope = {n for n in self.in_scope if next(
                (p for p in PurePosixPath(n).parents if p == root or p in others),
                None) == root}

    def owner_of(self, name):
        index = self.owner.get(guid(PurePosixPath(name).stem))
        if index is not None:
            return index
        refs = self.referenced.get(name, set())
        return next(iter(refs)) if len(refs) == 1 else None

    def pou_ancestor(self, index):
        while index is not None:
            if self.entities[index]["type"] in POUS:
                return index
            index = self.entities[index]["parent"]
        return None

    # -- per-member handling ---------------------------------------------
    def gap(self, name, code, reason, owner=None):
        entry = {"member": name, "code": code, "reason": reason,
                 "identity": identity(self.entities[owner]) if owner is not None else None}
        self.gaps.append(entry)
        self.counts[f"gap:{code}"] += 1
        return entry

    def record_member(self, name, disposition, exported_to=None, fmt=None,
                      records=None, owner=None):
        self.member_index.append({
            "member": name, "size": self.project.members[name],
            "disposition": disposition, "format": fmt, "records": records,
            "exported_to": exported_to,
            "identity": identity(self.entities[owner]) if owner is not None else None})
        self.counts[f"member:{disposition}"] += 1

    def ladder_records(self, rows, warnings):
        from smc2_logic import analyze_segment, unverified

        out = []
        for row in rows:
            analysis = (unverified("载荷解析有缺口") if warnings
                        else analyze_segment(row["data"]))
            out.append({"segment": row["segment"], "location": row["location"],
                        "data": row["data"], "logic": analysis,
                        "drawing": {"sketch": draw_segment(row["data"]),
                                    "topology": "unverified"}})
        return out

    def payload_entry(self, name, owner, fmt, rows, warnings, raw):
        entity = self.entities[owner] if owner is not None else None
        entry = {"identity": identity(entity) if entity else None,
                 "member": name, "format": fmt, "size": len(raw),
                 "sha256": sha256(raw).hexdigest(), "records": len(rows),
                 "issues": _issue_list(warnings)}
        if fmt == "xml":
            entry["structured_text"] = structured_outline(rows, cap=20_000)
            entry["data"] = rows
        elif fmt == "ladder":
            entry["data"] = self.ladder_records(rows, warnings)
        elif fmt == "nrbf":
            entry["data"] = rows
            if rows:
                entry["nrbf_header"] = rows[0]
        else:  # st / slwd
            entry["data"] = rows
        return entry

    def place(self, name, owner, entry):
        """Route one parsed payload to its category file; return the path."""
        entity = self.entities[owner] if owner is not None else None
        ext = PurePosixPath(name).suffix[1:].casefold()
        if entity is not None and ext in PAYLOADS:
            pou = self.pou_ancestor(owner)
            if pou is not None:
                bucket = self.pou_files.setdefault(pou, {
                    "identity": identity(self.entities[pou]),
                    "declarations": [], "bodies": [], "attachments": []})
                role = entity["type"]
                if role == "Variables":
                    bucket["declarations"].append(entry)
                elif role == "PouBody":
                    bucket["bodies"].append(entry)
                else:
                    bucket["attachments"].append(entry)
                return f"pou/{self.pou_filename(pou)}"
            self.config[entity["type"]].append(entry)
            return f"config/{_safe_name(entity['type'], 'config')}.json"
        self.member_files[name] = entry
        return f"members/{self.member_filename(name)}"

    def pou_filename(self, index):
        entity = self.entities[index]
        suffix = sha256((entity["id"] or entity["path"]).encode()).hexdigest()[:8]
        return f"{_safe_name(entity['name'], 'pou')}--{suffix}.json"

    def member_filename(self, name):
        digest = sha256(name.encode("utf-8")).hexdigest()[:8]
        stem = _safe_name(PurePosixPath(name).stem, "member")
        ext = _safe_name(PurePosixPath(name).suffix[1:], "bin")
        return f"{stem}.{ext}--{digest}.json"

    def text_entry(self, name, owner, raw, fmt, rows, warnings):
        """Original text (redacted) plus structured outline, raw-command parity."""
        if fmt == "xml":
            try:
                root = safe_xml(raw)
                _redact(root, device=True)
                text = ET.tostring(root, encoding="unicode")
            except ValueError:
                text = raw.decode("utf-8-sig", "replace")
        else:
            text = raw.decode("utf-8-sig", "replace")
            text, masked = _SENSITIVE_LINE.subn(r"\1[redacted]", text)
            if masked:
                warnings = [*warnings, DeclarationIssue(
                    "", f"已遮蔽 {masked} 行敏感键值（结构完整，仅值不显示）",
                    "redacted")]
        entry = self.payload_entry(name, owner, fmt, rows, warnings, raw)
        entry["data"] = {"structured_text": structured_outline(rows, cap=20_000)
                         if fmt == "xml" else "",
                         "text": text, "total_characters": len(text)}
        return entry, warnings

    def oversized_member(self, name, owner):
        """Stream an oversized text member to members/ in masked windows."""
        chunks, offset, masked, digest, total = [], 0, 0, None, 0
        page = self.project.read_text_window(name, offset, 500_000)
        while not page["binary"]:
            chunks.append(page["text"])
            masked += page["masked_lines"]
            digest, total = page["sha256"], page["total_characters"]
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
            page = self.project.read_text_window(name, offset, 500_000)
        if page["binary"]:
            self.gap(name, "binary_member",
                     "二进制成员不解析原文；NRBF 型 .dat 请用 dat 命令", owner)
            self.record_member(name, "not_parsed", owner=owner)
            return
        text = "".join(chunks)
        entry = {"identity": identity(self.entities[owner]) if owner is not None else None,
                 "member": name, "format": "raw_text_streamed",
                 "size": self.project.members[name], "sha256": digest,
                 "records": 0,
                 "issues": [{"code": "oversized_member",
                             "message": "成员超过单次全量读取上限，已流式取原文；"
                                        "结构化大纲在此体积下不可用"}]
                 + ([{"code": "redacted",
                      "message": f"已遮蔽 {masked} 行敏感键值"}] if masked else []),
                 "data": {"structured_text": "", "text": text,
                          "total_characters": total}}
        self.member_files[name] = entry
        self.gap(name, "oversized_member",
                 "超限文本成员已流式导出原文，无结构化大纲", owner)
        self.record_member(name, "exported_partial",
                           f"members/{self.member_filename(name)}",
                           "raw_text_streamed", 0, owner)

    def handle_member(self, name):
        project = self.project
        owner = self.owner_of(name)
        if name not in self.in_scope:
            self.gap(name, "out_of_scope",
                     "属于其他 OEM 工程，本次未导出；用 --oem 指定该工程后单独导出",
                     owner)
            self.record_member(name, "out_of_scope", owner=owner)
            return
        if name == project.oem:
            self.record_member(name, "exported", "entities.json", "oem",
                               len(self.entities), owner)
            return
        ext = PurePosixPath(name).suffix[1:].casefold()
        if ext == "zip":
            self.gap(name, "compiled_artifact",
                     "内嵌编译产物包按设计不解析（非源码，占包体积大头）", owner)
            self.record_member(name, "not_parsed", owner=owner)
            return
        if ext == "stsdb4":
            self.gap(name, "private_format",
                     ".stsdb4 为 Sysmac 私有数据库格式，按设计不解析", owner)
            self.record_member(name, "not_parsed", owner=owner)
            return
        if "usermanagerdata" in ext:
            self.gap(name, "credential_data", "用户管理/凭据相关数据按设计不取", owner)
            self.record_member(name, "not_parsed", owner=owner)
            return
        if project.members[name] > MAX_READ_BYTES:
            return self.oversized_member(name, owner)
        try:
            raw = project.read(name)
        except (ValueError, OSError) as exc:
            self.gap(name, "read_failed", error_reason(exc), owner)
            self.record_member(name, "read_failed", owner=owner)
            return
        entity = self.entities[owner] if owner is not None else None
        kind = (entity["type"] + "/" + entity["subtype"]) if entity else ""
        device = ext in DRIVE_EXT | {"communicationsetting"}
        fmt, rows, warnings = parse_payload(raw, kind, device=device)
        if fmt == "encrypted":
            entry = self.payload_entry(name, owner, fmt, rows, warnings, raw)
            entry["data"] = rows  # protection metadata only, never body text
            placed = self.place(name, owner, entry)
            self.gap(name, "encrypted",
                     "Sysmac 数据保护：给密码也解不了；在 Sysmac Studio 中授权"
                     "另存可读副本后查副本（见 SKILL.md 密码边界）", owner)
            self.record_member(name, "encrypted", placed, fmt, len(rows), owner)
            return
        if fmt == "unknown":
            # Any decodable text stays reachable as original text, with the
            # parse warning recorded; only binary content is not parsed.
            if b"\x00" not in raw[:4096]:
                plain = [] if warnings == ["未识别的载荷格式"] else warnings
                entry, warnings = self.text_entry(name, owner, raw, "text", [], plain)
                placed = self.place(name, owner, entry)
                self.note_warnings(name, owner, warnings)
                self.record_member(name, "exported_partial" if warnings else "exported",
                                   placed, "text", 0, owner)
            else:
                self.gap(name, "unsupported",
                         "；".join(str(w) for w in warnings)[:500] or "未识别的载荷格式",
                         owner)
                self.record_member(name, "not_parsed", owner=owner)
            return
        if fmt == "empty":
            entry = self.payload_entry(name, owner, fmt, rows, warnings, raw)
            placed = self.place(name, owner, entry)
            self.record_member(name, "empty", placed, fmt, 0, owner)
            return
        # Text/XML members outside the payload extensions keep the raw
        # command's shape: structured outline plus original text.
        if ext not in PAYLOADS and fmt in ("xml", "text"):
            entry, warnings = self.text_entry(name, owner, raw, fmt, rows, warnings)
        else:
            entry = self.payload_entry(name, owner, fmt, rows, warnings, raw)
        placed = self.place(name, owner, entry)
        self.note_warnings(name, owner, warnings)
        disposition = "exported_partial" if warnings else "exported"
        self.record_member(name, disposition, placed, fmt, len(rows), owner)

    def note_warnings(self, name, owner, warnings):
        for warning in warnings:
            code = warning.code if isinstance(warning, DeclarationIssue) else "partial_parse"
            self.gap(name, code, str(warning)[:500], owner)

    # -- assembly ---------------------------------------------------------
    def pou_payload(self, index):
        bucket = self.pou_files.get(index, {
            "identity": identity(self.entities[index]),
            "declarations": [], "bodies": [], "attachments": []})
        children = [identity(self.entities[j]) for j in self.children[index]]
        return {**bucket, "children": children}

    def build(self, root):
        self.prepare()
        for name in sorted(self.project.members):
            self.handle_member(name)
        types = Counter(e["type"] for e in self.entities)
        entities_doc = {
            "oem": self.project.oem, "entity_count": len(self.entities),
            "types": dict(sorted(types.items())),
            "entities": [identity(e) for e in self.entities]}
        self.files["entities.json"] = self._emit(root, "entities.json", entities_doc,
                                                 len(self.entities))
        pou_index = []
        for index, entity in enumerate(self.entities):
            if entity["type"] not in POUS:
                continue
            relative = f"pou/{self.pou_filename(index)}"
            payload = self.pou_payload(index)
            records = sum(len(payload[k]) for k in
                          ("declarations", "bodies", "attachments"))
            self.files[relative] = self._emit(root, relative, payload, records)
            pou_index.append({"identity": identity(entity), "file": relative,
                              "declarations": len(payload["declarations"]),
                              "bodies": len(payload["bodies"])})
        for type_name, entries in sorted(self.config.items()):
            relative = f"config/{_safe_name(type_name, 'config')}.json"
            doc = {"type": type_name, "entity_count": types[type_name],
                   "payload_count": len(entries), "payloads": entries}
            self.files[relative] = self._emit(root, relative, doc, len(entries))
        for name, entry in sorted(self.member_files.items()):
            relative = f"members/{self.member_filename(name)}"
            self.files[relative] = self._emit(root, relative, entry,
                                              entry["records"])
        manifest = self.manifest(types, pou_index)
        # Exact total: files so far + manifest (with any split parts) + README.
        manifest["counts"]["files"] = (
            len(self.files) + self._count_files(manifest, "manifest.json") + 1)
        self.files["manifest.json"] = self._emit(root, "manifest.json", manifest,
                                                 len(self.member_index))
        readme = self.readme(manifest)
        data = readme.encode("utf-8")
        with (root / "README.md").open("xb") as stream:
            stream.write(data)
        self.files["README.md"] = {"bytes": len(data),
                                   "sha256": sha256(data).hexdigest(),
                                   "records": None}
        return manifest

    def _split_plan(self, value, relative):
        """(index_doc, [(part_relative, part_doc)]) or None if it fits."""
        if _json_len(value) <= MAX_FILE_BYTES:
            return None
        field_size, path = _largest_field(value)
        if path is None or field_size < 100_000:
            return None
        field = _get_path(value, path)
        pieces = _chunks(field)
        stem = relative[:-5] if relative.endswith(".json") else relative
        parts = []
        for number, piece in enumerate(pieces, 1):
            parts.append((f"{stem}.part{number:03d}.json",
                          {"part": number, "parts": len(pieces),
                           "field_path": [str(p) for p in path],
                           "chunk": piece}))
        import copy
        index_doc = copy.deepcopy(value)
        parent = _get_path(index_doc, path[:-1]) if len(path) > 1 else index_doc
        parent[path[-1]] = {"split_into": [name for name, _ in parts],
                            "total_items": len(field),
                            "note": "字段过大已分片，按 part 文件顺序读 chunk"}
        return index_doc, parts

    def _count_files(self, value, relative):
        plan = self._split_plan(value, relative)
        if plan is None:
            return 1
        index_doc, parts = plan
        return (self._count_files(index_doc, relative)
                + sum(self._count_files(doc, name) for name, doc in parts))

    def _emit(self, root, relative, value, records):
        """Write one JSON file, chunking oversized fields into part files.

        The file at ``relative`` stays the entry point: when split it is an
        index naming the part files, so a weak agent never has to read a
        multi-hundred-KB file whole.
        """
        plan = self._split_plan(value, relative)
        if plan is None:
            size, digest = _write_json(root, relative, value)
            return {"bytes": size, "sha256": digest, "records": records}
        index_doc, parts = plan
        for part_relative, part_doc in parts:
            piece = part_doc["chunk"]
            self.files[part_relative] = self._emit(
                root, part_relative, part_doc,
                len(piece) if isinstance(piece, list) else None)
        info = self._emit(root, relative, index_doc, records)
        info.setdefault("split_into", [name for name, _ in parts])
        return info

    def manifest(self, types, pou_index):
        categories = {}
        for key, (where, label) in CATEGORIES.items():
            stem = where[:-5] if where.endswith(".json") else where
            files = [f for f in self.files
                     if f == where or f.startswith(where)
                     or f.startswith(stem + ".part")]
            categories[key] = {
                "label": label, "location": where, "files": len(files),
                "bytes": sum(self.files[f]["bytes"] for f in files)}
        categories["pou"]["pou_count"] = len(pou_index)
        categories["pou"]["index"] = pou_index
        categories["config"]["types"] = {
            t: {"entities": types[t], "payloads": len(entries),
                "file": f"config/{_safe_name(t, 'config')}.json"}
            for t, entries in sorted(self.config.items())}
        # Entity types with no payload file still live in entities.json.
        categories["config"]["types_without_payload"] = {
            t: types[t] for t in sorted(types)
            if t not in self.config and t not in POUS}
        return {
            "format": "smc2-full-export/1",
            "oem": self.project.oem,
            "how_to_read": [
                "先读本清单，再按 categories 定位文件；不要整目录读入上下文",
                "pou/ 每文件一个 Program/Function/FunctionBlock：declarations 声明、"
                "bodies 正文（ST 文本或梯形图段+logic 候选式+草图）",
                "config/ 按实体类型分文件：任务/设备/IO/EtherCAT/事件表/数据类型/"
                "库引用等载荷，structured_text 是可直接引用的字段大纲",
                "members/ 文本/XML/DAT 成员：structured_text 大纲加原文 text",
                "gaps 列出加密/遮蔽/不解析/超限成员及原因，不是漏查",
                "member_index 是全部成员的处置对账表，每成员恰好一条",
            ],
            "counts": {
                "entities": len(self.entities),
                "entity_types": dict(sorted(types.items())),
                "members": len(self.project.members),
                "member_dispositions": {k[7:]: v for k, v in sorted(self.counts.items())
                                        if k.startswith("member:")},
                "gap_codes": {k[4:]: v for k, v in sorted(self.counts.items())
                              if k.startswith("gap:")},
                "files": None,  # filled by build() once the manifest is final
            },
            "categories": categories,
            "gaps": self.gaps,
            "member_index": self.member_index,
            "files": self.files,
        }

    def readme(self, manifest):
        counts = manifest["counts"]
        lines = ["# SMC2 全量结构化导出", "",
                 f"- 实体 {counts['entities']} 个，成员 {counts['members']} 个，"
                 f"文件 {counts['files']} 个",
                 f"- 成员处置：{counts['member_dispositions']}",
                 f"- 缺口代码：{counts['gap_codes'] or '无'}", "",
                 "先读 `manifest.json`，按 categories 定位文件，不要整目录读入上下文。",
                 "`pou/` 每文件一个程序/函数/功能块；`config/` 按实体类型分文件；"
                 "`members/` 是文本/XML/DAT 成员原文与大纲；`entities.json` 是全部实体清单。",
                 "加密/遮蔽/不解析项在 manifest 的 gaps 中逐条说明原因，不是漏查。",
                 "导出含工程源码与配置，不视为已脱敏，不要提交到仓库。", ""]
        return "\n".join(lines)


def export_all(args):
    """Run the export; return a bounded JSON receipt (never local paths)."""
    try:
        target = _target_dir(args, args.terms[0])
    except ExportError as exc:
        return {"status": "error", "exported": False,
                "code": "export_refused", "error": str(exc)}
    except FileExistsError:
        return {"status": "error", "exported": False, "code": "export_refused",
                "error": "目标目录已存在，请指定仓库外的新目录名，已有目录不会覆盖"}
    except (OSError, RuntimeError, ValueError):
        return {"status": "error", "exported": False, "code": "export_refused",
                "error": "导出目录不可用，请核对父目录存在且可写"}
    staging = None
    try:
        with Project(args.archive,
                     ask_zip=getattr(args, "ask_zip_password", False)) as project:
            project.begin_query()
            oems = [n for n in project.members if n.casefold().endswith(".oem")]
            if not args.oem and len(oems) > 1:
                return {"status": "ambiguous", "exported": False,
                        "code": "ambiguous_oem",
                        "error": "包内有多个 OEM 工程，请用 --oem 指定完整成员路径后"
                                 "分别导出",
                        "oem_members": oems[:40],
                        "next_steps": [{"purpose": "导出指定工程",
                                        "command": f'export-all <新目录> --oem "{oems[0]}"'}]}
            project.load_oem(args.oem)
            exporter = _Exporter(args, project)
            staging = Path(tempfile.mkdtemp(
                prefix=f".{target.name}.tmp-", dir=target.parent))
            manifest = exporter.build(staging)
            if os.path.lexists(target):
                raise FileExistsError
            os.rename(staging, target)
            staging = None
    except FileExistsError:
        if os.path.lexists(target):
            return {"status": "error", "exported": False, "code": "export_refused",
                    "error": "目标目录已存在，请指定仓库外的新目录名，已有目录不会覆盖"}
        return {"status": "error", "exported": False,
                "error": "导出文件重名冲突，未生成导出目录"}
    except (OSError, ValueError, RecursionError) as exc:
        return {"status": "error", "exported": False,
                "error": error_reason(exc)}
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    counts = manifest["counts"]
    gaps = counts["gap_codes"]
    status = "partial" if gaps else "complete"
    return {
        "status": status, "exported": True,
        "directory": target.name,
        "landing": landing_info(args.terms[0], target),
        "counts": counts,
        "categories": {k: {"location": v["location"], "files": v["files"],
                           "bytes": v["bytes"]}
                       for k, v in manifest["categories"].items()},
        "partial_reasons": sorted(gaps),
        "next_steps": [
            {"purpose": "先读索引清单，不要整目录读入上下文",
             "command": f"读 {target.name}/manifest.json 的 categories 与 gaps"},
            {"purpose": "按清单定位具体 POU/配置/成员文件再读",
             "command": f"读 {target.name}/README.md"}],
    }
