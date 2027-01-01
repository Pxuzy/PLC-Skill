"""Read-only, per-query SMC2 archive/directory and OEM indexes (Python 3.9+)."""

import os
import stat
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

# Limits sized for large real projects (multi-axis/multi-station Sysmac
# exports), not just the samples seen so far. Bomb resistance does not rest
# on entry/OEM counts: declared member/total sizes are checked before any
# decompression, every read is capped at the declared size + 1 and length
# verified, retained cache bytes are bounded (with eviction, see read()),
# and XML parsing has its own depth/node caps. Entry count is paired with
# a total name-character budget so index memory stays bounded even with
# maximally long adversarial names.
MAX_ENTRIES = 50_000
MAX_NAME_CHARS = 16 * 1024**2
MAX_TOTAL_BYTES = 512 * 1024**2
MAX_MEMBER_BYTES = 256 * 1024**2
MAX_READ_BYTES = 64 * 1024**2
MAX_OEM_BYTES = 32 * 1024**2
MAX_CACHE_BYTES = 128 * 1024**2
MAX_ENTITIES = 100_000


def _prompt_zip():
    """A local, non-echoing prompt only. Do not fall back to a redirected stream."""
    import getpass
    import sys
    import warnings

    if not sys.stdin or not sys.stdin.isatty():
        raise ValueError("encrypted ZIP 密码仅可在本地交互终端输入")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass("ZIP 密码（不是 Sysmac 密码，不回显）：").encode("utf-8")
    except (getpass.GetPassWarning, EOFError, OSError, KeyboardInterrupt, UnicodeError):
        raise ValueError("encrypted 无法安全输入 ZIP 密码或已取消") from None
    if not value:
        raise ValueError("encrypted 已取消 ZIP 读取")
    return value


def _checked_stat(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("拒绝链接或重解析点")
    if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1):
        raise ValueError("拒绝特殊文件或硬链接")
    return info


def _zip_entries(archive):
    offsets = set()
    for info in archive.infolist():
        # orig_filename preserves any NULs or backslashes normalized by zipfile.
        name = info.orig_filename
        kind = stat.S_IFMT(info.external_attr >> 16)
        expected = stat.S_IFDIR if info.is_dir() else stat.S_IFREG
        if kind not in (0, expected) or info.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"拒绝 ZIP 链接或特殊成员 {name!r}")
        if info.header_offset in offsets or info.header_offset < 0:
            raise ValueError(f"重复或无效的 ZIP 成员偏移 {name!r}")
        offsets.add(info.header_offset)
        yield name.removesuffix("/"), info.is_dir(), info.file_size


def _entities(root):
    entities, nodes = [], []
    pending = [(root, None)]
    path_chars = 0
    while pending:
        node, parent = pending.pop()
        if node.tag.rsplit("}", 1)[-1] == "Entity":
            attrs = node.attrib
            item = {}
            for key in ("id", "type", "subtype", "name", "DN"):
                if key in attrs:
                    item[key] = attrs[key]
                    continue
                values = {v for k, v in attrs.items() if k.endswith("}" + key)}
                if len(values) > 1:
                    raise ValueError(f"ambiguous OEM 属性 {key} 在不同命名空间中冲突")
                item[key] = next(iter(values), "")
            label = item["name"] or item["DN"] or item["type"] or item["id"] or "[unnamed]"
            path = (entities[parent]["path"] if parent is not None else "") + "/" + label
            # A long ancestor name would otherwise be copied into every descendant.
            path_chars += len(path)
            if len(entities) >= MAX_ENTITIES or len(path) > 4096 or path_chars > 16 * 1024**2:
                raise ValueError("OEM 对象数或路径长度超限；请在 Sysmac Studio 中拆分工程后"
                                 "分别导出子工程，或用 --oem 指定单个 OEM 成员再查")
            item.update(parent=parent, path=path, attrs=attrs)
            parent = len(entities)
            entities.append(item)
            nodes.append(node)
        pending.extend((child, parent) for child in reversed(node))
    if not entities:
        raise ValueError("OEM 未发现 Entity 对象树")
    return entities, nodes


