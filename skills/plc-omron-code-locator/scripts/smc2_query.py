"""Offline, scoped SMC2 query. Run with Python 3.9+; see references/zip-query-paths.md."""

import argparse
from collections import Counter, defaultdict
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sys
from uuid import UUID

from smc2_index import Project
from smc2_payload import draw_segment, parse_payload


POUS = {"Program", "Function", "FunctionBlock"}
SEARCH_ROLES = {"var": "Variables", "text": "PouBody"}
ROLES = set(SEARCH_ROLES.values())
LIBRARIES = {"PouIFLibraryHolder", "PouIFLibrary"}
HOLDERS = {"SourceHolder", "PouBodySourceHolder"}
PAYLOADS = {".xml", ".dat", ".model", ".element", ".communicationsetting"}
MAX_CHARS = 500_000


def guid(value):
    try:
        return str(UUID(value))
    except ValueError:
        return ""


def identity(entity):
    return {k: entity[k] for k in ("id", "name", "DN", "type", "subtype", "path")}


def fields(value, path="", st=False):
    """String leaves, with exact paths for call parameters and embedded ST."""
    if isinstance(value, str):
        yield path, value, st
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from fields(item, f"{path}[{index}]", st)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in {"location", "__type", "segment"}:
                embedded = key == "TXT" and value.get("__type") == "IST"
                yield from fields(item, f"{path}.{key}" if path else key, st or embedded)


def path_references(node):
    """Include wrapped metadata such as Members, stopping at other entities."""
    for key, value in node.items():
        if key.rsplit("}", 1)[-1] in {"SourcePath", "FilePath", "URI"} and value:
            yield value.replace("\\", "/")
    for child in node:
        if child.tag.rsplit("}", 1)[-1] != "Entity":
            yield from path_references(child)


def error_status(exc):
    prefix = str(exc).split(" ", 1)[0]
    return prefix if prefix in {"encrypted", "unsupported", "ambiguous"} else "error"


def error_reason(exc):
    # OS error strings can include the full path of the project or its parent.
    return f"工程文件访问失败 ({type(exc).__name__})" if isinstance(exc, OSError) else str(exc)


def search_rows(fmt, rows, terms, word_patterns=None, name_only=False):
    """Yield a record and the distinct folded terms found in that source row."""
    if fmt == "slwd":
        for row in rows:
            keys, by_term = [], defaultdict(list)
            for key, value in row.items():
                if key == "location" or (name_only and key != "N"):
                    continue
                folded = value.casefold()
                for term in terms:
                    if name_only:
                        hit = term == folded
                    elif word_patterns:
                        hit = word_patterns[term].search(folded)
                    else:
                        hit = term in folded
                    if hit:
                        by_term[term].append(key)
                        if not keys or keys[-1] != key:
                            keys.append(key)
            if by_term:
                match = dict(row, matched_fields=keys)
                if len(terms) > 1:
                    match["matched_fields_by_term"] = by_term
                yield match, by_term
        return

    from smc2_hits import MAX_OCCURRENCES, search_text

    for row in rows:
        for key, value, st in fields(row, st=fmt == "st"):
            for line_no, line, hits, occurrences in search_text(value, terms, word_patterns, st=st):
                match = {"location": f"{row['location']}/{key}:L{line_no}",
                         "field": key, "text": line, "terms": hits,
                         "occurrences": occurrences[:MAX_OCCURRENCES]}
                if len(occurrences) > MAX_OCCURRENCES:
                    match["occurrences_truncated"] = True
                yield match, hits


