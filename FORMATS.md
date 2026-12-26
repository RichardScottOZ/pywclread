# ALT WellCAD Binary Borehole Log (`.wcl`) Format Specification

> **Clean-room documentation** derived solely from inspecting publicly archived government borehole filings (US DOE Geothermal Data Repository, Northern Territory GEMIS, South Australia SARIG) and verifying decoded values against paired public `.csv` and `.las` exports. Zero proprietary WellCAD binaries, SDKs, or decompilation were used.

Field certainty markers used below:
- **`[CONFIRMED]`** — verified bit-exact or analytically across multiple public files and paired witnesses.
- **`[LIKELY]`** — consistent across all observed files; exact UI semantics inferred from context.
- **`[UNKNOWN]`** — display/styling/internal bytes whose length is fixed and confirmed, but whose individual flag meanings are not decoded.

---

## 1. Outer Container `[CONFIRMED]`

Every `.wcl` file is a standard **Microsoft OLE2 Compound Binary File (CFBF v3, 512-byte sectors)** (`D0 CF 11 E0 A1 B1 1A E1`) containing a single named stream:

- **`Contents`** — Microsoft MFC `CArchive` binary serialization stream.

---

## 2. Inner Serialization Wire Protocol (`MFC CArchive`) `[CONFIRMED]`

Standard little-endian MFC `CArchive` object graph with a 1-based `m_pLoadArray`:

| Tag (`uint16`) | Meaning |
| :--- | :--- |
| `0x0000` | `NULL` object pointer |
| `0xFFFF` | New runtime class definition: `schema: u16`, `name_len: u16`, `class_name: ASCII[name_len]`. Appends `CLASS` and `OBJ` to `m_pLoadArray`. |
| `0x8000 \| idx` | New instance of previously defined class at 1-based index `idx`. Appends `OBJ` to `m_pLoadArray`. |
| `0x7FFF` | 32-bit escape tag (`tag32: u32`); bit 31 set = class ref (`tag32 & 0x7FFFFFFF`), clear = object back-reference. |
| `0x0001..0x7FFE` | Back-reference to previously serialized object at 1-based index `tag`. |

Primitive encodings:
- **`CString` (ANSI / Windows-1252):** `u8 len`; if `0xFF`, read `u16 len`; if `0xFFFF`, read `u32 len`; followed by `len` bytes.
- **`ReadCount`:** `u16 count`; if `0xFFFF`, read `u32 count`.
- **Length-prefixed `LOGFONT`:** `u32 size` (`0` if unset, `60` if present), followed by `size` bytes (standard Win32 `LOGFONTA`).

---

## 3. Document Object Hierarchy `[CONFIRMED]`

Observed root schemas: `CBoreholeWnd` schemas **5** (WellCAD 4.0), **6** (WellCAD 4.2), and **7** (WellCAD 4.3–4.4).

```
CBoreholeWnd (s5 | s6 | s7)
├── creator_tag:  CWellCADAppTag (s1 | s2)
├── modifier_tag: CWellCADAppTag (s1 | s2)
├── scroll_depth: float32                       [LIKELY]
└── borehole:     CBHole (s4)
    ├── borehole_name: CString
    ├── width_units:   u32                      [LIKELY]
    ├── tracks:        CObArray[n_tracks]
    │   ├── CWellLog     (s7 | s8 | s9)   — 1D wireline curve
    │   ├── CFormula     (s8)             — 1D formula curve + expression
    │   ├── CFwsLog      (s6)             — 2D full-waveform sonic / VDL / image
    │   ├── CRGBLog      (s5+)            — 2D true-color RGB borehole / core / mudlog image
    │   ├── CFracLog     (s9)             — structural dip/azimuth & deviation picks
    │   ├── CLithoLog    (s8)             — lithology intervals + pattern library
    │   └── CEnginLog    (s5)             — engineering / drilling items
    ├── groups:        CObArray                 (0 items in observed corpus)
    ├── depth:         CDepth (s7 | s9)
    └── header:        CBHoleHeader (s1)
        └── headers:   CObArray[n_headers]
            └── CHeader (s1 | s2 | s3)
                ├── header_layout: 28 bytes     [UNKNOWN]
                └── items: CMapStringToOb
                    └── key: CString -> CHeaderTextItem (s0 | s1 | s2)
```

