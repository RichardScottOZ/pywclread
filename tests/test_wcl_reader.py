"""Self-contained synthetic unit tests for pywclread (no external data required)."""

from __future__ import annotations

import csv
import math
import struct
from pathlib import Path

import pytest

from pywclread import (
    Ole2FormatError,
    WclFormatError,
    export_csv,
    export_fractures_csv,
    export_las,
    export_lithology_csv,
    export_parquet,
    export_xarray,
    extract_ole2_stream,
    list_ole2_streams,
    read_wcl,
)
from pywclread.cli import main as cli_main

# ---------------------------------------------------------------------------
# Minimal OLE2 + MFC CArchive synthetic builders (for clean unit tests only)
# ---------------------------------------------------------------------------


def _build_ole2_single_stream(stream_name: str, payload: bytes) -> bytes:
    """Build a minimal valid OLE2 CFBF v3 (512 B sector) file with one stream >= 4096 B."""
    sec_size = 512
    # Pad stream payload >= 4096 bytes so it lives in regular FAT (not MiniFAT)
    actual_size = len(payload)
    n_stream_secs = max(1, (max(actual_size, 4096) + sec_size - 1) // sec_size)
    # Sector layout: 0 = FAT, 1 = Directory, 2..(2+n_stream_secs-1) = stream data
    fat_sec = 0
    dir_sec = 1
    first_stream_sec = 2
    total_secs = 2 + n_stream_secs

    # 512-byte OLE2 header
    hdr = bytearray(512)
    hdr[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<H", hdr, 24, 0x003E)  # minor ver
    struct.pack_into("<H", hdr, 26, 0x0003)  # major ver 3
    struct.pack_into("<H", hdr, 28, 0xFFFE)  # little endian
    struct.pack_into("<H", hdr, 30, 9)  # sector shift 512
    struct.pack_into("<H", hdr, 32, 6)  # mini sector shift 64
    struct.pack_into("<I", hdr, 44, 1)  # 1 FAT sector
    struct.pack_into("<I", hdr, 48, dir_sec)
    struct.pack_into("<I", hdr, 56, 4096)  # mini cutoff
    struct.pack_into("<I", hdr, 60, 0xFFFFFFFE)  # no minifat
    struct.pack_into("<I", hdr, 64, 0)
    struct.pack_into("<I", hdr, 68, 0xFFFFFFFE)  # no difat
    struct.pack_into("<I", hdr, 72, 0)
    for i in range(109):
        struct.pack_into("<I", hdr, 76 + i * 4, fat_sec if i == 0 else 0xFFFFFFFF)

    # FAT sector (128 u32 entries)
    fat = [0xFFFFFFFF] * 128
    fat[fat_sec] = 0xFFFFFFFD  # FATSECT
    fat[dir_sec] = 0xFFFFFFFE  # ENDOFCHAIN
    for i in range(n_stream_secs):
        sec_id = first_stream_sec + i
        fat[sec_id] = sec_id + 1 if i + 1 < n_stream_secs else 0xFFFFFFFE
    assert total_secs <= 128
    fat_bytes = struct.pack("<128I", *fat)

    # Directory sector (4 x 128B entries: Root Entry + target stream)
    dir_bytes = bytearray(512)

    def _put_dir_entry(slot: int, name: str, obj_type: int, start_s: int, size: int, child: int = 0xFFFFFFFF):
        off = slot * 128
        raw_name = (name + "\x00").encode("utf-16-le")
        dir_bytes[off : off + len(raw_name)] = raw_name
        struct.pack_into("<H", dir_bytes, off + 64, len(raw_name))
        dir_bytes[off + 66] = obj_type
        dir_bytes[off + 67] = 1  # black
        struct.pack_into("<III", dir_bytes, off + 68, 0xFFFFFFFF, 0xFFFFFFFF, child)
        struct.pack_into("<II", dir_bytes, off + 116, start_s, size)

    _put_dir_entry(0, "Root Entry", 5, 0xFFFFFFFE, 0, child=1)
    _put_dir_entry(1, stream_name, 2, first_stream_sec, max(actual_size, 4096))

    # Stream sectors (keep exact actual_size in dir if >=4096, else pad contents with zeros)
    padded_payload = payload.ljust(n_stream_secs * sec_size, b"\x00")
    if actual_size >= 4096:
        struct.pack_into("<I", dir_bytes, 128 + 120, actual_size)
    return bytes(hdr) + fat_bytes + bytes(dir_bytes) + padded_payload


class _MfcWriter:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.classes: dict[tuple[str, int], int] = {}
        self.next_idx = 1

    def write(self, b: bytes) -> None:
        self.buf.extend(b)

    def u8(self, v: int) -> None:
        self.buf.append(v & 0xFF)

    def u16(self, v: int) -> None:
        self.buf.extend(struct.pack("<H", v))

    def u32(self, v: int) -> None:
        self.buf.extend(struct.pack("<I", v))

    def u64(self, v: int) -> None:
        self.buf.extend(struct.pack("<Q", v))

    def f32(self, v: float) -> None:
        self.buf.extend(struct.pack("<f", v))

    def count(self, n: int) -> None:
        if n < 0xFFFF:
            self.u16(n)
        else:
            self.u16(0xFFFF)
            self.u32(n)

    def cstring_bytes(self, b: bytes) -> None:
        n = len(b)
        if n < 0xFF:
            self.u8(n)
        else:
            self.u8(0xFF)
            self.u16(n)
        self.write(b)

    def cstring(self, s: str) -> None:
        self.cstring_bytes(s.encode("latin1"))

    def obj(self, cname: str, schema: int) -> None:
        key = (cname, schema)
        if key not in self.classes:
            self.u16(0xFFFF)
            self.u16(schema)
            raw = cname.encode("ascii")
            self.u16(len(raw))
            self.write(raw)
            self.classes[key] = self.next_idx
            self.next_idx += 2  # CLASS + OBJ
        else:
            idx = self.classes[key]
            self.u16(0x8000 | idx)
            self.next_idx += 1  # OBJ

    def null_obj(self) -> None:
        self.u16(0x0000)

    def logfont(self, present: bool = True) -> None:
        if present:
            self.u32(60)
            self.write(b"\x00" * 60)
        else:
            self.u32(0)


def _xor55(s: str) -> bytes:
    return bytes(b ^ 0x55 for b in s.encode("latin1"))


def _write_app_tag(w: _MfcWriter, schema: int, ver: tuple[int, int, int], ts: int, org: str) -> None:
    w.obj("CWellCADAppTag", schema)
    w.u32(3)
    w.cstring_bytes(_xor55("WORKSTATION"))
    w.cstring_bytes(_xor55("geologist"))
    w.u32(ts) if schema == 1 else w.u64(ts)
    w.write(struct.pack("<7I", 1, ver[0], ver[1], ver[2], 1, 100, 200))
    w.cstring_bytes(_xor55(org))
    w.cstring_bytes(_xor55(org))
    if schema == 1:
        w.write(b"\x00" * 6)
    else:
        w.cstring_bytes(_xor55("SER-123"))
        w.write(b"\x00" * 8)


def _write_title_box(w: _MfcWriter, schema: int, name: str, alias: str = "", font2_present: bool = True) -> None:
    w.obj("CLogTitleBox", schema)
    w.f32(0.0)
    w.f32(0.2)
    w.cstring(name)
    w.write(b"\x00" * (68 if schema == 1 else 88))
    w.cstring(alias)
    w.logfont(True)
    w.logfont(font2_present)
    w.write(b"\x00" * 22)
    w.logfont(True)
    w.write(b"\x00" * (50 if schema == 1 else 54))


def _write_history(w: _MfcWriter, msgs: list[str], item_schema: int = 1) -> None:
    w.obj("CObArray", 0)
    w.count(len(msgs))
    for m in msgs:
        w.obj("CLogHistoryItem", item_schema)
        w.u32(1_700_000_000) if item_schema == 1 else w.u64(1_700_000_000)
        w.cstring(m)


def _write_synthetic_wcl(
    *,
    wnd_schema: int = 7,
    well_schema: int = 9,
    tb_schema: int = 2,
    depth_unit_m: float = 1.0,
    scale_ratio: float = 200.0,
    header_item_schema: int = 1,
    include_all_track_types: bool = True,
) -> bytes:
    w = _MfcWriter()
    w.obj("CBoreholeWnd", wnd_schema)
    tag_sch = 2 if header_item_schema == 2 else 1
    _write_app_tag(w, tag_sch, (4, 3, 2319), 1_369_299_692, "Open Geo")
    _write_app_tag(w, tag_sch, (4, 3, 2319), 1_369_300_000, "Open Geo")
    w.f32(-10.0)

    w.obj("CBHole", 4)
    w.cstring("SYNTH_WELL_1")
    w.u32(2000)

    n_tracks = 7 if include_all_track_types else 1
    w.obj("CObArray", 0)
    w.count(n_tracks)

    # Track 0: CWellLog (bottom-to-top, with padded capacity buffer!)
    vals_t2b = [10.0, 25.0, -999.25, 45.0, 60.0]
    vals_b2t = list(reversed(vals_t2b))
    w.obj("CWellLog", well_schema)
    _write_title_box(w, tb_schema, "GR", alias="Gamma Ray", font2_present=False)
    if well_schema >= 8:
        _write_history(w, ["Created as new Well Log."], item_schema=2 if header_item_schema == 2 else 1)
    w.cstring("API")
    w.write(struct.pack("<fI5f", 14.0, len(vals_b2t), 1.0, 10.0, 60.0, 35.0, 19.3649))
    b64 = bytearray(64)
    struct.pack_into("<2f", b64, 4, 0.0, 150.0)
    struct.pack_into("<f", b64, 52, -999.25)
    w.write(bytes(b64))
    if well_schema >= 9:
        w.obj("CImgPalette", 1)
        w.obj("CObArray", 0)
        w.count(1)
        w.obj("CPaletteItem", 0)
        w.write(struct.pack("<4I", 0, 0, 0, 128))
        w.write(struct.pack("<2I", 64, 0))
    w.write(b"\x00" * 58)
    # Test padded capacity buffer (e.g. 512 bytes >= 20 bytes)
    padded_curve = struct.pack(f"<{len(vals_b2t)}f", *vals_b2t).ljust(512, b"\x00")
    w.u32(len(padded_curve))
    w.write(padded_curve)

    if include_all_track_types:
        # Track 1: CFormula (s8)
        f_vals_t2b = [20.0, 50.0, -999.25, 90.0, 120.0]
        f_vals_b2t = list(reversed(f_vals_t2b))
        w.obj("CFormula", 8)
        _write_title_box(w, tb_schema, "GR2")
        _write_history(w, ["Formula created"])
        w.cstring("API")
        w.write(struct.pack("<fI5f", 14.0, len(f_vals_b2t), 1.0, 20.0, 120.0, 70.0, 38.7298))
        w.write(bytes(b64))
        w.write(b"\x00" * 58)
        raw_f = struct.pack(f"<{len(f_vals_b2t)}f", *f_vals_b2t)
        w.u32(len(raw_f))
        w.write(raw_f)
        w.cstring("2*{GR}")
        w.write(b"\x00" * 6)

        # Track 2: CFwsLog (s6) — 3 traces x 4 samples (stored bottom-to-top)
        w.obj("CFwsLog", 6)
        _write_title_box(w, tb_schema, "SONIC")
        _write_history(w, ["FWS import"])
        w.cstring("mV")
        w.write(struct.pack("<fIf", 12.0, 3, 1.0))
        fb64 = bytearray(64)
        struct.pack_into("<I", fb64, 52, 4)
        struct.pack_into("<f", fb64, 56, -999.25)
        w.write(bytes(fb64))
        w.obj("CVdlPalette", 0)
        w.u32(0)
        w.obj("CDWordArray", 0)
        w.count(2)
        w.write(struct.pack("<2I", 0x00FFFFFF, 0x00000000))
        w.obj("CFwsPalette", 1)
        w.obj("CObArray", 0)
        w.count(0)
        w.write(struct.pack("<2I", 64, 0))
        w.write(b"\x00" * 24)
        w.cstring("us")
        # Row 0 (bottom = 12m): [30, 31, 32, 33], Row 1 (11m): [20..23], Row 2 (top = 10m): [10..13]
        fws_rows_b2t = [30.0, 31.0, 32.0, 33.0, 20.0, 21.0, 22.0, 23.0, 10.0, 11.0, 12.0, 13.0]
        raw_fws = struct.pack("<12f", *fws_rows_b2t)
        w.u32(len(raw_fws))
        w.write(raw_fws)

        # Track 3: CFracLog (s9)
        w.obj("CFracLog", 9)
        _write_title_box(w, tb_schema, "FRACS")
        _write_history(w, [])
        w.obj("CObArray", 0)
        w.count(1)
        w.obj("CFracture", 2)
        w.write(struct.pack("<4f", 11.5, 135.0, 42.5, 1.2))
        w.obj("CMapStringToString", 0)
        w.count(1)
        w.cstring("CLASS")
        w.cstring("OPEN")
        w.u32(0)
        w.obj("CObArray", 0)
        w.count(1)
        w.obj("CFracAttribute", 1)
        w.cstring("CLASS")
        w.obj("CFracDatabase", 1)
        w.cstring("")
        w.obj("CMapStringToOb", 0)
        w.count(0)
        w.write(b"\x00" * 78)

        # Track 4: CLithoLog (s8)
        w.obj("CLithoLog", 8)
        _write_title_box(w, tb_schema, "LITH")
        _write_history(w, [])
        w.u32(0)
        w.obj("CContactDatabase", 1)
        w.cstring("Contacts")
        w.obj("CObArray", 0)
        w.count(1)
        w.obj("CContact", 1)
        w.cstring("392")
        w.cstring("sharp")
        w.write(b"\x00" * 16)
        w.obj("CLithoDatabase", 1)
        w.cstring("TEST_DB")
        w.obj("CMapStringToOb", 0)
        w.count(2)
        for code, desc in [("SS", "SANDSTONE"), ("CO", "COAL")]:
            w.cstring(code)
            w.obj("CLithoPattern", 3)
            w.cstring(code)
            w.cstring(desc)
            w.write(b"\x00" * 16)
            w.u32(6)
            w.write(b"\x03\x00\x00\x00\x00\x00")
        w.obj("CObArray", 0)
        w.count(2)
        for code, top_m, bot_m in [("SS", 10.0, 12.0), ("CO", 12.0, 14.0)]:
            w.obj("CLithoBed", 2)
            w.cstring(code)
            w.cstring("392")
            w.cstring("")
            w.write(struct.pack("<4f", top_m, bot_m, 0.75, 0.5))
        w.write(b"\x00" * 20)

        # Track 5: CEnginLog (s5)
        w.obj("CEnginLog", 5)
        _write_title_box(w, tb_schema, "WELL")
        _write_history(w, [])
        w.write(struct.pack("<2f", 500.0, 0.0))
        w.obj("CDrilling", 0)
        w.u32(0)
        w.obj("CObArray", 0)
        w.count(1)
        w.obj("CDrillItem", 0)
        w.write(struct.pack("<2f", 1.0, 0.5))
        w.obj("CObArray", 0)
        w.count(0)
        w.write(b"\x00" * 12)

        # Track 6: CRGBLog (s5, 3 rows x 2 cols RGB stored bottom-to-top)
        w.obj("CRGBLog", 5)
        _write_title_box(w, tb_schema, "MUDIMG", alias="Mudlog Image")
        # Row 0 (bottom = 12.0m): red + green; Row 1 (11.0m): blue + white; Row 2 (top = 10.0m): black + magenta
        rgb_b2t = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255, 0, 0, 0, 255, 0, 255])
        w.write(struct.pack("<2f7I", 12.0, 1.0, 3, 2, 1, 4, 0, 0, len(rgb_b2t)))
        w.write(rgb_b2t)

    # Empty group CObArray before CDepth
    w.obj("CObArray", 0)
    w.count(0)

    # CDepth
    depth_sch = 7 if well_schema == 7 else 9
    w.obj("CDepth", depth_sch)
    _write_title_box(w, tb_schema, "Depth")
    if depth_sch >= 9:
        _write_history(w, [])
    w.write(struct.pack("<f2I2f", 10.0, 1, 1, scale_ratio, depth_unit_m))
    w.write(b"\x00" * (46 if depth_sch < 9 else 50))
    w.cstring("%H:%M:%S")
    w.cstring("%d/%m/%y")
    w.write(b"\x00" * 48)
    w.logfont(depth_sch >= 9)

    # CBHoleHeader -> CHeader -> CMapStringToOb -> CHeaderTextItem
    w.obj("CBHoleHeader", 1)
    w.obj("CObArray", 0)
    w.count(1)
    w.obj("CHeader", header_item_schema + 1)
    w.write(b"\x00" * 28)
    w.obj("CMapStringToOb", 0)
    w.count(2)
    for k, val, val2 in [("WELL", "TEST-01", ""), ("ELEVATION", "", "123.4m")]:
        w.cstring(k)
        w.obj("CHeaderTextItem", header_item_schema)
        w.cstring(k)
        w.cstring(val)
        if header_item_schema == 0:
            w.write(b"\x00" * 156)
            w.cstring(val2)
            w.write(b"\x00" * 4)
        elif header_item_schema == 1:
            w.write(b"\x00" * 184)
            w.cstring(val2)
            w.write(b"\x00" * 4)
        else:
            w.write(b"\x00" * 184)
            w.cstring(val2)
            w.write(b"\x00" * 28)

    return _build_ole2_single_stream("Contents", bytes(w.buf))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_ole2_stream_extraction_and_error() -> None:
    raw = _build_ole2_single_stream("Contents", b"hello-wellcad" * 400)
    streams = list_ole2_streams(raw)
    assert "Contents" in streams
    assert extract_ole2_stream(raw, "Contents").startswith(b"hello-wellcad")

    with pytest.raises(Ole2FormatError):
        extract_ole2_stream(b"NOT_AN_OLE2_FILE")
    with pytest.raises(KeyError):
        extract_ole2_stream(raw, "MissingStream")


