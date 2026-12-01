"""Acoustic tolerance and uncertainty study for #1129 (epic #1113).

Separates solver/design-table analysis from physical instrument validation:
1. Open-pipe Native American Flute (NAF) physical model (Levine-Schwinger foot
   end correction + single-parameter TSH chimney correction + Benade/Nederveen
   open tone-hole shunt impedance), calibrated and validated on a strict split
   of non-PII engineering geometry extracted from the owner-authorized workbook
   (Flutes.xlsx, SHA-256 ``441980c7...``), with ``B4`` held out for validation.
2. Wood tongue-drum parametric uncertainty study running the local Euler-Bernoulli
   Hermite FEM solver (``makerbench.acoustic_beam.fundamental_hz``) across wood
   MOE/density variability, species swaps, plate thickness tolerance, clamp-plane
   shifts, and off-axis grain runout (Hankinson formula), plus invariance of
   relative inter-tongue intervals.

Strict honesty & separation guarantees:
- Never included in the five base arena checks or published pass rates.
- Never fabricates physical Hz measurements: raw live tuner traces for Flute
  Serial #003 (B4) and physical strike-test Hz readings for the real wood tongue
  drum are absent from the authorized inputs, so physical validation remains
  explicitly ``physical_measurements_required``.
- Zero private spreadsheet files, owner names, customer records, prices, or host
  filesystem paths are stored or emitted.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Sequence

import numpy as np

from .acoustic_beam import WOODS, Wood, fundamental_hz
from .canary import CANARY

SCHEMA = "makerbench-acoustic-tolerance-study-v1"
MODEL_VERSION = "naf-open-pipe-v1+beam-fem-v1"
IN_TO_MM = 25.4
DEFAULT_TEMP_C = 22.2222  # 72 deg F reference playing temperature
AUTHORIZED_WORKBOOK_SHA256 = (
    "441980c77511b8cfe703973d41c0abb42d6c285b54aa7e01dbebdfef5e5bdcc8"
)
OWNER_PUBLICATION_APPROVAL = (
    "2026-11-29: repository owner approved publishing these non-PII engineering rows "
    "extracted from Flutes.xlsx (zero owner, customer, price, date, or private note PII)."
)
PREDECLARED_OPEN_HOLE_TOLERANCE_CENTS = 50.0  # a priori half-semitone budget before inspecting B4 holes


@dataclass(frozen=True)
class NafKeySpec:
    """Non-PII engineering dimensions from Flutes.xlsx ``Low to High Range`` (mm)."""

    key: str
    target_hz: float
    chamber_length_mm: float
    bore_id_mm: float
    wall_mm: float
    tsh_width_mm: float
    tsh_length_mm: float


@dataclass(frozen=True)
class ToneHoleSpec:
    hole_num: int
    note: str
    target_hz: float
    diameter_mm: float
    distance_from_foot_mm: float


# Non-PII engineering dimensions extracted from authorized Flutes.xlsx sheet
# "Low to High Range" (columns C..Y, converted from inches to mm).
# Strictly omits owner, customer, price, dates, notes, and private paths.
NAF_WORKBOOK_KEYS: tuple[NafKeySpec, ...] = (
    NafKeySpec("G3", 195.9977, 29.704 * IN_TO_MM, 1.3750 * IN_TO_MM, 0.3125 * IN_TO_MM, 0.6875 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("Ab3", 207.6523, 27.759 * IN_TO_MM, 1.3750 * IN_TO_MM, 0.3125 * IN_TO_MM, 0.6875 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("A3", 220.0000, 25.881 * IN_TO_MM, 1.2500 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.6250 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("Bb3", 233.0819, 24.147 * IN_TO_MM, 1.2500 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.6250 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("B3", 246.9417, 23.910 * IN_TO_MM, 1.1250 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.5625 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("C4", 261.6256, 22.364 * IN_TO_MM, 1.1250 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.5625 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("Db4", 277.1826, 21.372 * IN_TO_MM, 1.0000 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.5000 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("D4", 293.6648, 19.996 * IN_TO_MM, 1.0000 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.5000 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("Eb4", 311.1270, 18.696 * IN_TO_MM, 1.0000 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.5000 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("E4", 329.6276, 18.188 * IN_TO_MM, 0.8750 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.4375 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("F4", 349.2282, 17.030 * IN_TO_MM, 0.8750 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.4375 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("Gb4", 369.9944, 15.937 * IN_TO_MM, 0.8750 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.4375 * IN_TO_MM, 0.2500 * IN_TO_MM),
    NafKeySpec("G4", 391.9954, 15.179 * IN_TO_MM, 0.7500 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3750 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("Ab4", 415.3047, 14.206 * IN_TO_MM, 0.7500 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3750 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("A4", 440.0000, 13.287 * IN_TO_MM, 0.7500 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3750 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("Bb4", 466.1638, 12.824 * IN_TO_MM, 0.7500 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3750 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("B4", 493.8833, 12.006 * IN_TO_MM, 0.6250 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3125 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("C5", 523.2511, 11.233 * IN_TO_MM, 0.6250 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3125 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("Db5", 554.3653, 10.504 * IN_TO_MM, 0.6250 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3125 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("D5", 587.3295, 10.262 * IN_TO_MM, 0.6250 * IN_TO_MM, 0.1875 * IN_TO_MM, 0.3125 * IN_TO_MM, 0.2250 * IN_TO_MM),
    NafKeySpec("Eb5", 622.2540, 9.612 * IN_TO_MM, 0.5000 * IN_TO_MM, 0.1250 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.1875 * IN_TO_MM),
    NafKeySpec("E5", 659.2551, 8.999 * IN_TO_MM, 0.5000 * IN_TO_MM, 0.1250 * IN_TO_MM, 0.2500 * IN_TO_MM, 0.1875 * IN_TO_MM),
    NafKeySpec("F5", 698.4565, 8.598 * IN_TO_MM, 0.4375 * IN_TO_MM, 0.1250 * IN_TO_MM, 0.2188 * IN_TO_MM, 0.1875 * IN_TO_MM),
)

# B4 six-hole minor-pentatonic geometry from authorized Flutes.xlsx "Low to High Range" col S.
NAF_B4_HOLES: tuple[ToneHoleSpec, ...] = (
    ToneHoleSpec(1, "D5", 587.3295, 0.33 * IN_TO_MM, 3.088 * IN_TO_MM),
    ToneHoleSpec(2, "E5", 659.2551, 0.35 * IN_TO_MM, 4.142 * IN_TO_MM),
    ToneHoleSpec(3, "Gb5", 739.9888, 0.38 * IN_TO_MM, 5.151 * IN_TO_MM),
    ToneHoleSpec(4, "G5", 783.9909, 0.30 * IN_TO_MM, 5.989 * IN_TO_MM),
    ToneHoleSpec(5, "A5", 880.0000, 0.32 * IN_TO_MM, 6.816 * IN_TO_MM),
    ToneHoleSpec(6, "B5", 987.7666, 0.30 * IN_TO_MM, 7.565 * IN_TO_MM),
)


def speed_of_sound_mm_s(temp_c: float = DEFAULT_TEMP_C) -> float:
    """Dry-air speed of sound in mm/s at temperature ``temp_c`` (deg C)."""
    if not math.isfinite(temp_c) or temp_c <= -273.15:
        raise ValueError("temp_c must be finite and above absolute zero")
    return 331300.0 * math.sqrt(1.0 + temp_c / 273.15)


def signed_cents(predicted_hz: float, reference_hz: float) -> float:
    if predicted_hz <= 0 or reference_hz <= 0 or not (math.isfinite(predicted_hz) and math.isfinite(reference_hz)):
        raise ValueError("frequencies must be finite and positive")
    return 1200.0 * math.log2(predicted_hz / reference_hz)


def levine_schwinger_k1_mm(bore_id_mm: float) -> float:
    """Unflanged open-pipe radiation end correction K1 = 0.6133 * r_bore (Levine & Schwinger 1948)."""
    if bore_id_mm <= 0 or not math.isfinite(bore_id_mm):
        raise ValueError("bore_id_mm must be finite and positive")
    return 0.6133 * (bore_id_mm / 2.0)


def tsh_chimney_basis_mm(
    bore_id_mm: float,
    wall_mm: float,
    tsh_width_mm: float,
    tsh_length_mm: float,
) -> float:
    """Dimensionally consistent acoustic chimney basis for a rectangular true sound hole (TSH).

    Uses equivalent circular diameter ``d_eq = 2*sqrt(w*l/pi)`` and classical open-hole
    chimney length ``(D / d_eq)^2 * (t + 0.85 * d_eq)`` (Benade / Nederveen).
    """
    for val, name in (
        (bore_id_mm, "bore_id_mm"),
        (wall_mm, "wall_mm"),
        (tsh_width_mm, "tsh_width_mm"),
        (tsh_length_mm, "tsh_length_mm"),
    ):
        if val <= 0 or not math.isfinite(val):
            raise ValueError(f"{name} must be finite and positive")
    d_eq = 2.0 * math.sqrt(tsh_width_mm * tsh_length_mm / math.pi)
    return (bore_id_mm / d_eq) ** 2 * (wall_mm + 0.85 * d_eq)


def calibrate_tsh_beta(
    calibration_rows: Sequence[NafKeySpec],
    *,
    temp_c: float = DEFAULT_TEMP_C,
) -> float:
    """Fit single dimensionless TSH chimney scale ``beta`` by least squares on calibration rows only."""
    if not calibration_rows:
        raise ValueError("calibration_rows must not be empty")
    c = speed_of_sound_mm_s(temp_c)
    num = 0.0
    den = 0.0
    for row in calibration_rows:
        basis = tsh_chimney_basis_mm(row.bore_id_mm, row.wall_mm, row.tsh_width_mm, row.tsh_length_mm)
        k1 = levine_schwinger_k1_mm(row.bore_id_mm)
        l_eff_target = c / (2.0 * row.target_hz)
        k2_implied = l_eff_target - row.chamber_length_mm - k1
        num += basis * k2_implied
        den += basis * basis
    if den <= 0 or num <= 0:
        raise ValueError("Cannot calibrate positive TSH beta from supplied rows")
    return num / den


def predict_naf_fundamental_hz(
    spec: NafKeySpec,
    *,
    beta: float,
    temp_c: float = DEFAULT_TEMP_C,
) -> float:
    """Predict open-pipe fundamental frequency (Hz) from chamber geometry + calibrated TSH ``beta``."""
    if beta <= 0 or not math.isfinite(beta):
        raise ValueError("beta must be finite and positive")
    c = speed_of_sound_mm_s(temp_c)
    k1 = levine_schwinger_k1_mm(spec.bore_id_mm)
    k2 = beta * tsh_chimney_basis_mm(spec.bore_id_mm, spec.wall_mm, spec.tsh_width_mm, spec.tsh_length_mm)
    l_eff = spec.chamber_length_mm + k1 + k2
    return c / (2.0 * l_eff)


def predict_naf_scale_hz(
    spec: NafKeySpec,
    holes: Sequence[ToneHoleSpec],
    *,
    beta: float,
    temp_c: float = DEFAULT_TEMP_C,
) -> list[dict[str, Any]]:
    """Predict sequential open-hole frequencies using cascaded Benade/Nederveen shunt impedance."""
    c = speed_of_sound_mm_s(temp_c)
    k1 = levine_schwinger_k1_mm(spec.bore_id_mm)
    k2 = beta * tsh_chimney_basis_mm(spec.bore_id_mm, spec.wall_mm, spec.tsh_width_mm, spec.tsh_length_mm)
    ordered = sorted(holes, key=lambda h: h.distance_from_foot_mm)
    out: list[dict[str, Any]] = []
    prev_shunt: float | None = None
    prev_dist: float | None = None
    for hole in ordered:
        x_from_tsh = spec.chamber_length_mm - hole.distance_from_foot_mm
        if x_from_tsh <= 0:
            raise ValueError(f"Hole {hole.hole_num} lies past the sound hole")
        t_eff = spec.wall_mm + 0.75 * hole.diameter_mm
        l_hole = (spec.bore_id_mm / hole.diameter_mm) ** 2 * t_eff
        if prev_shunt is None or prev_dist is None:
            l_tail = hole.distance_from_foot_mm + k1
        else:
            spacing = hole.distance_from_foot_mm - prev_dist
            l_tail = spacing + prev_shunt
        l_shunt = 1.0 / (1.0 / l_hole + 1.0 / l_tail)
        prev_shunt = l_shunt
        prev_dist = hole.distance_from_foot_mm
        l_eff = k2 + x_from_tsh + l_shunt
        pred_hz = c / (2.0 * l_eff)
        err_cents = signed_cents(pred_hz, hole.target_hz)
        out.append(
            {
                "hole_num": hole.hole_num,
                "note": hole.note,
                "target_hz": round(hole.target_hz, 3),
                "predicted_hz": round(pred_hz, 3),
                "error_cents": round(err_cents, 2),
                "diameter_mm": round(hole.diameter_mm, 3),
                "distance_from_foot_mm": round(hole.distance_from_foot_mm, 3),
            }
        )
    return out


def _rms(values: Sequence[float]) -> float:
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else 0.0


def derive_fundamental_tolerance_from_calibration(
    cal_rms_cents: float,
    cal_uncertainty_budget_cents: dict[str, float],
    *,
    cal_sigma_multiplier: float = 2.0,
    round_step_cents: float = 5.0,
) -> float:
    """Derive provisional fundamental tolerance strictly from calibration RMS and physical budget.

    Never reads held-out validation rows or validation residuals, preserving the held-out
    split as an independent coverage evaluation of the derived band.
    """
    if cal_rms_cents < 0 or not math.isfinite(cal_rms_cents):
        raise ValueError("cal_rms_cents must be finite and non-negative")
    if cal_sigma_multiplier <= 0 or not math.isfinite(cal_sigma_multiplier):
        raise ValueError("cal_sigma_multiplier must be finite and positive")
    if round_step_cents <= 0 or not math.isfinite(round_step_cents):
        raise ValueError("round_step_cents must be finite and positive")
    terms = [cal_sigma_multiplier * cal_rms_cents]
    for key in (
        "ambient_temp_plus_3c",
        "chamber_cut_plus_0_5mm",
        "bore_id_plus_0_25mm",
    ):
        val = float(cal_uncertainty_budget_cents[key])
        if not math.isfinite(val):
            raise ValueError(f"uncertainty budget term {key} must be finite")
        terms.append(abs(val))
    raw_cents = math.hypot(*terms)
    return float(math.ceil(raw_cents / round_step_cents) * round_step_cents)


def _calibration_uncertainty_budget(
    cal_keys: Sequence[NafKeySpec],
    *,
    beta: float,
    temp_c: float,
) -> dict[str, float]:
    """Compute RMS analytical physical perturbations across calibration keys only."""
    temp_shifts: list[float] = []
    cut_shifts: list[float] = []
    bore_shifts: list[float] = []
    for row in cal_keys:
        nom = predict_naf_fundamental_hz(row, beta=beta, temp_c=temp_c)
        temp_shifts.append(
            abs(signed_cents(predict_naf_fundamental_hz(row, beta=beta, temp_c=temp_c + 3.0), nom))
        )
        cut_shifts.append(
            abs(
                signed_cents(
                    predict_naf_fundamental_hz(
                        NafKeySpec(
                            row.key,
                            row.target_hz,
                            row.chamber_length_mm + 0.5,
                            row.bore_id_mm,
                            row.wall_mm,
                            row.tsh_width_mm,
                            row.tsh_length_mm,
                        ),
                        beta=beta,
                        temp_c=temp_c,
                    ),
                    nom,
                )
            )
        )
        bore_shifts.append(
            abs(
                signed_cents(
                    predict_naf_fundamental_hz(
                        NafKeySpec(
                            row.key,
                            row.target_hz,
                            row.chamber_length_mm,
                            row.bore_id_mm + 0.25,
                            row.wall_mm,
                            row.tsh_width_mm,
                            row.tsh_length_mm,
                        ),
                        beta=beta,
                        temp_c=temp_c,
                    ),
                    nom,
                )
            )
        )
    return {
        "ambient_temp_plus_3c": round(_rms(temp_shifts), 2),
        "chamber_cut_plus_0_5mm": round(_rms(cut_shifts), 2),
        "bore_id_plus_0_25mm": round(_rms(bore_shifts), 2),
    }


def run_naf_workbook_split_study(
    keys: Sequence[NafKeySpec] = NAF_WORKBOOK_KEYS,
    *,
    temp_c: float = DEFAULT_TEMP_C,
) -> dict[str, Any]:
    """Run strict calibration / held-out validation split on non-PII NAF workbook geometry.

    ``B4`` is always held out in validation and never enters the ``beta`` fit or tolerance
    derivation. Candidate tolerances are fixed strictly before evaluating held-out coverage.
    """
    cal = [row for idx, row in enumerate(keys) if idx % 2 == 0 and row.key != "B4"]
    val = [row for idx, row in enumerate(keys) if idx % 2 == 1 or row.key == "B4"]
    beta = calibrate_tsh_beta(cal, temp_c=temp_c)

    def _eval(subset: Sequence[NafKeySpec]) -> list[dict[str, Any]]:
        rows = []
        for row in subset:
            pred = predict_naf_fundamental_hz(row, beta=beta, temp_c=temp_c)
            cents = signed_cents(pred, row.target_hz)
            rows.append(
                {
                    "key": row.key,
                    "target_hz": round(row.target_hz, 3),
                    "predicted_hz": round(pred, 3),
                    "error_cents": round(cents, 2),
                    "chamber_length_mm": round(row.chamber_length_mm, 3),
                    "bore_id_mm": round(row.bore_id_mm, 3),
                }
            )
        return rows

    cal_rows = _eval(cal)
    cal_errs = [r["error_cents"] for r in cal_rows]
    cal_rms = _rms(cal_errs)

    # Derive fundamental tolerance strictly from calibration split + calibration physical budget.
    cal_uncertainty = _calibration_uncertainty_budget(cal, beta=beta, temp_c=temp_c)
    fundamental_tol_cents = derive_fundamental_tolerance_from_calibration(
        cal_rms,
        cal_uncertainty,
    )
    open_hole_tol_cents = PREDECLARED_OPEN_HOLE_TOLERANCE_CENTS

    # Evaluate held-out validation split independently against the locked calibration-derived band.
    val_rows = _eval(val)
    val_errs = [r["error_cents"] for r in val_rows]
    val_within = [r for r in val_rows if abs(r["error_cents"]) <= fundamental_tol_cents]
    val_exceeding = [
        {"key": r["key"], "error_cents": r["error_cents"]}
        for r in val_rows
        if abs(r["error_cents"]) > fundamental_tol_cents
    ]

    b4_spec = next(row for row in keys if row.key == "B4")
    b4_holes = predict_naf_scale_hz(b4_spec, NAF_B4_HOLES, beta=beta, temp_c=temp_c)
    b4_holes_within = [h for h in b4_holes if abs(h["error_cents"]) <= open_hole_tol_cents]
    b4_holes_exceeding = [
        {"hole_num": h["hole_num"], "note": h["note"], "error_cents": h["error_cents"]}
        for h in b4_holes
        if abs(h["error_cents"]) > open_hole_tol_cents
    ]

    # Analytical physical uncertainty perturbations around B4 (diagnostic reference only;
    # never used to set fundamental_tol_cents).
    b4_nom = predict_naf_fundamental_hz(b4_spec, beta=beta, temp_c=temp_c)
    temp_plus3 = signed_cents(predict_naf_fundamental_hz(b4_spec, beta=beta, temp_c=temp_c + 3.0), b4_nom)
    cut_plus05 = signed_cents(
        predict_naf_fundamental_hz(
            NafKeySpec(
                b4_spec.key,
                b4_spec.target_hz,
                b4_spec.chamber_length_mm + 0.5,
                b4_spec.bore_id_mm,
                b4_spec.wall_mm,
                b4_spec.tsh_width_mm,
                b4_spec.tsh_length_mm,
            ),
            beta=beta,
            temp_c=temp_c,
        ),
        b4_nom,
    )
    bore_plus025 = signed_cents(
        predict_naf_fundamental_hz(
            NafKeySpec(
                b4_spec.key,
                b4_spec.target_hz,
                b4_spec.chamber_length_mm,
                b4_spec.bore_id_mm + 0.25,
                b4_spec.wall_mm,
                b4_spec.tsh_width_mm,
                b4_spec.tsh_length_mm,
            ),
            beta=beta,
            temp_c=temp_c,
        ),
        b4_nom,
    )

    return {
        "family": "naf_open_pipe_flute",
        "workbook_sha256": AUTHORIZED_WORKBOOK_SHA256,
        "owner_publication_approval": OWNER_PUBLICATION_APPROVAL,
        "physical_validation_status": "physical_measurements_required",
        "physical_validation_note": (
            "Authorized Flutes.xlsx Built row for Serial #003 (White Oak, Key B4) records blank "
            "construction dimensions (15.625 in blank long chamber before tuning, 1.5x0.75x21.5 in "
            "blank, plus an Excel date-coerced Inner Diameter cell '43528' representing '3/4' inch), "
            "not live tuner Hz readings for fundamental or finger holes. Calibration/validation below "
            "evaluates the physics model against workbook design-table targets only."
        ),
        "reference_temp_c": round(temp_c, 3),
        "fitted_tsh_beta": round(beta, 5),
        "calibration": {
            "n_keys": len(cal_rows),
            "keys": [r["key"] for r in cal_rows],
            "rms_cents": round(cal_rms, 2),
            "max_abs_cents": round(max(abs(e) for e in cal_errs), 2),
            "uncertainty_budget_cents": cal_uncertainty,
            "rows": cal_rows,
        },
        "validation": {
            "n_keys": len(val_rows),
            "keys": [r["key"] for r in val_rows],
            "b4_held_out": True,
            "rms_cents": round(_rms(val_errs), 2),
            "max_abs_cents": round(max(abs(e) for e in val_errs), 2),
            "tolerance_coverage": {
                "evaluated_tolerance_cents": fundamental_tol_cents,
                "within_tolerance_count": len(val_within),
                "n_keys": len(val_rows),
                "coverage_fraction": round(len(val_within) / len(val_rows), 4),
                "exceeding_keys": val_exceeding,
            },
            "rows": val_rows,
        },
        "b4_six_hole_design_table_comparison": {
            "status": "workbook_design_table_comparison_only",
            "holes": b4_holes,
            "rms_cents": round(_rms([h["error_cents"] for h in b4_holes]), 2),
            "max_abs_cents": round(max(abs(h["error_cents"]) for h in b4_holes), 2),
            "predeclared_tolerance_coverage": {
                "evaluated_tolerance_cents": open_hole_tol_cents,
                "within_tolerance_count": len(b4_holes_within),
                "n_holes": len(b4_holes),
                "coverage_fraction": round(len(b4_holes_within) / len(b4_holes), 4),
                "exceeding_holes": b4_holes_exceeding,
            },
        },
        "uncertainty_budget_cents": {
            "ambient_temp_plus_3c": round(temp_plus3, 2),
            "chamber_cut_plus_0_5mm": round(cut_plus05, 2),
            "bore_id_plus_0_25mm": round(bore_plus025, 2),
        },
        "candidate_tolerance_cents": {
            "fundamental_provisional": fundamental_tol_cents,
            "fundamental_derivation": (
                "ceil_5(hypot(2 * cal_rms_cents, cal_rms_temp_3c, cal_rms_cut_0_5mm, "
                "cal_rms_bore_0_25mm)) computed strictly on the 11-key calibration split"
            ),
            "fundamental_status": "calibration_derived_proposal_awaiting_physical_validation",
            "open_tone_holes_provisional": open_hole_tol_cents,
            "open_tone_holes_derivation": (
                "predeclared a priori half-semitone budget (50.0 cents) locked before "
                "evaluating B4 six-hole workbook errors"
            ),
            "open_tone_holes_status": "predeclared_proposal_awaiting_independent_validation",
            "status": "provisional_pending_live_blow_test_trace",
        },
    }


def hankinson_modulus_pa(
    e_parallel_pa: float,
    angle_deg: float,
    *,
    e_perp_ratio: float = 0.08,
    exponent: float = 2.0,
) -> float:
    """Off-axis wood elastic modulus via Hankinson's formula (USDA Wood Handbook)."""
    if e_parallel_pa <= 0 or not math.isfinite(e_parallel_pa):
        raise ValueError("e_parallel_pa must be finite and positive")
    if not (0.0 <= angle_deg <= 90.0) or not math.isfinite(angle_deg):
        raise ValueError("angle_deg must be in [0, 90]")
    theta = math.radians(angle_deg)
    e_perp = e_parallel_pa * e_perp_ratio
    c_n = abs(math.cos(theta)) ** exponent
    s_n = abs(math.sin(theta)) ** exponent
    return (e_parallel_pa * e_perp) / (e_parallel_pa * s_n + e_perp * c_n)


