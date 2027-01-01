"""Local, single-FB ST delivery. Consume a bounded get result, never a JSON file."""

from collections import Counter
from hashlib import sha256
from io import BytesIO
from itertools import groupby
import json
import os
from pathlib import Path, PureWindowsPath
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile, ZipInfo

from smc2_hits import _regions


GROUPS = {"VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR", "VAR_TEMP", "VAR_EXTERNAL"}
ATTRIBUTES = ("Ord", "R", "RO", "A", "NTP")
FIELDS = {"N", "D", "G", "GN", "Com", "EC", "AT", "IV", "Const", "group", "comment", "location", "raw", *ATTRIBUTES}
IDENTIFIER = re.compile(r"[^\W\d]\w*")


class ExportError(ValueError):
    """Only fixed diagnostics, never project content or local paths."""


class ConversionError(ExportError):
    """The source is complete, but not representable by this ST renderer."""

    def __init__(self, code):
        self.code = code
        super().__init__("声明属性、类型或地址暂不支持重建，未生成 ST")


def local_target(args, filename):
    """Reject device, network and alternate-stream names before any path resolution."""
    win = PureWindowsPath(filename)
    if (win.drive.startswith("\\\\") or win.is_reserved()
            or any(":" in part for part in win.parts if part != win.anchor)):
        raise ExportError("请使用普通本地文件名导出")
    path = Path(filename)
    parent = path.parent.resolve(strict=True)
    if parent.as_posix().startswith("//"):
        raise ExportError("请将结果导出到本地目录")
    for source in (args.archive, getattr(args, "authorized_copy", None)):
        if source is not None and source.is_dir() and parent.is_relative_to(source.resolve()):
            raise ExportError("导出文件必须位于解包工程目录之外")
    # Resolve only the parent. Never follow a link at the destination itself.
    return parent / path.name


def _is_bare_repository(path):
    """A bare repo has no .git child; it *is* the git directory.

    Recognize it structurally (HEAD + objects/ + refs/) under a *.git name
    so an ordinary folder that merely ends in .git is not refused.
    """
    return (path.name.endswith(".git") and (path / "HEAD").is_file()
            and (path / "objects").is_dir() and (path / "refs").is_dir())


def _new_target(args, filename, what="源码"):
    target = local_target(args, filename)
    if any((p / ".git").exists() or _is_bare_repository(p) for p in target.parents):
        suffix = Path(filename).suffix or ".json"
        raise ExportError(
            f"拒绝将{what}导出到 Git 仓库内：导出文件可能含工程源码与配置，"
            f"写进仓库有误提交风险；请改到仓库外已有本地目录的新文件名，"
            f"如 ../exports/新文件名{suffix}")
    if os.path.lexists(target):
        raise FileExistsError
    return target


def landing_info(filename, target):
    """Report where an export actually landed without echoing local paths.

    The parent directory is resolved before writing, so a symlinked parent
    silently redirects the file. Receipts never contain local paths, so
    report only whether resolution changed the parent; the caller knows
    the name it asked for and can resolve the parent itself to verify.
    """
    given = Path(filename).parent
    differs = given.absolute() != target.parent
    return {"parent_symlink_resolved": differs,
            "note": ("父目录经符号链接解析，实际落点为解析后的父目录加文件名；"
                     "回执不回显本机路径" if differs else
                     "实际落点为所给父目录加文件名；回执不回显本机路径")}


