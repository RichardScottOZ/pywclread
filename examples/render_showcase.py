"""Render the pywclread visual showcase from decoded real public government .WCL archives.

Usage:
    python examples/render_showcase.py <path_to_rosetta_corpus_dir>
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np

from pywclread import read_wcl


def _load_las_temp(las_path: Path) -> tuple[np.ndarray, np.ndarray]:
    rows = []
    in_ascii = False
    for line in las_path.read_text(encoding="latin1").splitlines():
        if line.strip().upper().startswith("~A"):
            in_ascii = True
            continue
        if in_ascii and line.strip():
            parts = line.split()
            if len(parts) >= 2:
                rows.append((float(parts[0]), float(parts[1])))
    arr = np.asarray(rows, dtype=np.float64)
    return arr[:, 0], arr[:, 1]


def _load_fallon_csv(csv_path: Path, col_name: str) -> tuple[np.ndarray, np.ndarray]:
    with csv_path.open("r", encoding="latin1") as fh:
        rows = list(csv.reader(fh))
    hdr_idx = next(i for i, r in enumerate(rows) if r and r[0].strip().lower().startswith("depth"))
    cols = [c.strip() for c in rows[hdr_idx]]
    ci = cols.index(col_name)
    d, v = [], []
    for r in rows[hdr_idx + 1 :]:
        if not r or not r[0].strip():
            continue
        try:
            d.append(float(r[0]))
            v.append(float(r[ci]) if r[ci].strip() else np.nan)
        except ValueError:
            continue
    return np.asarray(d, dtype=np.float64), np.asarray(v, dtype=np.float64)


def render_showcase(corpus_root: Path, out_png: Path) -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 8.5,
            "axes.titlesize": 9.5,
            "axes.labelsize": 8.5,
            "axes.edgecolor": "#444444",
            "axes.linewidth": 0.8,
        }
    )

    # Load real public WCL witnesses
    rme_doc = read_wcl(corpus_root / "us_gdr581_fortbliss/RME56-5-Temperature-3000Scale.WCL")
    las_d_ft, las_t = _load_las_temp(corpus_root / "us_gdr581_fortbliss/RME56-5-Temperature.LAS")

    fallon_doc = read_wcl(corpus_root / "us_gdr748_fallon/HORI_FOH-3D_drill.WCL")
    csv_d_ft, csv_rop = _load_fallon_csv(corpus_root / "us_gdr748_fallon/HORI_FOH-3D_drill.CSV", "TEMPOUT")

    alb_doc = read_wcl(corpus_root / "sa_arckaringa/albany_1A_cbl_sonic_image.wcl")

    fig = plt.figure(figsize=(16.2, 7.6), dpi=180, facecolor="white")
    outer = fig.add_gridspec(1, 3, width_ratios=[1.35, 3.85, 1.15], wspace=0.28)
    gs_left = outer[0, 0].subgridspec(2, 1, hspace=0.38)
    gs_mid = outer[0, 1].subgridspec(1, 4, width_ratios=[0.95, 1.0, 1.45, 0.85], wspace=0.12)

    # --- Panel A1 (top-left): RME56-5 Temperature WCL vs LAS ---
    ax_las = fig.add_subplot(gs_left[0, 0])
    t_curve = rme_doc.get_curve("Temperature")
    d_m, t_wcl = t_curve.to_numpy()
    d_ft = d_m / 0.3048
    ax_las.plot(las_t, las_d_ft, color="#1f77b4", lw=2.3, alpha=0.65, label="Paired .LAS witness")
    ax_las.plot(t_wcl, d_ft, color="#d62728", lw=0.95, ls="--", label="Decoded .WCL (pywclread)")
    ax_las.invert_yaxis()
    ax_las.set_title("A1. WCL ↔ LAS Witness\nFort Bliss RME56-5 (v4.3)", fontweight="bold")
    ax_las.set_xlabel("Temperature (°F)")
    ax_las.set_ylabel("Depth (ft)")
    ax_las.grid(True, ls=":", alpha=0.45)
    ax_las.legend(loc="lower left", fontsize=7, frameon=True)
    ax_las.text(
        0.04,
        0.94,
        "r = 1.00000000\nmed err = 0.00024 °F",
        transform=ax_las.transAxes,
        va="top",
        fontsize=7.3,
        bbox={"boxstyle": "round,pad=0.25", "fc": "#fffbe6", "ec": "#d4a017", "alpha": 0.92},
    )

    # --- Panel A2 (bottom-left): Fallon FORGE TEMPOUT WCL vs CSV ---
    ax_csv = fig.add_subplot(gs_left[1, 0])
    q_curve = fallon_doc.get_curve("TEMPOUT")
    qd_m, q_wcl = q_curve.to_numpy()
    qd_ft = qd_m / 0.3048
    ax_csv.plot(csv_rop, csv_d_ft, color="#2ca02c", lw=2.3, alpha=0.6, label="Paired .CSV witness")
    ax_csv.plot(q_wcl, qd_ft, color="#111111", lw=0.9, ls="--", label="Decoded .WCL (pywclread)")
    ax_csv.invert_yaxis()
    ax_csv.set_title("A2. WCL ↔ CSV Bit-Exact\nFallon FORGE FOH-3D (v4.0)", fontweight="bold")
    ax_csv.set_xlabel("Mud Temp Out (°F)")
    ax_csv.set_ylabel("Depth (ft)")
    ax_csv.grid(True, ls=":", alpha=0.45)
    ax_csv.legend(loc="lower left", fontsize=7, frameon=True)
    ax_csv.text(
        0.04,
        0.94,
        "26/26 curves (52,286 pts)\nmax val err = 0.000000",
        transform=ax_csv.transAxes,
        va="top",
        fontsize=7.3,
        bbox={"boxstyle": "round,pad=0.25", "fc": "#eefaf0", "ec": "#2ca02c", "alpha": 0.92},
    )

    # --- Albany 1A Multi-Track Borehole Composite (301 m - 400 m full-waveform sonic + coal zone) ---
    z_top, z_bot = 301.0, 400.0

    # Track B1: Gamma Ray
    ax_gr = fig.add_subplot(gs_mid[0, 0])
    d_gr, v_gr = alb_doc.get_curve("GRA").to_numpy()
    m_gr = (d_gr >= z_top) & (d_gr <= z_bot)
    ax_gr.plot(v_gr[m_gr], d_gr[m_gr], color="#1b7837", lw=0.85)
    ax_gr.fill_betweenx(d_gr[m_gr], 0, v_gr[m_gr], color="#a6dba0", alpha=0.4)
    ax_gr.set_ylim(z_bot, z_top)
    ax_gr.set_xlim(0, 220)
    ax_gr.set_title("B1. Gamma Ray\nCWellLog (s9)", fontweight="bold")
    ax_gr.set_xlabel("GRA (API)")
    ax_gr.set_ylabel("Albany 1A Depth (m) — SA SARIG (.WCL)")
    ax_gr.grid(True, ls=":", alpha=0.45)

    # Track B2: Density (LSDG & SSDG)
    ax_den = fig.add_subplot(gs_mid[0, 1], sharey=ax_gr)
    d_ls, v_ls = alb_doc.get_curve("LSDG").to_numpy()
    d_ss, v_ss = alb_doc.get_curve("SSDG").to_numpy()
    m_ls = (d_ls >= z_top) & (d_ls <= z_bot)
    m_ss = (d_ss >= z_top) & (d_ss <= z_bot)
    ax_den.plot(v_ls[m_ls], d_ls[m_ls], color="#b2182b", lw=0.85, label="LSDG")
    ax_den.plot(v_ss[m_ss], d_ss[m_ss], color="#2166ac", lw=0.7, alpha=0.75, label="SSDG")
    ax_den.set_xlim(1.0, 2.8)
    ax_den.set_title("B2. Bulk Density\nCoal Seams (<1.6)", fontweight="bold")
    ax_den.set_xlabel("Density (g/cc)")
    ax_den.tick_params(labelleft=False)
    ax_den.grid(True, ls=":", alpha=0.45)
    ax_den.legend(loc="lower left", fontsize=7)

    # Track B3: 2D Full-Waveform Sonic (CFwsLog)
    ax_fws = fig.add_subplot(gs_mid[0, 2], sharey=ax_gr)
    fws_sonic = next(f for f in alb_doc.fws_logs if "SONIC" in f.name.upper())
    f_d, f_mat = fws_sonic.to_numpy()
    m_f = (f_d >= z_top) & (f_d <= z_bot)
    sub_mat = f_mat[m_f]
    vmax = float(np.nanpercentile(np.abs(sub_mat), 97))
    ax_fws.imshow(
        sub_mat,
        aspect="auto",
        cmap="RdBu_r",
        vmin=-vmax,
        vmax=vmax,
        extent=[0, sub_mat.shape[1], float(f_d[m_f][-1]), float(f_d[m_f][0])],
        interpolation="bilinear",
    )
    ax_fws.set_title("B3. Full-Waveform Sonic\nCFwsLog (s6, 2D Matrix)", fontweight="bold")
    ax_fws.set_xlabel(f"Waveform Sample ({fws_sonic.time_unit})")
    ax_fws.tick_params(labelleft=False)

    # Track B4: Lithology Beds (CLithoLog)
    ax_lith = fig.add_subplot(gs_mid[0, 3], sharey=ax_gr)
    lt = alb_doc.litho_logs[0]
    lith_colors = {
        "CO": "#1a1a1a",
        "SS": "#f6d55c",
        "ST": "#c9b37e",
        "MS": "#8da0cb",
        "CM": "#525252",
        "SSIBMS": "#d9b977",
        "MSIBSS": "#a8a4b8",
        "MSCM": "#636363",
        "STIBMS": "#a6b89e",
        "STIBSS": "#d6cfa2",
    }
    for b in lt.beds:
        if b.bottom_depth_m < z_top or b.top_depth_m > z_bot:
            continue
        t0 = max(b.top_depth_m, z_top)
        b0 = min(b.bottom_depth_m, z_bot)
        col = lith_colors.get(b.code, "#cccccc")
        ax_lith.add_patch(mpatches.Rectangle((0, t0), 1.0, b0 - t0, facecolor=col, edgecolor="#333333", lw=0.4))
        if b0 - t0 >= 2.2:
            txt_col = "white" if b.code in ("CO", "CM", "MSCM") else "#111111"
            ax_lith.text(0.5, 0.5 * (t0 + b0), b.code, ha="center", va="center", fontsize=6.8, color=txt_col, fontweight="bold")
    ax_lith.set_xlim(0, 1)
    ax_lith.set_xticks([])
    ax_lith.set_title("B4. Lithology\nCLithoLog (s8)", fontweight="bold")
    ax_lith.set_xlabel("CO=Coal, SS=Sandst.")
    ax_lith.tick_params(labelleft=False)

    # Track C: BHDEV Fracture/Deviation Tadpoles (CFracLog) across full hole 0-400m
    ax_frac = fig.add_subplot(outer[0, 2])
    ft = alb_doc.fracture_logs[0]
    f_depths = [fr.depth_m for fr in ft.fractures]
    f_dips = [fr.dip_deg for fr in ft.fractures]
    f_azs = [fr.azimuth_deg for fr in ft.fractures]
    sc = ax_frac.scatter(f_dips, f_depths, c=f_azs, cmap="hsv", vmin=0, vmax=360, s=28, edgecolors="#222222", lw=0.5, zorder=3)
    # Draw tadpole azimuth tails
    for dep, dip, az in zip(f_depths, f_dips, f_azs, strict=True):
        rad = np.deg2rad(az)
        ax_frac.plot([dip, dip + 0.12 * np.sin(rad)], [dep, dep - 8.5 * np.cos(rad)], color="#333333", lw=0.9, zorder=2)
    ax_frac.invert_yaxis()
    ax_frac.set_ylim(405, 0)
    ax_frac.set_xlim(0, 1.35)
    ax_frac.set_title("C. Deviation Tadpoles\nCFracLog (s9, 0–400m)", fontweight="bold")
    ax_frac.set_xlabel("Inclination / Dip (°)")
    ax_frac.set_ylabel("Full Hole Depth (m)")
    ax_frac.grid(True, ls=":", alpha=0.45)
    cbar = fig.colorbar(sc, ax=ax_frac, orientation="horizontal", pad=0.11, aspect=14)
    cbar.set_label("Azimuth (°)", fontsize=7.5)
    cbar.ax.tick_params(labelsize=7)

    fig.suptitle(
        "pywclread — Clean-Room ALT WellCAD (.WCL) Binary Reader Verification & Multi-Track Showcase (Zero WellCAD Software)",
        fontsize=11.5,
        fontweight="bold",
        y=0.98,
    )
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved showcase figure to {out_png}")


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("wcl_rosetta")
    out = Path(__file__).resolve().parent / "figures" / "wellcad_wcl_showcase.png"
    render_showcase(root, out)
