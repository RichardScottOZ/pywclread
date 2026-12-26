"""Clean-room, read-only parser for ALT WellCAD binary borehole log (``.wcl``) files.

Supports WellCAD ``CBoreholeWnd`` schemas 5-7 (WellCAD v4.0-v4.4+) including:
- ``CWellLog`` (schemas 7, 8, 9) — 1D continuous wireline curves
- ``CFormula`` (schema 8) — 1D formula-derived wireline curves + expression string
- ``CFwsLog`` (schema 6) — 2D full-waveform sonic / CBL / VDL / image matrices
- ``CRGBLog`` (schema 5+) — 2D true-color RGB borehole / core / mudlog image strips
- ``CFracLog`` (schema 9) / ``CFracture`` (schema 2) — structural dip/azimuth & deviation picks
- ``CLithoLog`` (schema 8) / ``CLithoBed`` (schema 2) — lithology intervals + pattern dictionary
- ``CEnginLog`` (schema 5) — engineering / drilling-diameter records
- ``CDepth`` (schemas 7, 9) — display depth unit (``m`` vs ``ft``) and plot scale ratio
- ``CBHoleHeader`` / ``CHeader`` (schemas 1-3) / ``CHeaderTextItem`` (schemas 0-2) — well header metadata
"""

from __future__ import annotations

import datetime as dt
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .mfc import MfcArchiveError, MfcReader
from .ole2 import extract_ole2_stream

FEET_PER_METER = 1.0 / 0.3048
METERS_PER_FOOT = 0.3048


class WclFormatError(ValueError):
    """Raised when a ``.wcl`` file cannot be parsed."""


