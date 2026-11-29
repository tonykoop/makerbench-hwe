"""Optional-local CFD wind-tunnel contract and OpenFOAM solver runner.

Mirrors ``makerbench.simulation_fea``:
1. **Importable with zero heavy dependencies.** The typed requirement models,
   pure deterministic grader (:func:`grade_cfd_requirements`), and OpenFOAM
   output parsers stay pure Python so public CI tests them without OpenFOAM.
2. **Profile-scoped.** Never touches core L1-L4 MakerBench scoring.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator

PROFILE_NAME = "simulation-cfd"

CfdRequirementType = Literal[
    "max_drag_force_n",
    "max_lift_force_n",
    "max_drag_coeff",
    "min_intake_velocity_ms",
    "max_intake_velocity_ms",
]

CFD_REQUIREMENT_METRIC: dict[str, str] = {
    "max_drag_force_n": "drag_force_n",
    "max_lift_force_n": "lift_force_n",
    "max_drag_coeff": "drag_coeff",
    "min_intake_velocity_ms": "intake_velocity_ms",
    "max_intake_velocity_ms": "intake_velocity_ms",
}


@dataclass(frozen=True)
class CfdSolverAvailability:
    available: bool
    status: str
    block_mesh: bool = False
    snappy_hex_mesh: bool = False
    simple_foam: bool = False
    reason: str = ""


def cfd_solver_availability() -> CfdSolverAvailability:
    """Return whether OpenFOAM meshing and RANS binaries are on PATH."""
    bm = shutil.which("blockMesh") is not None
    shm = shutil.which("snappyHexMesh") is not None
    sf = shutil.which("simpleFoam") is not None
    if bm and shm and sf:
        return CfdSolverAvailability(
            available=True,
            status="available",
            block_mesh=True,
            snappy_hex_mesh=True,
            simple_foam=True,
        )
    missing = [
        name
        for name, ok in (
            ("blockMesh", bm),
            ("snappyHexMesh", shm),
            ("simpleFoam", sf),
        )
        if not ok
    ]
    return CfdSolverAvailability(
        available=False,
        status="unavailable",
        block_mesh=bm,
        snappy_hex_mesh=shm,
        simple_foam=sf,
        reason=f"OpenFOAM tools missing ({', '.join(missing)}); CFD grading is optional_local",
    )


class CfdLoadCase(BaseModel):
    """One virtual wind-tunnel condition."""

    name: str
    description: str = ""
    freestream_velocity_ms: float = Field(gt=0.0, description="Inlet wind speed in m/s (31.3 m/s = 70 mph).")
    air_density_kg_m3: float = Field(default=1.225, gt=0.0)
    kinematic_viscosity_m2_s: float = Field(default=1.5e-5, gt=0.0)
    probe_point_mm: Optional[tuple[float, float, float]] = Field(
        default=None,
        description="Optional (x, y, z) sensor intake probe point in model mm coordinates.",
    )
    iterations: int = Field(default=120, ge=10, le=2000)


class CfdRequirement(BaseModel):
    requirement_type: CfdRequirementType
    load_case: str
    limit: float
    units: str = ""
    label: str = ""

    @property
    def direction(self) -> Literal["max", "min"]:
        return "max" if self.requirement_type.startswith("max_") else "min"

    @property
    def measured_metric(self) -> str:
        return CFD_REQUIREMENT_METRIC[self.requirement_type]


class CfdRequirementSet(BaseModel):
    schema_version: str = "0.1"
    task_id: str
    load_cases: list[CfdLoadCase] = Field(default_factory=list)
    requirements: list[CfdRequirement] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_refs(self) -> "CfdRequirementSet":
        by_name = {lc.name: lc for lc in self.load_cases}
        if len(by_name) != len(self.load_cases):
            raise ValueError("duplicate CFD load_case name")
        for req in self.requirements:
            if req.load_case not in by_name:
                raise ValueError(
                    f"CFD requirement {req.requirement_type!r} references undefined load_case {req.load_case!r}"
                )
        return self


class CfdRequirementResult(BaseModel):
    requirement_type: CfdRequirementType
    load_case: str
    direction: Literal["max", "min"]
    limit: float
    measured: Optional[float] = None
    passed: bool = False
    margin: Optional[float] = None
    utilization: Optional[float] = None
    detail: str = ""


class CfdGradeResult(BaseModel):
    schema_version: str = "0.1"
    task_id: str
    profile: str = PROFILE_NAME
    results: list[CfdRequirementResult] = Field(default_factory=list)
    passed: bool = False
    n_pass: int = 0
    n_total: int = 0


def grade_cfd_requirements(
    measured: dict[str, dict[str, float]],
    requirements: CfdRequirementSet,
) -> CfdGradeResult:
    """Deterministically grade measured CFD metrics against typed requirements."""
    results: list[CfdRequirementResult] = []
    for req in requirements.requirements:
        observed = measured.get(req.load_case, {}).get(req.measured_metric)
        if observed is None or not math.isfinite(observed):
            results.append(
                CfdRequirementResult(
                    requirement_type=req.requirement_type,
                    load_case=req.load_case,
                    direction=req.direction,
                    limit=req.limit,
                    measured=None,
                    passed=False,
                    margin=None,
                    utilization=None,
                    detail=f"no measured {req.measured_metric} for load case {req.load_case!r}",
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
            CfdRequirementResult(
                requirement_type=req.requirement_type,
                load_case=req.load_case,
                direction=req.direction,
                limit=req.limit,
                measured=round(float(observed), 6),
                passed=passed,
                margin=round(float(margin), 6),
                utilization=round(float(utilization), 6) if utilization is not None else None,
                detail="met" if passed else "exceeded bound",
            )
        )
    n_total = len(results)
    n_pass = sum(1 for r in results if r.passed)
    return CfdGradeResult(
        task_id=requirements.task_id,
        results=results,
        passed=n_total > 0 and n_pass == n_total,
        n_pass=n_pass,
        n_total=n_total,
    )


# --------------------------------------------------------------------------- #
# Pure-Python OpenFOAM output parsers (unit-tested in CI without OpenFOAM)    #
# --------------------------------------------------------------------------- #

_VEC_RE = re.compile(r"\(\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s+([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s+([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*\)")


def parse_openfoam_forces(text: str) -> list[dict[str, float]]:
    """Parse OpenFOAM ``forces.dat`` (total pressure + viscous force vectors per step).

    Handles both OpenCFD v1912+ ``forces.dat`` format (time + nested ``((fp) (fv) (fp_por))``)
    and simplified whitespace/vector rows. Returns a list of ``{time, fx, fy, fz}`` dicts.
    """
    rows: list[dict[str, float]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        try:
            t_val = float(parts[0])
        except ValueError:
            continue
        vecs = _VEC_RE.findall(parts[1])
        if len(vecs) >= 2:
            # First two vectors in OpenFOAM forces.dat are pressure force and viscous force.
            fp = tuple(float(x) for x in vecs[0])
            fv = tuple(float(x) for x in vecs[1])
            fx = fp[0] + fv[0]
            fy = fp[1] + fv[1]
            fz = fp[2] + fv[2]
            rows.append({"time": t_val, "fx": fx, "fy": fy, "fz": fz})
        elif len(vecs) == 1:
            f = tuple(float(x) for x in vecs[0])
            rows.append({"time": t_val, "fx": f[0], "fy": f[1], "fz": f[2]})
    return rows


def parse_openfoam_probes_u(text: str) -> list[dict[str, float]]:
    """Parse OpenFOAM ``probes/.../U`` velocity vectors at probe 0."""
    rows: list[dict[str, float]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        try:
            t_val = float(parts[0])
        except ValueError:
            continue
        vecs = _VEC_RE.findall(parts[1])
        if vecs:
            ux, uy, uz = (float(x) for x in vecs[0])
            mag = math.sqrt(ux * ux + uy * uy + uz * uz)
            rows.append({"time": t_val, "ux": ux, "uy": uy, "uz": uz, "umag": mag})
    return rows


# --------------------------------------------------------------------------- #
# OpenFOAM case builder + runner (optional-local / Docker Referee container)  #
# --------------------------------------------------------------------------- #

def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _export_stl_in_meters(stl_path: Path, out_stl: Path) -> dict[str, Any]:
    """Load an STL in mm, orient/translate cleanly onto z=0 ground plane, and export in meters."""
    import numpy as np
    import trimesh

    mesh = trimesh.load(str(stl_path), force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise ValueError(f"Invalid STL mesh: {stl_path}")

    bounds_mm = mesh.bounds.copy()  # (2, 3)
    size_mm = bounds_mm[1] - bounds_mm[0]
    # Center X/Y at origin and seat bottom on z = 0 (vehicle roof plane).
    offset_mm = np.array([
        0.5 * (bounds_mm[0][0] + bounds_mm[1][0]),
        0.5 * (bounds_mm[0][1] + bounds_mm[1][1]),
        bounds_mm[0][2],
    ])
    mesh_m = mesh.copy()
    mesh_m.apply_translation(-offset_mm)
    mesh_m.apply_scale(0.001)  # mm -> m

    # Frontal projected area (YZ plane, flow along +X) in m^2.
    # Approximate via Y*Z bounding-box occupancy on a 64x64 raster for deterministic Cd.
    verts_m = mesh_m.vertices
    y_min, y_max = float(verts_m[:, 1].min()), float(verts_m[:, 1].max())
    z_min, z_max = float(verts_m[:, 2].min()), float(verts_m[:, 2].max())
    frontal_area_m2 = max(1e-5, (y_max - y_min) * (z_max - z_min) * 0.78)
    try:
        # More accurate projected frontal area using triangle projections onto YZ plane.
        tris = mesh_m.triangles
        # Project onto YZ: area of each triangle's YZ shadow, divided by 2 for closed surface.
        v0 = tris[:, 0, 1:3]
        v1 = tris[:, 1, 1:3]
        v2 = tris[:, 2, 1:3]
        cross = np.abs((v1[:, 0] - v0[:, 0]) * (v2[:, 1] - v0[:, 1]) - (v1[:, 1] - v0[:, 1]) * (v2[:, 0] - v0[:, 0]))
        proj_area = float(0.25 * np.sum(cross))  # 0.5 for triangle area * 0.5 front+back
        if proj_area > 1e-6:
            frontal_area_m2 = proj_area
    except Exception:
        pass

    out_stl.parent.mkdir(parents=True, exist_ok=True)
    # Write ASCII STL with named solid "pod" so snappyHexMesh creates patch "pod".
    ascii_stl = trimesh.exchange.stl.export_stl_ascii(mesh_m)
    lines = ascii_stl.splitlines()
    if lines and lines[0].startswith("solid"):
        lines[0] = "solid pod"
    if lines and lines[-1].startswith("endsolid"):
        lines[-1] = "endsolid pod"
    out_stl.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "offset_mm": [float(x) for x in offset_mm],
        "size_m": [float(x) * 0.001 for x in size_mm],
        "bounds_m": [[float(c) for c in row] for row in mesh_m.bounds],
        "frontal_area_m2": float(frontal_area_m2),
    }


# --------------------------------------------------------------------------- #
# OpenFOAM polyMesh + field integrator (zero postProcess dependency)          #
# --------------------------------------------------------------------------- #

_PATCH_BLOCK_RE = re.compile(
    r"(?P<name>[A-Za-z0-9_.-]+)\s*\{(?P<body>[^{}]*)\}",
    re.S,
)


def _read_foam_scalar_list(path: Path) -> list[float]:
    """Read an OpenFOAM ASCII ``internalField`` scalar list (or uniform scalar)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    m_uni = re.search(r"internalField\s+uniform\s+([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*;", text)
    if m_uni:
        return [float(m_uni.group(1))]
    m = re.search(r"internalField\s+nonuniform\s+List<scalar>\s+(\d+)\s*\((.*?)\)\s*;", text, re.S)
    if not m:
        raise ValueError(f"Could not parse OpenFOAM scalar internalField in {path}")
    return [float(tok) for tok in m.group(2).split()]