# Fixed receipts per failure code; never echo project content or local paths.
_INCOMPLETE_MESSAGES = {
    "encrypted": "FB 正文受库保护，无法导出完整 ST；变量声明可单独查询，"
                 "原文包不生成是预期结果，未生成任何文件",
    "ambiguous": "目标不唯一，未导出；请用 find 消歧后传完整 ID 或路径，未生成任何文件",
    "missing_member": "缺少目标对应的成员文件，未导出；请核对工程完整性，未生成任何文件",
    "missing_body": "未定位到 FB 正文角色，未导出；请核对目标，未生成任何文件",
    "missing_variables": "未定位到 FB 声明角色，未导出；请核对目标，未生成任何文件",
    "no_target_role": "指定范围内未定位到声明或正文角色，未导出，未生成任何文件",
    "malformed_declaration": "声明表损坏或存疑，未导出；请按成员和行号核对缺口，未生成任何文件",
    "library_reference": "目标是库引用而非可导出的 FB，未生成任何文件",
    "unsupported": "载荷格式或角色不受支持，未导出，未生成任何文件",
    "truncated": "声明或正文超过单条上限被截断，未导出，未生成任何文件",
    "truncated_records": "声明或正文超过单条上限被截断，未导出，未生成任何文件",
    "output_limit": "结果超出单次预算，未导出；请缩小范围后重试，未生成任何文件",
    "evidence_truncated": "成员证据明细被截断，无法确认完整性，未导出，未生成任何文件",
    "parse_failed": "载荷未能解析，未导出，未生成任何文件",
    "partial_parse": "载荷仅部分解析，未导出，未生成任何文件",
    "redacted": "载荷含已遮蔽的敏感字段值，无法确认导出完整，未生成任何文件",
    "read_failed": "成员读取失败，未导出，未生成任何文件",
    "copy_not_verified": "无法确认原工程与授权副本的归属，未导出，未生成任何文件",
    "scope_not_found": "未找到指定范围，未导出，未生成任何文件",
    "not_found": "未找到目标 FB，未导出；请核对名称、完整路径或 ID，未生成任何文件",
    "error": "读取工程时出错，未导出，未生成任何文件",
    "partial": "未取得完整的 FB 声明和正文，未导出；请核对读取缺口，未生成任何文件",
}


def _incomplete(result):
    cov = result["coverage"]
    codes = [item.get("code") for item in cov.get("skipped", [])]
    codes += result.get("partial_reasons", [])
    if cov.get("truncated_records"):
        codes.append("truncated")
    codes.append(result["status"])
    priority = ("encrypted", "ambiguous", "missing_member", "missing_body",
                "missing_variables", "no_target_role", "malformed_declaration",
                "library_reference", "unsupported", "truncated", "truncated_records",
                "output_limit", "evidence_truncated", "parse_failed", "partial_parse",
                "redacted",
                "read_failed", "copy_not_verified", "scope_not_found", "not_found",
                "error", "partial")
    code = next((c for c in priority if c in codes),
                next((c for c in codes if c), "partial"))
    error = ExportError(_INCOMPLETE_MESSAGES.get(
        code, "未取得唯一、完整的 FB 声明和正文，未导出，未生成任何文件"))
    error.code = "truncated" if code == "truncated_records" else code
    return error


def _sources(result):
    cov = result["coverage"]
    if (result["status"] != "complete" or not cov["result_complete"] or cov["truncated"]
            or cov["truncated_records"] or cov.get("output_limited") or cov["skipped"]
            or cov["issues"] or not cov.get("search_complete", True)):
        raise _incomplete(result)
    fb, matches = result["identity"], result["matches"]
    if not fb or fb["type"] != "FunctionBlock" or not IDENTIFIER.fullmatch(fb["name"]):
        raise ExportError("无法确认功能块名称")
    evidence = result["evidence"]
    if (cov["target_entities"] != 2 or len(evidence) != 2
            or {e["format"] for e in evidence} != {"slwd", "st"}):
        raise ExportError("仅支持一个 SLWD 声明表和一个 ST 程序体，不拼接并列或混合语言程序体")
    if not (len(matches) == cov["returned"] == cov["total_matches"] == cov["unique_source_records"]):
        raise ExportError("记录数不一致")
    counts = Counter((m["member"], m["format"]) for m in matches)
    if (any(counts[e["member"], e["format"]] != e["records"] for e in evidence)
            or sum(e["records"] for e in evidence) != len(matches)):
        raise ExportError("成员记录数与返回条目不一致")
    rows, bodies = [], []
    for m in matches:
        owner, data = m["identity"], m["data"]
        role = "Variables" if m["format"] == "slwd" else "PouBody"
        if (owner["type"] != role or not owner["path"].startswith(fb["path"] + "/")
                or data.get("truncated") or m["location"] != data["location"]):
            raise ExportError("声明或正文归属不明、记录不完整")
        (rows if role == "Variables" else bodies).append(data)
    if len(bodies) != 1 or not rows:
        raise ExportError("需要非空声明表及单一 ST 正文，不能推测多段正文的拼接方式")
    body = bodies[0]
    if (body.get("truncated") is not False
            or not (len(body["text"]) == body["returned_characters"] == body["total_characters"])):
        raise ExportError("正文字符数不一致")
    return fb["name"], rows, body


