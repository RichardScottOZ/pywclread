"""Pure-Python OLE2 Compound Binary File (CFBF v3/v4) stream reader.

Implements the documented Microsoft Compound File Binary Format (MS-CFB)
read-only subset needed to extract named streams (specifically ``Contents``)
from binary ``.wcl`` borehole files with zero external dependencies.
"""

from __future__ import annotations

import struct

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREESECT = 0xFFFFFFFF
_ENDOFCHAIN = 0xFFFFFFFE
_FATSECT = 0xFFFFFFFD
_DIFSECT = 0xFFFFFFFC


class Ole2FormatError(ValueError):
    """Raised when input bytes are not a valid OLE2 Compound Binary File."""


def list_ole2_streams(data: bytes) -> dict[str, int]:
    """Return ``{stream_name: byte_size}`` for all streams in an OLE2 file."""
    entries, _ = _parse_directory(data)
    return {name: size for name, (obj_type, _, size) in entries.items() if obj_type == 2}


def extract_ole2_stream(data: bytes, stream_name: str = "Contents") -> bytes:
    """Extract a named stream from an OLE2 Compound Binary container."""
    entries, ctx = _parse_directory(data)
    if stream_name not in entries:
        avail = sorted(k for k, v in entries.items() if v[0] == 2)
        raise KeyError(f"OLE2 stream {stream_name!r} not found (available: {avail})")
    obj_type, start_sec, stream_size = entries[stream_name]
    if obj_type != 2:
        raise Ole2FormatError(f"OLE2 entry {stream_name!r} is not a stream (type={obj_type})")
    if stream_size == 0:
        return b""

    if stream_size < ctx["mini_cutoff"]:
        root_info = ctx["root_entry"]
        if root_info is None:
            raise Ole2FormatError("OLE2 mini-stream requested but Root Entry is missing")
        mini_stream = _read_fat_chain(data, ctx["fat"], root_info[0], ctx["sec_size"], root_info[1])
        mfat_bytes = _read_fat_chain(
            data,
            ctx["fat"],
            ctx["first_minifat_sec"],
            ctx["sec_size"],
            ctx["n_minifat_secs"] * ctx["sec_size"],
        )
        mfat = struct.unpack_from(f"<{len(mfat_bytes) // 4}I", mfat_bytes, 0)
        mini_sec_size = ctx["mini_sec_size"]
        chunks: list[bytes] = []
        s = start_sec
        seen: set[int] = set()
        while s < _DIFSECT and s not in seen:
            seen.add(s)
            off = s * mini_sec_size
            chunks.append(mini_stream[off : off + mini_sec_size])
            if s >= len(mfat):
                break
            s = mfat[s]
        return b"".join(chunks)[:stream_size]

    return _read_fat_chain(data, ctx["fat"], start_sec, ctx["sec_size"], stream_size)


def _sec_off(sec_id: int, sec_size: int) -> int:
    return (sec_id + 1) * sec_size


def _read_fat_chain(
    data: bytes,
    fat: list[int],
    start_sec: int,
    sec_size: int,
    expected_size: int | None = None,
) -> bytes:
    chunks: list[bytes] = []
    s = start_sec
    seen: set[int] = set()
    total = 0
    while s < _DIFSECT and s not in seen:
        seen.add(s)
        off = _sec_off(s, sec_size)
        if off + sec_size > len(data):
            chunks.append(data[off:])
            break
        chunks.append(data[off : off + sec_size])
        total += sec_size
        if expected_size is not None and total >= expected_size:
            break
        if s >= len(fat):
            break
        s = fat[s]
    out = b"".join(chunks)
    return out[:expected_size] if expected_size is not None else out


def _parse_directory(data: bytes) -> tuple[dict[str, tuple[int, int, int]], dict]:
    if len(data) < 512 or data[:8] != OLE2_MAGIC:
        raise Ole2FormatError("Input is not an OLE2 Compound Binary file (missing D0 CF 11 E0 magic)")

    major_ver = struct.unpack_from("<H", data, 26)[0]
    sec_shift = struct.unpack_from("<H", data, 30)[0]
    mini_shift = struct.unpack_from("<H", data, 32)[0]
    if sec_shift not in (9, 12):
        raise Ole2FormatError(f"Unsupported OLE2 sector shift: {sec_shift}")
    sec_size = 1 << sec_shift
    mini_sec_size = 1 << mini_shift

    first_dir_sec = struct.unpack_from("<I", data, 48)[0]
    mini_cutoff = struct.unpack_from("<I", data, 56)[0]
    first_minifat_sec = struct.unpack_from("<I", data, 60)[0]
    n_minifat_secs = struct.unpack_from("<I", data, 64)[0]
    first_difat_sec = struct.unpack_from("<I", data, 68)[0]
    n_difat_secs = struct.unpack_from("<I", data, 72)[0]

    fat_secs = [x for x in struct.unpack_from("<109I", data, 76) if x < _DIFSECT]
    difat_sec = first_difat_sec
    seen_difat: set[int] = set()
    for _ in range(n_difat_secs):
        if difat_sec >= _DIFSECT or difat_sec in seen_difat:
            break
        seen_difat.add(difat_sec)
        off = _sec_off(difat_sec, sec_size)
        if off + sec_size > len(data):
            break
        vals = struct.unpack_from(f"<{sec_size // 4}I", data, off)
        fat_secs.extend(x for x in vals[:-1] if x < _DIFSECT)
        difat_sec = vals[-1]

    fat: list[int] = []
    per_sec = sec_size // 4
    for fs in fat_secs:
        off = _sec_off(fs, sec_size)
        if off + sec_size <= len(data):
            fat.extend(struct.unpack_from(f"<{per_sec}I", data, off))

    dir_bytes = _read_fat_chain(data, fat, first_dir_sec, sec_size)
    entries: dict[str, tuple[int, int, int]] = {}
    root_entry: tuple[int, int] | None = None
    for off in range(0, len(dir_bytes), 128):
        ent = dir_bytes[off : off + 128]
        if len(ent) < 128:
            break
        name_len = struct.unpack_from("<H", ent, 64)[0]
        obj_type = ent[66]
        if obj_type == 0 or name_len < 2 or name_len > 64:
            continue
        name = ent[: name_len - 2].decode("utf-16-le", errors="replace")
        start_sec = struct.unpack_from("<I", ent, 116)[0]
        stream_size = struct.unpack_from("<Q" if major_ver == 4 else "<I", ent, 120)[0]
        if obj_type == 5:
            root_entry = (start_sec, stream_size)
        entries[name] = (obj_type, start_sec, stream_size)

    return entries, {
        "sec_size": sec_size,
        "mini_sec_size": mini_sec_size,
        "mini_cutoff": mini_cutoff,
        "first_minifat_sec": first_minifat_sec,
        "n_minifat_secs": n_minifat_secs,
        "fat": fat,
        "root_entry": root_entry,
    }