def check_export(original, copy, oem):
    """Verify object identities, not plaintext equivalence. Read only the two indexes."""
    from hashlib import sha256
    from uuid import UUID

    if original.path == copy.path:
        raise ValueError("需要不同的授权副本")
    for project in (original, copy):
        project.load_oem(oem)
    if original.oem != copy.oem:
        raise ValueError("OEM 成员不同")

    def signature(project):
        return [(e["id"], e["type"], e["subtype"], e["name"], e["DN"], e["parent"])
                for e in project.entities]

    if signature(original) != signature(copy):
        raise ValueError("OEM 对象或归属不同")
    ids = [UUID(e["id"]) for e in original.entities if e["type"] == "PouBody"]
    if not ids or len(ids) != len(set(ids)) or any(not i.int for i in ids):
        raise ValueError("程序体身份不明确")
    return {"kind": "authorized_copy", "object_tree": "matched", "content_equivalence": "unverified",
            "original_oem_sha256": sha256(original.read(original.oem)).hexdigest(),
            "copy_oem_sha256": sha256(copy.read(copy.oem)).hexdigest()}


class Project:
    """Index names on entry. Only read selected members, once per context."""

    def __init__(self, path: Path, *, ask_zip=False):
        self.path = Path(path).absolute()
        self.ask_zip = ask_zip
        self.total_reads = {}
        self._archive = None
        self._open = False

    def __enter__(self):
        self._zip_key = None
        self._zip_prompted = False
        self.members, self.read_bytes, self.total_reads = {}, {}, {}
        self.oem, self.entities, self.nodes = None, [], []
        self._files, self._cache = {}, {}
        self._cache_bytes = 0
        info = _checked_stat(self.path)
        self.is_directory = stat.S_ISDIR(info.st_mode)
        if self.is_directory:
            self._index(self._directory_entries())
        else:
            if info.st_size > MAX_TOTAL_BYTES:
                raise ValueError("ZIP 文件大小超限")
            try:
                self._archive = zipfile.ZipFile(self.path, "r")
            except (zipfile.BadZipFile, NotImplementedError) as exc:
                raise ValueError(f"无效 ZIP 工程 {exc}") from exc
            try:
                self._index(_zip_entries(self._archive))
            except BaseException:
                self._archive.close()
                raise
        self._open = True
        return self

    def __exit__(self, *args):
        self._open = False
        self._zip_key = None
        self._cache.clear()
        self._cache_bytes = 0
        if self._archive:
            self._archive.close()
            self._archive = None

    def begin_query(self):
        """Count logical reads independently, including hits in the shared cache."""
        self.read_bytes = {}

    def _directory_entries(self):
        pending = [self.path]
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    name = path.relative_to(self.path).as_posix()
                    info = _checked_stat(path)
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(path)
                        yield name, True, 0
                    else:
                        self._files[name] = info
                        yield name, False, info.st_size

    def _index(self, entries):
        seen = {}
        total = 0
        name_chars = 0
        for name, directory, size in entries:
            if len(seen) >= MAX_ENTRIES or name_chars + len(name) > MAX_NAME_CHARS:
                raise ValueError("工程目录项数量或成员名总长超限；请在 Sysmac Studio 中拆分工程，"
                                 "或提供解包副本中目标设备子目录后再查")
            name_chars += len(name)
            parts = name.split("/")
            if (len(name) > 4096 or len(parts) > 128 or any(c in name for c in "\0\\:")
                    or any(not part or part.endswith((".", " ")) for part in parts)):
                raise ValueError(f"不安全的成员路径 {name!r}")
            key = name.casefold()
            if key in seen:
                raise ValueError(f"重复成员 {name!r}")
            seen[key] = directory
            total += size
            if size > MAX_MEMBER_BYTES or total > MAX_TOTAL_BYTES or (directory and size):
                raise ValueError(f"工程或成员大小超限或无效 {name!r}")
            if not directory:
                self.members[name] = size
        for name in seen:
            parent = name.rpartition("/")[0]
            while parent:
                if seen.get(parent) is False:
                    raise ValueError(f"成员同时用作文件和目录 {parent!r}")
                parent = parent.rpartition("/")[0]

    @contextmanager
    def _open_member(self, name):
        if self._archive:
            info = self._archive.getinfo(name)
            if info.flag_bits & 0x40 or info.compress_type == 99:
                raise ValueError("unsupported 不支持强加密或 AES ZIP，请提供经授权的可读副本")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError(f"unsupported 不支持 ZIP 压缩方式 {info.compress_type}")
            if not info.flag_bits & 1:
                with self._archive.open(info, "r") as stream:
                    yield stream
                return
            if not self.ask_zip:
                raise ValueError("encrypted 传统 ZIP 成员加密，请在本地终端加 --ask-zip-password")
            if not self._zip_prompted:
                self._zip_prompted = True
                self._zip_key = _prompt_zip()
            if self._zip_key is None:
                raise ValueError("encrypted 本次 ZIP 授权未成功，未重试")
            try:
                with self._archive.open(info, "r", pwd=self._zip_key) as stream:
                    yield stream
            except (RuntimeError, zipfile.BadZipFile, EOFError, zlib.error):
                self._zip_key = None
                raise ValueError("encrypted ZIP 密码不匹配或成员损坏，未重试") from None
            return

        path = self.path
        for part in name.split("/"):
            _checked_stat(path)
            path = path / part
        indexed = self._files[name]
        current = _checked_stat(path)
        if not os.path.samestat(current, indexed) or current.st_mtime_ns != indexed.st_mtime_ns:
            raise ValueError(f"工程成员已变化 {name}")
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (not os.path.samestat(opened, indexed) or opened.st_nlink > 1
                    or opened.st_size != indexed.st_size):
                raise ValueError(f"工程成员已变化 {name}")
            yield stream

    def read(self, path: str) -> bytes:
        if not self._open or path not in self.members:
            raise ValueError(f"工程未打开或成员不存在 {path!r}")
        if path in self._cache:
            self.read_bytes[path] = len(self._cache[path])
            return self._cache[path]
        size = self.members[path]
        is_oem = path.casefold().endswith(".oem")
        limit = MAX_OEM_BYTES if is_oem else MAX_READ_BYTES
        if size > limit or size > MAX_CACHE_BYTES:
            hint = ("请在 Sysmac Studio 中拆分工程后分别导出子工程" if is_oem else
                    "文本成员可用 raw 流式分片取原文；结构化解析请缩小目标或拆分工程")
            raise ValueError(f"单项读取字节数超限 {path}；{hint}")
        try:
            with self._open_member(path) as stream:
                data = stream.read(size + 1)
        except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
            raise ValueError(f"无法读取 ZIP 成员 {path} {exc}") from exc
        self.read_bytes[path] = self.total_reads[path] = len(data)
        if len(data) != size:
            raise ValueError(f"成员实际长度与索引不符 {path}")
        # The cache cap bounds retained memory, not total work: evict older
        # members (oldest first) instead of refusing later reads in a batch.
        # Evicted members are simply re-read and re-verified on next access.
        while self._cache and self._cache_bytes + size > MAX_CACHE_BYTES:
            old = next(iter(self._cache))
            self._cache_bytes -= len(self._cache.pop(old))
        self._cache[path] = data
        self._cache_bytes += size
        return data

    def read_text_window(self, path: str, offset: int, chars: int) -> dict:
        """Stream-decode one oversized text member, returning a char window.

        Degradation path for members above MAX_READ_BYTES: memory stays
        bounded by the window plus one chunk, however large the member is
        (declared size is already capped by MAX_MEMBER_BYTES and the actual
        byte count is verified). Offsets count characters of the masked
        text stream, so pages are stable across calls; sensitive
        ``key=value`` lines are masked during the scan even when the key
        lies before the requested window. No structured outline is built.
        """
        import codecs
        import re
        from hashlib import sha256

        if not self._open or path not in self.members:
            raise ValueError(f"工程未打开或成员不存在 {path!r}")
        size = self.members[path]
        sensitive = re.compile(r"password|token|secret|密码|口令", re.I)
        digest = sha256()
        total_bytes = 0
        head = b""
        decoder = None
        encoding = "utf-8"
        # Masked-stream state: current line prefix (before = or :) decides
        # sensitivity; once sensitive, the rest of the line is dropped.
        line_prefix = ""
        line_state = "prefix"  # prefix | value | masked
        masked_lines = 0
        position = 0  # chars emitted into the masked stream so far
        window = []

        def emit(text):
            nonlocal position
            start = position
            position += len(text)
            lo, hi = max(start, offset), min(position, offset + chars)
            if lo < hi:
                window.append(text[lo - start:hi - start])

        def feed(text):
            # Line-segment processing (never char-by-char): each state
            # consumes up to the next newline in one slice.
            nonlocal line_state, line_prefix, masked_lines
            while text:
                if line_state == "masked":
                    end = text.find("\n")
                    if end < 0:
                        return
                    emit("\n")
                    line_state = "prefix"
                    text = text[end + 1:]
                    continue
                if line_state == "value":
                    end = text.find("\n")
                    if end < 0:
                        emit(text)
                        return
                    emit(text[:end + 1])
                    line_state = "prefix"
                    text = text[end + 1:]
                    continue
                # prefix: decide sensitivity from the part before = or :,
                # looking at most 1025 chars into the line.
                end = text.find("\n")
                segment = text if end < 0 else text[:end]
                head = line_prefix + segment[:1025 - len(line_prefix)]
                separators = [i for i in (head.find("="), head.find(":")) if i >= 0]
                if separators:
                    cut = min(separators)
                    key = head[:cut]
                    if sensitive.search(key):
                        emit(key + head[cut] + " [redacted]")
                        masked_lines += 1
                        line_state = "masked"
                    else:
                        emit(line_prefix + segment[:cut - len(line_prefix) + 1])
                        line_state = "value"
                    text = segment[cut - len(line_prefix) + 1:] + ("\n" if end >= 0 else "") + (text[end + 1:] if end >= 0 else "")
                    line_prefix = ""
                    continue
                if end >= 0:
                    emit(line_prefix + segment + "\n")
                    line_prefix = ""
                    text = text[end + 1:]
                elif len(line_prefix) + len(segment) > 1024:
                    # No separator in a long prefix: not a key=value line.
                    emit(line_prefix + segment)
                    line_prefix = ""
                    line_state = "value"
                    return
                else:
                    line_prefix += segment
                    return


        try:
            with self._open_member(path) as stream:
                chunk = stream.read(256 * 1024)
                while chunk:
                    total_bytes += len(chunk)
                    if total_bytes > size:
                        raise ValueError(f"成员实际长度与索引不符 {path}")
                    digest.update(chunk)
                    if decoder is None:
                        head = chunk[:4096]
                        for bom, name in ((codecs.BOM_UTF32_LE, "utf-32-le"),
                                          (codecs.BOM_UTF32_BE, "utf-32-be"),
                                          (codecs.BOM_UTF16_LE, "utf-16-le"),
                                          (codecs.BOM_UTF16_BE, "utf-16-be"),
                                          (codecs.BOM_UTF8, "utf-8-sig")):
                            if chunk.startswith(bom):
                                encoding = name
                                break
                        decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
                        if encoding == "utf-8" and b"\x00" in head:
                            # Binary member: refuse without decompressing the rest.
                            self.read_bytes[path] = self.total_reads[path] = total_bytes
                            return {"text": "", "total_characters": 0, "offset": offset,
                                    "returned_characters": 0, "next_offset": None,
                                    "masked_lines": 0, "sha256": None, "binary": True,
                                    "nrbf": head.startswith(
                                        b"\x00\x01\x00\x00\x00\xff\xff\xff\xff")}
                    text = decoder.decode(chunk)
                    if total_bytes == len(chunk) and text.startswith("\ufeff"):
                        text = text[1:]
                    feed(text)
                    chunk = stream.read(256 * 1024)
                if decoder is not None:
                    feed(decoder.decode(b"", final=True))
        except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
            raise ValueError(f"无法读取 ZIP 成员 {path} {exc}") from exc
        if total_bytes != size:
            raise ValueError(f"成员实际长度与索引不符 {path}")
        if line_state == "prefix" and line_prefix:
            emit(line_prefix)
        self.read_bytes[path] = self.total_reads[path] = size
        text = "".join(window)
        return {"text": text, "total_characters": position, "offset": offset,
                "returned_characters": len(text),
                "next_offset": offset + len(text) if offset + len(text) < position else None,
                "masked_lines": masked_lines, "sha256": digest.hexdigest(),
                "binary": encoding == "utf-8" and b"\x00" in head,
                "nrbf": head.startswith(b"\x00\x01\x00\x00\x00\xff\xff\xff\xff")}

    def load_oem(self, preferred: Optional[str] = None):
        if not self._open:
            raise ValueError("工程未打开")
        names = [name for name in self.members if name.casefold().endswith(".oem")]
        if preferred is None:
            if not names:
                raise ValueError("工程中没有 .oem 成员")
            if len(names) != 1:
                raise ValueError(f"ambiguous 存在 {len(names)} 个 OEM，请指定完整成员路径")
            preferred = names[0]
        elif preferred not in names:
            raise ValueError(f"找不到指定的 OEM 成员 {preferred!r}")
        if self.oem == preferred:
            self.read(preferred)
            return
        from smc2_payload import safe_xml

        self.oem, self.entities, self.nodes = None, [], []
        try:
            self.entities, self.nodes = _entities(safe_xml(self.read(preferred)))
        except OSError as exc:
            raise ValueError(f"无法读取 OEM {preferred} ({type(exc).__name__})") from exc
        self.oem = preferred
