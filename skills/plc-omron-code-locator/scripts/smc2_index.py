"""Read-only, per-query SMC2 archive/directory and OEM indexes (Python 3.9+)."""

import os
import stat
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

MAX_ENTRIES = 5_000
MAX_TOTAL_BYTES = 512 * 1024**2
MAX_MEMBER_BYTES = 256 * 1024**2
MAX_READ_BYTES = 32 * 1024**2
MAX_OEM_BYTES = 8 * 1024**2
MAX_CACHE_BYTES = 128 * 1024**2
MAX_ENTITIES = 50_000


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
            if len(entities) >= MAX_ENTITIES or len(path) > 4096 or path_chars > 8 * 1024**2:
                raise ValueError("OEM 对象数或路径长度超限")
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
        for name, directory, size in entries:
            if len(seen) >= MAX_ENTRIES:
                raise ValueError("工程目录项数量超限")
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
        limit = MAX_OEM_BYTES if path.casefold().endswith(".oem") else MAX_READ_BYTES
        if size > limit or sum(self.total_reads.values()) + size > MAX_CACHE_BYTES:
            raise ValueError(f"单项或累计读取字节数超限 {path}")
        try:
            with self._open_member(path) as stream:
                data = stream.read(size + 1)
        except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
            raise ValueError(f"无法读取 ZIP 成员 {path} {exc}") from exc
        self.read_bytes[path] = self.total_reads[path] = len(data)
        if len(data) != size:
            raise ValueError(f"成员实际长度与索引不符 {path}")
        self._cache[path] = data
        return data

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
