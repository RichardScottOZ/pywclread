"""Command-line interface for ``pywclread`` (inspect and convert WellCAD ``.wcl`` files)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .exporters import (
    export_csv,
    export_fractures_csv,
    export_las,
    export_lithology_csv,
    export_parquet,
)
from .wcl_reader import WclFormatError, read_wcl


def _discover_wcl_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    seen: set[str] = set()
    out: list[Path] = []
    for p in sorted(target.rglob("*")):
        if p.is_file() and p.suffix.lower() == ".wcl":
            key = str(p.resolve()).lower()
            if key not in seen:
                seen.add(key)
                out.append(p)
    return out


def _cmd_info(args: argparse.Namespace) -> int:
    files = _discover_wcl_files(Path(args.path))
    if not files:
        print(f"No .wcl files found under {args.path}", file=sys.stderr)
        return 1

    ok = 0
    for p in files:
        try:
            doc = read_wcl(p)
        except WclFormatError as exc:
            print(f"[FAIL] {p.name}: {exc}", file=sys.stderr)
            continue
        ok += 1
        well = doc.header.get("WELL") or doc.header.get("WELL ID") or doc.header.get("BOREHOLE") or doc.borehole_name
        summary = (
            f"curves={len(doc.curves)} fws={len(doc.fws_logs)} rgb={len(doc.rgb_logs)} "
            f"litho_beds={sum(len(lt.beds) for lt in doc.litho_logs)} "
            f"fractures={sum(len(ft.fractures) for ft in doc.fracture_logs)} "
            f"hdr={len(doc.header)}"
        )
        print(f"[OK] {p.name:<38s} v{doc.wellcad_version:<9s} unit={doc.depth_unit:<2s} 1:{doc.depth.scale_ratio:<5.0f} well={well!r:<18s} {summary}")
        if args.verbose:
            for c in doc.curves:
                extra = f" formula={c.formula!r}" if c.formula else ""
                print(
                    f"     - {c.kind:<7s} {c.name:<22s} [{c.unit:<10s}] n={c.n_samples:6d} "
                    f"depth={c.top_depth_m:.2f}..{c.bottom_depth_m:.2f}m step={c.depth_step_m:.4f}m{extra}"
                )
            for fws in doc.fws_logs:
                print(
                    f"     - fws     {fws.name:<22s} shape={fws.shape} "
                    f"depth={fws.depths_m[0] if fws.depths_m else 0:.2f}..{fws.bottom_depth_m:.2f}m time_u={fws.time_unit!r}"
                )
            for rgb in doc.rgb_logs:
                print(
                    f"     - rgb     {rgb.name:<22s} shape={rgb.shape} "
                    f"depth={rgb.top_depth_m:.2f}..{rgb.bottom_depth_m:.2f}m step={rgb.depth_step_m:.4f}m"
                )
            for lt in doc.litho_logs:
                print(f"     - litho   {lt.name:<22s} db={lt.database_name!r} beds={len(lt.beds)} patterns={len(lt.patterns)}")
            for ft in doc.fracture_logs:
                print(f"     - frac    {ft.name:<22s} picks={len(ft.fractures)}")
    return 0 if ok == len(files) else 2


def _cmd_convert(args: argparse.Namespace) -> int:
    doc = read_wcl(args.input)
    out = Path(args.output)
    ext = out.suffix.lower()
    if args.table == "lithology":
        export_lithology_csv(doc, out)
    elif args.table == "fractures":
        export_fractures_csv(doc, out)
    elif ext == ".las":
        export_las(doc, out, depth_unit=args.depth_unit, step=args.step)
    elif ext == ".csv":
        export_csv(doc, out, depth_unit=args.depth_unit, step=args.step)
    elif ext == ".parquet":
        export_parquet(doc, out, depth_unit=args.depth_unit, step=args.step)
    else:
        print(f"Unsupported output extension {ext!r} (expected .las, .csv, or .parquet)", file=sys.stderr)
        return 1
    print(f"Wrote {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pywclread", description="Clean-room reader for ALT WellCAD .wcl borehole logs")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_info = sub.add_parser("info", help="Inspect a .wcl file or directory of .wcl files")
    p_info.add_argument("path", help="Path to a .wcl file or directory")
    p_info.add_argument("-v", "--verbose", action="store_true", help="List individual tracks")
    p_info.set_defaults(func=_cmd_info)

    p_conv = sub.add_parser("convert", help="Convert a .wcl file to LAS 2.0, CSV, or Parquet")
    p_conv.add_argument("input", help="Input .wcl file")
    p_conv.add_argument("-o", "--output", required=True, help="Output file (.las, .csv, .parquet)")
    p_conv.add_argument("--depth-unit", choices=["m", "ft"], default=None, help="Override output depth unit")
    p_conv.add_argument("--step", type=float, default=None, help="Override depth step in output unit")
    p_conv.add_argument(
        "--table",
        choices=["curves", "lithology", "fractures"],
        default="curves",
        help="Which log table to export (default: curves)",
    )
    p_conv.set_defaults(func=_cmd_convert)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