@dataclass(frozen=True)
class WclAppTag:
    """WellCAD application provenance tag (``CWellCADAppTag``, schemas 1 & 2)."""

    wellcad_version: str
    timestamp_unix: int
    organization: str
    user: str
    machine: str

    @property
    def timestamp_utc(self) -> dt.datetime | None:
        if self.timestamp_unix <= 0:
            return None
        try:
            return dt.datetime.fromtimestamp(self.timestamp_unix, tz=dt.timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None


@dataclass(frozen=True)
class WclHistoryEntry:
    """Single audit-history entry attached to a log track (``CLogHistoryItem``)."""

    timestamp_unix: int
    message: str


@dataclass(frozen=True)
class WclCurveTrack:
    """1D wireline or formula curve track (``CWellLog`` / ``CFormula``).

    ``depths_m`` and ``values`` are returned in **top-to-bottom** (increasing depth)
    order. WellCAD stores all internal depths in **meters**; use ``depths_display()``
    for the document's native display unit (``ft`` or ``m``).
    """

    name: str
    alias: str
    unit: str
    kind: str  # "curve" or "formula"
    schema: int
    depths_m: tuple[float, ...]
    values: tuple[float, ...]
    bottom_depth_m: float
    depth_step_m: float
    null_value: float
    scale_low: float
    scale_high: float
    stored_stats: tuple[float, float, float, float]  # (min, max, mean, std)
    formula: str = ""
    history: tuple[WclHistoryEntry, ...] = ()

    @property
    def n_samples(self) -> int:
        return len(self.values)

    @property
    def top_depth_m(self) -> float:
        return self.depths_m[0] if self.depths_m else 0.0

    def valid_values(self) -> list[float]:
        nv = self.null_value
        return [v for v in self.values if math.isfinite(v) and abs(v - nv) > 1e-3]

    def to_numpy(self, replace_null_with_nan: bool = True):
        """Return ``(depths_m, values)`` as 1D ``numpy.ndarray``s."""
        import numpy as np

        d = np.asarray(self.depths_m, dtype=np.float64)
        v = np.asarray(self.values, dtype=np.float32)
        if replace_null_with_nan and v.size > 0:
            v = v.copy()
            v[np.abs(v - self.null_value) < 1e-3] = np.nan
        return d, v


@dataclass(frozen=True)
class WclFwsTrack:
    """2D full-waveform sonic / VDL / image log track (``CFwsLog``, schema 6).

    ``traces`` is stored top-to-bottom as ``n_traces`` rows of length
    ``samples_per_trace`` (raw little-endian float32 buffer in ``raw_bytes_t2b``
    for zero-copy NumPy access via ``to_numpy()``).
    """

    name: str
    alias: str
    unit: str
    time_unit: str
    schema: int
    depths_m: tuple[float, ...]
    n_traces: int
    samples_per_trace: int
    bottom_depth_m: float
    depth_step_m: float
    null_value: float
    raw_bytes_t2b: bytes = field(repr=False)
    history: tuple[WclHistoryEntry, ...] = ()

    @property
    def shape(self) -> tuple[int, int]:
        return (self.n_traces, self.samples_per_trace)

    def trace(self, index: int) -> tuple[float, ...]:
        """Return a single waveform/image row (top-to-bottom index) as floats."""
        if index < 0:
            index += self.n_traces
        if index < 0 or index >= self.n_traces:
            raise IndexError(f"Trace index {index} out of range (n_traces={self.n_traces})")
        row_bytes = self.samples_per_trace * 4
        start = index * row_bytes
        return struct.unpack_from(f"<{self.samples_per_trace}f", self.raw_bytes_t2b, start)

    def to_numpy(self, replace_null_with_nan: bool = True):
        """Return ``(depths_m, matrix_2d)`` as ``numpy.ndarray``s."""
        import numpy as np

        d = np.asarray(self.depths_m, dtype=np.float64)
        arr = np.frombuffer(self.raw_bytes_t2b, dtype="<f4").reshape(self.n_traces, self.samples_per_trace).copy()
        if replace_null_with_nan and arr.size > 0:
            arr[np.abs(arr - self.null_value) < 1e-3] = np.nan
        return d, arr


@dataclass(frozen=True)
class WclRgbTrack:
    """2D true-color RGB image log track (``CRGBLog``, schema 5+).

    Pixel rows are returned in **top-to-bottom** (increasing depth) order as
    ``height`` rows of ``width`` RGB ``uint8`` triples (stored in ``raw_rgb_t2b``
    for zero-copy NumPy access via ``to_numpy()``).
    """

    name: str
    alias: str
    schema: int
    depths_m: tuple[float, ...]
    height: int
    width: int
    bottom_depth_m: float
    depth_step_m: float
    raw_rgb_t2b: bytes = field(repr=False)
    history: tuple[WclHistoryEntry, ...] = ()

    @property
    def shape(self) -> tuple[int, int, int]:
        return (self.height, self.width, 3)

    @property
    def top_depth_m(self) -> float:
        return self.depths_m[0] if self.depths_m else 0.0

    def to_numpy(self):
        """Return ``(depths_m, rgb_3d)`` as ``(float64[H], uint8[H, W, 3])`` NumPy arrays."""
        import numpy as np

        d = np.asarray(self.depths_m, dtype=np.float64)
        arr = np.frombuffer(self.raw_rgb_t2b, dtype=np.uint8).reshape(self.height, self.width, 3).copy()
        return d, arr


@dataclass(frozen=True)
class WclFracture:
    """Single planar structure / borehole-deviation pick (``CFracture``, schema 2)."""

    depth_m: float
    azimuth_deg: float
    dip_deg: float
    aperture: float
    attributes: dict[str, str]


@dataclass(frozen=True)
class WclFractureTrack:
    """Structural dip/azimuth tadpole or deviation pick track (``CFracLog``, schema 9)."""

    name: str
    alias: str
    schema: int
    fractures: tuple[WclFracture, ...]
    history: tuple[WclHistoryEntry, ...] = ()


@dataclass(frozen=True)
class WclLithoBed:
    """Single stratigraphic / lithology interval (``CLithoBed``, schema 2)."""

    code: str
    description: str
    top_depth_m: float
    bottom_depth_m: float
    contact_top: str
    contact_bottom: str
    hardness_top: float
    hardness_bottom: float


@dataclass(frozen=True)
class WclLithoTrack:
    """Lithology interval track (``CLithoLog``, schema 8)."""

    name: str
    alias: str
    schema: int
    database_name: str
    patterns: dict[str, str]
    contacts: dict[str, str]
    beds: tuple[WclLithoBed, ...]
    history: tuple[WclHistoryEntry, ...] = ()


@dataclass(frozen=True)
class WclEnginTrack:
    """Engineering / borehole-construction track (``CEnginLog``, schema 5)."""

    name: str
    alias: str
    schema: int
    drill_items: tuple[tuple[float, float], ...]
    history: tuple[WclHistoryEntry, ...] = ()


@dataclass(frozen=True)
class WclDepthInfo:
    """Depth-axis display configuration (``CDepth``, schemas 7 & 9)."""

    scale_ratio: float
    depth_unit_meters: float
    tick_spacing_m: float
    time_format: str
    date_format: str

    @property
    def depth_unit(self) -> str:
        if abs(self.depth_unit_meters - METERS_PER_FOOT) < 1e-4:
            return "ft"
        if abs(self.depth_unit_meters - 1.0) < 1e-4:
            return "m"
        return f"{self.depth_unit_meters:g}m"


@dataclass(frozen=True)
class WclHeaderItem:
    """Single well-header key/label/value entry (``CHeaderTextItem``, schemas 0-2)."""

    key: str
    label: str
    value: str


@dataclass(frozen=True)
class WclDocument:
    """Decoded WellCAD ``.wcl`` borehole document."""

    source_name: str
    borehole_name: str
    wnd_schema: int
    creator_tag: WclAppTag
    modifier_tag: WclAppTag
    depth: WclDepthInfo
    header: dict[str, str]
    header_items: tuple[WclHeaderItem, ...]
    curves: tuple[WclCurveTrack, ...]
    fws_logs: tuple[WclFwsTrack, ...]
    fracture_logs: tuple[WclFractureTrack, ...]
    litho_logs: tuple[WclLithoTrack, ...]
    engin_logs: tuple[WclEnginTrack, ...]
    rgb_logs: tuple[WclRgbTrack, ...] = ()
    skipped_tracks: tuple[str, ...] = ()

    @property
    def wellcad_version(self) -> str:
        return self.modifier_tag.wellcad_version

    @property
    def depth_unit(self) -> str:
        return self.depth.depth_unit

    @property
    def curve_names(self) -> list[str]:
        return [c.name for c in self.curves]

    def get_curve(self, name: str) -> WclCurveTrack:
        for c in self.curves:
            if c.name == name:
                return c
        for c in self.curves:
            if c.name.lower() == name.lower():
                return c
        raise KeyError(f"Curve {name!r} not found (available: {self.curve_names})")

    def depths_in_display_unit(self, depths_m: tuple[float, ...]) -> list[float]:
        """Convert internal meter depths to the document's display unit (``ft`` or ``m``)."""
        factor = 1.0 / self.depth.depth_unit_meters if self.depth.depth_unit_meters > 0 else 1.0
        return [d * factor for d in depths_m]


def read_wcl(
    source: str | Path | bytes,
    *,
    source_name: str | None = None,
    strict: bool = True,
) -> WclDocument:
    """Read and parse a binary WellCAD ``.wcl`` file from a path or raw bytes.

    When ``strict=False``, encountering an unsupported track class stops track decoding
    gracefully instead of raising ``WclFormatError``, recording the class in
    ``doc.skipped_tracks`` and returning all tracks decoded up to that point.
    """
    if isinstance(source, (bytes, bytearray, memoryview)):
        raw_ole2 = bytes(source)
        name = source_name or "<bytes>"
    else:
        path = Path(source)
        raw_ole2 = path.read_bytes()
        name = source_name or path.name

    try:
        contents = extract_ole2_stream(raw_ole2, "Contents")
    except (KeyError, ValueError) as exc:
        raise WclFormatError(f"Failed to extract OLE2 'Contents' stream from {name}: {exc}") from exc

    try:
        return _parse_contents_stream(contents, name, strict=strict)
    except MfcArchiveError as exc:
        raise WclFormatError(f"MFC CArchive parse error in {name}: {exc}") from exc


def _xor55(raw: bytes) -> str:
    return bytes(b ^ 0x55 for b in raw).decode("latin1", errors="replace")


def _read_app_tag(r: MfcReader, schema: int) -> WclAppTag:
    _flags = r.u32()
    machine = _xor55(r.cstring_bytes())
    user = _xor55(r.cstring_bytes())
    ts = r.u32() if schema == 1 else r.u64()
    nums = struct.unpack("<7I", r.read(28))
    org = _xor55(r.cstring_bytes())
    _reg = _xor55(r.cstring_bytes())
    if schema == 1:
        r.read(6)
    elif schema == 2:
        _serial = _xor55(r.cstring_bytes())
        r.read(8)
    else:
        raise WclFormatError(f"Unsupported CWellCADAppTag schema {schema}")
    return WclAppTag(
        wellcad_version=f"{nums[1]}.{nums[2]}.{nums[3]}",
        timestamp_unix=ts,
        organization=org,
        user=user,
        machine=machine,
    )


def _read_title_box(r: MfcReader) -> tuple[str, str]:
    cname, schema, _ = r.read_object_header()
    if cname != "CLogTitleBox":
        raise WclFormatError(f"Expected CLogTitleBox at {r.pos:#x}, got {cname!r}")
    _left, _right = r.f32(), r.f32()
    name = r.cstring()
    if schema == 1:
        r.read(68)
    elif schema == 2:
        r.read(88)
    else:
        raise WclFormatError(f"Unsupported CLogTitleBox schema {schema}")
    alias = r.cstring()
    r.skip_logfont()
    r.skip_logfont()
    r.read(22)
    r.skip_logfont()
    r.read(50 if schema == 1 else 54)
    return name, alias


def _read_history(r: MfcReader) -> tuple[WclHistoryEntry, ...]:
    cname, _, _ = r.read_object_header()
    if cname is None:
        return ()
    if cname != "CObArray":
        raise WclFormatError(f"Expected CObArray for track history at {r.pos:#x}, got {cname!r}")
    items: list[WclHistoryEntry] = []
    for _ in range(r.count()):
        ic, isch, _ = r.read_object_header()
        if ic != "CLogHistoryItem":
            raise WclFormatError(f"Expected CLogHistoryItem at {r.pos:#x}, got {ic!r}")
        if isch == 1:
            ts = r.u32()
        elif isch == 2:
            ts = r.u64()
        else:
            raise WclFormatError(f"Unsupported CLogHistoryItem schema {isch}")
        items.append(WclHistoryEntry(timestamp_unix=ts, message=r.cstring()))
    return tuple(items)


def _skip_palette_array(r: MfcReader) -> None:
    ac, _, _ = r.read_object_header()
    if ac != "CObArray":
        raise WclFormatError(f"Expected CObArray inside palette at {r.pos:#x}, got {ac!r}")
    for _ in range(r.count()):
        pc, _, _ = r.read_object_header()
        if pc != "CPaletteItem":
            raise WclFormatError(f"Expected CPaletteItem at {r.pos:#x}, got {pc!r}")
        r.read(16)
    r.read(8)


def _read_well_log(r: MfcReader, schema: int, *, is_formula: bool) -> WclCurveTrack:
    name, alias = _read_title_box(r)
    history = _read_history(r) if schema >= 8 else ()
    unit = r.cstring()
    bottom_m, n_samples, step_m, vmin, vmax, vmean, vstd = struct.unpack("<fI5f", r.read(28))
    block64 = r.read(64)
    scale_low, scale_high = struct.unpack_from("<2f", block64, 4)
    null_value = struct.unpack_from("<f", block64, 52)[0]
    if schema >= 9:
        pc, _, _ = r.read_object_header()
        if pc is not None:
            if pc != "CImgPalette":
                raise WclFormatError(f"Expected CImgPalette at {r.pos:#x}, got {pc!r}")
            _skip_palette_array(r)
    r.read(58)
    n_bytes = r.u32()
    if n_bytes < n_samples * 4:
        raise WclFormatError(
            f"Track {name!r}: serialized byte count {n_bytes} < n_samples*4 ({n_samples * 4})"
        )
    raw_buf = r.read(n_bytes)
    formula = ""
    if is_formula:
        formula = r.cstring()
        r.read(6)

    if n_samples > 0:
        vals_b2t = struct.unpack_from(f"<{n_samples}f", raw_buf, 0)
        values = vals_b2t[::-1]
        top_m = bottom_m - (n_samples - 1) * step_m
        depths_m = tuple(top_m + i * step_m for i in range(n_samples))
    else:
        values = ()
        depths_m = ()

    return WclCurveTrack(
        name=name,
        alias=alias,
        unit=unit,
        kind="formula" if is_formula else "curve",
        schema=schema,
        depths_m=depths_m,
        values=values,
        bottom_depth_m=bottom_m,
        depth_step_m=step_m,
        null_value=null_value,
        scale_low=scale_low,
        scale_high=scale_high,
        stored_stats=(vmin, vmax, vmean, vstd),
        formula=formula,
        history=history,
    )


def _read_fws_log(r: MfcReader, schema: int) -> WclFwsTrack:
    name, alias = _read_title_box(r)
    history = _read_history(r)
    unit = r.cstring()
    bottom_m, n_traces, step_m = struct.unpack("<fIf", r.read(12))
    block64 = r.read(64)
    samples_per_trace = struct.unpack_from("<I", block64, 52)[0]
    null_value = struct.unpack_from("<f", block64, 56)[0]

    vc, _, _ = r.read_object_header()
    if vc is not None:
        if vc != "CVdlPalette":
            raise WclFormatError(f"Expected CVdlPalette at {r.pos:#x}, got {vc!r}")
        r.u32()
        dc, _, _ = r.read_object_header()
        if dc != "CDWordArray":
            raise WclFormatError(f"Expected CDWordArray in CVdlPalette at {r.pos:#x}, got {dc!r}")
        r.read(r.count() * 4)

    fc, _, _ = r.read_object_header()
    if fc is not None:
        if fc != "CFwsPalette":
            raise WclFormatError(f"Expected CFwsPalette at {r.pos:#x}, got {fc!r}")
        _skip_palette_array(r)

    r.read(24)
    time_unit = r.cstring()
    n_bytes = r.u32()
    expected = n_traces * samples_per_trace * 4
    if n_bytes < expected:
        raise WclFormatError(f"CFwsLog {name!r}: n_bytes={n_bytes} < expected {expected}")
    raw_buf = r.read(n_bytes)

    row_bytes = samples_per_trace * 4
    if n_traces > 0 and row_bytes > 0:
        # Reverse trace rows from bottom-to-top into top-to-bottom order
        mv = memoryview(raw_buf)
        t2b_chunks = [mv[(n_traces - 1 - i) * row_bytes : (n_traces - i) * row_bytes] for i in range(n_traces)]
        raw_t2b = b"".join(t2b_chunks)
        top_m = bottom_m - (n_traces - 1) * step_m
        depths_m = tuple(top_m + i * step_m for i in range(n_traces))
    else:
        raw_t2b = b""
        depths_m = ()

    return WclFwsTrack(
        name=name,
        alias=alias,
        unit=unit,
        time_unit=time_unit,
        schema=schema,
        depths_m=depths_m,
        n_traces=n_traces,
        samples_per_trace=samples_per_trace,
        bottom_depth_m=bottom_m,
        depth_step_m=step_m,
        null_value=null_value,
        raw_bytes_t2b=raw_t2b,
        history=history,
    )


def _read_rgb_log(r: MfcReader, schema: int) -> WclRgbTrack:
    name, alias = _read_title_box(r)
    history = _read_history(r) if schema >= 6 else ()
    bottom_m, step_m, height, width, _u1, _u2, _u3, _u4, n_bytes = struct.unpack("<2f7I", r.read(36))
    expected = height * width * 3
    if n_bytes < expected:
        raise WclFormatError(f"CRGBLog {name!r}: n_bytes={n_bytes} < expected {expected} ({height}x{width}x3)")
    raw_buf = r.read(n_bytes)

    row_bytes = width * 3
    if height > 0 and row_bytes > 0:
        # Reverse RGB scanlines from bottom-to-top into top-to-bottom order
        mv = memoryview(raw_buf)
        t2b_chunks = [mv[(height - 1 - i) * row_bytes : (height - i) * row_bytes] for i in range(height)]
        raw_t2b = b"".join(t2b_chunks)
        top_m = bottom_m - (height - 1) * step_m
        depths_m = tuple(top_m + i * step_m for i in range(height))
    else:
        raw_t2b = b""
        depths_m = ()

    return WclRgbTrack(
        name=name,
        alias=alias,
        schema=schema,
        depths_m=depths_m,
        height=height,
        width=width,
        bottom_depth_m=bottom_m,
        depth_step_m=step_m,
        raw_rgb_t2b=raw_t2b,
        history=history,
    )


def _read_engin_log(r: MfcReader, schema: int) -> WclEnginTrack:
    name, alias = _read_title_box(r)
    history = _read_history(r)
    r.read(8)
    dc, _, _ = r.read_object_header()
    if dc != "CDrilling":
        raise WclFormatError(f"Expected CDrilling in CEnginLog at {r.pos:#x}, got {dc!r}")
    r.u32()
    ac1, _, _ = r.read_object_header()
    if ac1 != "CObArray":
        raise WclFormatError(f"Expected CObArray in CDrilling at {r.pos:#x}, got {ac1!r}")
    items: list[tuple[float, float]] = []
    for _ in range(r.count()):
        ic, _, _ = r.read_object_header()
        if ic != "CDrillItem":
            raise WclFormatError(f"Expected CDrillItem at {r.pos:#x}, got {ic!r}")
        items.append(struct.unpack("<2f", r.read(8)))
    ac2, _, _ = r.read_object_header()
    if ac2 != "CObArray":
        raise WclFormatError(f"Expected equipment CObArray in CEnginLog at {r.pos:#x}, got {ac2!r}")
    n_eq = r.count()
    if n_eq > 0:
        raise WclFormatError(f"Non-empty equipment array ({n_eq}) in CEnginLog is not yet supported")
    r.read(12)
    return WclEnginTrack(name=name, alias=alias, schema=schema, drill_items=tuple(items), history=history)


def _read_frac_log(r: MfcReader, schema: int) -> WclFractureTrack:
    name, alias = _read_title_box(r)
    history = _read_history(r)
    ac, _, _ = r.read_object_header()
    if ac != "CObArray":
        raise WclFormatError(f"Expected CObArray in CFracLog at {r.pos:#x}, got {ac!r}")
    fracs: list[WclFracture] = []
    for _ in range(r.count()):
        fc, _, _ = r.read_object_header()
        if fc != "CFracture":
            raise WclFormatError(f"Expected CFracture at {r.pos:#x}, got {fc!r}")
        depth_m, azim, dip, aper = struct.unpack("<4f", r.read(16))
        mc, _, _ = r.read_object_header()
        attrs: dict[str, str] = {}
        if mc is not None:
            if mc != "CMapStringToString":
                raise WclFormatError(f"Expected CMapStringToString in CFracture at {r.pos:#x}, got {mc!r}")
            for _ in range(r.count()):
                k = r.cstring()
                v = r.cstring()
                attrs[k] = v
        r.u32()
        fracs.append(WclFracture(depth_m=depth_m, azimuth_deg=azim, dip_deg=dip, aperture=aper, attributes=attrs))

    ac2, _, _ = r.read_object_header()
    if ac2 != "CObArray":
        raise WclFormatError(f"Expected CFracAttribute CObArray at {r.pos:#x}, got {ac2!r}")
    for _ in range(r.count()):
        fac, _, _ = r.read_object_header()
        if fac != "CFracAttribute":
            raise WclFormatError(f"Expected CFracAttribute at {r.pos:#x}, got {fac!r}")
        r.cstring()
        dbc, _, _ = r.read_object_header()
        if dbc != "CFracDatabase":
            raise WclFormatError(f"Expected CFracDatabase at {r.pos:#x}, got {dbc!r}")
        r.cstring()
        mc, _, _ = r.read_object_header()
        if mc != "CMapStringToOb":
            raise WclFormatError(f"Expected CMapStringToOb in CFracDatabase at {r.pos:#x}, got {mc!r}")
        nm = r.count()
        if nm > 0:
            raise WclFormatError(f"Non-empty CFracDatabase map ({nm}) is not yet supported")
    r.read(78)
    return WclFractureTrack(name=name, alias=alias, schema=schema, fractures=tuple(fracs), history=history)


def _read_litho_log(r: MfcReader, schema: int) -> WclLithoTrack:
    name, alias = _read_title_box(r)
    history = _read_history(r)
    r.u32()

    # Bedding contact dictionary
    cc, _, _ = r.read_object_header()
    if cc != "CContactDatabase":
        raise WclFormatError(f"Expected CContactDatabase in CLithoLog at {r.pos:#x}, got {cc!r}")
    r.cstring()
    cac, _, _ = r.read_object_header()
    if cac != "CObArray":
        raise WclFormatError(f"Expected CObArray in CContactDatabase at {r.pos:#x}, got {cac!r}")
    contacts: dict[str, str] = {}
    for _ in range(r.count()):
        ct, _, _ = r.read_object_header()
        if ct != "CContact":
            raise WclFormatError(f"Expected CContact at {r.pos:#x}, got {ct!r}")
        code = r.cstring()
        desc = r.cstring()
        r.read(16)
        contacts[code] = desc

    # Lithology pattern dictionary (includes embedded WMF vector hatch patterns)
    lc, _, _ = r.read_object_header()
    if lc != "CLithoDatabase":
        raise WclFormatError(f"Expected CLithoDatabase in CLithoLog at {r.pos:#x}, got {lc!r}")
    db_name = r.cstring()
    lmc, _, _ = r.read_object_header()
    if lmc != "CMapStringToOb":
        raise WclFormatError(f"Expected CMapStringToOb in CLithoDatabase at {r.pos:#x}, got {lmc!r}")
    patterns: dict[str, str] = {}
    for _ in range(r.count()):
        _key = r.cstring()
        pc, _, _ = r.read_object_header()
        if pc != "CLithoPattern":
            raise WclFormatError(f"Expected CLithoPattern at {r.pos:#x}, got {pc!r}")
        code = r.cstring()
        desc = r.cstring()
        r.read(16)
        wmf_len = r.u32()
        r.read(wmf_len)
        patterns[code] = desc

    # Lithology beds
    bac, _, _ = r.read_object_header()
    if bac != "CObArray":
        raise WclFormatError(f"Expected CLithoBed CObArray at {r.pos:#x}, got {bac!r}")
    beds: list[WclLithoBed] = []
    for _ in range(r.count()):
        bc, _, _ = r.read_object_header()
        if bc != "CLithoBed":
            raise WclFormatError(f"Expected CLithoBed at {r.pos:#x}, got {bc!r}")
        code = r.cstring()
        ctop = r.cstring()
        cbot = r.cstring()
        top_m, bot_m, h1, h2 = struct.unpack("<4f", r.read(16))
        beds.append(
            WclLithoBed(
                code=code,
                description=patterns.get(code, ""),
                top_depth_m=top_m,
                bottom_depth_m=bot_m,
                contact_top=contacts.get(ctop, ctop),
                contact_bottom=contacts.get(cbot, cbot),
                hardness_top=h1,
                hardness_bottom=h2,
            )
        )
    r.read(20)
    return WclLithoTrack(
        name=name,
        alias=alias,
        schema=schema,
        database_name=db_name,
        patterns=patterns,
        contacts=contacts,
        beds=tuple(beds),
        history=history,
    )


def _read_depth_and_header(r: MfcReader) -> tuple[WclDepthInfo, dict[str, str], tuple[WclHeaderItem, ...]]:
    gc, _, _ = r.read_object_header()
    if gc != "CObArray":
        raise WclFormatError(f"Expected group CObArray before CDepth at {r.pos:#x}, got {gc!r}")
    n_groups = r.count()
    if n_groups > 0:
        raise WclFormatError(f"Non-empty group array ({n_groups}) before CDepth is not yet supported")

    dc, ds, _ = r.read_object_header()
    if dc != "CDepth":
        raise WclFormatError(f"Expected CDepth at {r.pos:#x}, got {dc!r}")
    _read_title_box(r)
    if ds >= 9:
        _read_history(r)
    tick_m, _f1, _f2, scale_ratio, depth_unit_m = struct.unpack("<f2I2f", r.read(20))
    r.read(46 if ds < 9 else 50)
    time_fmt = r.cstring()
    date_fmt = r.cstring()
    r.read(48)
    r.skip_logfont()
    depth_info = WclDepthInfo(
        scale_ratio=scale_ratio,
        depth_unit_meters=depth_unit_m,
        tick_spacing_m=tick_m,
        time_format=time_fmt,
        date_format=date_fmt,
    )

    hhc, _, _ = r.read_object_header()
    if hhc != "CBHoleHeader":
        raise WclFormatError(f"Expected CBHoleHeader at {r.pos:#x}, got {hhc!r}")
    hac, _, _ = r.read_object_header()
    if hac != "CObArray":
        raise WclFormatError(f"Expected CObArray in CBHoleHeader at {r.pos:#x}, got {hac!r}")
    n_hdrs = r.count()

    header_dict: dict[str, str] = {}
    header_items: list[WclHeaderItem] = []
    if n_hdrs > 0:
        hc, _, _ = r.read_object_header()
        if hc != "CHeader":
            raise WclFormatError(f"Expected CHeader at {r.pos:#x}, got {hc!r}")
        r.read(28)
        mc, _, _ = r.read_object_header()
        if mc != "CMapStringToOb":
            raise WclFormatError(f"Expected CMapStringToOb in CHeader at {r.pos:#x}, got {mc!r}")
        for _ in range(r.count()):
            key = r.cstring()
            ic, isch, _ = r.read_object_header()
            if ic != "CHeaderTextItem":
                raise WclFormatError(f"Expected CHeaderTextItem at {r.pos:#x}, got {ic!r}")
            label = r.cstring()
            val = r.cstring()
            if isch == 0:
                r.read(156)
                val2 = r.cstring()
                r.read(4)
            elif isch == 1:
                r.read(184)
                val2 = r.cstring()
                r.read(4)
            elif isch == 2:
                r.read(184)
                val2 = r.cstring()
                r.read(28)
            else:
                raise WclFormatError(f"Unsupported CHeaderTextItem schema {isch}")
            effective = val.strip() or val2.strip()
            header_items.append(WclHeaderItem(key=key, label=label, value=effective))
            clean_key = key.strip()
            if clean_key and effective:
                header_dict[clean_key] = effective

    return depth_info, header_dict, tuple(header_items)


def _parse_contents_stream(contents: bytes, source_name: str, *, strict: bool = True) -> WclDocument:
    r = MfcReader(contents)
    c0, wnd_schema, _ = r.read_object_header()
    if c0 != "CBoreholeWnd":
        raise WclFormatError(f"Expected root class CBoreholeWnd, got {c0!r}")

    c1, s1, _ = r.read_object_header()
    if c1 != "CWellCADAppTag":
        raise WclFormatError(f"Expected creator CWellCADAppTag, got {c1!r}")
    creator_tag = _read_app_tag(r, s1)

    c2, s2, _ = r.read_object_header()
    if c2 != "CWellCADAppTag":
        raise WclFormatError(f"Expected modifier CWellCADAppTag, got {c2!r}")
    modifier_tag = _read_app_tag(r, s2)

    _scroll_depth = r.f32()
    cb_c, _, _ = r.read_object_header()
    if cb_c != "CBHole":
        raise WclFormatError(f"Expected CBHole at {r.pos:#x}, got {cb_c!r}")
    borehole_name = r.cstring()
    _width = r.u32()

    ac, _, _ = r.read_object_header()
    if ac != "CObArray":
        raise WclFormatError(f"Expected track CObArray at {r.pos:#x}, got {ac!r}")
    n_tracks = r.count()

    curves: list[WclCurveTrack] = []
    fws_logs: list[WclFwsTrack] = []
    rgb_logs: list[WclRgbTrack] = []
    fracture_logs: list[WclFractureTrack] = []
    litho_logs: list[WclLithoTrack] = []
    engin_logs: list[WclEnginTrack] = []
    skipped_tracks: list[str] = []

    aborted = False
    for _ in range(n_tracks):
        tc, ts, _ = r.read_object_header()
        if tc == "CWellLog":
            curves.append(_read_well_log(r, ts, is_formula=False))
        elif tc == "CFormula":
            curves.append(_read_well_log(r, ts, is_formula=True))
        elif tc == "CFwsLog":
            fws_logs.append(_read_fws_log(r, ts))
        elif tc == "CRGBLog":
            rgb_logs.append(_read_rgb_log(r, ts))
        elif tc == "CEnginLog":
            engin_logs.append(_read_engin_log(r, ts))
        elif tc == "CFracLog":
            fracture_logs.append(_read_frac_log(r, ts))
        elif tc == "CLithoLog":
            litho_logs.append(_read_litho_log(r, ts))
        else:
            if strict:
                raise WclFormatError(f"Unsupported WellCAD track class {tc!r} (schema={ts}) at {r.pos:#x}")
            skipped_tracks.append(f"{tc}(schema={ts})")
            aborted = True
            break

    if aborted:
        depth_info = WclDepthInfo(
            scale_ratio=0.0,
            depth_unit_meters=1.0,
            tick_spacing_m=0.0,
            time_format="",
            date_format="",
        )
        header_dict: dict[str, str] = {}
        header_items: tuple[WclHeaderItem, ...] = ()
    else:
        depth_info, header_dict, header_items = _read_depth_and_header(r)

    return WclDocument(
        source_name=source_name,
        borehole_name=borehole_name,
        wnd_schema=wnd_schema,
        creator_tag=creator_tag,
        modifier_tag=modifier_tag,
        depth=depth_info,
        header=header_dict,
        header_items=header_items,
        curves=tuple(curves),
        fws_logs=tuple(fws_logs),
        fracture_logs=tuple(fracture_logs),
        litho_logs=tuple(litho_logs),
        engin_logs=tuple(engin_logs),
        rgb_logs=tuple(rgb_logs),
        skipped_tracks=tuple(skipped_tracks),
    )