def _read_foam_vector_list(path: Path) -> list[tuple[float, float, float]]:
    """Read an OpenFOAM ASCII ``internalField`` vector list (or uniform vector)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    m_uni = re.search(r"internalField\s+uniform\s*\(([^)]+)\)\s*;", text)
    if m_uni:
        parts = [float(x) for x in m_uni.group(1).split()]
        return [(parts[0], parts[1], parts[2])]
    m = re.search(r"internalField\s+nonuniform\s+List<vector>\s+(\d+)\s*\((.*?)\)\s*;", text, re.S)
    if not m:
        raise ValueError(f"Could not parse OpenFOAM vector internalField in {path}")
    return [(float(a), float(b), float(c)) for a, b, c in _VEC_RE.findall(m.group(2))]


def _read_foam_int_list(path: Path) -> list[int]:
    text = path.read_text(encoding="utf-8", errors="replace")
    # Strip C/C++ style comments.
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//.*", "", text)
    m = re.search(r"(\d+)\s*\(([^()]+)\)", text, re.S)
    if not m:
        raise ValueError(f"Could not parse OpenFOAM labelList in {path}")
    return [int(tok) for tok in m.group(2).split()]


def _read_foam_points(path: Path) -> Any:
    import numpy as np

    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//.*", "", text)
    m = re.search(r"\n\s*(\d+)\s*\((.*)\)\s*$", text, re.S)
    if not m:
        raise ValueError(f"Could not parse OpenFOAM points in {path}")
    vecs = [(float(a), float(b), float(c)) for a, b, c in _VEC_RE.findall(m.group(2))]
    return np.asarray(vecs, dtype=float)


def _read_foam_faces(path: Path) -> list[list[int]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//.*", "", text)
    m = re.search(r"\n\s*(\d+)\s*\((.*)\)\s*$", text, re.S)
    if not m:
        raise ValueError(f"Could not parse OpenFOAM faces in {path}")
    faces: list[list[int]] = []
    for fm in re.finditer(r"\d+\s*\(([^)]+)\)", m.group(2)):
        faces.append([int(tok) for tok in fm.group(1).split()])
    return faces


def _read_patch_range(boundary_path: Path, patch_name: str) -> tuple[int, int]:
    text = boundary_path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//.*", "", text)
    for m in _PATCH_BLOCK_RE.finditer(text):
        if m.group("name") == patch_name:
            body = m.group("body")
            nf = re.search(r"nFaces\s+(\d+)\s*;", body)
            sf = re.search(r"startFace\s+(\d+)\s*;", body)
            if nf and sf:
                return int(sf.group(1)), int(nf.group(1))
    raise ValueError(f"Patch {patch_name!r} not found in {boundary_path}")


def _extract_poly_mesh_geometry(case: Path, patch_name: str = "pod") -> dict[str, Any]:
    """Compute exact pod patch face area vectors, centroids, and all cell centers."""
    import numpy as np

    poly = case / "constant" / "polyMesh"
    pts = _read_foam_points(poly / "points")
    faces = _read_foam_faces(poly / "faces")
    owner = _read_foam_int_list(poly / "owner")
    neighbour = _read_foam_int_list(poly / "neighbour")
    start_face, n_faces = _read_patch_range(poly / "boundary", patch_name)

    n_cells = max(max(owner), max(neighbour) if neighbour else 0) + 1
    cell_sum = np.zeros((n_cells, 3), dtype=float)
    cell_cnt = np.zeros(n_cells, dtype=float)

    # Compute face centroids and accumulate approximate cell centers from incident faces.
    face_centers = np.zeros((len(faces), 3), dtype=float)
    for fi, verts in enumerate(faces):
        fc = pts[verts].mean(axis=0)
        face_centers[fi] = fc
        oc = owner[fi]
        cell_sum[oc] += fc
        cell_cnt[oc] += 1.0
        if fi < len(neighbour):
            nc = neighbour[fi]
            cell_sum[nc] += fc
            cell_cnt[nc] += 1.0

    cell_centers = cell_sum / np.maximum(cell_cnt[:, None], 1.0)

    # Exact outward face area vectors S_f on the pod boundary patch.
    # OpenFOAM boundary face normals point out of the fluid domain = into the solid pod.
    patch_owners = np.array(owner[start_face : start_face + n_faces], dtype=int)
    patch_areas = np.zeros((n_faces, 3), dtype=float)
    patch_centers = np.zeros((n_faces, 3), dtype=float)

    for idx in range(n_faces):
        fi = start_face + idx
        verts = faces[fi]
        p_verts = pts[verts]
        fc = p_verts.mean(axis=0)
        sf_vec = np.zeros(3, dtype=float)
        nv = len(verts)
        for k in range(nv):
            v0 = p_verts[k] - fc
            v1 = p_verts[(k + 1) % nv] - fc
            sf_vec += 0.5 * np.cross(v0, v1)
        # Ensure orientation points from owner cell center toward face center (out of fluid).
        if float(np.dot(sf_vec, fc - cell_centers[patch_owners[idx]])) < 0.0:
            sf_vec = -sf_vec
        patch_areas[idx] = sf_vec
        patch_centers[idx] = fc

    return {
        "n_cells": n_cells,
        "cell_centers": cell_centers,
        "patch_owners": patch_owners,
        "patch_areas": patch_areas,
        "patch_centers": patch_centers,
    }


def _integrate_checkpoint_forces_and_probe(
    time_dir: Path,
    mesh_geo: dict[str, Any],
    *,
    rho: float,
    nu: float,
    probe_m: tuple[float, float, float],
) -> tuple[dict[str, float], dict[str, float], Any]:
    """Integrate pressure + viscous aerodynamic forces on ``pod`` and sample velocity at probe."""
    import numpy as np

    t_val = float(time_dir.name)
    p_list = _read_foam_scalar_list(time_dir / "p")
    u_list = _read_foam_vector_list(time_dir / "U")
    p_arr = np.asarray(p_list, dtype=float)
    u_arr = np.asarray(u_list, dtype=float)
    if len(p_arr) == 1:
        p_arr = np.full(mesh_geo["n_cells"], p_arr[0], dtype=float)
    if len(u_arr) == 1:
        u_arr = np.repeat(u_arr, mesh_geo["n_cells"], axis=0)

    nut_path = time_dir / "nut"
    if nut_path.is_file():
        nut_list = _read_foam_scalar_list(nut_path)
        nut_arr = np.asarray(nut_list, dtype=float)
        if len(nut_arr) == 1:
            nut_arr = np.full(mesh_geo["n_cells"], nut_arr[0], dtype=float)
    else:
        nut_arr = np.zeros(mesh_geo["n_cells"], dtype=float)

    owners = mesh_geo["patch_owners"]
    s_f = mesh_geo["patch_areas"]  # points into solid pod
    fc = mesh_geo["patch_centers"]
    cc = mesh_geo["cell_centers"]

    # Pressure force exerted by fluid ON pod: F_p = rho * sum(p_owner * S_f)
    p_owner = p_arr[owners]
    f_pressure = rho * np.sum(p_owner[:, None] * s_f, axis=0)

    # Viscous wall shear force exerted by fluid ON pod.
    area_mag = np.linalg.norm(s_f, axis=1)
    n_hat = s_f / np.maximum(area_mag[:, None], 1e-12)
    u_owner = u_arr[owners]
    u_tang = u_owner - np.sum(u_owner * n_hat, axis=1)[:, None] * n_hat
    d_wall = np.maximum(1e-4, np.abs(np.sum((fc - cc[owners]) * n_hat, axis=1)))
    nu_eff = nu + np.maximum(0.0, nut_arr[owners])
    f_viscous = rho * np.sum((nu_eff * area_mag / d_wall)[:, None] * u_tang, axis=0)

    f_total = f_pressure + f_viscous
    force_row = {
        "time": t_val,
        "fx": float(f_total[0]),
        "fy": float(f_total[1]),
        "fz": float(f_total[2]),
    }

    # Nearest fluid cell center to the Venturi intake probe point.
    probe_vec = np.asarray(probe_m, dtype=float)
    dists = np.linalg.norm(cc - probe_vec[None, :], axis=1)
    nearest = int(np.argmin(dists))
    ux, uy, uz = (float(u_arr[nearest, 0]), float(u_arr[nearest, 1]), float(u_arr[nearest, 2]))
    probe_row = {
        "time": t_val,
        "ux": ux,
        "uy": uy,
        "uz": uz,
        "umag": math.sqrt(ux * ux + uy * uy + uz * uz),
    }
    return force_row, probe_row, u_arr


def _render_cfd_plot(
    force_rows: list[dict[str, float]],
    probe_rows: list[dict[str, float]],
    summary: dict[str, Any],
    out_png: Path,
    *,
    cell_centers: Any = None,
    u_field: Any = None,
    pod_bounds_m: Any = None,
) -> None:
    """Render 2D centerline velocity field slice + force convergence chart (Agg backend)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.4), dpi=140)
    fig.patch.set_facecolor("#0f172a")
    for ax in axes:
        ax.set_facecolor("#1e293b")
        ax.tick_params(colors="#cbd5e1", labelsize=8.5)
        for spine in ax.spines.values():
            spine.set_color("#475569")

    # Left: Centerline (Y ≈ 0) OpenFOAM velocity magnitude field around the pod!
    ax0 = axes[0]
    if cell_centers is not None and u_field is not None:
        cc = np.asarray(cell_centers)
        umag = np.linalg.norm(np.asarray(u_field), axis=1)
        # Tight centerline slice around Y = 0 for a crisp 2D wind-tunnel contour.
        slice_half = 0.022
        mask = np.abs(cc[:, 1]) <= slice_half
        if int(np.sum(mask)) < 40:
            slice_half = max(0.03, 0.14 * float(cc[:, 1].max() - cc[:, 1].min()))
            mask = np.abs(cc[:, 1]) <= slice_half
        if int(np.sum(mask)) >= 20:
            xs = cc[mask, 0] * 1000.0
            zs = cc[mask, 2] * 1000.0
            us = np.clip(umag[mask], 0.0, summary["freestream_velocity_ms"] * 1.45)
            levels = np.linspace(0.0, summary["freestream_velocity_ms"] * 1.35, 22)
            try:
                cf = ax0.tricontourf(xs, zs, us, levels=levels, cmap="turbo", extend="max")
                cbar = fig.colorbar(cf, ax=ax0, fraction=0.042, pad=0.02)
            except Exception:
                sc = ax0.scatter(xs, zs, c=us, cmap="turbo", s=16, vmin=0.0, vmax=summary["freestream_velocity_ms"] * 1.35, edgecolors="none")
                cbar = fig.colorbar(sc, ax=ax0, fraction=0.042, pad=0.02)
            cbar.set_label("|U| (m/s)", color="#f8fafc", fontsize=8.5)
            cbar.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=8)
        if pod_bounds_m is not None:
            bmin, bmax = pod_bounds_m
            ax0.set_xlim(bmin[0] * 1000.0 - 150.0, bmax[0] * 1000.0 + 280.0)
            ax0.set_ylim(0.0, bmax[2] * 1000.0 + 160.0)
    ax0.set_title("OpenFOAM 70 mph Wind Tunnel — Centerline |U| Field", color="#f8fafc", fontsize=10, fontweight="bold")
    ax0.set_xlabel("X (mm, 70 mph airflow →)", color="#cbd5e1", fontsize=8.5)
    ax0.set_ylabel("Z (mm above roof)", color="#cbd5e1", fontsize=8.5)
    ax0.grid(color="#334155", alpha=0.28)

    # Right: Drag & Lift convergence history across SIMPLE iterations
    ax1 = axes[1]
    if force_rows:
        ts = [r["time"] for r in force_rows]
        drag = [r["fx"] for r in force_rows]
        lift = [r["fz"] for r in force_rows]
        ax1.plot(ts, drag, "o-", color="#38bdf8", linewidth=2.0, markersize=4.5, label=f"Drag Fx ({summary['drag_force_n']:.2f} N)")
        ax1.plot(ts, lift, "s--", color="#f472b6", linewidth=1.8, markersize=4.5, label=f"Lift Fz ({summary['lift_force_n']:.2f} N)")
    ax1.axhline(0.0, color="#64748b", linewidth=0.8, alpha=0.6)
    ax1.set_title("Aerodynamic Forces Convergence (simpleFoam k-ω SST)", color="#f8fafc", fontsize=10, fontweight="bold")
    ax1.set_xlabel("SIMPLE Iteration", color="#cbd5e1", fontsize=8.5)
    ax1.set_ylabel("Force on Pod (N)", color="#cbd5e1", fontsize=8.5)
    ax1.legend(facecolor="#0f172a", edgecolor="#475569", labelcolor="#f8fafc", fontsize=8.5)
    ax1.grid(color="#334155", alpha=0.4)

    footer = (
        f"U∞ = {summary['freestream_velocity_ms']:.1f} m/s (70 mph)  ·  "
        f"Drag = {summary['drag_force_n']:.2f} N (Cd = {summary['drag_coeff']:.2f})  ·  "
        f"Lift = {summary['lift_force_n']:.2f} N  ·  "
        f"Intake |U| = {summary['intake_velocity_ms']:.2f} m/s  ·  "
        f"Cells = {summary.get('n_cells', 0):,}"
    )
    fig.text(0.5, 0.015, footer, ha="center", color="#94a3b8", fontsize=8.5)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out_png), dpi=140)
    plt.close(fig)