def _header(row):
    group = row["group"]
    const = row.get("Const", "").casefold()
    if group not in GROUPS or const not in ("", "0", "1", "false", "true"):
        raise ExportError("无法确认声明组或常量属性")
    return group + (" CONSTANT" if const in ("1", "true") else "")


def _unsupported(row):
    if row.keys() - FIELDS:
        return "unsupported_attribute"
    if not re.fullmatch(r"[\w.,\[\]*+\\ -]+", row["D"]):
        return "unsupported_type"
    if row.get("AT") and not re.fullmatch(r"%[IQM][XBWDL]?(?:\d+(?:\.\d+)*|\*)", row["AT"], re.I):
        return "unsupported_address"
    return None


def _declaration(row):
    name, dtype = row["N"], row["D"]
    address, initial = row.get("AT", ""), row.get("IV", "")
    if (not IDENTIFIER.fullmatch(name) or not dtype.strip() or "//" in dtype
            or any(token in value for value in (dtype, address) for token in (";", "(*", "*)", ":="))):
        raise ExportError("变量名、类型或地址边界不明确")
    line = "    " + name + (f" AT {address}" if address else "") + " : " + dtype
    if initial:
        # A semicolon inside an IEC string is data, not a second declaration.
        start = 0
        for end, kind, _ in _regions(initial, 0):
            if kind not in ("code", "string") or (kind == "code" and ";" in initial[start:end]):
                raise ExportError("初值含不明确的语句或注释边界")
            start = end
        line += " := " + initial
    # Keep vendor attributes visible without inventing IEC semantics for them.
    notes = [row["comment"]] if row["comment"] else []
    attrs = [f"{key}={row[key]}" for key in ATTRIBUTES if key in row]
    if attrs:
        notes.append("[SLWD " + " ".join(attrs) + "]")
    line += ";" + (" // " + " ".join(notes) if notes else "")
    raw = row["raw"].splitlines()
    field = raw[0].rsplit("\t", 1)[-1].partition("=")[0]
    for continuation in raw[1:]:
        prefix, tab, fields = continuation.partition("\t")
        if prefix.strip() and field != "EC":
            if field != "Com":
                raise ExportError("声明续行归属不明")
            line += "\n    // " + prefix.replace("$t", " ")
        if tab:
            field = fields.rsplit("\t", 1)[-1].partition("=")[0]
    if "EC" in row:
        # JSON escapes CR/LF and controls. Escape the other Unicode line
        # separators too, so no part of a value can leave the // comment.
        value = json.dumps(row["EC"], ensure_ascii=False)
        for char in ("\x85", "\u2028", "\u2029"):
            value = value.replace(char, f"\\u{ord(char):04x}")
        line += "\n    // [SLWD EC] " + value
    return line