def test_read_all_track_types_and_schemas() -> None:
    raw = _write_synthetic_wcl(wnd_schema=7, well_schema=9, tb_schema=2, depth_unit_m=1.0, scale_ratio=250.0)
    doc = read_wcl(raw, source_name="synthetic.wcl")

    assert doc.wellcad_version == "4.3.2319"
    assert doc.borehole_name == "SYNTH_WELL_1"
    assert doc.depth_unit == "m"
    assert doc.depth.scale_ratio == pytest.approx(250.0)
    assert doc.header == {"WELL": "TEST-01", "ELEVATION": "123.4m"}

    # 1D CWellLog + CFormula (reversed to top-to-bottom)
    assert doc.curve_names == ["GR", "GR2"]
    gr = doc.get_curve("gr")
    assert gr.alias == "Gamma Ray"
    assert gr.unit == "API"
    assert gr.depths_m == pytest.approx((10.0, 11.0, 12.0, 13.0, 14.0))
    assert gr.values == pytest.approx((10.0, 25.0, -999.25, 45.0, 60.0))
    assert gr.valid_values() == pytest.approx([10.0, 25.0, 45.0, 60.0])

    gr2 = doc.get_curve("GR2")
    assert gr2.kind == "formula"
    assert gr2.formula == "2*{GR}"
    assert gr2.values[0] == pytest.approx(20.0)
    assert gr2.values[-1] == pytest.approx(120.0)

    # 2D CFwsLog (reversed top-to-bottom)
    assert len(doc.fws_logs) == 1
    fws = doc.fws_logs[0]
    assert fws.shape == (3, 4)
    assert fws.time_unit == "us"
    assert fws.depths_m == pytest.approx((10.0, 11.0, 12.0))
    assert fws.trace(0) == pytest.approx((10.0, 11.0, 12.0, 13.0))
    assert fws.trace(-1) == pytest.approx((30.0, 31.0, 32.0, 33.0))

    # CFracLog
    assert len(doc.fracture_logs) == 1
    fr = doc.fracture_logs[0].fractures[0]
    assert fr.depth_m == pytest.approx(11.5)
    assert fr.azimuth_deg == pytest.approx(135.0)
    assert fr.dip_deg == pytest.approx(42.5)
    assert fr.attributes == {"CLASS": "OPEN"}

    # CLithoLog
    assert len(doc.litho_logs) == 1
    lt = doc.litho_logs[0]
    assert lt.database_name == "TEST_DB"
    assert lt.patterns == {"SS": "SANDSTONE", "CO": "COAL"}
    assert len(lt.beds) == 2
    assert lt.beds[0].code == "SS"
    assert lt.beds[0].description == "SANDSTONE"
    assert lt.beds[0].contact_top == "sharp"
    assert lt.beds[1].code == "CO"
    assert lt.beds[1].bottom_depth_m == pytest.approx(14.0)

    # CEnginLog
    assert len(doc.engin_logs) == 1
    assert doc.engin_logs[0].drill_items == ((1.0, 0.5),)

    # CRGBLog (reversed top-to-bottom RGB uint8 image)
    assert len(doc.rgb_logs) == 1
    rgb = doc.rgb_logs[0]
    assert rgb.name == "MUDIMG"
    assert rgb.alias == "Mudlog Image"
    assert rgb.shape == (3, 2, 3)
    assert rgb.depths_m == pytest.approx((10.0, 11.0, 12.0))
    d_rgb, arr_rgb = rgb.to_numpy()
    assert d_rgb.tolist() == pytest.approx([10.0, 11.0, 12.0])
    assert arr_rgb[0, 0].tolist() == [0, 0, 0]
    assert arr_rgb[0, 1].tolist() == [255, 0, 255]
    assert arr_rgb[2, 0].tolist() == [255, 0, 0]
    assert arr_rgb[2, 1].tolist() == [0, 255, 0]