---

## 4. Class-by-Class Byte Layouts

### 4.1 `CWellCADAppTag` (schemas 1 & 2) `[CONFIRMED]`

Strings inside `CWellCADAppTag` are trivially XOR-masked with `0x55` (`byte ^ 0x55`).

| Field | Type | Notes |
| :--- | :--- | :--- |
| `flags` | `u32` | `[UNKNOWN]` |
| `machine` | `CString ^ 0x55` | Workstation hostname `[CONFIRMED]` |
| `user` | `CString ^ 0x55` | Windows username `[CONFIRMED]` |
| `timestamp` | `u32` (s1) / `u64` (s2) | Unix epoch seconds `[CONFIRMED]` |
| `version_block` | `7 × u32` | `nums[1:4]` = `(major, minor, build)` e.g. `(4, 3, 2319)` `[CONFIRMED]` |
| `organization` | `CString ^ 0x55` | Registered org `[CONFIRMED]` |
| `registration` | `CString ^ 0x55` | Registered licensee `[CONFIRMED]` |
| `serial` *(s2 only)* | `CString ^ 0x55` | License/serial string `[LIKELY]` |
| `tail` | `6 B` (s1) / `8 B` (s2) | `[UNKNOWN]` |

### 4.2 `CLogTitleBox` (schemas 1 & 2) `[CONFIRMED]`

Shared header embedded as the first field of every track (`CWellLog`, `CFormula`, `CFwsLog`, `CFracLog`, `CLithoLog`, `CEnginLog`, `CDepth`):

| Field | Type | Notes |
| :--- | :--- | :--- |
| `left_pos`, `right_pos` | `2 × f32` | Normalized horizontal track bounds `[LIKELY]` |
| `name` | `CString` | Track mnemonic / name `[CONFIRMED]` |
| `style_block_1` | `68 B` (s1) / `88 B` (s2) | Track box styling, colors, border widths `[UNKNOWN]` |
| `alias` | `CString` | Optional display title / subtitle `[CONFIRMED]` |
| `font_1`, `font_2` | `2 × LOGFONT` | Each is `u32 len` (`0` or `60`) + `len` bytes `[CONFIRMED]` |
| `style_block_2` | `22 B` | Title height / alignment `[UNKNOWN]` |
| `font_3` | `LOGFONT` | `u32 len` (`0` or `60`) + `len` bytes `[CONFIRMED]` |
| `style_block_3` | `50 B` (s1) / `54 B` (s2) | Fill / grid / frame flags `[UNKNOWN]` |

### 4.3 `CLogHistoryItem` (schemas 1 & 2) `[CONFIRMED]`

Serialized inside a `CObArray` on tracks with schema >= 8 (`CWellLog`, `CFormula`, `CFwsLog`, `CFracLog`, `CLithoLog`, `CEnginLog`, `CDepth` s9):

- `timestamp`: `u32` (schema 1) or `u64` (schema 2), Unix epoch seconds `[CONFIRMED]`
- `message`: `CString` (e.g. `"Created as new Well Log."`, `"Data imported from ..."`) `[CONFIRMED]`

### 4.4 `CWellLog` (schemas 7, 8, 9) and `CFormula` (schema 8) `[CONFIRMED]`

> **Depth Convention:** All internal WellCAD depths are stored in **meters**. Sample arrays are stored **bottom-to-top** (index `0` is `bottom_depth_m`; index `n_samples - 1` is `bottom_depth_m - (n_samples - 1) * depth_step_m`).