def _render(name, rows, body):
    lines = [f"FUNCTION_BLOCK {name}", ""]
    names, groups = set(), Counter()
    reason = None
    # Only coalesce adjacent identical headers: never sort pins by GN, Ord or name.
    for header, declarations in groupby(rows, _header):
        lines.append(header)
        for row in declarations:
            symbol = row["N"].casefold()
            if symbol in names:
                raise ExportError("声明名称重复，不能确认变量身份")
            names.add(symbol)
            lines.append(_declaration(row))
            reason = reason or _unsupported(row)
            groups[header.partition(" ")[0]] += 1
        lines.extend(("END_VAR", ""))
    if groups != Counter(row["group"] for row in rows) or len(names) != len(rows):
        raise ExportError("声明分组或数量不一致")
    # A conversion limitation must never mask a later damaged declaration.
    if reason:
        raise ConversionError(reason)
    prefix = ("\n".join(lines) + "\n").encode("utf-8")
    source = body["text"].encode("utf-8")
    data = prefix + source + b"\nEND_FUNCTION_BLOCK\n"
    return data, {"format": "st", "groups": dict(groups)}


def _source_zip(result, raw_table, body, reason):
    evidence = {e["format"]: e for e in result["evidence"]}
    table = evidence["slwd"]
    if (not isinstance(raw_table, bytes) or len(raw_table) != table["size"]
            or sha256(raw_table).hexdigest() != table["sha256"]):
        raise ExportError("原始变量表与成员校验值不一致")
    text = body["text"].encode("utf-8")
    manifest = {
        "identity": result["identity"], "oem": result["location"], "reason": reason,
        "files": {
            "variables.slwd": {"member": table["member"], "sha256": table["sha256"]},
            "body.st": {"member": evidence["st"]["member"], "location": body["location"],
                        "member_sha256": evidence["st"]["sha256"], "sha256": sha256(text).hexdigest()},
        },
    }
    if "source" in result:
        manifest["source"] = result["source"]
    files = {"variables.slwd": raw_table, "body.st": text,
             "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")}
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in files.items():
            # Fixed timestamps and creator metadata; no local paths or host details.
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100600 << 16
            archive.writestr(entry, data)
    with ZipFile(stream) as archive:
        if archive.namelist() != list(files) or any(archive.read(k) != v for k, v in files.items()):
            raise ExportError("原文包成员回读不一致")
    return stream.getvalue(), {"format": "source_zip", "reason": reason}


def _publish(target, data):
    # Same-directory staging plus exclusive linking: a failed write or a racing
    # creator must never expose a partial export or replace an existing destination.
    staging = None
    try:
        with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as stream:
            staging = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.seek(0)
            if stream.read(len(data) + 1) != data:
                raise ExportError("临时文件回读不一致")
        os.link(staging, target)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def export_st(args, result, *, raw_table=None):
    """Return a bounded receipt even if a failed lookup has many matches."""
    code = None
    chosen = args.export_st
    try:
        target = _new_target(args, args.export_st)
        fallback = _new_target(args, args.fallback_raw) if hasattr(args, "fallback_raw") else None
        name, rows, body = _sources(result)
        try:
            data, summary = _render(name, rows, body)
        except ConversionError as exc:
            if fallback is None:
                raise
            target = fallback
            chosen = args.fallback_raw
            data, summary = _source_zip(result, raw_table, body, exc.code)
        _publish(target, data)
    except ExportError as exc:
        error = str(exc)
        code = getattr(exc, "code", None)
    except FileExistsError:
        error = "目标已存在，请指定新文件名"
    except (OSError, RuntimeError, ValueError, BadZipFile):
        error = "导出失败，请核对本地目录、写入权限及硬链接支持"
    else:
        return {"status": "complete", "exported": True, "verified": True, **summary,
                "variables": len(rows), "body_characters": body["total_characters"],
                "landing": landing_info(chosen, target),
                "sha256": sha256(data).hexdigest(),
                **({"source": result["source"]} if "source" in result else {})}
    cov = result["coverage"]
    code = code or (cov["skipped"][0]["code"] if cov["skipped"] else result["status"])
    return {"status": "error", "exported": False, "error": error,
            **({"code": code} if code != "complete" else {})}