@pytest.mark.parametrize(
    ("wnd_s", "well_s", "tb_s", "hdr_s", "du_m", "expected_unit"),
    [
        (5, 7, 1, 0, 0.3048, "ft"),
        (6, 8, 2, 1, 1.0, "m"),
        (7, 9, 2, 2, 1.0, "m"),
    ],
)
def test_schema_variants(wnd_s: int, well_s: int, tb_s: int, hdr_s: int, du_m: float, expected_unit: str) -> None:
    raw = _write_synthetic_wcl(
        wnd_schema=wnd_s,
        well_schema=well_s,
        tb_schema=tb_s,
        depth_unit_m=du_m,
        header_item_schema=hdr_s,
        include_all_track_types=False,
    )
    doc = read_wcl(raw)
    assert doc.depth_unit == expected_unit
    assert doc.header["WELL"] == "TEST-01"
    assert doc.header["ELEVATION"] == "123.4m"
    assert doc.curves[0].values[0] == pytest.approx(10.0)


def test_exports_and_cli(tmp_path: Path) -> None:
    wcl_path = tmp_path / "synth.wcl"
    wcl_path.write_bytes(_write_synthetic_wcl())
    doc = read_wcl(wcl_path)

    # LAS 2.0 export
    las_out = export_las(doc, tmp_path / "out.las")
    las_text = las_out.read_text(encoding="utf-8")
    assert "~VERSION INFORMATION" in las_text
    assert "WELL.     TEST-01" in las_text
    assert "~A " in las_text
    assert "-999.25000" in las_text

    # CSV exports (curves, lithology, fractures)
    csv_out = export_csv(doc, tmp_path / "curves.csv")
    rows = list(csv.reader(csv_out.open(encoding="utf-8")))
    assert rows[0] == ["DEPTH_M", "GR", "GR2"]
    assert len(rows) == 6
    assert rows[3][1] == ""  # null masked as blank

    lith_out = export_lithology_csv(doc, tmp_path / "lith.csv")
    lith_rows = list(csv.reader(lith_out.open(encoding="utf-8")))
    assert len(lith_rows) == 3
    assert lith_rows[2][3:5] == ["CO", "COAL"]

    frac_out = export_fractures_csv(doc, tmp_path / "frac.csv")
    frac_rows = list(csv.reader(frac_out.open(encoding="utf-8")))
    assert len(frac_rows) == 2
    assert frac_rows[1][-1] == "OPEN"

    # Parquet & xarray exports (optional deps installed in dev env)
    pq_out = export_parquet(doc, tmp_path / "curves.parquet")
    assert pq_out.exists() and pq_out.stat().st_size > 0

    ds = export_xarray(doc)
    assert "GR" in ds.data_vars
    assert "SONIC" in ds.data_vars
    assert ds["SONIC"].shape == (3, 4)
    assert "MUDIMG" in ds.data_vars
    assert ds["MUDIMG"].shape == (3, 2, 3)
    assert math.isnan(float(ds["GR"].values[2]))

    # CLI info & convert
    assert cli_main(["info", str(wcl_path), "-v"]) == 0
    assert cli_main(["convert", str(wcl_path), "-o", str(tmp_path / "cli.las")]) == 0
    assert (tmp_path / "cli.las").exists()