def _synthetic_paddle_profile(length_mm: float, neck_mm: float, head_mm: float, elements: int = 80):
    edges = np.linspace(0.0, length_mm, elements + 1)
    mids = (edges[:-1] + edges[1:]) / 2.0
    # Smooth neck-to-head paddle widening representative of wood tongue-drum tongues.
    frac = np.clip((mids / length_mm - 0.35) / 0.35, 0.0, 1.0)
    widths = neck_mm + (head_mm - neck_mm) * (0.5 - 0.5 * np.cos(math.pi * frac))
    return edges, widths


def run_tongue_drum_uncertainty_study(
    *,
    species: str = "white_oak",
    thickness_mm: float = 12.0,
    short_length_mm: float = 105.0,
    long_length_mm: float = 150.0,
    neck_width_mm: float = 22.0,
    head_width_mm: float = 42.0,
    elements: int = 80,
) -> dict[str, Any]:
    """Quantify wood property, grain, thickness, and clamp-plane uncertainty on ``acoustic_beam``."""
    base_wood = WOODS[species]
    e_short, w_short = _synthetic_paddle_profile(short_length_mm, neck_width_mm, head_width_mm, elements)
    e_long, w_long = _synthetic_paddle_profile(long_length_mm, neck_width_mm, head_width_mm, elements)

    f_short_0 = fundamental_hz(e_short, w_short, thickness_mm, base_wood)
    f_long_0 = fundamental_hz(e_long, w_long, thickness_mm, base_wood)
    base_interval_cents = signed_cents(f_short_0, f_long_0)

    def _case(label: str, wood: Wood, t_mm: float, l_short: float, l_long: float) -> dict[str, Any]:
        es, ws = _synthetic_paddle_profile(l_short, neck_width_mm, head_width_mm, elements)
        el, wl = _synthetic_paddle_profile(l_long, neck_width_mm, head_width_mm, elements)
        fs = fundamental_hz(es, ws, t_mm, wood)
        fl = fundamental_hz(el, wl, t_mm, wood)
        interval_shift = signed_cents(fs, fl) - base_interval_cents
        return {
            "factor": label,
            "short_tongue_shift_cents": round(signed_cents(fs, f_short_0), 2),
            "long_tongue_shift_cents": round(signed_cents(fl, f_long_0), 2),
            "relative_interval_shift_cents": round(interval_shift, 4),
        }

    factors = [
        _case("moe_minus_20pct", Wood(base_wood.species, base_wood.young_pa * 0.80, base_wood.density_kg_m3, base_wood.source, "MOE -20%"), thickness_mm, short_length_mm, long_length_mm),
        _case("moe_plus_20pct", Wood(base_wood.species, base_wood.young_pa * 1.20, base_wood.density_kg_m3, base_wood.source, "MOE +20%"), thickness_mm, short_length_mm, long_length_mm),
        _case("density_minus_10pct", Wood(base_wood.species, base_wood.young_pa, base_wood.density_kg_m3 * 0.90, base_wood.source, "rho -10%"), thickness_mm, short_length_mm, long_length_mm),
        _case("density_plus_10pct", Wood(base_wood.species, base_wood.young_pa, base_wood.density_kg_m3 * 1.10, base_wood.source, "rho +10%"), thickness_mm, short_length_mm, long_length_mm),
        _case("species_swap_padauk", WOODS["padauk"], thickness_mm, short_length_mm, long_length_mm),
        _case("species_swap_sapele", WOODS["sapele"], thickness_mm, short_length_mm, long_length_mm),
        _case("thickness_minus_0_25mm", base_wood, thickness_mm - 0.25, short_length_mm, long_length_mm),
        _case("thickness_plus_0_25mm", base_wood, thickness_mm + 0.25, short_length_mm, long_length_mm),
        _case("thickness_minus_0_50mm", base_wood, thickness_mm - 0.50, short_length_mm, long_length_mm),
        _case("thickness_plus_0_50mm", base_wood, thickness_mm + 0.50, short_length_mm, long_length_mm),
        _case("clamp_shift_plus_2mm", base_wood, thickness_mm, short_length_mm + 2.0, long_length_mm + 2.0),
        _case("clamp_shift_plus_5mm", base_wood, thickness_mm, short_length_mm + 5.0, long_length_mm + 5.0),
        _case(
            "grain_runout_5deg",
            Wood(base_wood.species, hankinson_modulus_pa(base_wood.young_pa, 5.0), base_wood.density_kg_m3, base_wood.source, "Hankinson 5 deg"),
            thickness_mm,
            short_length_mm,
            long_length_mm,
        ),
        _case(
            "grain_runout_10deg",
            Wood(base_wood.species, hankinson_modulus_pa(base_wood.young_pa, 10.0), base_wood.density_kg_m3, base_wood.source, "Hankinson 10 deg"),
            thickness_mm,
            short_length_mm,
            long_length_mm,
        ),
    ]

    # Root-sum-square (RSS) uncalibrated single-board absolute uncertainty:
    # MOE (±20% ~ 175c), density (±10% ~ 86c), thickness (±0.25mm ~ 36c), clamp (±2mm ~ 55c)
    by_name = {f["factor"]: f for f in factors}
    moe_c = max(abs(by_name["moe_minus_20pct"]["short_tongue_shift_cents"]), abs(by_name["moe_plus_20pct"]["short_tongue_shift_cents"]))
    rho_c = max(abs(by_name["density_minus_10pct"]["short_tongue_shift_cents"]), abs(by_name["density_plus_10pct"]["short_tongue_shift_cents"]))
    t_c = abs(by_name["thickness_minus_0_25mm"]["short_tongue_shift_cents"])
    clamp_c = abs(by_name["clamp_shift_plus_2mm"]["short_tongue_shift_cents"])
    rss_uncalibrated = math.sqrt(moe_c**2 + rho_c**2 + t_c**2 + clamp_c**2)

    return {
        "family": "wood_tongue_drum",
        "physical_validation_status": "physical_measurements_required",
        "physical_validation_note": (
            "No physical strike-test Hz readings for the real wood tongue drum are present in "
            "the repository or owner-supplied inputs. Sensitivity bounds below come from the "
            "verified Euler-Bernoulli Hermite FEM solver only, not physical instrument calibration."
        ),
        "baseline": {
            "species": species,
            "material": asdict(base_wood),
            "thickness_mm": thickness_mm,
            "short_length_mm": short_length_mm,
            "long_length_mm": long_length_mm,
            "short_hz": round(f_short_0, 2),
            "long_hz": round(f_long_0, 2),
            "baseline_interval_cents": round(base_interval_cents, 2),
        },
        "sensitivities": factors,
        "rss_uncalibrated_absolute_cents": round(rss_uncalibrated, 1),
        "candidate_tolerance_cents": {
            "absolute_uncalibrated": None,
            "absolute_uncalibrated_note": (
                f"Unavailable for tight pass/fail without board calibration: single-board wood/clamp/thickness "
                f"RSS spans ~±{rss_uncalibrated:.0f} cents."
            ),
            "relative_inter_tongue_interval_provisional": 75.0,
            "absolute_post_board_calibration_provisional": 50.0,
            "status": "physical_measurements_required",
        },
    }


def build_tolerance_study_report() -> dict[str, Any]:
    """Assemble the complete #1129 tolerance & uncertainty study report."""
    return {
        "schema": SCHEMA,
        "canary": CANARY,
        "model_version": MODEL_VERSION,
        "included_in_base_checks": False,
        "included_in_published_rates": False,
        "naf_open_pipe_flute": run_naf_workbook_split_study(),
        "wood_tongue_drum": run_tongue_drum_uncertainty_study(),
    }
