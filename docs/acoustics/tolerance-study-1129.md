# Measured-instrument acoustic tolerance & uncertainty study (#1129)

Story [#1129](https://github.com/tonykoop/makerbench-hwe/issues/1129) (epic [#1113](https://github.com/tonykoop/makerbench-hwe/issues/1113)).
Implemented by `makerbench/acoustic_tolerance_study.py` (`schema: makerbench-acoustic-tolerance-study-v1`,
`model_version: naf-open-pipe-v1+beam-fem-v1`).

> **Strict separation & honesty notice**
> - This study is **never** blended into the five base arena checks or published pass rates
>   (`included_in_base_checks: false`, `included_in_published_rates: false`).
> - Analytical solver verification and workbook design-table comparison are **not** physical
>   instrument validation.
> - **Physical validation status is `physical_measurements_required` for both instruments**:
>   - The owner-authorized workbook (`Flutes.xlsx`, SHA-256 `441980c77511b8cfe703973d41c0abb42d6c285b54aa7e01dbebdfef5e5bdcc8`)
>     records **blank construction geometry** for Serial #003 (White Oak, Key B4) and parametric
>     design tables (`Low to High Range`), **not** live acoustic tuner Hz traces for the
>     fundamental or six finger holes.
>   - No physical strike-test Hz readings for the real wood tongue drum exist in the repository
>     or owner-supplied inputs.
>   - No measurements were fabricated, and no private workbook, customer, price, or owner PII
>     is committed.
>   - **Owner publication approval (2026-11-29)**: the repository owner explicitly approved
>     publishing the non-PII engineering rows extracted from `Flutes.xlsx` (`Low to High Range`
>     dimensions and `B4` six-hole layout) in public source and documentation, while keeping the
>     raw workbook and all owner/customer/price/date/note fields private.

---

## 1. Open-pipe Native American Flute (NAF) study & Serial #003 (B4) audit

### Serial #003 (B4, White Oak) workbook audit

The `Built` sheet row for Serial #003 (authorized inspection of `Flutes.xlsx`; owner/price/PII
fields omitted) records:
- **Wood species**: White Oak · **Key**: `B4` (target equal-tempered fundamental `493.883 Hz`)
- **Blank geometry**: width `1.5 in` (`38.1 mm`), half-thickness `0.75 in` (`19.05 mm`),
  blank length `21.5 in` (`546.1 mm`), mouthpiece `2.0 in`, slow-air chamber `3.0 in`,
  spacing `0.75 in`, pre-tuning blank long chamber `15.625 in` (`396.875 mm`).
- **Data-hygiene finding**: the `Inner Diameter` cell contains Excel serial date `43528`
  (`2019-03-04`, auto-coerced from `"3/4"` inch = `19.05 mm`; sibling rows similarly coerced
  `"7/8"` → `43654` and `"5/8"` → `43593`). The `Finished Long Chamber` and
  `Length Before Tuning` columns are blank, and no tuner Hz or cents readings are recorded.
- **Result**: live physical blow-test validation for Serial #003 remains **`physical_measurements_required`**.

### Physical open-pipe model (strict calibration vs. validation split)

Using standard open-pipe acoustics at $T = 72^\circ\text{F}$ ($22.222^\circ\text{C}$,
$c = 344.52\text{ m/s}$):
- **Foot-end radiation correction** (Levine & Schwinger 1948, unflanged): $K_1 = 0.6133 \, r_{\text{bore}}$.
- **True sound hole (TSH) chimney end correction**:
  $K_2 = \beta \left(\frac{D}{d_{\text{eq}}}\right)^2 (t + 0.85 \, d_{\text{eq}})$ where
  $d_{\text{eq}} = 2\sqrt{w_{\text{TSH}} l_{\text{TSH}} / \pi}$.
- **Fundamental frequency**: $f_0 = c / (2 (L_{\text{chamber}} + K_1 + K_2))$.

Across the 23 non-PII engineering rows (`G3`–`F5`) of the `Low to High Range` design table
(published with explicit owner approval on 2026-11-29; zero PII):
- **Calibration split (11 even-index keys, `B4` strictly excluded)**:
  fitted single dimensionless coefficient $\beta = 0.78197$ → **RMS `14.36 cents`**,
  **max `39.65 cents`**. Calibration-split RMS physical perturbations: `+3 °C` = `8.75 c`,
  `+0.5 mm` cut = `2.13 c`, `+0.25 mm` bore = `5.54 c`.