def run_openfoam_wind_tunnel(
    stl_path: str | Path,
    load_case: CfdLoadCase,
    *,
    plot_path: Optional[Path] = None,
    timeout_s: int = 240,
) -> dict[str, Any]:
    """Run a deterministic steady-state OpenFOAM RANS wind-tunnel simulation on an STL pod."""
    avail = cfd_solver_availability()
    if not avail.available:
        return {
            "status": "unavailable",
            "available": False,
            "profile": PROFILE_NAME,
            "reason": avail.reason,
        }

    stl_path = Path(stl_path).resolve()
    if not stl_path.is_file():
        raise FileNotFoundError(f"STL not found: {stl_path}")

    with tempfile.TemporaryDirectory(prefix="mb_of_cfd_") as tmp:
        case = Path(tmp) / "case"
        case.mkdir()
        pod_stl = case / "constant" / "triSurface" / "pod.stl"
        geo = _export_stl_in_meters(stl_path, pod_stl)
        bmin, bmax = geo["bounds_m"]
        lx, ly, lz = geo["size_m"]
        char_len = max(lx, ly, lz, 0.05)

        # Wind-tunnel domain sized around pod (roof plane at z = 0).
        xmin = -2.5 * char_len
        xmax = 5.0 * char_len
        ymin = -2.2 * char_len
        ymax = 2.2 * char_len
        zmin = 0.0
        zmax = 3.0 * char_len

        # Coarse-but-fast background grid (24 x 14 x 12) refined around the pod by snappyHexMesh.
        nx, ny, nz = 24, 14, 12
        u_inf = load_case.freestream_velocity_ms
        rho = load_case.air_density_kg_m3
        nu = load_case.kinematic_viscosity_m2_s
        # Turbulence inlet values (5% intensity, length scale 10% char_len).
        k_val = 1.5 * (0.05 * u_inf) ** 2
        omega_val = math.sqrt(k_val) / (0.09 ** 0.25 * max(0.1 * char_len, 0.005))

        # Probe coordinate in shifted meter coordinates (default: center of pod intake zone).
        offset_mm = geo["offset_mm"]
        if load_case.probe_point_mm is not None:
            px = (load_case.probe_point_mm[0] - offset_mm[0]) * 0.001
            py = (load_case.probe_point_mm[1] - offset_mm[1]) * 0.001
            pz = max(0.005, (load_case.probe_point_mm[2] - offset_mm[2]) * 0.001)
        else:
            # Default: just inside/ahead of mid-height frontal plane.
            px = bmin[0] - 0.006
            py = 0.0
            pz = max(0.01, 0.5 * (bmin[2] + bmax[2]))

        # Point guaranteed outside the pod in the wind tunnel for snappyHexMesh keep-region.
        loc_in_mesh = (xmin + 0.1 * char_len, ymin + 0.1 * char_len, zmax - 0.1 * char_len)

        _write_text(case / "system" / "blockMeshDict", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}}
