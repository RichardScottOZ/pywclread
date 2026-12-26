"""Open scientific format exporters for decoded WellCAD ``.wcl`` borehole documents.

- ``export_las`` — standard CWLS LAS 2.0 (``.las``), zero external dependencies
- ``export_csv`` / ``export_lithology_csv`` / ``export_fractures_csv`` — tabular CSV, zero dependencies
- ``export_parquet`` — Apache Parquet (requires optional ``pyarrow``)
- ``export_xarray`` — ``xarray.Dataset`` including 2D FWS/sonic waveform arrays (requires ``numpy`` + ``xarray``)
"""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path

from .wcl_reader import METERS_PER_FOOT, WclCurveTrack, WclDocument


def _unit_scale(doc: WclDocument, depth_unit: str | None) -> tuple[str, float]:
    unit = (depth_unit or doc.depth_unit).lower()
    if unit in ("ft", "feet", "f"):
        return "FT", 1.0 / METERS_PER_FOOT
    return "M", 1.0


def _sanitize_las_mnemonic(name: str, used: set[str]) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]", "_", name.strip()).strip("_") or "CURVE"
    clean = clean.upper()[:16]
    cand = clean
    idx = 2
    while cand in used:
        cand = f"{clean[:13]}_{idx}"
        idx += 1
    used.add(cand)
    return cand


def _interp_curve_on_grid(
    curve: WclCurveTrack,
    grid_m: list[float],
    null_value: float,
) -> list[float]:
    """Sample ``curve`` onto ``grid_m`` (exact lookup if identical grid, else linear interpolation)."""
    n = curve.n_samples
    if n == 0:
        return [null_value] * len(grid_m)

    # Fast exact-grid check
    if n == len(grid_m) and abs(curve.depths_m[0] - grid_m[0]) < 1e-4 and abs(curve.depths_m[-1] - grid_m[-1]) < 1e-4:
        nv = curve.null_value
        return [null_value if (not math.isfinite(v) or abs(v - nv) < 1e-3) else v for v in curve.values]

    nv = curve.null_value
    top = curve.depths_m[0]
    bot = curve.depths_m[-1]
    step = curve.depth_step_m
    if step <= 0:
        return [null_value] * len(grid_m)

    out: list[float] = []
    for d in grid_m:
        if d < top - 1e-6 or d > bot + 1e-6:
            out.append(null_value)
            continue
        pos = (d - top) / step
        i0 = int(math.floor(pos))
        if i0 < 0:
            i0 = 0
        if i0 >= n - 1:
            v = curve.values[-1]
            out.append(null_value if (not math.isfinite(v) or abs(v - nv) < 1e-3) else v)
            continue
        frac = pos - i0
        v0 = curve.values[i0]
        v1 = curve.values[i0 + 1]
        ok0 = math.isfinite(v0) and abs(v0 - nv) >= 1e-3
        ok1 = math.isfinite(v1) and abs(v1 - nv) >= 1e-3
        if ok0 and ok1:
            out.append(v0 + frac * (v1 - v0))
        elif ok0 and frac < 0.5:
            out.append(v0)
        elif ok1 and frac >= 0.5:
            out.append(v1)
        else:
            out.append(null_value)
    return out


def _build_common_grid_m(
    curves: list[WclCurveTrack],
    step_m: float | None = None,
) -> tuple[list[float], float]:
    non_empty = [c for c in curves if c.n_samples > 0]
    if not non_empty:
        return [], 0.0

    # If all non-empty curves share an identical grid and caller did not override step, preserve exact depths!
    ref = non_empty[0]
    if step_m is None and all(
        c.n_samples == ref.n_samples
        and abs(c.depths_m[0] - ref.depths_m[0]) < 1e-4
        and abs(c.depth_step_m - ref.depth_step_m) < 1e-6
        for c in non_empty[1:]
    ):
        return list(ref.depths_m), ref.depth_step_m

    d_min = min(c.depths_m[0] for c in non_empty)
    d_max = max(c.depths_m[-1] for c in non_empty)
    eff_step = step_m if step_m is not None else min(c.depth_step_m for c in non_empty if c.depth_step_m > 0)
    n_steps = int(round((d_max - d_min) / eff_step)) + 1
    return [d_min + i * eff_step for i in range(n_steps)], eff_step