- **Calibration-derived fundamental band (locked BEFORE evaluating held-out validation)**:
  $\lceil \sqrt{(2 \times 14.36)^2 + 8.75^2 + 2.13^2 + 5.54^2} \rceil_5 = \lceil 30.60 \rceil_5 = \mathbf{\pm 35.0\text{ cents}}$
  (`calibration_derived_proposal_awaiting_physical_validation`). Zero held-out validation rows
  or residuals enter this formula.
- **Independent held-out validation split (12 keys including `B4`)**:
  **RMS `26.54 cents`**, **max `61.04 cents`**. Evaluated against the locked calibration-derived
  `±35.0 cents` band, **`9 / 12` (`75.0%`)** of held-out keys fall within tolerance (including
  held-out `B4` at `+3.32 cents`), while `3 / 12` exceed it at discrete fractional router-bit
  bore transitions: `Bb3` (`+42.27 c`), `Bb4` (`-48.62 c`), and `D5` (`-61.04 c`).
- **Held-out `B4` fundamental** (`L = 304.952 mm`, `D = 15.875 mm`, `t = 4.763 mm`):
  predicted **`494.83 Hz`** vs. target **`493.88 Hz`** (**`+3.32 cents`**).

### Held-out `B4` six-hole open-pipe comparison (design-table only)

Cascaded Benade/Nederveen parallel-shunt open-hole impedance (zero per-hole fitting)
evaluated against the **predeclared a priori `±50.0 cents` half-semitone open-hole budget**
(`predeclared_proposal_awaiting_independent_validation`, locked before inspecting B4 hole
residuals) on `B4` minor-pentatonic workbook targets (`status: workbook_design_table_comparison_only`):

| Hole | Note | Target (Hz) | Predicted (Hz) | Error (cents) | Hole dia (mm) | Dist from foot (mm) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| H1 | D5 | 587.330 | 590.598 | +9.61 | 8.382 | 78.435 |
| H2 | E5 | 659.255 | 663.199 | +10.33 | 8.890 | 105.207 |
| H3 | Gb5 | 739.989 | 743.562 | +8.34 | 9.652 | 130.835 |
| H4 | G5 | 783.991 | 810.409 | +57.37 | 7.620 | 152.121 |
| H5 | A5 | 880.000 | 901.491 | +41.78 | 8.128 | 173.126 |
| H6 | B5 | 987.767 | 999.346 | +20.18 | 7.620 | 192.151 |

**Six-hole RMS**: `30.86 cents`, **max**: `+57.37 cents`. Against the predeclared `±50.0 cents`
budget, **`5 / 6` (`83.3%`)** of holes fall within tolerance and **H4 (`G5`, `+57.37 cents`)
exceeds it** (reflecting the single-shunt open-lattice approximation without closed-hole volume
or NAF cross-fingering dispersion).

### Flute physical uncertainty budget (around `B4`)
- Ambient/breath temperature `+3 °C`: **`+8.75 cents`**
- Chamber cut length `+0.5 mm`: **`-2.48 cents`**
- Bore diameter `+0.25 mm` (humidity swelling / routing): **`-6.41 cents`**
- Player breath-pressure / embouchure voicing range (literature NAF baseline): **`±15–25 cents`**

---

## 2. Wood tongue-drum uncertainty study (`makerbench/acoustic_beam.py`)

Physical strike-test Hz readings for the real wood tongue drum are **unavailable**
(`physical_validation_status: physical_measurements_required`). Below is the exact
parametric sensitivity of the local Euler–Bernoulli Hermite FEM solver (`12.0 mm`
white oak baseline, representative `105 mm` short and `150 mm` long paddle tongues,
`22 mm` neck → `42 mm` head, 80 elements):

