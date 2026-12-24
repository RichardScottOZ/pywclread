"""Pure-Python Microsoft MFC ``CArchive`` binary stream reader.

Implements the standard MFC ``CArchive`` object serialization wire protocol
(1-based load table, ``0xFFFF`` new runtime-class tags, ``0x8000 | idx``
existing-class tags, ``0x7FFF`` 32-bit escape tags, ``ReadCount``, ``CString``,
and length-prefixed Win32 ``LOGFONT`` records).
"""

from __future__ import annotations

import struct


class MfcArchiveError(ValueError):
    """Raised when an MFC ``CArchive`` stream is malformed or truncated."""


class MfcReader:
    """Sequential binary reader for an MFC ``CArchive`` byte stream."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.n = len(data)
        # 1-based MFC m_pLoadArray: ("CLASS", name, schema) or ("OBJ", name)
        self.table: list[tuple[str, ...]] = [("NULL",)]

    def read(self, k: int) -> bytes:
        if k < 0 or self.pos + k > self.n:
            raise MfcArchiveError(f"Unexpected EOF at {self.pos:#x} reading {k} bytes (stream len={self.n:#x})")
        out = self.data[self.pos : self.pos + k]
        self.pos += k
        return out

    def u8(self) -> int:
        if self.pos >= self.n:
            raise MfcArchiveError(f"Unexpected EOF at {self.pos:#x} reading u8")
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def u64(self) -> int:
        v = struct.unpack_from("<Q", self.data, self.pos)[0]
        self.pos += 8
        return v

    def f32(self) -> float:
        v = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 4
        return v

    def count(self) -> int:
        """Read an MFC ``CArchive::ReadCount`` integer (u16, or 0xFFFF + u32)."""
        c = self.u16()
        return self.u32() if c == 0xFFFF else c

    def cstring_bytes(self) -> bytes:
        """Read an ANSI MFC ``CString`` raw byte payload."""
        c = self.u8()
        if c == 0xFF:
            c = self.u16()
            if c == 0xFFFF:
                c = self.u32()
        return self.read(c)

    def cstring(self, encoding: str = "latin1") -> str:
        """Read an ANSI MFC ``CString`` decoded as ``latin1`` (Windows-1252 compatible)."""
        return self.cstring_bytes().decode(encoding, errors="replace")

    def skip_logfont(self) -> int:
        """Read and skip a length-prefixed Win32 ``LOGFONT`` (size 0 or 60)."""
        p0 = self.pos
        sz = self.u32()
        if sz not in (0, 60):
            raise MfcArchiveError(f"Expected LOGFONT length 0 or 60 at {p0:#x}, got {sz}")
        self.read(sz)
        return sz

    def read_object_header(self) -> tuple[str | None, int, bool]:
        """Read an MFC ``ReadObject`` tag.

        Returns ``(class_name, schema, is_new)``:
        - ``(None, 0, False)`` for a NULL object pointer (``0x0000``).
        - ``("__REF__", obj_idx, False)`` for a back-reference to a previously loaded object.
        - ``(class_name, schema, True)`` for a new object instance.
        """
        p0 = self.pos
        tag = self.u16()
        if tag == 0x0000:
            return None, 0, False
        if tag == 0x7FFF:
            tag32 = self.u32()
            if tag32 & 0x80000000:
                idx = tag32 & 0x7FFFFFFF
                return self._resolve_class_ref(idx, p0)
            return "__REF__", tag32, False
        if tag == 0xFFFF:
            schema = self.u16()
            clen = self.u16()
            cname = self.read(clen).decode("ascii", errors="replace")
            self.table.append(("CLASS", cname, str(schema)))
            self.table.append(("OBJ", cname))
            return cname, schema, True
        if tag & 0x8000:
            idx = tag & 0x7FFF
            return self._resolve_class_ref(idx, p0)
        return "__REF__", tag, False

    def _resolve_class_ref(self, idx: int, pos: int) -> tuple[str, int, bool]:
        if idx <= 0 or idx >= len(self.table):
            raise MfcArchiveError(f"Invalid MFC class index {idx} at {pos:#x} (table size={len(self.table)})")
        entry = self.table[idx]
        if entry[0] != "CLASS":
            raise MfcArchiveError(f"MFC tag at {pos:#x} references non-class entry {idx}: {entry}")
        cname = entry[1]
        schema = int(entry[2])
        self.table.append(("OBJ", cname))
        return cname, schema, True