def export_las(
    doc: WclDocument,
    out_path: str | Path,
    *,
    depth_unit: str | None = None,
    step: float | None = None,
    null_value: float = -999.25,
) -> Path:
    """Export all 1D wireline/formula curves in ``doc`` to a standard CWLS LAS 2.0 file."""
    path = Path(out_path)
    unit_lbl, factor = _unit_scale(doc, depth_unit)
    non_empty = [c for c in doc.curves if c.n_samples > 0]
    if not non_empty:
        raise ValueError(f"Document {doc.source_name!r} has no non-empty 1D curves to export to LAS")

    step_m = (step / factor) if step is not None else None
    grid_m, eff_step_m = _build_common_grid_m(non_empty, step_m=step_m)
    grid_disp = [d * factor for d in grid_m]
    step_disp = eff_step_m * factor

    used_mnem: set[str] = {"DEPT"}
    mnems = [_sanitize_las_mnemonic(c.name, used_mnem) for c in non_empty]
    cols = [_interp_curve_on_grid(c, grid_m, null_value) for c in non_empty]

    well_name = (
        doc.header.get("WELL")
        or doc.header.get("WELL ID")
        or doc.header.get("BOREHOLE")
        or doc.borehole_name
        or Path(doc.source_name).stem
    )
    uwi = doc.header.get("UWI") or doc.header.get("API Well Number:") or ""
    company = doc.header.get("COMPANY") or doc.header.get("CLIENT") or ""
    date_str = doc.header.get("LOG DATE") or doc.header.get("DATE") or ""

    lines: list[str] = [
        "~VERSION INFORMATION",
        " VERS.                          2.0 : CWLS LOG ASCII STANDARD - VERSION 2.0",
        " WRAP.                           NO : ONE LINE PER DEPTH STEP",
        "~WELL INFORMATION",
        f" STRT.{unit_lbl:<4s} {grid_disp[0]:>16.4f} : START DEPTH",
        f" STOP.{unit_lbl:<4s} {grid_disp[-1]:>16.4f} : STOP DEPTH",
        f" STEP.{unit_lbl:<4s} {step_disp:>16.6f} : STEP",
        f" NULL.     {null_value:>16.4f} : NULL VALUE",
        f" WELL.     {well_name:<24s} : WELL",
    ]
    if company:
        lines.append(f" COMP.     {company:<24s} : COMPANY")
    if date_str:
        lines.append(f" DATE.     {date_str:<24s} : LOG DATE")
    if uwi:
        lines.append(f" UWI .     {uwi:<24s} : UNIQUE WELL ID")

    lines.append("~CURVE INFORMATION")
    lines.append(f" DEPT.{unit_lbl:<8s} : 1  DEPTH")
    for idx, (c, mnem) in enumerate(zip(non_empty, mnems, strict=True), start=2):
        u_clean = c.unit.replace(":", "").strip()[:12]
        desc = f"{c.name} (formula: {c.formula})" if c.formula else c.name
        lines.append(f" {mnem:<10s}.{u_clean:<8s} : {idx}  {desc}")

    if doc.header:
        lines.append("~OTHER")
        lines.append(f" Exported from {doc.source_name} (WellCAD v{doc.wellcad_version}) via pywclread")
        for k, v in list(doc.header.items())[:25]:
            lines.append(f" {k}: {v}")

    header_cols = ["DEPT", *mnems]
    lines.append("~A " + " ".join(f"{h:>13s}" for h in header_cols))
    for i, d_val in enumerate(grid_disp):
        row_str = f"{d_val:14.4f}" + "".join(f"{col[i]:14.5f}" for col in cols)
        lines.append(row_str)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def export_csv(
    doc: WclDocument,
    out_path: str | Path,
    *,
    depth_unit: str | None = None,
    step: float | None = None,
) -> Path:
    """Export all non-empty 1D wireline/formula curves to a tabular CSV file."""
    path = Path(out_path)
    unit_lbl, factor = _unit_scale(doc, depth_unit)
    non_empty = [c for c in doc.curves if c.n_samples > 0]
    if not non_empty:
        raise ValueError(f"Document {doc.source_name!r} has no non-empty 1D curves to export to CSV")

    step_m = (step / factor) if step is not None else None
    grid_m, _ = _build_common_grid_m(non_empty, step_m=step_m)
    grid_disp = [d * factor for d in grid_m]
    cols = [_interp_curve_on_grid(c, grid_m, float("nan")) for c in non_empty]

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([f"DEPTH_{unit_lbl}", *[c.name for c in non_empty]])
        for i, d_val in enumerate(grid_disp):
            writer.writerow([f"{d_val:.6f}", *["" if math.isnan(col[i]) else f"{col[i]:.6g}" for col in cols]])
    return path