convertToMeters 1;
vertices
(
    ({xmin:.6f} {ymin:.6f} {zmin:.6f})
    ({xmax:.6f} {ymin:.6f} {zmin:.6f})
    ({xmax:.6f} {ymax:.6f} {zmin:.6f})
    ({xmin:.6f} {ymax:.6f} {zmin:.6f})
    ({xmin:.6f} {ymin:.6f} {zmax:.6f})
    ({xmax:.6f} {ymin:.6f} {zmax:.6f})
    ({xmax:.6f} {ymax:.6f} {zmax:.6f})
    ({xmin:.6f} {ymax:.6f} {zmax:.6f})
);
blocks
(
    hex (0 1 2 3 4 5 6 7) ({nx} {ny} {nz}) simpleGrading (1 1 1)
);
edges ();
boundary
(
    inlet {{ type patch; faces ((0 4 7 3)); }}
    outlet {{ type patch; faces ((1 2 6 5)); }}
    ground {{ type wall; faces ((0 3 2 1)); }}
    topAndSides
    {{
        type slip;
        faces
        (
            (4 5 6 7)
            (0 1 5 4)
            (3 7 6 2)
        );
    }}
);
mergePatchPairs ();
""")

        _write_text(case / "system" / "snappyHexMeshDict", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      snappyHexMeshDict;
}}
castellatedMesh true;
snap            true;
addLayers       false;
geometry
{{
    pod.stl
    {{
        type triSurfaceMesh;
        name pod;
    }}
    wakeBox
    {{
        type searchableBox;
        min ({bmin[0] - 0.35*char_len:.6f} {bmin[1] - 0.35*char_len:.6f} {zmin:.6f});
        max ({bmax[0] + 1.2*char_len:.6f} {bmax[1] + 0.35*char_len:.6f} {bmax[2] + 0.45*char_len:.6f});
    }}
}}
castellatedMeshControls
{{
    maxLocalCells 120000;
    maxGlobalCells 250000;
    minRefinementCells 0;
    maxLoadUnbalance 0.10;
    nCellsBetweenLevels 2;
    features ();
    refinementSurfaces
    {{
        pod
        {{
            level (2 3);
            patchInfo {{ type wall; }}
        }}
    }}
    resolveFeatureAngle 30;
    refinementRegions
    {{
        wakeBox
        {{
            mode inside;
            levels ((1E15 1));
        }}
    }}
    locationInMesh ({loc_in_mesh[0]:.6f} {loc_in_mesh[1]:.6f} {loc_in_mesh[2]:.6f});
    allowFreeStandingZoneFaces true;
}}
snapControls
{{
    nSmoothPatch 3;
    tolerance 2.0;
    nSolveIter 20;
    nRelaxIter 5;
}}
addLayersControls
{{
    relativeSizes true;
    layers {{}}
    expansionRatio 1.2;
    finalLayerThickness 0.3;
    minThickness 0.1;
    nGrow 0;
    featureAngle 60;
    nRelaxIter 3;
    nSmoothSurfaceNormals 1;
    nSmoothNormals 3;
    nSmoothThickness 10;
    maxFaceThicknessRatio 0.5;
    maxThicknessToMedialRatio 0.3;
    minMedianAxisAngle 90;
    nBufferCellsNoExtrude 0;
    nLayerIter 20;
}}
meshQualityControls
{{
    maxNonOrtho 65;
    maxBoundarySkewness 20;
    maxInternalSkewness 4;
    maxConcave 80;
    minVol 1e-13;
    minTetQuality -1e30;
    minArea -1;
    minTwist 0.02;
    minDeterminant 0.001;
    minFaceWeight 0.02;
    minVolRatio 0.01;
    minTriangleTwist -1;
    nSmoothScale 4;
    errorReduction 0.75;
}}
mergeTolerance 1e-6;
""")

        write_every = max(1, load_case.iterations // 6)
        _write_text(case / "system" / "controlDict", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      controlDict;
}}
application     simpleFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         {load_case.iterations};
deltaT          1;
writeControl    timeStep;
writeInterval   {write_every};
purgeWrite      0;
writeFormat     ascii;
writePrecision  6;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable false;
""")

        _write_text(case / "system" / "forces", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      forces;
}}
type            forces;
libs            ("libforces.so");
patches         (pod);
rho             rhoInf;
rhoInf          {rho:.6f};
CofR            (0 0 0);
""")

        _write_text(case / "system" / "intakeProbes", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      intakeProbes;
}}
type            probes;
libs            ("libsampling.so");
fields          (U p);
probeLocations
(
    ({px:.6f} {py:.6f} {pz:.6f})
);
""")

        _write_text(case / "system" / "fvSchemes", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvSchemes;
}
ddtSchemes      { default steadyState; }
gradSchemes     { default cellLimited Gauss linear 1; }
divSchemes
{
    default                         none;
    div(phi,U)                      bounded Gauss upwind;
    div(phi,k)                      bounded Gauss upwind;
    div(phi,omega)                  bounded Gauss upwind;
    div((nuEff*dev2(T(grad(U)))))   Gauss linear;
}
laplacianSchemes { default Gauss linear limited corrected 0.33; }
interpolationSchemes { default linear; }
snGradSchemes    { default limited corrected 0.33; }
wallDist         { method meshWave; }
""")

        _write_text(case / "system" / "fvSolution", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvSolution;
}
solvers
{
    p
    {
        solver          GAMG;
        tolerance       1e-6;
        relTol          0.05;
        smoother        GaussSeidel;
    }
    Phi
    {
        solver          GAMG;
        tolerance       1e-6;
        relTol          0.01;
        smoother        GaussSeidel;
    }
    "(U|k|omega)"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-6;
        relTol          0.05;
    }
}
SIMPLE
{
    nNonOrthogonalCorrectors 2;
    consistent      no;
    residualControl
    {
        p               1e-4;
        U               1e-4;
        "(k|omega)"     1e-4;
    }
}
relaxationFactors
{
    fields      { p 0.25; }
    equations   { U 0.5; k 0.4; omega 0.4; }
}
""")

        _write_text(case / "constant" / "transportProperties", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      transportProperties;
}}
transportModel  Newtonian;
nu              [0 2 -1 0 0 0 0] {nu:.6e};
""")

        _write_text(case / "constant" / "turbulenceProperties", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      turbulenceProperties;
}
simulationType  RAS;
RAS
{
    RASModel        kOmegaSST;
    turbulence      on;
    printCoeffs     on;
}
""")

        _write_text(case / "0" / "U", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volVectorField;
    object      U;
}}
dimensions      [0 1 -1 0 0 0 0];
internalField   uniform ({u_inf:.6f} 0 0);
boundaryField
{{
    inlet       {{ type fixedValue; value uniform ({u_inf:.6f} 0 0); }}
    outlet      {{ type inletOutlet; inletValue uniform (0 0 0); value uniform ({u_inf:.6f} 0 0); }}
    ground      {{ type noSlip; }}
    pod         {{ type noSlip; }}
    topAndSides {{ type slip; }}
}}
""")

        _write_text(case / "0" / "p", """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      p;
}
dimensions      [0 2 -2 0 0 0 0];
internalField   uniform 0;
boundaryField
{
    inlet       { type zeroGradient; }
    outlet      { type fixedValue; value uniform 0; }
    ground      { type zeroGradient; }
    pod         { type zeroGradient; }
    topAndSides { type slip; }
}
""")

        _write_text(case / "0" / "k", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      k;
}}
dimensions      [0 2 -2 0 0 0 0];
internalField   uniform {k_val:.6e};
boundaryField
{{
    inlet       {{ type fixedValue; value uniform {k_val:.6e}; }}
    outlet      {{ type inletOutlet; inletValue uniform {k_val:.6e}; value uniform {k_val:.6e}; }}
    ground      {{ type kqRWallFunction; value uniform {k_val:.6e}; }}
    pod         {{ type kqRWallFunction; value uniform {k_val:.6e}; }}
    topAndSides {{ type slip; }}
}}
""")

        _write_text(case / "0" / "omega", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      omega;
}}
dimensions      [0 0 -1 0 0 0 0];
internalField   uniform {omega_val:.6e};
boundaryField
{{
    inlet       {{ type fixedValue; value uniform {omega_val:.6e}; }}
    outlet      {{ type inletOutlet; inletValue uniform {omega_val:.6e}; value uniform {omega_val:.6e}; }}
    ground      {{ type omegaWallFunction; value uniform {omega_val:.6e}; }}
    pod         {{ type omegaWallFunction; value uniform {omega_val:.6e}; }}
    topAndSides {{ type slip; }}
}}
""")

        _write_text(case / "0" / "nut", """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      nut;
}
dimensions      [0 2 -1 0 0 0 0];
internalField   uniform 0;
boundaryField
{
    inlet       { type calculated; value uniform 0; }
    outlet      { type calculated; value uniform 0; }
    ground      { type nutkWallFunction; value uniform 0; }
    pod         { type nutkWallFunction; value uniform 0; }
    topAndSides { type slip; }
}
""")

        def _run_step(cmd: list[str], step_timeout: int) -> subprocess.CompletedProcess[str]:
            res = subprocess.run(
                cmd,
                cwd=str(case),
                capture_output=True,
                text=True,
                timeout=step_timeout,
            )
            if res.returncode != 0:
                tail = (res.stderr or res.stdout)[-1200:]
                raise RuntimeError(f"OpenFOAM step {' '.join(cmd)} failed (rc={res.returncode}): {tail}")
            return res

        _run_step(["blockMesh"], min(60, timeout_s))
        _run_step(["snappyHexMesh", "-overwrite"], min(120, timeout_s))
        _run_step(["simpleFoam", "-noFunctionObjects"], timeout_s)

        # Integrate aerodynamic forces and Venturi probe velocity directly from the
        # solved OpenFOAM polyMesh + p/U/nut fields across all saved checkpoints.
        mesh_geo = _extract_poly_mesh_geometry(case, patch_name="pod")
        time_dirs = sorted(
            [
                d
                for d in case.iterdir()
                if d.is_dir() and re.fullmatch(r"\d+(?:\.\d+)?", d.name) and float(d.name) > 0.0 and (d / "p").is_file()
            ],
            key=lambda d: float(d.name),
        )
        if not time_dirs:
            raise RuntimeError("OpenFOAM simpleFoam completed but produced no saved time directories")

        force_rows: list[dict[str, float]] = []
        probe_rows: list[dict[str, float]] = []
        last_u_field = None
        for tdir in time_dirs:
            f_row, p_row, last_u_field = _integrate_checkpoint_forces_and_probe(
                tdir,
                mesh_geo,
                rho=rho,
                nu=nu,
                probe_m=(px, py, pz),
            )
            force_rows.append(f_row)
            probe_rows.append(p_row)

        tail_n = max(1, min(len(force_rows), 2))
        tail_forces = force_rows[-tail_n:]
        drag_n = sum(r["fx"] for r in tail_forces) / len(tail_forces)
        lift_n = sum(r["fz"] for r in tail_forces) / len(tail_forces)
        q_dyn = 0.5 * rho * u_inf * u_inf
        drag_coeff = drag_n / max(1e-6, q_dyn * geo["frontal_area_m2"])

        tail_p = probe_rows[-max(1, min(len(probe_rows), 2)):]
        intake_vel = sum(r["umag"] for r in tail_p) / len(tail_p)

        summary = {
            "drag_force_n": round(float(drag_n), 4),
            "lift_force_n": round(float(lift_n), 4),
            "drag_coeff": round(float(drag_coeff), 4),
            "intake_velocity_ms": round(float(intake_vel), 4),
            "freestream_velocity_ms": float(u_inf),
            "frontal_area_m2": round(float(geo["frontal_area_m2"]), 6),
            "n_cells": int(mesh_geo["n_cells"]),
            "iterations_completed": int(force_rows[-1]["time"]),
        }

        if plot_path is not None:
            _render_cfd_plot(
                force_rows,
                probe_rows,
                summary,
                Path(plot_path),
                cell_centers=mesh_geo["cell_centers"],
                u_field=last_u_field,
                pod_bounds_m=geo["bounds_m"],
            )

        return {
            "status": "solved",
            "available": True,
            "profile": PROFILE_NAME,
            "measured": {
                "drag_force_n": summary["drag_force_n"],
                "lift_force_n": summary["lift_force_n"],
                "drag_coeff": summary["drag_coeff"],
                "intake_velocity_ms": summary["intake_velocity_ms"],
            },
            "summary": summary,
        }
