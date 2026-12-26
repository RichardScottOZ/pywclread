# pywclread — Clean-Room ALT WellCAD `.wcl` Borehole Log Reader

> [!IMPORTANT]
> **Clean-Room & Non-Affiliation Notice**
>
> `pywclread` is an independent, **clean-room**, **read-only** open-source Python library for reading binary **Advanced Logic Technology (ALT) WellCAD** borehole log files (`.wcl`) archived in public government geological, geothermal, and mineral-exploration repositories.
>
> - **Not affiliated with or endorsed by Advanced Logic Technology (ALT) or any successor vendor.** "WellCAD" is a trademark of its respective owner.
> - **Zero proprietary software or code used.** All format documentation and parsing logic were derived strictly by inspecting publicly archived statutory government borehole filings (US DOE Geothermal Data Repository, Northern Territory GEMIS, South Australia SARIG) and cross-checking against paired public `.las` and `.csv` exports — with no WellCAD software, SDK, COM libraries, binaries, or decompilation.
> - **Strictly read-only.** This repository reads public borehole logs and exports them to open formats (CWLS LAS 2.0 `.las`, `.csv`, `.parquet`, `xarray.Dataset`); it does not write, create, or modify proprietary `.wcl` files.
> - **No warranties / archival & interoperability use only.** Provided under the MIT License as-is for data preservation, geoscientific research, and open-data interoperability.

---

## Visual Showcase (Decoded Directly From Public Government `.WCL` Archives — Zero WellCAD Software)

- **Left:** Ground-truth `.WCL` ↔ `.LAS` / `.CSV` witness verification on US DOE Geothermal Data Repository filings (`RME56-5-Temperature-3000Scale.WCL` vs `.LAS`, **`r = 1.00000000`**; Fallon FORGE `HORI_FOH-3D_{2min,drill,lith}.WCL` vs `.CSV`, **`max_val_err = 0.000000`** across all 26 curves / 52,286 samples).
- **Center-Left / Center-Right:** Multi-track borehole composite decoded directly from South Australia SARIG `albany_1A_cbl_sonic_image.wcl` (WellCAD v4.3.1221, 31.6 MB) — continuous wireline Gamma Ray (`GRA`) + Density (`LSDG`/`SSDG`), **2D Full-Waveform Sonic (`FULLWAVE SONIC`, 2,020 × 256 traces)**, **2D Cement Bond Log VDL (`CBL`, 6,254 × 256)**, **Lithology Beds (`LITH`, 55 beds with Arckaringa coal seams)**, and **Borehole Deviation / Fracture Tadpoles (`BHDEV`, 40 picks)**.
- **Right:** Corpus summary across **13 real public `.WCL` files** spanning WellCAD v4.0.729–v4.4.1024 (`105` curves, `3` 2D FWS/VDL arrays, `55` lithology beds, `40` dip/azimuth picks).

![WellCAD .wcl verification and multi-track borehole log showcase](examples/figures/wellcad_wcl_showcase.png)

---

## Format Coverage & Verification Summary

| WellCAD Class / Structure | Data Type | Schemas | Status | Verified Public Corpus |
| :--- | :--- | :--- | :--- | :--- |
| **OLE2 `Contents` + MFC `CArchive`** | Binary container & object graph | `CBoreholeWnd` s5–s7 | **Confirmed** | **16 / 16** files (WellCAD v4.0–v4.4, incl. all 6 Fallon FORGE files) |
| **`CWellLog`** | 1D continuous wireline curves | s7, s8, s9 | **Confirmed (Bit-Exact)** | **29 / 29** paired LAS/CSV curves (`0.000000` err across 58,319 samples) + `103` curves total |
| **`CFormula`** | 1D formula-derived curves + expression | s8 | **Confirmed** | `5` formula curves (NT uranium dead-time & eU3O8) |
| **`CFwsLog`** | 2D Full-Waveform Sonic / CBL / VDL / image | s6 | **Confirmed** | `3` 2D waveform matrices (`1522×256`, `6254×256`, `2020×256`) |
| **`CRGBLog`** | 2D true-color RGB borehole / core / mudlog image | s5+ | **Confirmed** | `3` RGB image strips (`8022×249×3`, `3380×247×3`, `2040×247×3`, exact 0 B tail) |
| **`CLithoLog` / `CLithoBed`** | Lithology intervals + WMF pattern dictionary | s8 / s2 | **Confirmed** | `55` beds + `20` pattern codes (`LINC ENERGY ARKARINGA`) |
| **`CFracLog` / `CFracture`** | Structural dip/azimuth & deviation picks | s9 / s2 | **Confirmed** | `40` tadpole picks + attribute map |
| **`CEnginLog` / `CDrilling`** | Engineering / drilling records | s5 / s0 | **Confirmed** | `1` engineering track |
| **`CDepth`** | Depth display unit (`m` / `ft`) & scale ratio | s7, s9 | **Confirmed** | **13 / 13** files (`1:200`–`1:3000`, `m` & `ft`) |
| **`CBHoleHeader` / `CHeaderTextItem`** | Well header metadata key/value map | s0, s1, s2 | **Confirmed** | **13 / 13** files (all well names, elevations, dates, UWIs) |

