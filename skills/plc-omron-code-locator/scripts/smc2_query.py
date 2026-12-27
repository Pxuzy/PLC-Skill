"""Offline, scoped SMC2 query. Run with Python 3.9+; see references/zip-query-paths.md."""

import argparse
from collections import Counter, defaultdict
from contextlib import nullcontext
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys
from uuid import UUID

from smc2_index import Project
from smc2_payload import DeclarationIssue, draw_segment, parse_payload


POUS = {"Program", "Function", "FunctionBlock"}
SEARCH_ROLES = {"var": "Variables", "text": "PouBody"}
ROLES = set(SEARCH_ROLES.values())
LIBRARIES = {"PouIFLibraryHolder", "PouIFLibrary"}
HOLDERS = {"SourceHolder", "PouBodySourceHolder"}
DRIVE_EXT = {"param", "drive", "driveconn", "motor", "pvs", "conn", "autotune",
             "serial", "status", "uslc"}
PAYLOADS = {"xml", "dat", "model", "element", "communicationsetting"} | DRIVE_EXT
MAX_CHARS = 500_000
MAX_FULL_BYTES = 12 * 1024**2
MAX_DETAILS_BYTES = 1024**2


def guid(value):
    try:
        return str(UUID(value))
    except ValueError:
        return ""


def identity(entity):
    return {k: entity[k] for k in ("id", "name", "DN", "type", "subtype", "path")}


