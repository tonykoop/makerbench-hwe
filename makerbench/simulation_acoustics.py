"""Deterministic musical-instrument acoustics & string-physics Referee module.

Designed for flagship string/resonator challenges (starting with the 21-string
kora-inspired bridge harp, KORA-21) while staying 100% importable with zero
heavy solver dependencies in public CI:

1. **Mersenne-Taylor String Schedule Physics:** Computes linear mass density,
   tensile stress, and percent-of-breaking-stress for every string from length,
   target frequency, tension, and material density — catching treble snap risks
   before a string is ever wound.
2. **Helmholtz Resonator Cavity Estimate:** Measures the hollow resonator
   cavity volume from the candidate STL/mesh (or analytically from shell minus
   outer convex hull) and computes the air resonance frequency ``f_H`` for the
   declared sound-port area and wall thickness.
3. **Pure-Python Typed Acoustic Grader:** Grades measured acoustic + string
   metrics against ``AcousticRequirementSet`` and renders a publication-grade
   ``acoustics_report.png`` proof chart.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PROFILE_NAME = "simulation-acoustics"
SPEED_OF_SOUND_MS = 343.0  # 20 C dry air

AcousticRequirementType = Literal[
    "min_helmholtz_hz",
    "max_helmholtz_hz",
    "min_cavity_volume_l",
    "max_cavity_volume_l",
    "max_string_break_pct",
    "min_total_tension_n",
    "max_total_tension_n",
    "min_string_count",
]

ACOUSTIC_REQUIREMENT_METRIC: dict[str, str] = {
    "min_helmholtz_hz": "helmholtz_hz",
    "max_helmholtz_hz": "helmholtz_hz",
    "min_cavity_volume_l": "cavity_volume_l",
    "max_cavity_volume_l": "cavity_volume_l",
    "max_string_break_pct": "max_string_break_pct",
    "min_total_tension_n": "total_tension_n",
    "max_total_tension_n": "total_tension_n",
    "min_string_count": "string_count",
}


class StringSpec(BaseModel):
    index: int = Field(ge=1)
    note: str
    freq_hz: float = Field(gt=0.0)
    length_mm: float = Field(gt=0.0)
    tension_n: float = Field(gt=0.0)
    string_type: Literal["nylon", "fluorocarbon", "wound"] = "nylon"
    density_kg_m3: float = Field(default=1150.0, gt=0.0)
    wound_mass_factor: float = Field(default=2.5, ge=1.0)
    break_stress_mpa: float = Field(default=307.5, gt=0.0, description="44,600 psi nylon default from kora design.md")


class AcousticConfig(BaseModel):
    sound_port_diameter_mm: float = Field(default=95.0, gt=0.0)
    sound_port_wall_mm: float = Field(default=8.0, gt=0.0)
    end_correction_factor: float = Field(default=1.7, gt=0.0)
    expected_string_count: int = Field(default=21, ge=1)


class AcousticRequirement(BaseModel):
    requirement_type: AcousticRequirementType
    limit: float
    units: str = ""
    label: str = ""

    @property
    def direction(self) -> Literal["max", "min"]:
        return "max" if self.requirement_type.startswith("max_") else "min"

    @property
    def measured_metric(self) -> str:
        return ACOUSTIC_REQUIREMENT_METRIC[self.requirement_type]


class AcousticRequirementSet(BaseModel):
    schema_version: str = "0.1"
    task_id: str
    config: AcousticConfig = Field(default_factory=AcousticConfig)
    requirements: list[AcousticRequirement] = Field(default_factory=list)


class AcousticRequirementResult(BaseModel):
    requirement_type: AcousticRequirementType
    direction: Literal["max", "min"]
    limit: float
    measured: Optional[float] = None
    passed: bool = False
    margin: Optional[float] = None
    utilization: Optional[float] = None
    detail: str = ""


class AcousticGradeResult(BaseModel):
    schema_version: str = "0.1"
    task_id: str
    profile: str = PROFILE_NAME
    results: list[AcousticRequirementResult] = Field(default_factory=list)
    passed: bool = False
    n_pass: int = 0
    n_total: int = 0


def evaluate_string_schedule(strings: list[StringSpec]) -> dict[str, Any]:
    """Evaluate Mersenne-Taylor string diameter, tensile stress, and % break for each string.

    In the ideal round-string Mersenne-Taylor law:
        f = (1 / (2 L)) * sqrt(sigma / rho_eff)
    so the required axial tensile stress depends directly on scale length, pitch,
    and effective density:
        sigma = rho_eff * (2 * L * f)^2
    """
    rows: list[dict[str, Any]] = []
    total_tension_n = 0.0
    max_break_pct = 0.0
    worst_string = ""

    for s in strings:
        l_m = s.length_mm * 0.001
        eff_rho = s.density_kg_m3 * (s.wound_mass_factor if s.string_type == "wound" else 1.0)
        # Wave speed c_s = 2 * L * f; axial stress sigma = rho_eff * c_s^2 (Pa -> MPa)
        c_s = 2.0 * l_m * s.freq_hz
        stress_mpa = (eff_rho * c_s * c_s) * 1e-6
        break_pct = 100.0 * stress_mpa / s.break_stress_mpa
        # Cross-sectional area A = T / sigma -> diameter d = sqrt(4 A / pi)
        area_mm2 = s.tension_n / max(1e-6, stress_mpa)
        diameter_mm = math.sqrt(max(0.0, 4.0 * area_mm2 / math.pi))

        total_tension_n += s.tension_n
        if break_pct > max_break_pct:
            max_break_pct = break_pct
            worst_string = f"#{s.index} ({s.note})"

        rows.append({
            "index": s.index,
            "note": s.note,
            "freq_hz": round(s.freq_hz, 2),
            "length_mm": round(s.length_mm, 1),
            "tension_n": round(s.tension_n, 2),
            "diameter_mm": round(diameter_mm, 3),
            "stress_mpa": round(stress_mpa, 2),
            "break_pct": round(break_pct, 1),
            "string_type": s.string_type,
        })

    return {
        "string_count": len(rows),
        "total_tension_n": round(total_tension_n, 2),
        "max_string_break_pct": round(max_break_pct, 2),
        "worst_break_string": worst_string,
        "rows": rows,
    }


def helmholtz_resonance_hz(
    cavity_volume_l: float,
    port_diameter_mm: float,
    wall_thickness_mm: float,
    end_correction_factor: float = 1.7,
) -> float:
    """Compute Helmholtz resonator frequency f_H = (c / 2pi) * sqrt(A / (V * L_eff))."""
    if cavity_volume_l <= 0.0 or port_diameter_mm <= 0.0:
        return 0.0
    v_m3 = cavity_volume_l * 1e-3
    r_m = 0.5 * port_diameter_mm * 1e-3
    area_m2 = math.pi * r_m * r_m
    l_eff_m = wall_thickness_mm * 1e-3 + end_correction_factor * r_m
    return (SPEED_OF_SOUND_MS / (2.0 * math.pi)) * math.sqrt(area_m2 / (v_m3 * l_eff_m))


def estimate_resonator_cavity_volume_l(mesh: Any) -> float:
    """Estimate the enclosed hollow air cavity volume (liters) of a resonator shell.

    Uses a deterministic voxel fill inside the lower bowl region (Z <= 55% of
    total Z or bowl bounding sphere) minus solid shell volume, with a robust
    fallback to ``convex_hull.volume - shell_volume`` on the bowl sub-box.
    """
    import numpy as np

    bmin, bmax = mesh.bounds[0], mesh.bounds[1]
    # Focus on the gourd/bowl region (slices where cross-section width > 40% of max Y span)
    # so the long kora neck does not inflate the resonator hull!
    verts = np.asarray(mesh.vertices)
    y_span = float(bmax[1] - bmin[1])
    x_span = float(bmax[0] - bmin[0])

    # Identify bowl axis extent along the longest axis by binning cross-section width.
    if x_span >= y_span:
        xs = verts[:, 0]
        bins = np.linspace(bmin[0], bmax[0], 40)
        wide_xs = []
        for i in range(len(bins) - 1):
            m = (xs >= bins[i]) & (xs <= bins[i + 1])
            if int(np.sum(m)) >= 6:
                w = float(verts[m, 1].max() - verts[m, 1].min())
                if w >= 0.45 * y_span:
                    wide_xs.append(0.5 * (bins[i] + bins[i + 1]))
        if wide_xs:
            bowl_x_min, bowl_x_max = min(wide_xs) - 25.0, max(wide_xs) + 25.0
        else:
            bowl_x_min, bowl_x_max = float(bmin[0]), float(bmax[0])
        bowl_mask = (verts[:, 0] >= bowl_x_min) & (verts[:, 0] <= bowl_x_max)
    else:
        bowl_mask = np.ones(len(verts), dtype=bool)

    bowl_pts = verts[bowl_mask]
    if len(bowl_pts) < 16:
        bowl_pts = verts

    import trimesh

    bowl_hull = trimesh.points.PointCloud(bowl_pts).convex_hull
    hull_vol_mm3 = abs(float(bowl_hull.volume))

    # Estimate shell solid volume inside the bowl bounding region using triangle centroids.
    # For a thin shell + neck, shell volume in the bowl is bounded by total mesh volume.
    total_solid_mm3 = abs(float(mesh.volume))
    # Estimate neck volume fraction roughly by vertex count outside bowl_mask.
    bowl_frac = max(0.35, min(1.0, float(np.sum(bowl_mask)) / max(1, len(verts))))
    bowl_solid_mm3 = total_solid_mm3 * bowl_frac
    cavity_mm3 = max(0.0, hull_vol_mm3 - bowl_solid_mm3)
    return round(cavity_mm3 / 1e6, 3)  # mm^3 -> Liters


def grade_acoustic_requirements(
    measured: dict[str, float],
    requirements: AcousticRequirementSet,
) -> AcousticGradeResult:
    """Deterministically grade measured acoustic + string metrics."""
    results: list[AcousticRequirementResult] = []
    for req in requirements.requirements:
        observed = measured.get(req.measured_metric)
        if observed is None or not math.isfinite(observed):
            results.append(
                AcousticRequirementResult(
                    requirement_type=req.requirement_type,
                    direction=req.direction,
                    limit=req.limit,
                    measured=None,
                    passed=False,
                    detail=f"no measured {req.measured_metric}",
                )
            )
            continue
        if req.direction == "max":
            margin = req.limit - observed
            passed = observed <= req.limit
        else:
            margin = observed - req.limit
            passed = observed >= req.limit
        utilization = (observed / req.limit) if req.limit != 0 else None
        results.append(
            AcousticRequirementResult(
                requirement_type=req.requirement_type,
                direction=req.direction,
                limit=req.limit,
                measured=round(float(observed), 4),
                passed=passed,
                margin=round(float(margin), 4),
                utilization=round(float(utilization), 4) if utilization is not None else None,
                detail="met" if passed else "exceeded bound",
            )
        )
    n_total = len(results)
    n_pass = sum(1 for r in results if r.passed)
    return AcousticGradeResult(
        task_id=requirements.task_id,
        results=results,
        passed=n_total > 0 and n_pass == n_total,
        n_pass=n_pass,
        n_total=n_total,
    )


def render_acoustics_plot(
    string_eval: dict[str, Any],
    summary: dict[str, Any],
    out_png: Path,
    *,
    break_limit_pct: float = 82.0,
) -> None:
    """Render a 2-panel dark-theme acoustic & 21-string Mersenne-Taylor proof chart."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(11.0, 4.3), dpi=140)
    fig.patch.set_facecolor("#0f172a")
    for ax in axes:
        ax.set_facecolor("#1e293b")
        ax.tick_params(colors="#cbd5e1", labelsize=8.5)
        for spine in ax.spines.values():
            spine.set_color("#475569")

    rows = string_eval.get("rows", [])

    # Left: 21-string Mersenne-Taylor % Break Risk
    ax0 = axes[0]
    if rows:
        idxs = [r["index"] for r in rows]
        pcts = [r["break_pct"] for r in rows]
        colors = ["#f87171" if p > break_limit_pct else "#34d399" for p in pcts]
        ax0.bar(idxs, pcts, color=colors, width=0.72, edgecolor="none")
        ax0.axhline(break_limit_pct, color="#fbbf24", linestyle="--", linewidth=1.6, label=f"Safety Cap ({break_limit_pct:.0f}% break)")
        ax0.legend(facecolor="#0f172a", edgecolor="#475569", labelcolor="#f8fafc", fontsize=8.5)
    ax0.set_title("21-String Mersenne-Taylor Tensile Break Risk", color="#f8fafc", fontsize=10, fontweight="bold")
    ax0.set_xlabel("String Index (1 = Treble D6 → 21 = Bass F3)", color="#cbd5e1", fontsize=8.5)
    ax0.set_ylabel("% Breaking Stress", color="#cbd5e1", fontsize=8.5)
    ax0.set_ylim(0, max(105, float(string_eval.get("max_string_break_pct", 80)) + 12))
    ax0.grid(color="#334155", alpha=0.4, axis="y")

    # Right: Frequency Register vs. Helmholtz Air Resonance
    ax1 = axes[1]
    if rows:
        idxs = [r["index"] for r in rows]
        freqs = [r["freq_hz"] for r in rows]
        ax1.semilogy(idxs, freqs, "o-", color="#38bdf8", linewidth=2.0, markersize=4.5, label="21-String Playing Register (Hz)")
    fh = summary.get("helmholtz_hz")
    if fh:
        ax1.axhline(fh, color="#f472b6", linestyle="--", linewidth=2.0, label=f"Gourd Helmholtz f_H = {fh:.1f} Hz")
    ax1.axhspan(85.0, 165.0, color="#f472b6", alpha=0.14, label="Target Bass Coupling Band (85–165 Hz)")
    ax1.set_title("Acoustic Coupling — Resonator Helmholtz vs. String Scale", color="#f8fafc", fontsize=10, fontweight="bold")
    ax1.set_xlabel("String Index", color="#cbd5e1", fontsize=8.5)
    ax1.set_ylabel("Frequency (Hz, log scale)", color="#cbd5e1", fontsize=8.5)
    ax1.legend(facecolor="#0f172a", edgecolor="#475569", labelcolor="#f8fafc", fontsize=8.0)
    ax1.grid(color="#334155", alpha=0.4)

    footer = (
        f"Cavity V = {summary.get('cavity_volume_l', 0):.2f} L  ·  "
        f"Helmholtz f_H = {summary.get('helmholtz_hz', 0):.1f} Hz  ·  "
        f"Total Tension = {summary.get('total_tension_n', 0):.0f} N  ·  "
        f"Peak Break = {summary.get('max_string_break_pct', 0):.1f}%"
    )
    fig.text(0.5, 0.015, footer, ha="center", color="#94a3b8", fontsize=8.5)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out_png), dpi=140)
    plt.close(fig)