Full byte-level specification lives in [`FORMATS.md`](FORMATS.md).

---

## Installation

Pure Python (`>=3.10`) with **zero mandatory dependencies** for core `.wcl` reading and LAS 2.0 / CSV export:

```bash
git clone https://github.com/RichardScottOZ/pywclread.git
cd pywclread
pip install -e .
```

For NumPy arrays, Apache Parquet, `xarray.Dataset` export, and running tests:

```bash
pip install -e ".[export,dev]"
```

---

## Python API Quick Start

```python
from pywclread import (
    export_csv,
    export_fractures_csv,
    export_las,
    export_lithology_csv,
    export_parquet,
    export_xarray,
    read_wcl,
)

# 1. Read a binary WellCAD .wcl file (zero mandatory dependencies)
doc = read_wcl("albany_1A_cbl_sonic_image.wcl")
print(doc.wellcad_version, doc.depth_unit, f"1:{doc.depth.scale_ratio:.0f}")
print("Well header:", doc.header)
print("1D curves:", doc.curve_names)

# Access a 1D wireline curve (top-to-bottom depths in meters)
gr = doc.get_curve("GRA")
depths_m, gr_vals = gr.to_numpy()  # nulls automatically masked to NaN

# Access 2D Full-Waveform Sonic / VDL / image logs
for fws in doc.fws_logs:
    fws_depths_m, waveform_2d = fws.to_numpy()
    print(fws.name, waveform_2d.shape, fws.time_unit)

# Access lithology beds & structural/deviation picks
for lt in doc.litho_logs:
    for bed in lt.beds[:5]:
        print(f"{bed.top_depth_m:6.2f}-{bed.bottom_depth_m:6.2f} m : {bed.code} ({bed.description})")

# 2. Export to open formats
export_las(doc, "albany_1A.las")             # standard CWLS LAS 2.0 (zero deps)
export_csv(doc, "albany_1A_curves.csv")      # tabular curves CSV (zero deps)
export_lithology_csv(doc, "albany_1A_lith.csv")
export_fractures_csv(doc, "albany_1A_frac.csv")
export_parquet(doc, "albany_1A.parquet")     # requires pyarrow
ds = export_xarray(doc)                      # includes 1D curves + 2D FWS matrices
```

---

## CLI Usage

```bash
# Inspect a single .wcl file or directory tree
pywclread info borehole_folder/
pywclread info albany_1A_cbl_sonic_image.wcl -v

# Convert to open formats (LAS 2.0, CSV, Parquet)
pywclread convert RME56-5-Temperature-3000Scale.WCL -o RME56-5.las
pywclread convert albany_1A_cbl_sonic_image.wcl -o albany_1A.parquet
pywclread convert albany_1A_cbl_sonic_image.wcl -o albany_lith.csv --table lithology
pywclread convert albany_1A_cbl_sonic_image.wcl -o albany_frac.csv --table fractures
```

---

## Related Open-Source Geoscience Readers

### WellCAD Ecosystem
- **WellCAD ASCII export formats (`.waw`, `.waf`, `.wai`):** [`dew-waterscience/wellcadformats`](https://github.com/dew-waterscience/wellcadformats) — open-source Python reader/writer for WellCAD's ASCII export files (does not read binary `.wcl` files).
- **WellCAD Windows COM automation wrapper:** [`alt-lu/pywellcad`](https://github.com/alt-lu/pywellcad) — ALT's official Python wrapper around a licensed Windows WellCAD installation (not a standalone binary file reader).

### Sibling Clean-Room Mining, Borehole & Geophysics Readers
- [`pylfread`](https://github.com/RichardScottOZ/pylfread) — Clean-room Seequent Leapfrog `.lfview` / `.lfm` / `.msh` reader
- [`pymmread`](https://github.com/RichardScottOZ/pymmread) — Clean-room Micromine `.tridb` / `.tdb` / `.dhdb` / `.grd` / `.dat` reader
- [`pysrread`](https://github.com/RichardScottOZ/pysrread) — Clean-room GEOVIA Surpac `.str` / `.dtm` / `.mdl` reader
- [`pyvnread`](https://github.com/RichardScottOZ/pyvnread) — Clean-room Maptek Vulcan `.00t` / `.bmf` / `.isis` / `.arch_d` / `.dg1` / `vulZ` reader
- [`pyfosread`](https://github.com/RichardScottOZ/pyfosread) — Clean-room Integrated Spectronics PIMA SWIR `.fos` spectral reader
- [`pygocad`](https://github.com/RichardScottOZ/pygocad) — GOCAD / SKUA `.ts` / `.sg` / `.vo` / `.pl` / `.vs` reader
- [`pygdb`](https://github.com/jcapriot/pygdb) — Clean-room Geosoft `.gdb` / `.grd` (and `.geosoft_voxel` / `.geosoft_vectorvoxel`) reader
- [`mining-ds-toolkit`](https://github.com/RichardScottOZ/mining-ds-toolkit) — Datamine `.dm` binary converter