def test_malformed_input_rejected() -> None:
    with pytest.raises(WclFormatError):
        read_wcl(b"not a wcl file")


def test_unknown_track_class_strict_vs_non_strict() -> None:
    w = _MfcWriter()
    w.obj("CBoreholeWnd", 5)
    _write_app_tag(w, 1, (4, 0, 1008), 1_300_000_000, "Open Geo")
    _write_app_tag(w, 1, (4, 0, 1008), 1_300_000_000, "Open Geo")
    w.f32(0.0)
    w.obj("CBHole", 4)
    w.cstring("PARTIAL_WELL")
    w.u32(1000)
    w.obj("CObArray", 0)
    w.count(2)
    # Track 0: valid CWellLog
    w.obj("CWellLog", 7)
    _write_title_box(w, 1, "ROP")
    w.cstring("ft/hr")
    w.write(struct.pack("<fI5f", 12.0, 2, 1.0, 5.0, 10.0, 7.5, 2.5))
    b64 = bytearray(64)
    struct.pack_into("<f", b64, 52, -999.25)
    w.write(bytes(b64))
    w.write(b"\x00" * 58)
    raw_c = struct.pack("<2f", 10.0, 5.0)
    w.u32(len(raw_c))
    w.write(raw_c)
    # Track 1: hypothetical future track class
    w.obj("CFutureCustomLog", 3)
    w.write(b"\x00" * 32)
    raw = _build_ole2_single_stream("Contents", bytes(w.buf))

    with pytest.raises(WclFormatError, match="CFutureCustomLog"):
        read_wcl(raw, strict=True)

    doc = read_wcl(raw, strict=False)
    assert doc.curve_names == ["ROP"]
    assert doc.curves[0].values == pytest.approx((5.0, 10.0))
    assert doc.skipped_tracks == ("CFutureCustomLog(schema=3)",)