def json_bytes(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def candidate_summary(names, budget=None):
    """Fit a prefix without serializing the entire (possibly very long) path list."""
    total = len(names)

    def summary(n):
        return {"total": total, "returned": n, "omitted": total - n,
                "truncated": n < total, "members": []}

    count = min(total, 3)
    if budget is not None:
        count = 0
        for n, path in enumerate(names, 1):
            budget -= json_bytes(path) + (2 if n > 1 else 0)
            if json_bytes(summary(n)) > budget:
                break
            count = n
    return dict(summary(count), members=names[:count])


def fields(value, path=()):
    """String leaves, with exact paths for call parameters and embedded ST."""
    if isinstance(value, str):
        yield path, value, False
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from fields(item, path + (index,))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "__type":
                continue
            if (key == "TXT" and isinstance(item, str) and value.get("__type") == "IST"
                    and len(path) == 2 and path[0] == "CLs" and isinstance(path[1], int)):
                yield path + (key,), item, True
            else:
                yield from fields(item, path + (key,))


def display_path(path):
    """Display regular identifiers directly; escape literal punctuation and digit keys."""
    parts = []
    for part in path:
        if isinstance(part, int):
            parts.append(f"[{part}]")
        elif part.isidentifier():
            parts.append(("." if parts else "") + part)
        else:
            parts.append("[" + json.dumps(part, ensure_ascii=False) + "]")
    return "".join(parts)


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


def search_rows(fmt, rows, terms, word_patterns=None, name_only=False, xref=False):
    """Yield a record, its folded terms and a transient text origin for context."""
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
                yield match, by_term, None
        return

    from smc2_hits import MAX_OCCURRENCES, search_text

    for row in rows:
        leaves = fields(row["data"]) if fmt == "ladder" else [(("text",), row["text"], True)]
        for path, value, st in leaves:
            for line_no, line, hits, occurrences in search_text(value, terms, word_patterns, st=st):
                key = display_path(path)
                match = {"location": f"{row['location']}/{key}:L{line_no}",
                         "field": key, "field_path": list(path), "text": line, "terms": hits,
                         "occurrences": occurrences[:MAX_OCCURRENCES]}
                if fmt == "ladder":
                    match["segment"] = row["segment"]
                if len(occurrences) > MAX_OCCURRENCES:
                    match["occurrences_truncated"] = True
                if xref and fmt == "ladder":
                    from smc2_xref import ladder_context
                    context = ladder_context(row["data"], path)
                    if context:
                        match["context"] = context
                yield match, hits, (row["location"], path, value, line_no)


def arguments(argv=None, *, option_error=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("archive", type=Path)
    p.add_argument("command", choices="members list find var text xref get ladder draw dat config batch".split(),
                   help="batch: read a JSON array of query argument arrays from stdin")
    p.add_argument("terms", nargs="*")
    p.add_argument("--oem", help="exact .oem member path for multi-project inputs")
    p.add_argument("--scope", help="exact name, DN, full path, ID or unique ID prefix")
    p.add_argument("--scope-type", help="restrict the scope root to this type before resolving its name")
    p.add_argument("--all", action="store_true", help="search across the OEM, or get --all --part ...")
    p.add_argument("--type", help="filter Entity type; find --type lists objects, list --type counts them")
    p.add_argument("--whole-word", action="store_true",
                   help="var/text: match complete identifiers (uint1 does not match uint12)")
    p.add_argument("--name-only", action="store_true",
                   help="var: match the declaration name (N) exactly, ignoring case")
    p.add_argument("--part", choices=("body", "variables", "both"))
    p.add_argument("--ext", type=str.casefold, choices=sorted(PAYLOADS))
    p.add_argument("--field", help="XML: node/attribute/text; NRBF: class or field name (show safe values)")
    p.add_argument("--segment", type=int, help="one-based Ladder segment number per body")
    p.add_argument("--logic", action="store_true", help="ladder/draw: conservative network interpretation")
    p.add_argument("--ask-zip-password", action="store_true", default=argparse.SUPPRESS,
                   help="prompt locally for traditional ZIP encryption only, never a Sysmac password")
    p.add_argument("--authorized-copy", type=Path, default=argparse.SUPPRESS, metavar="COPY.smc2",
                   help="query a readable Sysmac export only after matching both OEM trees")
    p.add_argument("--full", action="store_true", help="collect all matching records in one bounded pass")
    p.add_argument("--compact", action="store_true", default=argparse.SUPPRESS,
                   help="var/text/xref: show a short evidence page (default 5 matches per side)")
    p.add_argument("--lines", default=argparse.SUPPRESS, metavar="START:END",
                   help="get: inclusive ST lines per body node, 1-based, up to 500 lines")
    p.add_argument("--context", default=argparse.SUPPRESS, type=int, metavar="N",
                   help="text/xref: show 0..50 lines around current-page hits, merged per field")
    p.add_argument("--export", metavar="NEW.json", help="write a full scoped result to a new local JSON file")
    p.add_argument("--export-st", metavar="NEW.st", default=argparse.SUPPRESS,
                   help="get one FunctionBlock: verify and save reconstructed declarations and original ST")
    p.add_argument("--fallback-raw", metavar="NEW.source.zip", default=argparse.SUPPRESS,
                   help="with --export-st: save original SLWD and decoded ST only if conversion is unsupported")
    p.add_argument("--limit", type=int, help="records per page: 1..500 (default 40)")
    p.add_argument("--offset", type=int, default=0, help="zero-based start; resume at coverage.next_offset")
    p.add_argument("--chars", type=int, help="text or structured record characters: 1..500000 (default 3000)")
    argv = sys.argv[1:] if argv is None else argv
    # Never echo an accidentally supplied secret in argparse diagnostics.
    for i, arg in enumerate(argv):
        if (arg.casefold().startswith(("--password", "--zip-password"))
                or (arg.casefold().startswith("--ask-zip-password") and
                    (arg != "--ask-zip-password" or i + 1 < len(argv) and not argv[i + 1].startswith("--")))):
            p.error("不接收明文密码；--ask-zip-password 是无参数的本机交互开关")
    a = p.parse_args(argv)
    if hasattr(a, "compact") or hasattr(a, "context") or hasattr(a, "lines"):
        if a.full or a.export is not None or hasattr(a, "export_st"):
            p.error("局部查询 --compact / --lines / --context 不能与 --full 或文件导出混用")
        if hasattr(a, "compact") and a.command not in ("var", "text", "xref"):
            p.error("--compact 仅适用于 var / text / xref")
        if hasattr(a, "context") and (a.command not in ("text", "xref") or not 0 <= a.context <= 50):
            p.error("--context 仅适用于 text / xref，范围 0..50")
        if hasattr(a, "lines"):
            if (a.command != "get" or a.all or a.part not in (None, "body") or a.ext or a.field is not None
                    or not re.fullmatch(r"[0-9]{1,9}:[0-9]{1,9}", a.lines)):
                p.error("--lines 起:止 仅用于 get 单目标 ST 正文，不接受字段或扩展名筛选")
            first, last = map(int, a.lines.split(":"))
            if not 1 <= first <= last < first + 500:
                p.error("--lines 从 1 起，含首尾，单次最多 500 行")
            a.part = "body"
        elif a.limit is None:
            a.limit = 5
    if option_error and (hasattr(a, "authorized_copy") or hasattr(a, "ask_zip_password")):
        option_error("批量子查询不接受交互授权或外部副本，请单独查询")
    if hasattr(a, "authorized_copy") and (a.command not in ("get", "var", "text", "xref", "ladder", "draw")
                                         or hasattr(a, "ask_zip_password")):
        p.error("--authorized-copy 仅适用于独立的正文或变量查询，不与 ZIP 授权混用")
    if hasattr(a, "authorized_copy"):
        win = PureWindowsPath(a.authorized_copy)
        if (a.authorized_copy.suffix.casefold() not in (".smc2", ".zip") or win.drive.startswith("\\\\")
                or win.is_reserved() or any(":" in s for s in win.parts if s != win.anchor)):
            p.error("授权副本必须为本地 .smc2 或 .zip 文件")
    if hasattr(a, "fallback_raw") and (not hasattr(a, "export_st")
                                       or Path(a.fallback_raw).suffix.casefold() != ".zip"):
        p.error("--fallback-raw 必须配合 --export-st，指定新的 .zip 文件名")
    if hasattr(a, "export_st"):
        if option_error is not None:
            option_error("批量子查询不能写文件，请单独使用 --export-st")
        if (a.command != "get" or a.all or a.export is not None or a.offset or a.ext or a.field is not None
                or a.part not in (None, "both") or (a.type is not None and a.type.casefold() != "functionblock")):
            p.error("--export-st 仅用于 get 单个 FunctionBlock 的完整声明和正文，不能筛选、续页或同时导出 JSON")
        if Path(a.export_st).suffix.casefold() != ".st":
            p.error("--export-st 需要新的 .st 文件名")
        a.type, a.part, a.full = "FunctionBlock", "both", True
    if a.export is not None:
        if option_error is not None:
            option_error("批量子查询不能写文件，请单独使用 --export")
        if not a.export.strip() or Path(a.export).suffix.casefold() != ".json":
            p.error("--export 需要新的 .json 文件名")
        a.full = True
    option_error = option_error or p.error
    if a.full and (a.limit is not None or a.chars is not None):
        p.error("--full / --export / --export-st 自动处理页长和字符数，不可同时指定 --limit、--chars")
    if a.full:
        a.chars = MAX_CHARS
    else:
        a.limit = 40 if a.limit is None else a.limit
        a.chars = 3000 if a.chars is None else a.chars
    if a.logic and a.command not in ("ladder", "draw"):
        p.error("--logic 仅适用于 ladder / draw")
    if a.command == "xref" and (a.type or len(a.terms) != 1):
        p.error("xref 只接收一个变量名，使用 --scope 或 --all 限定范围")
    role = SEARCH_ROLES.get(a.command)
    if role and a.type is not None and a.type.casefold() != role.casefold():
        option_error(f"{a.command} --type 仅允许 {role}，限定对象请用 --scope 和 --scope-type，枚举请用 find --type")
    if a.name_only and a.command != "var":
        option_error("--name-only 仅用于 var")
    if a.command == "batch" and len(argv) != 2:
        p.error("batch 只接收工程路径，各项查询参数放在标准输入的 JSON 数组中")
    if a.scope_type is not None and not a.scope:
        p.error("--scope-type 必须配合 --scope 使用")
    if a.command == "get" and a.all:
        if a.terms or not a.part or a.type or a.scope or a.ext or a.field:
            p.error("get --all 仅按 --part body / variables / both 提取整个 OEM 的程序数据")
    elif a.command in ("get", "ladder", "draw", "dat", "config") and len(a.terms) != 1:
        p.error("该命令需要一个明确的查询目标")
    if a.command in ("var", "text") and not a.terms:
        p.error("请提供关键词")
    if a.command == "find" and not a.terms and not a.type:
        p.error("find 需要关键词，或用 --type 枚举某一类对象")
    if a.whole_word and a.command not in ("var", "text"):
        p.error("--whole-word 仅用于 var 或 text")
    if any(not t.strip() for t in a.terms) or any(v is not None and not v.strip()
                                                for v in (a.scope, a.scope_type, a.type, a.field)):
        p.error("查询条件不能为空")
    if a.command in ("var", "text", "xref") and bool(a.scope) == a.all:
        p.error("选择 --scope 对象 或 --all 指定搜索范围")
    if a.command == "list" and a.terms:
        p.error("list 不接收关键词，可用 find")
    if not ((a.full or 1 <= a.limit <= 500) and a.offset >= 0 and 1 <= a.chars <= MAX_CHARS):
        p.error("limit 1..500, offset >= 0, chars 1..500000")
    if a.segment is not None and (a.segment < 1 or a.command not in ("ladder", "draw")):
        p.error("--segment 仅用于 ladder / draw，序号从 1 开始")
    if a.command in ("members", "dat", "config") and (a.scope or a.type or a.oem):
        p.error("成员查询不读取 OEM，请直接按成员路径或名称筛选")
    if ((a.command != "get" and (a.part or a.ext)) or
            (a.command not in ("get", "dat", "config") and a.field) or
            (a.command not in ("text", "var", "xref", "get") and a.all)):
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
            # Case folding can introduce a combining mark (e.g. U+0130).
            self.word_patterns = {t: re.compile(rf"(?<![\w\u0300-\u036f]){re.escape(t)}(?![\w\u0300-\u036f])")
                                  for t in self.terms}
        self.by_id = defaultdict(list)
        self.children = defaultdict(list)
        self.files = defaultdict(list)
        self.cov = {"opened": 0, "total_matches": 0, "skipped": [], "offset": a.offset}
        if self.role or a.command == "get":
            self.cov["unique_source_records"] = 0
        if self.role or (a.command == "get" and a.all):
            self.cov.update(search_complete=False, target_entities=0, missing_roles=0,
                            searched_targets=0, empty_targets=0, partial_targets=0)
        if self.role:
            self.cov["term_summary"] = list(self.term_counts.values())
        self.out = {"query": {**vars(a), "archive": None}, "status": "not_found",
                    "identity": None, "location": None, "matches": [], "evidence": [],
                    "coverage": self.cov}
        self.out["query"].pop("export", None)
        self.out["query"].pop("export_st", None)
        self.out["query"].pop("fallback_raw", None)
        self.out["query"].pop("authorized_copy", None)
        self.raw_table = None
        self.remaining = MAX_FULL_BYTES
        self.detail_bytes = MAX_DETAILS_BYTES
        self.issues = Counter()
        self.truncated_records = 0
        self.context_budget = MAX_CHARS
        if a.command == "text" and hasattr(a, "context"):
            self.out["contexts"] = []

    def detail(self, items, entry):
        if self.args.full:
            size = json_bytes(entry) + 2
            if size > self.detail_bytes:
                return False
            self.detail_bytes -= size
        elif len(items) >= 40:
            return False
        items.append(entry)
        return True

    def issue(self, status, reason, entity=None, member=None, code=None, *, location=None, candidates=None):
        self.issues[status] += 1
        item = {"status": status, "code": code or status, "reason": reason[:500],
                "member": member, "identity": identity(entity) if entity else None}
        if len(reason) > 500:
            item["reason_truncated"] = True
        if location:
            item["location"] = location
        if candidates:
            budget = None
            if self.args.full:
                # The two-byte {} placeholder accounts for detail()'s list delimiter.
                budget = self.detail_bytes - json_bytes(dict(item, candidates={}))
            item["candidates"] = candidate_summary(candidates, budget)
        self.detail(self.cov["skipped"], item)

    def emit(self, record, *, serialized=None):
        pos = self.cov["total_matches"]
        self.cov["total_matches"] += 1
        if pos < self.args.offset or self.cov.get("output_limited"):
            return
        if not self.args.full and pos >= self.args.offset + self.args.limit:
            return
        if "id" in record:
            # Object candidates keep their original flat fields for existing callers.
            record = {**record, "identity": record}
        if "data" in record:
            original = record["data"]
            record["data"] = self.limit_data(record, serialized)
            if record["format"] == "ladder" and not self.role:
                # A source field named "truncated" is not a trusted preview flag.
                record["data_truncated"] = record["data"] is not original
                if self.args.command == "draw":
                    drawing = {"sketch": None, "topology": "unverified"}
                    if record["data_truncated"]:
                        drawing["reason"] = "请补取完整原段后查看草图"
                    else:
                        drawing["sketch"] = draw_segment(original)
                    record["drawing"] = drawing
            if getattr(self.args, "xref", False):
                from smc2_xref import classify
                classify(record["data"])
        # The matcher already visits every row to count hits. Collect in that same
        # pass rather than re-opening and re-parsing the archive once per page.
        if self.args.full:
            size = json_bytes(record) + 2
            if size > self.remaining:
                self.cov["output_limited"] = True
                self.issue("partial", "结果超出单次预算，请从 next_offset 续查或缩小范围",
                           code="output_limit")
                return
            self.remaining -= size
        self.out["matches"].append(record)

    def limit_data(self, record, serialized=None):
        data = record["data"]
        if getattr(self.args, "compact", False) and record["format"] == "slwd":
            # Do not spend the character budget on a second copy of the raw line.
            data = {k: data[k] for k in ("N", "D", "group", "AT", "IV", "Const", "comment",
                                        "matched_fields", "matched_fields_by_term") if k in data}
        plain = record["format"] == "st" or self.args.command == "text"
        value = data["text"] if plain else serialized or json.dumps(data, ensure_ascii=False)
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
        if e["type"] in ROLES:
            # A drive sidecar cannot establish a missing declaration or body.
            names = [n for n in names if PurePosixPath(n).suffix[1:].casefold() not in DRIVE_EXT]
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
                self.issue("ambiguous", "显式引用与候选成员冲突，请用 --full 核对候选及 OEM 归属", e,
                           candidates=sorted(set(names) | paths))
                return []
            name = next(iter(paths))
            if e["type"] in ROLES and PurePosixPath(name).suffix[1:].casefold() in DRIVE_EXT:
                self.issue("unsupported", "驱动配置不能作为变量声明或程序正文", e, name)
                return []
            if self.args.ext and not name.casefold().endswith("." + self.args.ext):
                return []
            names = [name]
        if len(names) > 1:
            self.issue("ambiguous", "同 ID 多成员，请用 --full 或 members <GUID> --full 核实归属，"
                       "仅当扩展名可消歧时使用 get --ext", e, candidates=names)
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
        device = PurePosixPath(name).suffix[1:].casefold() in DRIVE_EXT
        fmt, rows, warnings = parse_payload(raw, kind, device=device, field=a.field)
        if fmt == "slwd" and hasattr(a, "fallback_raw"):
            # Keep the bytes from this read outside the JSON result. Delivery
            # requires exactly one table and verifies its digest before use.
            self.raw_table = raw
        binary = fmt == "nrbf"
        if binary:
            header = rows[0]
            decoded = "stream_end" in header
            # The header is evidence, never a positive field hit.
            if a.field:
                rows = rows[1:]
        stats = {"member": name, "format": fmt, "size": len(raw), "sha256": sha256(raw).hexdigest(),
                 "records": len(rows)}
        if binary:
            stats["nrbf"] = header
        if fmt == "encrypted":
            stats["protection"] = "sysmac_data"
        if fmt == "ladder":
            stats.update(elements=dict(Counter(str(c.get("__type", "?"))
                                               for row in rows for c in row["data"]["CLs"])),
                         VLs=sum(len(row["data"].get("VLs", [])) for row in rows))
            stats["topology"] = "unverified"
        if not self.detail(self.out["evidence"], stats):
            self.cov["evidence_truncated"] = True
        if (self.role or (a.command == "get" and a.all)) and fmt == "empty" and not warnings:
            self.cov["empty_targets"] += 1
            return
        if fmt == "encrypted":
            self.issue("encrypted", "Sysmac 数据保护：在 Sysmac Studio 中授权并导出可读副本，ZIP 密码不适用",
                       entity, name)
            return
        if fmt in ("unknown", "empty") or (binary and not decoded):
            state = {"unknown": "unsupported", "nrbf": "unsupported"}.get(fmt, fmt)
            if self.role and fmt == "empty":
                state = "partial"
            for warning in warnings or [fmt]:
                self.issue(state, warning, entity, name, "parse_failed" if fmt == "unknown" else state)
            if fmt != "nrbf" or a.command != "dat":
                return
        elif binary:
            for warning in warnings:
                self.issue("partial", warning, entity, name, "partial_parse")
        elif warnings:
            for warning in warnings:
                if isinstance(warning, DeclarationIssue):
                    self.issue("partial", warning, entity, name, warning.code, location=warning.location)
                else:
                    self.issue("partial" if rows else "error", warning, entity, name,
                               "partial_parse" if rows else "parse_failed")
            if not rows and fmt != "slwd":
                return
        if device and fmt != "xml":
            self.issue("unsupported", "不能确认为驱动配置 XML", entity, name)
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
            rows = search_rows(fmt, rows, self.terms, self.word_patterns, a.name_only,
                               getattr(a, "xref", False))
        elif hasattr(a, "lines"):
            if fmt != "st":
                self.issue("unsupported", "--lines 只读取 ST 正文，不能按梯形图字段取行", entity, name)
                return
            first, last = map(int, a.lines.split(":"))
        elif a.command in ("ladder", "draw"):
            if fmt != "ladder":
                self.issue("unsupported", "非可读梯形图", entity, name)
                return
        fields_on_page = {}
        for row in rows:
            if self.role:
                row, hits, origin = row
                if count_source:
                    for term in hits:
                        self.term_counts[term]["records"] += 1
            elif hasattr(a, "lines"):
                from smc2_hits import line_range
                total, text = line_range(row["text"], first, last)
                if total < last:
                    self.issue("partial", f"正文共 {total} 行，请核对请求区间", entity, name,
                               "line_range_missing" if text is None else "line_range_clipped",
                               location=row["location"])
                    self.cov["line_range_clipped"] = True
                if text is None:
                    continue
                row = dict(row, text=text, start_line=first, end_line=min(total, last), total_lines=total)
            if a.segment and a.segment != row.get("segment"):
                continue
            data = row["data"] if fmt == "ladder" and not self.role else row
            if a.field and not binary and a.field.casefold() not in json.dumps(data, ensure_ascii=False).casefold():
                continue
            match = {"identity": identity(entity) if entity else None, "member": name,
                     "location": row["location"], "format": fmt, "data": data}
            if fmt == "ladder":
                match["segment"] = row["segment"]
            serialized = None
            if a.logic:
                from smc2_logic import analyze_segment, unverified
                # Count the same analyses that can be returned, even off-page.
                serialized = json.dumps(data, ensure_ascii=False)
                if warnings:
                    analysis = unverified("载荷解析有缺口")
                elif len(serialized) > a.chars:
                    analysis = unverified("原段预览不完整，请先补取原段再核对候选网络")
                else:
                    analysis = analyze_segment(data)
                self.cov["logic"][analysis["status"]] += 1
                self.cov["network"][analysis["network"]["status"]] += 1
                match["logic"] = analysis
            if count_source and "unique_source_records" in self.cov:
                self.cov["unique_source_records"] += 1
            index = len(self.out["matches"])
            self.emit(match, serialized=serialized)
            if "contexts" in self.out and index < len(self.out["matches"]):
                location, path, value, number = origin
                _, hits = fields_on_page.setdefault((location, path), (value, []))
                hits.append((index, number))
        for value, hits in fields_on_page.values():
            from smc2_hits import context_windows
            windows, self.context_budget = context_windows(value, hits, a.context, a.chars, self.context_budget)
            self.out["contexts"].extend(windows)
            if any(w["truncated"] for w in windows):
                self.cov["contexts_truncated"] = True
                self.issue("partial", "上下文超出字符预算，请缩小窗口、减少页长或调大 --chars",
                           entity, name, "context_limit")
        if self.role or (a.command == "get" and a.all):
            self.cov["partial_targets" if warnings else "searched_targets"] += 1

    def member_query(self):
        names = self.project.members
        if self.args.command == "members":
            for name, size in names.items():
                if not self.terms or any(t in name.casefold() for t in self.terms):
                    self.emit({"member": name, "size": size, "status": "listed"})
            return
        key = self.terms[0]
        suffixes = {"dat"} if self.args.command == "dat" else DRIVE_EXT
        candidates = [n for n in names if PurePosixPath(n).suffix[1:].casefold() in suffixes]
        found = [n for n in candidates if n.casefold() == key]
        if not found:
            found = [n for n in candidates if PurePosixPath(n).name.casefold().startswith(key)]
        if len(found) == 1:
            self.out["location"] = found[0]
            self.payload(found[0])
        elif found:
            for name in found:
                self.emit({"member": name, "size": names[name]})
            self.issue("ambiguous", "多个成员候选，请指定完整成员路径")

    def targets(self, pool):
        a = self.args
        entities = self.entities
        if self.role or (a.command == "get" and a.all):
            # OEM order is parent first. A nested POU starts its own set of roles.
            requested = {self.role} if self.role else {
                "body": {"PouBody"}, "variables": {"Variables"}, "both": ROLES}[a.part]
            owners, missing, ids = {}, {}, []
            for i in pool:
                e = entities[i]
                if e["type"] in POUS:
                    owners[i] = i
                    for role in sorted(requested):
                        missing[i, role] = e
                else:
                    owners[i] = owners.get(e["parent"])
                    if e["type"] in requested:
                        ids.append(i)
                        missing.pop((owners[i], e["type"]), None)
            self.cov["missing_roles"] = len(missing)
            if not ids:
                self.issue("partial", "指定范围内未定位到目标角色，未检索载荷", code="no_target_role")
            for (_, role), e in missing.items():
                code = "missing_body" if role == "PouBody" else "missing_variables"
                self.issue("partial", f"未定位到所属 {role} 角色", e, code=code)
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
            names = self.files.get(guid(child["id"]), ())
            paths = path_references(self.project.nodes[j])
            return any(not a.ext or n.casefold().endswith("." + a.ext) for n in chain(names, paths))
        if has_file(i):
            return [i]
        ids = [j for j in self.descendants(i, True) if entities[j]["type"] not in HOLDERS and has_file(j)]
        if not ids:
            self.issue("partial", "没有匹配的直接载荷，仍需核对工程配置", e)
        return ids

    def execute(self):
        a = self.args
        if a.logic:
            self.cov["logic"] = Counter()
            self.cov["network"] = Counter()
        self.cov["members"] = len(self.project.members)
        if a.command in ("members", "dat", "config"):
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
                if not self.issues:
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
            if key and path.suffix[1:].casefold() in PAYLOADS:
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

    def _authorized(self):
        """Do not splice plaintext into the original or claim the two versions are equal."""
        from smc2_index import check_export

        original = Project(self.args.archive)
        copy = Project(self.args.authorized_copy)
        try:
            with original, copy:
                proof = check_export(original, copy, self.args.oem)
                child = argparse.Namespace(**vars(self.args))
                del child.authorized_copy
                child.archive = copy.path
                query = Query(child)
                result = query.run(project=copy)
                self.raw_table = query.raw_table
                result["source"] = proof
        except (OSError, ValueError, RecursionError):
            self.issue("error", "无法确认原工程与授权副本的 OEM 归属，未读取正文。请核实版本或单独查询可读副本",
                       code="copy_not_verified")
            self.cov.update(returned=0, result_complete=False, issues=dict(self.issues))
            result = self.out
            result["status"] = "error"
        # Count both OEM reads even when a mismatched pair was rejected.
        cov = result["coverage"]
        cov["opened"] = len(original.total_reads) + len(copy.total_reads)
        cov["original_index_bytes"] = sum(original.total_reads.values())
        cov["read_bytes"] = cov["original_index_bytes"] + sum(copy.total_reads.values())
        return result

    def run(self, project=None):
        if hasattr(self.args, "authorized_copy"):
            return self._authorized()
        try:
            ctx = nullcontext(project) if project is not None else Project(
                self.args.archive, ask_zip=getattr(self.args, "ask_zip_password", False))
            with ctx as self.project:
                self.project.begin_query()
                self.out["query"]["archive"] = "directory" if self.project.is_directory else "file"
                if self.args.command == "xref":
                    from smc2_xref import xref
                    return xref(self.args, self.project, Query)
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
        clipped = bool(self.truncated_records) or any(self.cov.get(k) for k in
                  ("occurrences_truncated", "contexts_truncated", "line_range_clipped"))
        self.cov.update(issues=dict(self.issues), truncated=page or clipped,
                        truncated_records=self.truncated_records, has_more=end < total,
                        next_offset=end if self.args.offset < end < total else None)
        if self.truncated_records:
            self.cov["issues"]["truncated"] = self.truncated_records
        candidates_only = "ambiguous" in self.issues and not self.out["evidence"]
        if "searched_targets" in self.cov:
            cov = self.cov
            checked = cov["searched_targets"] + cov["empty_targets"]
            cov["unread_targets"] = cov["target_entities"] - checked - cov["partial_targets"]
            cov["search_complete"] = checked > 0 and checked == cov["target_entities"] and not cov["missing_roles"]
        if self.cov.get("search_complete") and not self.cov["searched_targets"]:
            status = "empty"
        elif ("searched_targets" in self.cov and (checked or self.cov["partial_targets"])
              and not self.cov["search_complete"]):
            status = "partial"
        elif len(self.issues) == 1 and (not total or candidates_only or self.args.command in ("dat", "config")):
            status = next(iter(self.issues))
        elif self.issues or page or clipped or (self.args.full and self.cov.get("evidence_truncated")):
            status = "partial"
        elif total or (self.args.command == "list" and self.out["evidence"]):
            status = "complete"
        else:
            status = "not_found"
        self.out["status"] = status
        self.cov["returned"] = len(self.out["matches"])
        skipped = self.cov["skipped"]
        self.cov["skipped_truncated"] = (
            sum(self.issues.values()) > len(skipped) or
            any(item.get("reason_truncated") or item.get("candidates", {}).get("truncated") for item in skipped))
        needs_source = self.args.command in ("get", "ladder", "draw", "config", "dat")
        self.cov["result_complete"] = (
            status in ("complete", "empty", "not_found") and self.cov.get("search_complete", True)
            and not self.cov["truncated"] and not self.cov.get("evidence_truncated")
            and not self.cov["skipped_truncated"] and not self.issues.get("not_found")
            and (not needs_source or bool(self.out["evidence"])))
        if getattr(self.args, "compact", False):
            compact_page(self.out)
        return self.out


def compact_page(page):
    """Reduce a search page only after coverage, roles and pagination are final."""
    sources = page["sources"] = []
    indices = {}
    for match in page["matches"]:
        if "data" not in match:  # Keep ambiguous object/OEM choices, not fake source hits.
            continue
        owner, member = match.pop("identity"), match.pop("member")
        key = (owner["id"], owner["path"], member)
        if key not in indices:
            indices[key] = len(sources)
            sources.append({"identity": owner, "member": member, "format": match["format"]})
        match["source"] = indices[key]
        match.pop("format")
        data = match["data"]
        data.pop("location", None)
        data.pop("field", None)
        if not data.get("truncated"):
            data.pop("total_characters", None)
            data.pop("returned_characters", None)
    # Full member digests and read paths remain available without --compact.
    page.pop("evidence")
    for key in ("opened_paths", "paths_truncated", "entities", "members", "index_bytes"):
        page["coverage"].pop(key, None)
    page["query"] = {k: v for k, v in page["query"].items() if v is not None and v is not False}


def export_json(args, result):
    """Only a direct CLI request may create a new local result; never overwrite."""
    from smc2_export import local_target

    try:
        target = local_target(args, args.export)
        result["query"].pop("export", None)
        data = (json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        with target.open("xb") as stream:
            stream.write(data)
    except (OSError, RuntimeError, ValueError, RecursionError):
        return {"status": "error", "error": "导出失败，请核对本地新文件名和权限，已存在的文件不会覆盖"}
    cov = result["coverage"]
    return {"status": result["status"], "exported": True, "bytes": len(data),
            **({"source": result["source"]} if "source" in result else {}),
            "sha256": sha256(data).hexdigest(),
            "coverage": {k: v for k, v in cov.items() if k not in
                         ("opened_paths", "term_summary", "skipped")}}


if __name__ == "__main__":
    args = arguments()
    if args.command == "batch":
        from smc2_batch import run_batch
        result = run_batch(args.archive, sys.stdin.buffer, arguments, Query)
    else:
        query = Query(args)
        result = query.run()
        if hasattr(args, "export_st"):
            from smc2_export import export_st
            result = export_st(args, result, raw_table=query.raw_table)
        elif args.export is not None and result["status"] != "error":
            result = export_json(args, result)
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    sys.exit(0 if result["status"] in ("complete", "not_found", "empty") else 2)