| Field | Type | Notes |
| :--- | :--- | :--- |
| `title_box` | `CLogTitleBox` | Track name & layout `[CONFIRMED]` |
| `history` *(s >= 8)* | `CObArray[CLogHistoryItem]` | Audit log `[CONFIRMED]` |
| `unit` | `CString` | Physical curve unit (e.g. `"DegF"`, `"API"`, `"g/cc"`, `"%"`) `[CONFIRMED]` |
| `bottom_depth_m` | `f32` | Bottom-most sample depth in **meters** `[CONFIRMED]` |
| `n_samples` | `u32` | Number of valid float32 samples `[CONFIRMED]` |
| `depth_step_m` | `f32` | Constant vertical sample spacing in **meters** `[CONFIRMED]` |
| `min`, `max`, `mean`, `std` | `4 × f32` | Cached summary statistics of non-null samples `[CONFIRMED]` |
| `display_block` | `64 B` | Includes `scale_low: f32` (+4), `scale_high: f32` (+8), `null_value: f32` (+52, typically `-999.25` or `-999.0`) `[CONFIRMED]` |
| `img_palette` *(s >= 9)* | `CImgPalette` (nullable) | `CObArray[CPaletteItem]` (16 B each: `u32 idx, R, G, B`) + `8 B` (`u32 n_colors, flags`) `[CONFIRMED]` |
| `curve_style_tail` | `58 B` | Shading / line display settings `[UNKNOWN]` |
| `n_bytes` | `u32` | Serialized buffer size in bytes (`>= n_samples * 4`; dynamically allocated curves may pad capacity up to 512-byte multiples) `[CONFIRMED]` |
| `samples` | `bytes[n_bytes]` | First `n_samples × 4` bytes = little-endian `<f4` array **bottom-to-top** `[CONFIRMED]` |
| `formula` *(`CFormula` only)* | `CString` | Formula expression (e.g. `"({GRO})/(1-{GRO}*0.00000451553)"`) `[CONFIRMED]` |
| `formula_tail` *(`CFormula` only)* | `6 B` | `[UNKNOWN]` |

### 4.5 `CFwsLog` (schema 6) — 2D Full-Waveform Sonic / VDL / Image `[CONFIRMED]`

| Field | Type | Notes |
| :--- | :--- | :--- |
| `title_box` | `CLogTitleBox` | Track name `[CONFIRMED]` |
| `history` | `CObArray[CLogHistoryItem]` | Audit log `[CONFIRMED]` |
| `unit` | `CString` | Amplitude unit `[CONFIRMED]` |
| `bottom_depth_m`, `n_traces`, `depth_step_m` | `<fIf` | Depth axis in **meters** `[CONFIRMED]` |
| `fws_block` | `64 B` | Includes `samples_per_trace: u32` (+52, e.g. `256`) and `null_value: f32` (+56) `[CONFIRMED]` |
| `vdl_palette` | `CVdlPalette` (nullable) | `u32` + `CDWordArray` of COLORREFs `[CONFIRMED]` |
| `fws_palette` | `CFwsPalette` (nullable) | Same layout as `CImgPalette` `[CONFIRMED]` |
| `timing_block` | `24 B` | `[UNKNOWN]` |
| `time_unit` | `CString` | Waveform sample-axis unit (e.g. `"us"`) `[CONFIRMED]` |
| `n_bytes` | `u32` | `>= n_traces * samples_per_trace * 4` `[CONFIRMED]` |
| `traces` | `bytes[n_bytes]` | Row-major `<f4[n_traces, samples_per_trace]` stored **bottom-to-top** `[CONFIRMED]` |

### 4.6 `CRGBLog` (schema 5+) — 2D True-Color RGB Image Strip `[CONFIRMED]`

| Field | Type | Notes |
| :--- | :--- | :--- |
| `title_box` | `CLogTitleBox` | Track name & layout `[CONFIRMED]` |
| `history` *(s >= 6)* | `CObArray[CLogHistoryItem]` | Audit log `[LIKELY]` |
| `bottom_depth_m` | `f32` | Bottom-most pixel row depth in **meters** `[CONFIRMED]` |
| `depth_step_m` | `f32` | Vertical pixel spacing in **meters** `[CONFIRMED]` |
| `height`, `width` | `2 × u32` | Image height (depth rows) and width (columns) in pixels `[CONFIRMED]` |
| `display_flags` | `4 × u32` | Observed `(1, 4, 0, 0)` `[UNKNOWN]` |
| `n_bytes` | `u32` | Tightly packed byte count (`height × width × 3`, no row stride padding) `[CONFIRMED]` |
| `pixels` | `bytes[n_bytes]` | `uint8[height, width, 3]` RGB triples stored **bottom-to-top** (row `0` = `bottom_depth_m`; reversed to top-to-bottom by `pywclread`) `[CONFIRMED]` |