def arguments(argv=None, *, option_error=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("archive", type=Path)
    p.add_argument("command", choices="members list find var text get ladder draw dat batch".split(),
                   help="batch: read a JSON array of query argument arrays from stdin")
    p.add_argument("terms", nargs="*")
    p.add_argument("--oem", help="exact .oem member path for multi-project inputs")
    p.add_argument("--scope", help="exact name, DN, full path, ID or unique ID prefix")
    p.add_argument("--scope-type", help="restrict the scope root to this type before resolving its name")
    p.add_argument("--all", action="store_true", help="search all variable tables or all bodies")
    p.add_argument("--type", help="filter Entity type; find --type lists objects, list --type counts them")
    p.add_argument("--whole-word", action="store_true",
                   help="var/text: match complete identifiers (uint1 does not match uint12)")
    p.add_argument("--name-only", action="store_true",
                   help="var: match the declaration name (N) exactly, ignoring case")
    p.add_argument("--part", choices=("body", "variables", "both"))
    p.add_argument("--ext", choices=("xml", "dat", "model", "element", "communicationsetting"))
    p.add_argument("--field", help="filter configuration XML records by node, attribute or text")
    p.add_argument("--segment", type=int, help="one-based Ladder segment number per body")
    p.add_argument("--limit", type=int, default=40, help="records per page: 1..500 (default 40)")
    p.add_argument("--offset", type=int, default=0, help="zero-based start; resume at coverage.next_offset")
    p.add_argument("--chars", type=int, default=3000, help="text or structured record characters: 1..500000 (default 3000)")
    argv = sys.argv[1:] if argv is None else argv
    a = p.parse_args(argv)
    option_error = option_error or p.error
    role = SEARCH_ROLES.get(a.command)
    if role and a.type is not None and a.type.casefold() != role.casefold():
        option_error(f"{a.command} --type 仅允许 {role}，限定对象请用 --scope 和 --scope-type，枚举请用 find --type")
    if a.name_only and a.command != "var":
        option_error("--name-only 仅用于 var")
    if a.command == "batch" and len(argv) != 2:
        p.error("batch 只接收工程路径，各项查询参数放在标准输入的 JSON 数组中")
    if a.scope_type is not None and not a.scope:
        p.error("--scope-type 必须配合 --scope 使用")
    if a.command in ("get", "ladder", "draw", "dat") and len(a.terms) != 1:
        p.error("该命令需要一个明确的查询目标")
    if a.command in ("var", "text") and not a.terms:
        p.error("请提供关键词")
    if a.command == "find" and not a.terms and not a.type:
        p.error("find 需要关键词，或用 --type 枚举某一类对象")
    if a.whole_word and a.command not in ("var", "text"):
        p.error("--whole-word 仅用于 var 或 text")
    if any(not t.strip() for t in a.terms) or any(v is not None and not v.strip()
                                                for v in (a.scope, a.scope_type, a.type)):
        p.error("查询条件不能为空")
    if a.command in ("var", "text") and bool(a.scope) == a.all:
        p.error("选择 --scope 对象 或 --all 指定搜索范围")
    if a.command == "list" and a.terms:
        p.error("list 不接收关键词，可用 find")
    if not (1 <= a.limit <= 500 and a.offset >= 0 and 1 <= a.chars <= MAX_CHARS):
        p.error("limit 1..500, offset >= 0, chars 1..500000")
    if a.segment is not None and (a.segment < 1 or a.command not in ("ladder", "draw")):
        p.error("--segment 仅用于 ladder / draw，序号从 1 开始")
    if a.command in ("members", "dat") and (a.scope or a.type or a.oem):
        p.error("成员查询不读取 OEM，请直接按成员路径或名称筛选")
    if ((a.command != "get" and (a.part or a.ext)) or
            (a.command not in ("get", "dat") and a.field) or
            (a.command not in ("text", "var") and a.all)):
        p.error("请检查筛选选项是否适用于此查询")
    return a


class Query:
    def __init__(self, a):
        self.args = a
        self.role = SEARCH_ROLES.get(a.command)
        self.terms = [t.casefold() for t in a.terms]
        self.counted_members = set()
        if self.role:
            self.term_counts = {}
            for term, original in zip(self.terms, a.terms):
                self.term_counts.setdefault(term, {"term": original, "records": 0})
            self.terms = list(self.term_counts)
        # Compile once per query, shared across all declarations, ST and ladder members.
        self.word_patterns = {}
        if a.whole_word:
            self.word_patterns = {t: re.compile(rf"(?<!\w){re.escape(t)}(?!\w)")
                                  for t in self.terms}
        self.by_id = defaultdict(list)
        self.children = defaultdict(list)
        self.files = defaultdict(list)
        self.cov = {"opened": 0, "total_matches": 0, "skipped": [], "offset": a.offset}
        if self.role or a.command == "get":
            self.cov["unique_source_records"] = 0
        if self.role:
            self.cov.update(search_complete=False, target_entities=0, missing_roles=0,
                            searched_targets=0, empty_targets=0, partial_targets=0,
                            term_summary=list(self.term_counts.values()))
        self.out = {"query": {**vars(a), "archive": None}, "status": "not_found",
                    "identity": None, "location": None, "matches": [], "evidence": [],
                    "coverage": self.cov}
        self.issues = Counter()
        self.truncated_records = 0

    def issue(self, status, reason, entity=None, member=None, code=None):
        self.issues[status] += 1
        if len(self.cov["skipped"]) < 40:
            self.cov["skipped"].append({"status": status, "code": code or status,
                                        "reason": reason[:500], "member": member,
                                        "identity": identity(entity) if entity else None})

    def emit(self, record):
        pos = self.cov["total_matches"]
        self.cov["total_matches"] += 1
        if not self.args.offset <= pos < self.args.offset + self.args.limit:
            return
        if "id" in record:
            # Object candidates keep their original flat fields for existing callers.
            record = {**record, "identity": record}
        if "data" in record:
            record["data"] = self.limit_data(record)
        self.out["matches"].append(record)

    def limit_data(self, record):
        data = record["data"]
        plain = record["format"] == "st" or self.args.command == "text"
        value = data["text"] if plain else json.dumps(data, ensure_ascii=False)
        total, limit = len(value), self.args.chars
        if plain and data.get("occurrences_truncated"):
            self.cov["occurrences_truncated"] = True
            self.issue("partial", "单行命中位置过多，请按字段和原行复核",
                       member=record["member"], code="occurrences_truncated")
        if total <= limit:
            if plain:
                return dict(data, total_characters=total, returned_characters=total, truncated=False)
            return data
        self.truncated_records += 1
        # Clip decoded source, never its JSON representation. Other payloads are previews only.
        result = dict(data, text=value[:limit]) if plain else {"preview": value[:limit]}
        if self.args.command == "text":
            from smc2_hits import hidden_excerpt
            excerpt = hidden_excerpt(value, limit, data["terms"], self.word_patterns)
            if excerpt:
                result["excerpt"] = excerpt
        retry = total if total <= MAX_CHARS else None
        result.update(truncated=True, characters=total, total_characters=total,
                      returned_characters=limit, recommended_chars=retry,
                      hint=f"使用 --chars {retry} 补取本条" if retry else
                           f"超过 --chars 上限 {MAX_CHARS}，请按成员和位置核对原文")
        return result

    def select(self, pool, term):
        term = term.casefold()
        exact = [i for i in pool if term in (self.entities[i][k].casefold()
                                             for k in ("name", "DN", "id", "path"))]
        if exact:
            return exact
        prefix = guid(term) or term
        if not re.fullmatch(r"[a-f0-9-]{8,36}", prefix):
            return []
        return [i for i in pool if guid(self.entities[i]["id"]).startswith(prefix)]

    def resolve(self, pool, term):
        ids = self.select(pool, term)
        if len(ids) == 1:
            target = self.entities[ids[0]]
            if not target["id"] or len(self.by_id[guid(target["id"]) or target["id"]]) == 1:
                self.out["identity"] = identity(target)
                return ids[0]
        if ids:
            for i in ids:
                self.emit(identity(self.entities[i]))
            self.issue("ambiguous", "目标不唯一，请核对完整 ID、类型、对象路径或重复 ID")
        return None

    def descendants(self, i, stop_at_pou=False):
        yield i
        for child in self.children[i]:
            if not stop_at_pou or self.entities[child]["type"] not in POUS:
                yield from self.descendants(child, stop_at_pou)

    def bind(self, i):
        """Collect verified member candidates without opening any payload."""
        e = self.entities[i]
        uid = guid(e["id"])
        if e["id"] and len(self.by_id[uid or e["id"]]) > 1:
            self.issue("ambiguous", "重复的实体 ID", e)
            return []
        names = self.files.get(uid, [])
        if self.args.ext:
            names = [n for n in names if n.casefold().endswith("." + self.args.ext)]
        # A holder is a link, never a source member by itself.
        refs = {v for j in [i] + self.children[i]
                if j == i or self.entities[j]["type"] in HOLDERS
                for v in path_references(self.project.nodes[j])}
        if refs:
            paths = set()
            for ref in refs:
                path = PurePosixPath(ref)
                if path.is_absolute() or ".." in path.parts or ":" in ref:
                    self.issue("error", "不支持外部或越界的显式引用", e)
                    return []
                candidates = {str(path), str(PurePosixPath(self.project.oem).parent / path)}
                found = candidates.intersection(self.in_scope)
                if not found:
                    self.issue("partial", "显式路径无匹配成员", e, code="missing_member")
                    return []
                paths.update(found)
            if len(paths) != 1 or (names and not paths.issubset(names)):
                self.issue("ambiguous", "显式引用与候选成员冲突", e)
                return []
            name = next(iter(paths))
            if self.args.ext and not name.casefold().endswith("." + self.args.ext):
                return []
            names = [name]
        if len(names) > 1:
            self.issue("ambiguous", "同 ID 多成员，请核实归属或指定 --ext：" + ", ".join(names[:3]), e)
            return []
        return names

    def payload(self, name, entity=None):
        a = self.args
        etype = entity["type"] if entity else ""
        kind = etype + "/" + (entity["subtype"] if entity else "")
        try:
            raw = self.project.read(name)
        except (ValueError, OSError) as exc:
            self.issue(error_status(exc), error_reason(exc), entity, name, "read_failed")
            return
        fmt, rows, warnings = parse_payload(raw, kind)
        stats = {"member": name, "format": fmt, "size": len(raw), "sha256": sha256(raw).hexdigest(),
                 "records": len(rows)}
        if len(self.out["evidence"]) < 40:
            self.out["evidence"].append(stats)
        if fmt == "ladder":
            stats.update(elements=dict(Counter(str(c.get("__type", "?")) for row in rows for c in row["CLs"])),
                         VLs=sum(len(row.get("VLs", [])) for row in rows))
        if self.role and fmt == "empty" and not warnings:
            self.cov["empty_targets"] += 1
            return
        if fmt in ("unknown", "nrbf", "encrypted", "empty"):
            state = {"unknown": "unsupported", "nrbf": "unsupported"}.get(fmt, fmt)
            if self.role and fmt == "empty":
                state = "partial"
            self.issue(state, " / ".join(warnings[:3]) or fmt, entity, name,
                       "parse_failed" if fmt == "unknown" else state)
            if fmt != "nrbf" or a.command != "dat":
                return
        elif warnings:
            self.issue("partial" if rows else "error", " / ".join(warnings[:3]), entity, name,
                       "partial_parse" if rows else "parse_failed")
            if not rows:
                return
        if (etype == "Variables" and fmt != "slwd") or (etype == "PouBody" and fmt not in ("st", "ladder")):
            self.issue("unsupported", "角色和实际载荷不符，无法确认声明或正文", entity, name)
            return
        # Each alias of a member yields the same ordered locations and fields
        # under a single query. Count one pass, but emit every owner on its page.
        source = (name, fmt)
        count_source = source not in self.counted_members
        self.counted_members.add(source)
        if self.role:
            rows = search_rows(fmt, rows, self.terms, self.word_patterns, a.name_only)
        elif a.command in ("ladder", "draw"):
            if fmt != "ladder":
                self.issue("unsupported", "非可读梯形图", entity, name)
                return
            stats["topology"] = "unverified"
        for row in rows:
            if self.role:
                row, hits = row
                if count_source:
                    for term in hits:
                        self.term_counts[term]["records"] += 1
            if a.segment and a.segment != row.get("segment"):
                continue
            if a.field and a.field.casefold() not in json.dumps(row, ensure_ascii=False).casefold():
                continue
            if a.command == "draw":
                row = dict(row, sketch=draw_segment(row), topology="unverified")
            if count_source and "unique_source_records" in self.cov:
                self.cov["unique_source_records"] += 1
            self.emit({"identity": identity(entity) if entity else None, "member": name,
                       "location": row["location"], "format": fmt, "data": row})
        if self.role:
            self.cov["partial_targets" if warnings else "searched_targets"] += 1

    def member_query(self):
        names = self.project.members
        if self.args.command == "members":
            for name, size in names.items():
                if not self.terms or any(t in name.casefold() for t in self.terms):
                    self.emit({"member": name, "size": size})
            return
        key = self.terms[0]
        candidates = [n for n in names if n.casefold().endswith(".dat")]
        found = [n for n in candidates if n.casefold() == key]
        if not found:
            found = [n for n in candidates if PurePosixPath(n).name.casefold().startswith(key)]
        if len(found) == 1:
            self.out["location"] = found[0]
            self.payload(found[0])
        elif found:
            for name in found:
                self.emit({"member": name, "size": names[name]})
            self.issue("ambiguous", "多个 DAT 候选，请指定完整成员路径")

    def targets(self, pool):
        a = self.args
        entities = self.entities
        if self.role:
            # OEM order is parent first. A nested POU starts its own set of roles.
            owners, missing, ids = {}, {}, []
            for i in pool:
                e = entities[i]
                if e["type"] in POUS:
                    owners[i] = i
                    missing[i] = e
                else:
                    owners[i] = owners.get(e["parent"])
                    if e["type"] == self.role:
                        ids.append(i)
                        missing.pop(owners[i], None)
            self.cov["missing_roles"] = len(missing)
            if not ids:
                self.issue("partial", "指定范围内未定位到目标角色，未检索载荷", code="no_target_role")
            code = "missing_body" if self.role == "PouBody" else "missing_variables"
            for e in missing.values():
                self.issue("partial", f"未定位到所属 {self.role} 角色", e, code=code)
            return ids
        i = self.resolve(pool, self.terms[0])
        if i is None:
            return []
        e = entities[i]
        if e["type"] in LIBRARIES:
            self.issue("library_reference", "库引用", e)
            return []
        if e["type"] in HOLDERS:
            self.issue("unsupported", "Holder 是链接信息，需核对所属角色", e)
            return []
        part = "body" if a.command in ("draw", "ladder") else a.part
        if e["type"] in POUS or part or e["type"] in ROLES:
            roles = {"body": {"PouBody"}, "variables": {"Variables"}}.get(part, ROLES)
            ids = [j for j in self.descendants(i, True) if entities[j]["type"] in roles]
            if not ids:
                self.issue("partial", "未定位到请求的子角色", e)
            elif part == "both" and {entities[j]["type"] for j in ids} != ROLES:
                self.issue("partial", "缺少声明或正文角色", e)
            return ids
        # A configuration node can own a member or group children with distinct GUIDs.
        def has_file(j):
            child = entities[j]
            return bool(self.files.get(guid(child["id"]))) or any(path_references(self.project.nodes[j]))
        if has_file(i):
            return [i]
        ids = [j for j in self.descendants(i, True) if entities[j]["type"] not in HOLDERS and has_file(j)]
        if not ids:
            self.issue("partial", "没有匹配的直接载荷，仍需核对工程配置", e)
        return ids

    def execute(self):
        a = self.args
        self.cov["members"] = len(self.project.members)
        if a.command in ("members", "dat"):
            return self.member_query()
        oems = [n for n in self.project.members if n.casefold().endswith(".oem")]
        if not a.oem and len(oems) > 1:
            self.issue("ambiguous", "请用 --oem 指定完整成员路径")
            for name in oems:
                self.emit({"member": name})
            return
        self.project.load_oem(a.oem)
        self.entities = self.project.entities
        self.out["location"] = self.project.oem
        self.cov.update(entities=len(self.entities), index_bytes=self.project.read_bytes[self.project.oem])
        for i, entity in enumerate(self.entities):
            self.by_id[guid(entity["id"]) or entity["id"]].append(i)
            self.children[entity["parent"]].append(i)
        pool = range(len(self.entities))
        if a.scope:
            if a.scope_type:
                pool = [i for i in pool if self.entities[i]["type"].casefold() == a.scope_type.casefold()]
            scope = self.resolve(pool, a.scope.casefold())
            if scope is None:
                if self.role and not self.issues:
                    self.issue("not_found", "未找到指定范围，未检索载荷", code="scope_not_found")
                return
            scope_type = self.entities[scope]["type"]
            if self.role and scope_type in LIBRARIES:
                self.issue("library_reference", "库引用", self.entities[scope])
                return
            if self.role and scope_type in ROLES:
                pool = [scope]
            else:
                pool = list(self.descendants(scope, scope_type in POUS))
        if a.type and not self.role:
            pool = [i for i in pool if self.entities[i]["type"].casefold() == a.type.casefold()]
        if a.command == "list":
            self.out["evidence"] = [{"types": dict(Counter(self.entities[i]["type"] for i in pool))}]
            return
        if a.command == "find":
            exact = self.select(pool, self.terms[0]) if len(self.terms) == 1 else []
            if len(exact) > 1:
                self.issue("ambiguous", "多个精确匹配，请按 ID 或父级路径消歧")
            for i in exact or pool:
                obj = identity(self.entities[i])
                if not self.terms or exact or any(t in value.casefold() for t in self.terms for value in obj.values()):
                    self.emit(obj)
            return
        # Only bind to members in the selected OEM tree when the ZIP holds several projects.
        self.in_scope = set(self.project.members)
        if len(oems) > 1:
            root = PurePosixPath(self.project.oem).parent
            others = {PurePosixPath(n).parent for n in oems if n != self.project.oem}
            if root in others:
                self.issue("ambiguous", "多个 OEM 共用成员目录，需补充成员归属证据")
                return
            self.in_scope = {n for n in self.in_scope if
                             next((p for p in PurePosixPath(n).parents if p == root or p in others), None) == root}
        for name in sorted(self.in_scope):
            path = PurePosixPath(name)
            key = guid(path.stem)
            if key and path.suffix.casefold() in PAYLOADS:
                self.files[key].append(name)
        targets = self.targets(pool)
        self.cov["target_entities"] = len(targets)
        for i in targets:
            e = self.entities[i]
            before = sum(self.issues.values())
            names = self.bind(i)
            if not names and sum(self.issues.values()) == before:
                self.issue("partial", "缺少对应成员或扩展名不匹配", e, code="missing_member")
            for name in names:
                self.payload(name, e)

    def run(self, project=None):
        try:
            with (Project(self.args.archive) if project is None else nullcontext(project)) as self.project:
                self.project.begin_query()
                self.out["query"]["archive"] = "directory" if self.project.is_directory else "file"
                self.execute()
        except (OSError, ValueError, RecursionError) as exc:
            self.issue(error_status(exc), error_reason(exc))
        if hasattr(self, "project"):
            reads = self.project.read_bytes
            self.cov.update(opened=len(reads), read_bytes=sum(reads.values()),
                            opened_paths=list(reads)[:40], paths_truncated=len(reads) > 40)
        total = self.cov["total_matches"]
        end = self.args.offset + len(self.out["matches"])
        page = self.args.offset > 0 or end < total
        clipped = bool(self.truncated_records) or self.cov.get("occurrences_truncated", False)
        self.cov.update(issues=dict(self.issues), truncated=page or clipped,
                        truncated_records=self.truncated_records, has_more=end < total,
                        next_offset=end if end < total else None)
        if self.truncated_records:
            self.cov["issues"]["truncated"] = self.truncated_records
        candidates_only = "ambiguous" in self.issues and not self.out["evidence"]
        if self.role:
            cov = self.cov
            checked = cov["searched_targets"] + cov["empty_targets"]
            cov["unread_targets"] = cov["target_entities"] - checked - cov["partial_targets"]
            cov["search_complete"] = checked > 0 and checked == cov["target_entities"] and not cov["missing_roles"]
        if self.role and self.cov["search_complete"] and not self.cov["searched_targets"]:
            status = "empty"
        elif self.role and (checked or self.cov["partial_targets"]) and not self.cov["search_complete"]:
            status = "partial"
        elif len(self.issues) == 1 and (not total or candidates_only or self.args.command == "dat"):
            status = next(iter(self.issues))
        elif self.issues or page or self.truncated_records:
            status = "partial"
        elif total or (self.args.command == "list" and self.out["evidence"]):
            status = "complete"
        else:
            status = "not_found"
        self.out["status"] = status
        return self.out


if __name__ == "__main__":
    args = arguments()
    if args.command == "batch":
        from smc2_batch import run_batch
        result = run_batch(args.archive, sys.stdin.buffer, arguments, Query)
    else:
        result = Query(args).run()
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    sys.exit(0 if result["status"] in ("complete", "not_found", "empty") else 2)