def export_lithology_csv(doc: WclDocument, out_path: str | Path) -> Path:
    """Export all lithology bed intervals (``CLithoLog``) to a tabular CSV file."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "track",
                "top_depth_m",
                "bottom_depth_m",
                "code",
                "description",
                "contact_top",
                "contact_bottom",
                "hardness_top",
                "hardness_bottom",
            ]
        )
        for lt in doc.litho_logs:
            for b in lt.beds:
                writer.writerow(
                    [
                        lt.name,
                        f"{b.top_depth_m:.4f}",
                        f"{b.bottom_depth_m:.4f}",
                        b.code,
                        b.description,
                        b.contact_top,
                        b.contact_bottom,
                        f"{b.hardness_top:.4f}",
                        f"{b.hardness_bottom:.4f}",
                    ]
                )
    return path


def export_fractures_csv(doc: WclDocument, out_path: str | Path) -> Path:
    """Export all structural/deviation picks (``CFracLog``) to a tabular CSV file."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    extra_keys = sorted({k for ft in doc.fracture_logs for f in ft.fractures for k in f.attributes})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["track", "depth_m", "azimuth_deg", "dip_deg", "aperture", *extra_keys])
        for ft in doc.fracture_logs:
            for fr in ft.fractures:
                writer.writerow(
                    [
                        ft.name,
                        f"{fr.depth_m:.4f}",
                        f"{fr.azimuth_deg:.4f}",
                        f"{fr.dip_deg:.4f}",
                        f"{fr.aperture:.4f}",
                        *[fr.attributes.get(k, "") for k in extra_keys],
                    ]
                )
    return path


def export_parquet(
    doc: WclDocument,
    out_path: str | Path,
    *,
    depth_unit: str | None = None,
    step: float | None = None,
) -> Path:
    """Export all non-empty 1D curves to Apache Parquet (requires optional ``pyarrow``)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    path = Path(out_path)
    unit_lbl, factor = _unit_scale(doc, depth_unit)
    non_empty = [c for c in doc.curves if c.n_samples > 0]
    if not non_empty:
        raise ValueError(f"Document {doc.source_name!r} has no non-empty 1D curves to export to Parquet")

    step_m = (step / factor) if step is not None else None
    grid_m, _ = _build_common_grid_m(non_empty, step_m=step_m)
    grid_disp = [d * factor for d in grid_m]

    data: dict[str, list[float | None]] = {f"DEPTH_{unit_lbl}": grid_disp}
    for c in non_empty:
        col_vals = _interp_curve_on_grid(c, grid_m, float("nan"))
        data[c.name] = [None if math.isnan(v) else v for v in col_vals]

    table = pa.table(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)
    return path


def export_xarray(doc: WclDocument, *, depth_unit: str | None = None, step: float | None = None):
    """Export 1D curves and 2D FWS/sonic waveforms into an ``xarray.Dataset``."""
    import numpy as np
    import xarray as xr

    unit_lbl, factor = _unit_scale(doc, depth_unit)
    non_empty = [c for c in doc.curves if c.n_samples > 0]
    data_vars: dict[str, tuple] = {}
    coords: dict[str, tuple] = {}

    if non_empty:
        step_m = (step / factor) if step is not None else None
        grid_m, _ = _build_common_grid_m(non_empty, step_m=step_m)
        coords["depth"] = ("depth", np.asarray([d * factor for d in grid_m], dtype=np.float64), {"units": unit_lbl})
        for c in non_empty:
            arr = np.asarray(_interp_curve_on_grid(c, grid_m, float("nan")), dtype=np.float32)
            attrs = {"units": c.unit, "kind": c.kind}
            if c.formula:
                attrs["formula"] = c.formula
            data_vars[c.name] = (("depth",), arr, attrs)

    for idx, fws in enumerate(doc.fws_logs):
        d_m, mat = fws.to_numpy(replace_null_with_nan=True)
        d_dim = f"fws_depth_{idx}"
        s_dim = f"fws_sample_{idx}"
        coords[d_dim] = (d_dim, d_m * factor, {"units": unit_lbl})
        coords[s_dim] = (s_dim, np.arange(fws.samples_per_trace, dtype=np.int32), {"units": fws.time_unit})
        var_name = f"FWS_{fws.name}" if fws.name in data_vars else fws.name
        data_vars[var_name] = (
            (d_dim, s_dim),
            mat,
            {"units": fws.unit, "time_unit": fws.time_unit, "kind": "fws"},
        )

    for idx, rgb in enumerate(doc.rgb_logs):
        d_m, img = rgb.to_numpy()
        d_dim = f"rgb_depth_{idx}"
        w_dim = f"rgb_col_{idx}"
        c_dim = "rgb_channel"
        coords[d_dim] = (d_dim, d_m * factor, {"units": unit_lbl})
        coords[w_dim] = (w_dim, np.arange(rgb.width, dtype=np.int32))
        coords[c_dim] = (c_dim, np.asarray(["R", "G", "B"]))
        var_name = f"RGB_{rgb.name}" if rgb.name in data_vars else rgb.name
        data_vars[var_name] = (
            (d_dim, w_dim, c_dim),
            img,
            {"kind": "rgb"},
        )

    return xr.Dataset(
        data_vars=data_vars,
        coords=coords,
        attrs={
            "source_name": doc.source_name,
            "borehole_name": doc.borehole_name,
            "wellcad_version": doc.wellcad_version,
            "depth_unit": unit_lbl,
            "scale_ratio": float(doc.depth.scale_ratio),
            **{f"header_{k}": v for k, v in doc.header.items()},
        },
    )