### 4.7 `CFracLog` (schema 9) / `CFracture` (schema 2) `[CONFIRMED]`

- `title_box` (`CLogTitleBox`), `history` (`CObArray[CLogHistoryItem]`)
- `fractures`: `CObArray` of `CFracture(s2)`:
  - `depth_m: f32`, `azimuth_deg: f32`, `dip_deg: f32`, `aperture: f32` `[CONFIRMED]`
  - `attributes`: `CMapStringToString` (`count` pairs of `key: CString`, `value: CString`, e.g. `CLASS`, `APER`) `[CONFIRMED]`
  - `flags: u32` `[UNKNOWN]`
- `attribute_defs`: `CObArray` of `CFracAttribute(s1)` (`name: CString`, `CFracDatabase(s1)` = `db_name: CString` + `CMapStringToOb`) `[CONFIRMED]`
- `display_tail`: `78 B` `[UNKNOWN]`

### 4.7 `CLithoLog` (schema 8) / `CLithoBed` (schema 2) `[CONFIRMED]`

- `title_box` (`CLogTitleBox`), `history` (`CObArray[CLogHistoryItem]`), `u32`
- `CContactDatabase(s1)`: `name: CString`, `CObArray` of `CContact(s1)` (`code: CString`, `description: CString`, `16 B`) `[CONFIRMED]`
- `CLithoDatabase(s1)`: `db_name: CString`, `CMapStringToOb` of `key: CString` → `CLithoPattern(s3)` (`code: CString`, `description: CString`, `16 B`, `wmf_len: u32`, `wmf_bytes[wmf_len]` Win16 WMF vector hatch metafile) `[CONFIRMED]`
- `beds`: `CObArray` of `CLithoBed(s2)`:
  - `code: CString`, `contact_top: CString`, `contact_bottom: CString` `[CONFIRMED]`
  - `top_depth_m: f32`, `bottom_depth_m: f32`, `hardness_top: f32`, `hardness_bottom: f32` `[CONFIRMED]`
- `tail`: `20 B` `[UNKNOWN]`

### 4.8 `CEnginLog` (schema 5) `[CONFIRMED]`

- `title_box` (`CLogTitleBox`), `history` (`CObArray[CLogHistoryItem]`), `8 B`
- `CDrilling(s0)`: `u32`, `CObArray[CDrillItem]` (each `2 × f32`), `CObArray` (equipment), `12 B` `[CONFIRMED]`

### 4.9 `CDepth` (schemas 7 & 9) `[CONFIRMED]`

- `title_box` (`CLogTitleBox`)
- `history` *(s >= 9)*: `CObArray[CLogHistoryItem]`
- `tick_spacing_m: f32`, `2 × u32`, **`scale_ratio: f32`** (e.g. `200.0`, `600.0`, `3000.0`), **`depth_unit_meters: f32`** (`1.0` = meters, `0.3048` = feet) `[CONFIRMED]`
- `style_mid`: `46 B` (s7) / `50 B` (s9) `[UNKNOWN]`
- `time_format: CString` (`"%H:%M:%S"`), `date_format: CString` (`"%d/%m/%y"`) `[CONFIRMED]`
- `style_end`: `48 B` + `LOGFONT` `[CONFIRMED]`

### 4.10 `CBHoleHeader` / `CHeader` (schemas 1–3) / `CHeaderTextItem` (schemas 0–2) `[CONFIRMED]`

- `CBHoleHeader(s1)` → `CObArray[CHeader]`
- `CHeader` → `28 B` layout + `CMapStringToOb` of `key: CString` → `CHeaderTextItem`:
  - `label: CString`, `value: CString` `[CONFIRMED]`
  - `body`: `156 B` (s0) or `184 B` (s1 & s2) containing two unprefixed 60-byte `LOGFONTA` records and box geometry `[CONFIRMED]`
  - `secondary_value: CString` (used by s2 and selected s1 fields when `value` is empty) `[CONFIRMED]`
  - `tail`: `4 B` (s0 & s1) or `28 B` (s2) `[CONFIRMED]`