| Perturbation factor | Short tongue (cents) | Long tongue (cents) | Relative interval shift (cents) |
| --- | ---: | ---: | ---: |
| Board MOE `-20%` (USDA within-species CV ~22%) | -193.16 | -193.16 | 0.00 |
| Board MOE `+20%` | +157.82 | +157.82 | 0.00 |
| Board density `-10%` (USDA SG CV ~10%) | +91.20 | +91.20 | 0.00 |
| Board density `+10%` | -82.50 | -82.50 | 0.00 |
| Species swap: white oak → African padauk | +188.90 | +188.90 | 0.00 |
| Species swap: white oak → sapele | +195.05 | +195.05 | 0.00 |
| Plate thickness `-0.25 mm` (`11.75 mm`) | -36.45 | -36.45 | 0.00 |
| Plate thickness `+0.25 mm` (`12.25 mm`) | +35.70 | +35.70 | 0.00 |
| Plate thickness `-0.50 mm` (`11.50 mm`) | -73.68 | -73.68 | 0.00 |
| Plate thickness `+0.50 mm` (`12.50 mm`) | +70.67 | +70.67 | 0.00 |
| Effective clamp compliance `+2.0 mm` | -65.33 | -45.86 | -19.47 |
| Effective clamp compliance `+5.0 mm` | -161.08 | -113.53 | -47.54 |
| Off-axis grain runout `5°` (Hankinson) | -72.50 | -72.49 | 0.00 |
| Off-axis grain runout `10°` (Hankinson) | -257.70 | -257.70 | 0.00 |

### Key findings
1. **Uncalibrated single-board absolute pitch RSS is `±226.3 cents`** (more than two semitones),
   dominated by unmeasured board-specific longitudinal MOE (`±20%` → `158–193 c`), off-axis grain
   runout (`5°–10°` → `72–258 c`), and clamp compliance (`2–5 mm` → `46–161 c`). Therefore, an
   uncalibrated species-average model **cannot** support a tight absolute pass/fail threshold.
2. **Relative inter-tongue intervals ($f_i / f_{\text{ref}}$) cancel $\sqrt{E/\rho}$ and uniform
   plate thickness $t$ identically (`0.00 cents` drift)** across all uniform wood, species,
   grain-angle, and thickness perturbations — leaving only clamp-plane differentials (`-19.5`
   to `-47.5 cents` for `2–5 mm` compliance) and local kerf/taper geometry.

---

## 3. Derived candidate family tolerances

| Family | Metric | Candidate tolerance | Status | Basis & Independent Coverage |
| --- | --- | --- | --- | --- |
| `naf_open_pipe_flute` | Fundamental pitch | **±35 cents** | `calibration_derived_proposal_awaiting_physical_validation` | Derived strictly from 11-key calibration split (`2 × 14.36 c` + calibration RMS `±3 °C`/`±0.5 mm`/`±0.25 mm` RSS → `30.6 c` → `35 c`); independent held-out coverage is **`9/12` (`75.0%`)** |
| `naf_open_pipe_flute` | Open finger holes (H1–H6) | **±50 cents** | `predeclared_proposal_awaiting_independent_validation` | Predeclared a priori half-semitone budget (never fit to B4 holes); B4 six-hole coverage is **`5/6` (`83.3%`)** with H4 (`+57.37 c`) exceeding |
| `wood_tongue_drum` | Absolute pitch (uncalibrated board) | **Unavailable** | `physical_measurements_required` | Single-board RSS spans `±226.3 c` without board $E/\rho$ + clamp calibration |
| `wood_tongue_drum` | Relative inter-tongue intervals | **±75 cents** | Provisional (`physical_measurements_required`) | Uniform $E$, $\rho$, $t$ cancel; absorbs `2–5 mm` clamp differential (`20–48 c`) + margin |
| `wood_tongue_drum` | Absolute pitch (post-board calibration) | **±50 cents** | Provisional (`physical_measurements_required`) | Matches `#1128` default once per-board $E/\rho$ and clamp offset are calibrated |

## 4. What physical measurements are needed to graduate from provisional

1. **Flute Serial #003 (B4)**: record steady-breath fundamental + H1–H6 tuner Hz (3 trials per
   note), ambient room temperature (°C), finished long-chamber length (mm), and caliper bore ID (mm).
2. **Real wood tongue drum**: record FFT fundamental peak Hz for each struck tongue (3 strikes
   per tongue), measured plate thickness (mm) at root and tip, wood board mass/volume density,
   and an independent cantilever tap test on an offcut strip to separate board $E/\rho$ from
   frame clamp compliance.
