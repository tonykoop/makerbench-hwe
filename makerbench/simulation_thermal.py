"""Sequential thermo-mechanical solve for coupled-physics mission challenges.

Shared groundwork for missions whose failure mode only appears when two physics
are chained — e.g. a metrology fixture that "passes cold and fails hot". The
Referee solves steady heat conduction on the candidate's *own* geometry, feeds
the resulting temperature field into a structural solve on the same mesh, and
reads drift at fiducial probe points:

1. ``*HEAT TRANSFER, STEADY STATE``  ->  nodal temperatures (``NT`` in the ``.frd``)
2. ``*STATIC`` with those temperatures applied node-by-node through
   ``*TEMPERATURE``, ``*INITIAL CONDITIONS, TYPE=TEMPERATURE`` at the reference
   (stress-free) temperature and ``*EXPANSION`` in the material  ->  displacements

It is a *one-way* (sequential) coupling: deformation does not feed back into the
conduction problem, properties are temperature-independent, and there is no
radiation. That is the right model for small elastic thermal drift.

House rules, the same as :mod:`makerbench.simulation_fea`:

* **Importable without gmsh or CalculiX.** Deck generation, ``.frd`` parsing,
  probe interpolation and the fiducial rigid-motion fit are pure Python + numpy,
  so public CI exercises them with no solver. :func:`solve_thermo_mechanical`
  returns ``{"status": "unavailable", ...}`` instead of raising when the solver
  is absent; a gate built on it must then be ``skipped`` (overall verdict
  INCOMPLETE), never a pass — see
  :func:`makerbench.mission_referee.run_gate_requiring_solver`.
* **Nothing here changes an existing grader.** ``simulation_fea.py`` is not
  modified; this module only *calls* its mesher and availability probe.

Units
-----
Inputs use the engineering units the challenge material tables already use
(MPa, kg/m^3) plus SI thermal units (W, W/(m K), W/(m^2 K), 1/K, deg C). Decks
are written in the same consistent **mm / N / s / tonne / MPa** system as
``simulation_fea._write_ccx_deck``, which makes energy mJ and power mW:

==========================  ===================  ==============  ==========
quantity                    input unit           deck unit       factor
==========================  ===================  ==============  ==========
length / coordinates        mm                   mm              1
Young's modulus             MPa                  MPa             1
density                     kg/m^3               tonne/mm^3      1e-12
thermal conductivity        W/(m K)              mW/(mm K)       1
heat flux                   W/m^2                mW/mm^2         1e-3
heat power on a region      W                    mW (/ area)     1e3
film coefficient            W/(m^2 K)            mW/(mm^2 K)     1e-3
specific heat               J/(kg K)             mJ/(tonne K)    1e6
expansion coefficient       1/K                  1/K             1
temperature                 deg C                deg C           1
==========================  ===================  ==============  ==========

Element choice
--------------
The existing mesher (``simulation_fea._mesh_with_gmsh``) emits linear ``C3D4``
tetrahedra. Linear tets are fine for conduction but far too stiff in bending, and
thermal drift of a fixture *is* a bending problem (a through-thickness gradient
bows the part). This solve therefore defaults to ``C3D10``: the same gmsh mesh is
promoted in pure Python by inserting a node at every edge midpoint
(:func:`promote_to_quadratic`). Elements stay straight-sided, so the geometry is
exactly that of the linear mesh (curved faces keep their linear faceting; no
element can invert). Existing ``simulation_fea`` callers still get ``C3D4``.
``element_type="C3D4"`` remains available here for cheap conduction-only use.

Probes
------
Probe values use **element shape-function interpolation** (exact for the
straight-sided tets used here). A probe that lies just outside the mesh, within
``max_probe_snap_mm``, falls back to the nearest node and says so in its
``method`` field; a probe farther away is an error — the Referee never reads a
fiducial off some other part of the body.

Precision
---------
Results are read from the ASCII ``.frd`` file, which carries six significant
digits. For a 100 K rise over 100 mm of aluminium that is a few nanometres of
displacement — below anything a drift gate should resolve, but do not set a
tolerance tighter than about 1e-5 relative.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, Field, model_validator

from .simulation_fea import solver_availability

PROFILE_NAME = "simulation-thermal-structural"

TetElementType = Literal["C3D4", "C3D10"]

# Consistent mm / N / s / tonne unit system (energy mJ, power mW).
_W_PER_M2_TO_MW_PER_MM2 = 1.0e-3
_W_TO_MW = 1.0e3
_KG_PER_M3_TO_TONNE_PER_MM3 = 1.0e-12
_J_PER_KGK_TO_MJ_PER_TONNEK = 1.0e6
_G_MM_S2 = 9810.0

# Local (0-based) corner triples of the four faces of a CalculiX tetrahedron,
# in CalculiX face order S1..S4 (face 1 = 1-2-3, 2 = 1-4-2, 3 = 2-4-3, 4 = 3-4-1).
_TET_FACES: tuple[tuple[int, int, int], ...] = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))

# CalculiX C3D10 midside node (0-based local index) for each corner pair.
_TET10_EDGE_INDEX: dict[tuple[int, int], int] = {
    (0, 1): 4,
    (1, 2): 5,
    (0, 2): 6,
    (0, 3): 7,
    (1, 3): 8,
    (2, 3): 9,
}

_SELECT_TOL_MM = 1.0e-6
_INSIDE_TOL = 1.0e-9

Vec3 = tuple[float, float, float]


# --------------------------------------------------------------------------- #
# Typed inputs                                                                 #
# --------------------------------------------------------------------------- #


class BoxSelector(BaseModel):
    """Axis-aligned selection box in model coordinates (mm).

    An omitted bound is open, so a plane/half-space selector is a box with one
    bound set (``BoxSelector(z_max=0.0)`` selects the ``z <= 0`` side, i.e. the
    bottom face of a part sitting on ``z = 0``). A node is selected when it lies
    inside the box; a surface face is selected when all three of its corner nodes
    do.
    """

    x_min: Optional[float] = None
    x_max: Optional[float] = None
    y_min: Optional[float] = None
    y_max: Optional[float] = None
    z_min: Optional[float] = None
    z_max: Optional[float] = None

    @model_validator(mode="after")
    def _check_bounds(self) -> "BoxSelector":
        for axis in "xyz":
            lo, hi = getattr(self, f"{axis}_min"), getattr(self, f"{axis}_max")
            for val in (lo, hi):
                if val is not None and not math.isfinite(val):
                    raise ValueError(f"{axis} bound must be finite")
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"{axis}_min > {axis}_max")
        return self

    def contains(self, point: Sequence[float], tol: float = _SELECT_TOL_MM) -> bool:
        bounds = (
            (self.x_min, self.x_max),
            (self.y_min, self.y_max),
            (self.z_min, self.z_max),
        )
        for value, (lo, hi) in zip(point, bounds):
            if lo is not None and value < lo - tol:
                return False
            if hi is not None and value > hi + tol:
                return False
        return True


class ThermoMechMaterial(BaseModel):
    """Locked material properties for the coupled solve.

    Always built by the Referee from the challenge's locked material table — a
    candidate's self-reported properties are never read. The first four fields use
    the same names and units as ``mission_referee.MaterialSpec``.
    """

    name: str = "material"
    youngs_modulus_mpa: float = Field(gt=0.0)
    poissons_ratio: float = Field(gt=0.0, lt=0.5)
    density_kg_m3: float = Field(gt=0.0)
    thermal_conductivity_w_mk: float = Field(gt=0.0)
    thermal_expansion_per_k: float = Field(ge=0.0, lt=1.0e-2)
    specific_heat_j_kgk: Optional[float] = Field(
        default=None,
        gt=0.0,
        description="Not used by the steady-state solve; written to the deck for completeness.",
    )


class HeatSource(BaseModel):
    """Heat entering through the surface faces inside ``region``.

    Give exactly one of ``power_w`` (total power, spread uniformly over the
    selected area — the usual "a 5 W device sits on this pad") or ``flux_w_m2``.
    Negative values remove heat.
    """

    name: str
    region: BoxSelector
    power_w: Optional[float] = None
    flux_w_m2: Optional[float] = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "HeatSource":
        if (self.power_w is None) == (self.flux_w_m2 is None):
            raise ValueError(f"heat source {self.name!r}: give exactly one of power_w or flux_w_m2")
        value = self.power_w if self.power_w is not None else self.flux_w_m2
        if value is None or not math.isfinite(value):
            raise ValueError(f"heat source {self.name!r}: value must be finite")
        return self


class FixedTemperature(BaseModel):
    """Prescribed temperature (deg C) on every node inside ``region``."""

    name: str
    region: BoxSelector
    temperature_c: float


class ConvectionFilm(BaseModel):
    """Convection to a sink on the surface faces inside ``region``.

    ``sink_temperature_c`` defaults to the case's ambient temperature.
    """

    name: str
    region: BoxSelector
    film_coefficient_w_m2k: float = Field(gt=0.0)
    sink_temperature_c: Optional[float] = None


class MechanicalSupport(BaseModel):
    """Zero-displacement support on the listed DOFs (1=x, 2=y, 3=z).

    Give exactly one of ``region`` (every node inside the box) or ``point_mm``
    (the single nearest node — for kinematic 3-2-1 mounts that must not fight
    thermal growth).
    """

    name: str
    region: Optional[BoxSelector] = None
    point_mm: Optional[Vec3] = None
    dofs: tuple[int, ...] = (1, 2, 3)

    @model_validator(mode="after")
    def _check(self) -> "MechanicalSupport":
        if (self.region is None) == (self.point_mm is None):
            raise ValueError(f"support {self.name!r}: give exactly one of region or point_mm")
        if not self.dofs or any(d not in (1, 2, 3) for d in self.dofs) or len(set(self.dofs)) != len(self.dofs):
            raise ValueError(f"support {self.name!r}: dofs must be a non-empty subset of (1, 2, 3)")
        return self


class MechanicalLoad(BaseModel):
    """Total force (N) applied as a uniform traction over the faces inside ``region``."""

    name: str
    region: BoxSelector
    force_n: Vec3


class ProbePoint(BaseModel):
    """A fiducial / datum where temperature and displacement are read (mm)."""

    name: str
    position_mm: Vec3


class ThermoMechCase(BaseModel):
    """One coupled scenario: thermal boundary conditions, supports, loads, probes."""

    name: str
    reference_temperature_c: float = Field(
        default=20.0, description="Stress-free temperature: the part is undeformed here."
    )
    ambient_temperature_c: Optional[float] = Field(
        default=None, description="Default film sink temperature; defaults to the reference temperature."
    )
    heat_sources: list[HeatSource] = Field(default_factory=list)
    fixed_temperatures: list[FixedTemperature] = Field(default_factory=list)
    films: list[ConvectionFilm] = Field(default_factory=list)
    supports: list[MechanicalSupport] = Field(default_factory=list)
    loads: list[MechanicalLoad] = Field(default_factory=list)
    accel_g: Vec3 = (0.0, 0.0, 0.0)
    probes: list[ProbePoint] = Field(default_factory=list)
    max_probe_snap_mm: float = Field(
        default=0.5,
        ge=0.0,
        description="A probe outside the mesh by more than this is an error, not a guess.",
    )

    @property
    def ambient_c(self) -> float:
        return self.reference_temperature_c if self.ambient_temperature_c is None else self.ambient_temperature_c

    @model_validator(mode="after")
    def _check(self) -> "ThermoMechCase":
        if not self.fixed_temperatures and not self.films:
            raise ValueError(
                "steady-state conduction needs a temperature anchor: at least one "
                "fixed_temperatures or films entry"
            )
        if not self.supports:
            raise ValueError("the structural step needs at least one support")
        for group in (
            self.heat_sources,
            self.fixed_temperatures,
            self.films,
            self.supports,
            self.loads,
            self.probes,
        ):
            names = [item.name for item in group]
            if len(set(names)) != len(names):
                raise ValueError(f"duplicate name in {sorted(names)}")
        return self


# --------------------------------------------------------------------------- #
# Mesh container + pure-Python mesh helpers                                    #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TetMesh:
    """Tetrahedral mesh: node id -> (x, y, z) mm, and elements in CalculiX node order.

    Element ids are 1-based positions in ``elements`` (the id written to the deck).
    """

    nodes: dict[int, Vec3]
    elements: list[tuple[int, ...]]
    element_type: TetElementType = "C3D4"

    def __post_init__(self) -> None:
        expected = 4 if self.element_type == "C3D4" else 10
        if not self.nodes or not self.elements:
            raise ValueError("empty mesh")
        for elem in self.elements:
            if len(elem) != expected:
                raise ValueError(f"{self.element_type} element needs {expected} nodes, got {len(elem)}")


@dataclass(frozen=True)
class SurfaceFace:
    """One boundary triangle: owning element id, CalculiX face number 1..4, nodes, area."""

    element_id: int
    face_no: int
    corner_nodes: tuple[int, int, int]
    midside_nodes: tuple[int, ...]
    area_mm2: float


def _sub(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a: Sequence[float]) -> float:
    return math.sqrt(_dot(a, a))


def _tet_signed_volume(p0: Vec3, p1: Vec3, p2: Vec3, p3: Vec3) -> float:
    return _dot(_cross(_sub(p1, p0), _sub(p2, p0)), _sub(p3, p0)) / 6.0


def structured_box_mesh(
    size_mm: Vec3,
    divisions: tuple[int, int, int],
    *,
    origin_mm: Vec3 = (0.0, 0.0, 0.0),
    element_type: TetElementType = "C3D10",
) -> TetMesh:
    """Conforming tet mesh of an axis-aligned box, built without gmsh.

    Each grid cell is split into six tetrahedra along its main diagonal (Kuhn
    triangulation), which is conforming across cells. Used for analytic
    validation cases and solver-free tests.
    """
    nx, ny, nz = divisions
    if min(nx, ny, nz) < 1:
        raise ValueError("divisions must be >= 1")

    def nid(i: int, j: int, k: int) -> int:
        return 1 + i + (nx + 1) * (j + (ny + 1) * k)

    nodes: dict[int, Vec3] = {}
    for k in range(nz + 1):
        for j in range(ny + 1):
            for i in range(nx + 1):
                nodes[nid(i, j, k)] = (
                    origin_mm[0] + size_mm[0] * i / nx,
                    origin_mm[1] + size_mm[1] * j / ny,
                    origin_mm[2] + size_mm[2] * k / nz,
                )

    perms = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))
    tets: list[tuple[int, ...]] = []
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                for perm in perms:
                    idx = [i, j, k]
                    path = [nid(*idx)]
                    for axis in perm:
                        idx[axis] += 1
                        path.append(nid(*idx))
                    a, b, c, d = path
                    if _tet_signed_volume(nodes[a], nodes[b], nodes[c], nodes[d]) < 0.0:
                        b, c = c, b
                    tets.append((a, b, c, d))
    mesh = TetMesh(nodes=nodes, elements=tets, element_type="C3D4")
    return promote_to_quadratic(mesh) if element_type == "C3D10" else mesh


def promote_to_quadratic(mesh: TetMesh) -> TetMesh:
    """Promote a ``C3D4`` mesh to straight-sided ``C3D10`` by adding edge-midpoint nodes.

    Corner node ids and coordinates are unchanged; new ids follow the largest
    existing id in deterministic (element, edge) order. Midside nodes sit exactly
    at edge midpoints, so the geometry is identical to the linear mesh.
    """
    if mesh.element_type == "C3D10":
        return mesh
    nodes = dict(mesh.nodes)
    next_id = max(nodes) + 1
    edge_node: dict[tuple[int, int], int] = {}
    elements: list[tuple[int, ...]] = []
    edge_order = sorted(_TET10_EDGE_INDEX, key=_TET10_EDGE_INDEX.__getitem__)
    for elem in mesh.elements:
        mids: list[int] = []
        for la, lb in edge_order:
            a, b = elem[la], elem[lb]
            key = (a, b) if a < b else (b, a)
            mid = edge_node.get(key)
            if mid is None:
                mid = next_id
                next_id += 1
                edge_node[key] = mid
                pa, pb = nodes[a], nodes[b]
                nodes[mid] = (0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1]), 0.5 * (pa[2] + pb[2]))
            mids.append(mid)
        elements.append(tuple(elem[:4]) + tuple(mids))
    return TetMesh(nodes=nodes, elements=elements, element_type="C3D10")


def mesh_solid(
    model_path: str | Path,
    *,
    mesh_size_mm: float = 6.0,
    element_type: TetElementType = "C3D10",
) -> TetMesh:
    """Mesh a STEP/STL solid through the existing gmsh path, then optionally promote to C3D10.

    Requires gmsh. Reuses ``simulation_fea._mesh_with_gmsh`` unchanged, so the
    linear mesh is the one every other FEA gate sees; nodes that belong to no
    element are dropped (they would have no solved temperature).
    """
    from .simulation_fea import _mesh_with_gmsh

    raw_nodes, tets = _mesh_with_gmsh(Path(model_path), mesh_size_mm=mesh_size_mm)
    used = {n for tet in tets for n in tet}
    nodes = {nid: xyz for nid, xyz in raw_nodes.items() if nid in used}
    mesh = TetMesh(nodes=nodes, elements=[tuple(t) for t in tets], element_type="C3D4")
    return promote_to_quadratic(mesh) if element_type == "C3D10" else mesh


def boundary_faces(mesh: TetMesh) -> list[SurfaceFace]:
    """Return the free-surface triangles of the mesh (faces owned by exactly one element)."""
    seen: dict[tuple[int, int, int], list[tuple[int, int]]] = {}
    for eid, elem in enumerate(mesh.elements, start=1):
        for face_no, (a, b, c) in enumerate(_TET_FACES, start=1):
            key = tuple(sorted((elem[a], elem[b], elem[c])))
            seen.setdefault(key, []).append((eid, face_no))  # type: ignore[arg-type]

    faces: list[SurfaceFace] = []
    for owners in seen.values():
        if len(owners) != 1:
            continue
        eid, face_no = owners[0]
        elem = mesh.elements[eid - 1]
        la, lb, lc = _TET_FACES[face_no - 1]
        corners = (elem[la], elem[lb], elem[lc])
        pa, pb, pc = (mesh.nodes[n] for n in corners)
        area = 0.5 * _norm(_cross(_sub(pb, pa), _sub(pc, pa)))
        mids: tuple[int, ...] = ()
        if mesh.element_type == "C3D10":
            mids = tuple(
                elem[_TET10_EDGE_INDEX[(min(p, q), max(p, q))]] for p, q in ((la, lb), (lb, lc), (la, lc))
            )
        faces.append(SurfaceFace(eid, face_no, corners, mids, area))
    faces.sort(key=lambda f: (f.element_id, f.face_no))
    return faces


def select_faces(mesh: TetMesh, faces: Sequence[SurfaceFace], region: BoxSelector, *, what: str) -> list[SurfaceFace]:
    """Surface faces whose three corners all lie in ``region``; raises if none do."""
    chosen = [f for f in faces if all(region.contains(mesh.nodes[n]) for n in f.corner_nodes)]
    if not chosen:
        raise ValueError(f"{what}: region selects no surface faces on this geometry")
    return chosen


def select_nodes(mesh: TetMesh, region: BoxSelector, *, what: str) -> list[int]:
    """Node ids inside ``region`` (sorted); raises if there are none."""
    chosen = sorted(nid for nid, xyz in mesh.nodes.items() if region.contains(xyz))
    if not chosen:
        raise ValueError(f"{what}: region selects no nodes on this geometry")
    return chosen


def nearest_node(mesh: TetMesh, point: Sequence[float]) -> tuple[int, float]:
    """Return ``(node_id, distance_mm)`` of the mesh node closest to ``point`` (ties -> lowest id)."""
    best_id, best_d2 = -1, math.inf
    for nid in sorted(mesh.nodes):
        x, y, z = mesh.nodes[nid]
        d2 = (x - point[0]) ** 2 + (y - point[1]) ** 2 + (z - point[2]) ** 2
        if d2 < best_d2:
            best_id, best_d2 = nid, d2
    return best_id, math.sqrt(best_d2)


# --------------------------------------------------------------------------- #
# CalculiX deck writers (pure Python; CI-testable without ccx)                 #
# --------------------------------------------------------------------------- #


def _emit_mesh(lines: list[str], mesh: TetMesh) -> None:
    lines.append("*NODE, NSET=NALL")
    for nid in sorted(mesh.nodes):
        x, y, z = mesh.nodes[nid]
        lines.append(f"{nid}, {x:.6f}, {y:.6f}, {z:.6f}")
    lines.append(f"*ELEMENT, TYPE={mesh.element_type}, ELSET=EALL")
    for eid, elem in enumerate(mesh.elements, start=1):
        lines.append(f"{eid}, " + ", ".join(str(n) for n in elem))


def _emit_nset(lines: list[str], name: str, nids: Sequence[int]) -> None:
    lines.append(f"*NSET, NSET={name}")
    for i in range(0, len(nids), 10):
        lines.append(", ".join(str(n) for n in nids[i : i + 10]))


def write_heat_transfer_deck(
    inp_path: Path,
    mesh: TetMesh,
    material: ThermoMechMaterial,
    case: ThermoMechCase,
) -> dict[str, Any]:
    """Write the step-1 ``*HEAT TRANSFER, STEADY STATE`` deck; return selection diagnostics.

    Heat sources become ``*DFLUX`` on element faces (so the solver integrates them
    consistently), convection becomes ``*FILM``, prescribed temperatures become
    ``*BOUNDARY`` on DOF 11. Fails closed: a region that selects nothing on this
    geometry raises ``ValueError`` rather than silently dropping the condition.
    """
    faces = boundary_faces(mesh)

    fixed_temp: dict[int, float] = {}
    fixed_info: dict[str, Any] = {}
    for bc in case.fixed_temperatures:
        nids = select_nodes(mesh, bc.region, what=f"fixed temperature {bc.name!r}")
        for nid in nids:
            prior = fixed_temp.get(nid)
            if prior is not None and not math.isclose(prior, bc.temperature_c, rel_tol=0.0, abs_tol=1e-9):
                raise ValueError(
                    f"fixed temperature {bc.name!r}: node {nid} is already fixed at {prior} degC"
                )
            fixed_temp[nid] = bc.temperature_c
        fixed_info[bc.name] = {"n_nodes": len(nids), "temperature_c": bc.temperature_c}

    flux: dict[tuple[int, int], float] = {}
    source_info: dict[str, Any] = {}
    total_power_mw = 0.0
    for src in case.heat_sources:
        chosen = select_faces(mesh, faces, src.region, what=f"heat source {src.name!r}")
        area = sum(f.area_mm2 for f in chosen)
        if src.power_w is not None:
            q = src.power_w * _W_TO_MW / area
        else:
            q = float(src.flux_w_m2) * _W_PER_M2_TO_MW_PER_MM2  # type: ignore[arg-type]
        for f in chosen:
            key = (f.element_id, f.face_no)
            flux[key] = flux.get(key, 0.0) + q
        total_power_mw += q * area
        source_info[src.name] = {
            "n_faces": len(chosen),
            "area_mm2": round(area, 6),
            "flux_w_m2": q / _W_PER_M2_TO_MW_PER_MM2,
            "power_w": q * area / _W_TO_MW,
        }

    film: dict[tuple[int, int], tuple[float, float]] = {}
    film_info: dict[str, Any] = {}
    for conv in case.films:
        chosen = select_faces(mesh, faces, conv.region, what=f"film {conv.name!r}")
        sink = case.ambient_c if conv.sink_temperature_c is None else conv.sink_temperature_c
        h = conv.film_coefficient_w_m2k * _W_PER_M2_TO_MW_PER_MM2
        for f in chosen:
            key = (f.element_id, f.face_no)
            if key in film:
                raise ValueError(f"film {conv.name!r}: face {key} already has a film condition")
            film[key] = (sink, h)
        film_info[conv.name] = {
            "n_faces": len(chosen),
            "area_mm2": round(sum(f.area_mm2 for f in chosen), 6),
            "sink_temperature_c": sink,
        }

    lines: list[str] = ["*HEADING", f"MakerBench thermal step 1 (heat transfer) - {case.name}"]
    _emit_mesh(lines, mesh)
    lines.extend(
        [
            "*MATERIAL, NAME=MAT1",
            "*CONDUCTIVITY",
            f"{material.thermal_conductivity_w_mk:.8e}",
            "*DENSITY",
            f"{material.density_kg_m3 * _KG_PER_M3_TO_TONNE_PER_MM3:.8e}",
        ]
    )
    if material.specific_heat_j_kgk is not None:
        lines.extend(["*SPECIFIC HEAT", f"{material.specific_heat_j_kgk * _J_PER_KGK_TO_MJ_PER_TONNEK:.8e}"])
    lines.extend(
        [
            "*SOLID SECTION, ELSET=EALL, MATERIAL=MAT1",
            "*INITIAL CONDITIONS, TYPE=TEMPERATURE",
            f"NALL, {case.ambient_c:.8e}",
            "*STEP",
            "*HEAT TRANSFER, STEADY STATE",
        ]
    )
    if fixed_temp:
        lines.append("*BOUNDARY")
        for nid in sorted(fixed_temp):
            lines.append(f"{nid}, 11, 11, {fixed_temp[nid]:.8e}")
    if flux:
        lines.append("*DFLUX")
        for (eid, face_no), q in sorted(flux.items()):
            lines.append(f"{eid}, S{face_no}, {q:.8e}")
    if film:
        lines.append("*FILM")
        for (eid, face_no), (sink, h) in sorted(film.items()):
            lines.append(f"{eid}, F{face_no}, {sink:.8e}, {h:.8e}")
    lines.extend(["*NODE FILE", "NT", "*END STEP"])
    inp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "element_type": mesh.element_type,
        "n_nodes": len(mesh.nodes),
        "n_elements": len(mesh.elements),
        "n_surface_faces": len(faces),
        "fixed_temperatures": fixed_info,
        "heat_sources": source_info,
        "films": film_info,
        "total_heat_input_w": total_power_mw / _W_TO_MW,
    }


def write_thermal_stress_deck(
    inp_path: Path,
    mesh: TetMesh,
    material: ThermoMechMaterial,
    case: ThermoMechCase,
    nodal_temperatures_c: dict[int, float],
) -> dict[str, Any]:
    """Write the step-2 ``*STATIC`` deck with the step-1 temperatures applied per node.

    Every mesh node must have a finite solved temperature — a missing one raises
    instead of silently staying at the reference temperature (which would hide
    thermal strain). The stress-free state is ``reference_temperature_c``.
    """
    missing = [nid for nid in mesh.nodes if nid not in nodal_temperatures_c]
    if missing:
        raise ValueError(f"{len(missing)} mesh nodes have no solved temperature (first: {sorted(missing)[:5]})")
    bad = [nid for nid in mesh.nodes if not math.isfinite(nodal_temperatures_c[nid])]
    if bad:
        raise ValueError(f"non-finite solved temperature at nodes {sorted(bad)[:5]}")

    constrained: dict[tuple[int, int], str] = {}
    support_info: dict[str, Any] = {}
    for sup in case.supports:
        if sup.region is not None:
            nids = select_nodes(mesh, sup.region, what=f"support {sup.name!r}")
            snap = 0.0
        else:
            nid, snap = nearest_node(mesh, sup.point_mm)  # type: ignore[arg-type]
            if snap > case.max_probe_snap_mm:
                raise ValueError(
                    f"support {sup.name!r}: nearest node is {snap:.3f} mm from the support point "
                    f"(limit {case.max_probe_snap_mm} mm) - no material there"
                )
            nids = [nid]
        for nid in nids:
            for dof in sup.dofs:
                constrained.setdefault((nid, dof), sup.name)
        support_info[sup.name] = {"n_nodes": len(nids), "dofs": list(sup.dofs), "snap_distance_mm": round(snap, 6)}
    if len(constrained) < 6:
        raise ValueError(
            f"supports constrain only {len(constrained)} degrees of freedom; at least 6 are needed "
            "to remove rigid-body motion"
        )

    faces = boundary_faces(mesh)
    nodal_force: dict[int, list[float]] = {}
    load_info: dict[str, Any] = {}
    for load in case.loads:
        chosen = select_faces(mesh, faces, load.region, what=f"load {load.name!r}")
        area = sum(f.area_mm2 for f in chosen)
        for f in chosen:
            # Consistent nodal forces for a uniform traction: corners carry 1/3 each on a
            # linear face; on a quadratic face the corners carry 0 and midsides 1/3 each.
            carriers = f.midside_nodes if mesh.element_type == "C3D10" else f.corner_nodes
            share = f.area_mm2 / area / 3.0
            for nid in carriers:
                acc = nodal_force.setdefault(nid, [0.0, 0.0, 0.0])
                for axis in range(3):
                    acc[axis] += load.force_n[axis] * share
        load_info[load.name] = {"n_faces": len(chosen), "area_mm2": round(area, 6), "force_n": list(load.force_n)}

    lines: list[str] = ["*HEADING", f"MakerBench thermal step 2 (thermal stress) - {case.name}"]
    _emit_mesh(lines, mesh)
    lines.extend(
        [
            "*MATERIAL, NAME=MAT1",
            "*ELASTIC",
            f"{material.youngs_modulus_mpa:.6f}, {material.poissons_ratio:.6f}",
            "*DENSITY",
            f"{material.density_kg_m3 * _KG_PER_M3_TO_TONNE_PER_MM3:.8e}",
            f"*EXPANSION, ZERO={case.reference_temperature_c:.8e}",
            f"{material.thermal_expansion_per_k:.8e}",
            "*SOLID SECTION, ELSET=EALL, MATERIAL=MAT1",
            "*INITIAL CONDITIONS, TYPE=TEMPERATURE",
            f"NALL, {case.reference_temperature_c:.8e}",
            "*BOUNDARY",
        ]
    )
    for nid, dof in sorted(constrained):
        lines.append(f"{nid}, {dof}, {dof}, 0.0")
    lines.extend(["*STEP", "*STATIC", "*TEMPERATURE"])
    for nid in sorted(mesh.nodes):
        lines.append(f"{nid}, {nodal_temperatures_c[nid]:.8e}")
    if nodal_force:
        lines.append("*CLOAD")
        for nid in sorted(nodal_force):
            for axis in range(3):
                value = nodal_force[nid][axis]
                if value != 0.0:
                    lines.append(f"{nid}, {axis + 1}, {value:.8e}")
    accel = _norm(case.accel_g)
    if accel > 0.0:
        dx, dy, dz = (c / accel for c in case.accel_g)
        lines.extend(["*DLOAD", f"EALL, GRAV, {accel * _G_MM_S2:.6f}, {dx:.8f}, {dy:.8f}, {dz:.8f}"])
    lines.extend(["*NODE FILE", "U, NT", "*EL FILE", "S", "*END STEP"])
    inp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "element_type": mesh.element_type,
        "reference_temperature_c": case.reference_temperature_c,
        "n_constrained_dofs": len(constrained),
        "supports": support_info,
        "loads": load_info,
    }


# --------------------------------------------------------------------------- #
# .frd parsing (pure Python)                                                   #
# --------------------------------------------------------------------------- #

# A 3-digit exponent overflows the E12.5 field and Fortran drops the "E": 1.00000-100.
_FRD_NO_E_RE = re.compile(r"^([+-]?\d\.\d+)([+-]\d{3})$")


def _frd_float(field: str) -> float:
    token = field.strip()
    m = _FRD_NO_E_RE.match(token)
    if m:
        token = f"{m.group(1)}E{m.group(2)}"
    return float(token)


def _parse_frd_result_block(text: str, block_name: str, n_components: int) -> dict[int, tuple[float, ...]]:
    """Read one named nodal result block from an ASCII ``.frd`` (fixed-width records).

    If the block occurs more than once (several increments) the last one wins.
    """
    out: dict[int, tuple[float, ...]] = {}
    active = False
    for line in text.splitlines():
        if line.startswith(" -4"):
            parts = line.split()
            active = len(parts) >= 2 and parts[1].upper() == block_name
            if active:
                out = {}
            continue
        if line.startswith(" -3"):
            active = False
            continue
        if not active or not line.startswith(" -1"):
            continue
        node_str = line[3:13].strip()
        if not node_str.isdigit():
            continue
        body = line[13:]
        if len(body) < 12 * n_components:
            raise ValueError(f"truncated {block_name} record for node {node_str}")
        out[int(node_str)] = tuple(_frd_float(body[12 * i : 12 * (i + 1)]) for i in range(n_components))
    return out


def parse_frd_nodal_temperatures(text: str) -> dict[int, float]:
    """Parse nodal temperatures (the ``NDTEMP`` block written by ``*NODE FILE`` / ``NT``)."""
    return {nid: vals[0] for nid, vals in _parse_frd_result_block(text, "NDTEMP", 1).items()}


def parse_frd_displacement_vectors(text: str) -> dict[int, Vec3]:
    """Parse nodal displacement vectors in mm (the ``DISP`` block written by ``U``)."""
    return {
        nid: (vals[0], vals[1], vals[2]) for nid, vals in _parse_frd_result_block(text, "DISP", 3).items()
    }


# --------------------------------------------------------------------------- #
# Probes (shape-function interpolation)                                        #
# --------------------------------------------------------------------------- #


def _barycentric(point: Sequence[float], p0: Vec3, p1: Vec3, p2: Vec3, p3: Vec3) -> Optional[tuple[float, float, float, float]]:
    vol = _tet_signed_volume(p0, p1, p2, p3)
    if vol == 0.0:
        return None
    l0 = _tet_signed_volume(point, p1, p2, p3) / vol  # type: ignore[arg-type]
    l1 = _tet_signed_volume(p0, point, p2, p3) / vol  # type: ignore[arg-type]
    l2 = _tet_signed_volume(p0, p1, point, p3) / vol  # type: ignore[arg-type]
    return l0, l1, l2, 1.0 - l0 - l1 - l2


def _shape_weights(mesh: TetMesh, elem: tuple[int, ...], lam: Sequence[float]) -> dict[int, float]:
    if mesh.element_type == "C3D4":
        return {elem[i]: lam[i] for i in range(4)}
    weights = {elem[i]: lam[i] * (2.0 * lam[i] - 1.0) for i in range(4)}
    for (a, b), idx in _TET10_EDGE_INDEX.items():
        weights[elem[idx]] = 4.0 * lam[a] * lam[b]
    return weights


def locate_probe(mesh: TetMesh, point: Sequence[float], *, max_snap_mm: float) -> dict[str, Any]:
    """Locate ``point`` in the mesh and return interpolation weights.

    Returns ``{"method": "shape_function", "element_id", "weights": {node: w}}`` when
    the point is inside (or on the boundary of) an element; otherwise falls back to
    ``{"method": "nearest_node", ...}`` if a node lies within ``max_snap_mm``;
    otherwise raises ``ValueError``.
    """
    best: Optional[tuple[float, int, tuple[float, float, float, float]]] = None
    for eid, elem in enumerate(mesh.elements, start=1):
        p0, p1, p2, p3 = (mesh.nodes[n] for n in elem[:4])
        lo = [min(p[a] for p in (p0, p1, p2, p3)) for a in range(3)]
        hi = [max(p[a] for p in (p0, p1, p2, p3)) for a in range(3)]
        if any(point[a] < lo[a] - _SELECT_TOL_MM or point[a] > hi[a] + _SELECT_TOL_MM for a in range(3)):
            continue
        lam = _barycentric(point, p0, p1, p2, p3)
        if lam is None:
            continue
        worst = min(lam)
        if best is None or worst > best[0]:
            best = (worst, eid, lam)
    if best is not None and best[0] >= -_INSIDE_TOL:
        _, eid, lam = best
        clipped = [max(0.0, v) for v in lam]
        total = sum(clipped)
        lam_n = [v / total for v in clipped]
        return {
            "method": "shape_function",
            "element_id": eid,
            "snap_distance_mm": 0.0,
            "weights": _shape_weights(mesh, mesh.elements[eid - 1], lam_n),
        }
    nid, dist = nearest_node(mesh, point)
    if dist > max_snap_mm:
        raise ValueError(
            f"probe at {tuple(point)} is outside the part: nearest node is {dist:.3f} mm away "
            f"(limit {max_snap_mm} mm)"
        )
    return {"method": "nearest_node", "node_id": nid, "snap_distance_mm": dist, "weights": {nid: 1.0}}


def evaluate_probes(
    mesh: TetMesh,
    case: ThermoMechCase,
    nodal_temperatures_c: dict[int, float],
    nodal_displacements_mm: dict[int, Vec3],
) -> dict[str, dict[str, Any]]:
    """Temperature and displacement vector at every probe of ``case``."""
    out: dict[str, dict[str, Any]] = {}
    for probe in case.probes:
        loc = locate_probe(mesh, probe.position_mm, max_snap_mm=case.max_probe_snap_mm)
        weights: dict[int, float] = loc["weights"]
        temp = sum(w * nodal_temperatures_c[n] for n, w in weights.items())
        disp = [sum(w * nodal_displacements_mm[n][axis] for n, w in weights.items()) for axis in range(3)]
        out[probe.name] = {
            "position_mm": list(probe.position_mm),
            "method": loc["method"],
            "snap_distance_mm": round(float(loc["snap_distance_mm"]), 6),
            "temperature_c": temp,
            "temperature_rise_c": temp - case.reference_temperature_c,
            "displacement_mm": disp,
            "displacement_magnitude_mm": _norm(disp),
        }
    return out


# --------------------------------------------------------------------------- #
# Fiducial rigid-motion fit (pure Python + numpy)                              #
# --------------------------------------------------------------------------- #


def fiducial_rigid_motion(
    positions_mm: Sequence[Sequence[float]],
    displacements_mm: Sequence[Sequence[float]],
    *,
    datum_displacement_mm: Sequence[float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Reduce fiducial displacements to a rigid translation and tilt of their plane.

    ``positions_mm`` are the undeformed fiducial positions (three or more, not
    collinear); ``displacements_mm`` their displacement vectors. Every displacement
    is first made relative to the base datum by subtracting ``datum_displacement_mm``.

    Small-angle model, about the fiducial centroid ``c``::

        u_i  ~=  t + theta x (p_i - c)

    * ``translation_mm`` — ``t``, the mean relative displacement (motion of the centroid).
    * ``tilt_vector_rad`` — the part of ``theta`` lying in the fiducial plane: the
      least-squares best-fit plane through the out-of-plane displacements (exact for
      three fiducials). **Right-hand rule**: the plane normal moves by
      ``tilt_vector x normal``. For fiducials in the XY plane, a positive tilt about
      +Y lowers the +X side (``u_z = -theta_y * x``) and a positive tilt about +X
      raises the +Y side (``u_z = +theta_x * y``).
    * ``tilt_rad`` — magnitude of the tilt vector (angle between old and new normals).
    * ``spin_rad`` — rotation about the plane normal (least squares on in-plane motion).
    * ``residual_rms_mm`` — what the rigid fit does not explain (e.g. the fiducial
      pattern growing thermally); never folded into tilt or translation.

    Valid for small rotations (well under ~1 degree), which is the regime of thermal drift.
    """
    import numpy as np

    pts = np.asarray(positions_mm, dtype=float)
    disp = np.asarray(displacements_mm, dtype=float)
    if pts.ndim != 2 or pts.shape[1] != 3 or pts.shape != disp.shape or pts.shape[0] < 3:
        raise ValueError("need matching (n >= 3, 3) arrays of fiducial positions and displacements")
    if not (np.all(np.isfinite(pts)) and np.all(np.isfinite(disp))):
        raise ValueError("fiducial positions and displacements must be finite")
    rel = disp - np.asarray(datum_displacement_mm, dtype=float).reshape(1, 3)

    centroid = pts.mean(axis=0)
    r = pts - centroid
    _, sing, vt = np.linalg.svd(r)
    span = float(sing[0])
    if span <= 0.0 or sing[1] / span < 1.0e-6:
        raise ValueError("fiducials are collinear; a tilt is undefined")
    if pts.shape[0] > 3 and sing[2] / span > 1.0e-3:
        raise ValueError("fiducials are not coplanar")
    e1, e2 = vt[0], vt[1]
    normal = np.cross(e1, e2)
    normal /= np.linalg.norm(normal)
    # Deterministic orientation: the normal points to the positive side of its dominant axis.
    dominant = int(np.argmax(np.abs(normal)))
    if normal[dominant] < 0.0:
        normal, e2 = -normal, -e2

    translation = rel.mean(axis=0)
    dev = rel - translation

    # Out-of-plane: w_i = theta . (r_i x n), with theta = a*e1 + b*e2 in the plane.
    w = dev @ normal
    rxn = np.cross(r, normal)
    design_tilt = np.column_stack([rxn @ e1, rxn @ e2])
    (a, b), *_ = np.linalg.lstsq(design_tilt, w, rcond=None)
    tilt_vec = a * e1 + b * e2

    # In-plane: dev_inplane_i = spin * (n x r_i).
    nxr = np.cross(normal, r)
    dev_in = dev - np.outer(w, normal)
    denom = float(np.sum(nxr * nxr))
    spin = float(np.sum(dev_in * nxr) / denom)

    theta = tilt_vec + spin * normal
    residual = dev - np.cross(theta, r)
    return {
        "translation_mm": [float(v) for v in translation],
        "tilt_vector_rad": [float(v) for v in tilt_vec],
        "tilt_rad": float(np.linalg.norm(tilt_vec)),
        "tilt_arcsec": float(np.linalg.norm(tilt_vec)) * 180.0 / math.pi * 3600.0,
        "spin_rad": spin,
        "plane_normal": [float(v) + 0.0 for v in normal],
        "centroid_mm": [float(v) for v in centroid],
        "residual_rms_mm": float(np.sqrt(np.mean(np.sum(residual * residual, axis=1)))),
        "n_fiducials": int(pts.shape[0]),
    }


# --------------------------------------------------------------------------- #
# Solve (optional-local: needs CalculiX, and gmsh unless a mesh is supplied)   #
# --------------------------------------------------------------------------- #


def _run_ccx(job_dir: Path, job_name: str, *, ccx_binary: str, timeout_s: int) -> str:
    env = dict(os.environ)
    # Single-threaded by default: multithreaded ccx runs are not bit-reproducible.
    env.setdefault("OMP_NUM_THREADS", "1")
    res = subprocess.run(
        [ccx_binary, "-i", job_name],
        cwd=str(job_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    frd = job_dir / f"{job_name}.frd"
    if res.returncode != 0 or "*ERROR" in res.stdout or not frd.is_file():
        tail = (res.stderr or res.stdout)[-1200:]
        raise RuntimeError(f"CalculiX failed on {job_name!r} (rc={res.returncode}): {tail}")
    return frd.read_text(encoding="utf-8", errors="replace")


def solve_thermo_mechanical(
    model_path: str | Path | None,
    material: ThermoMechMaterial,
    case: ThermoMechCase,
    *,
    mesh: Optional[TetMesh] = None,
    ccx_binary: str = "ccx",
    mesh_size_mm: float = 6.0,
    element_type: TetElementType = "C3D10",
    timeout_s: int = 300,
    work_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Run the sequential heat-transfer -> thermal-stress solve and read the probes.

    Pass either ``model_path`` (STEP/STL, meshed through the existing gmsh path) or
    a ready ``mesh``. When the solver stack is missing the result is
    ``{"status": "unavailable", "available": False, "reason": ...}`` — callers must
    turn that into a ``skipped`` gate, never a pass.

    Solved result keys: ``thermal`` (``max_temperature_c``, ``min_temperature_c``,
    ``total_heat_input_w``), ``structural`` (``max_displacement_mm``), ``probes``
    (see :func:`evaluate_probes`), ``units`` and ``diagnostics``. Raises
    ``ValueError`` for a case that cannot be applied to this geometry and
    ``RuntimeError`` when CalculiX fails.
    """
    if (model_path is None) == (mesh is None):
        raise ValueError("give exactly one of model_path or mesh")
    availability = solver_availability(ccx_binary=ccx_binary)
    usable = availability.calculix and (mesh is not None or availability.gmsh)
    if not usable:
        return {
            "status": "unavailable",
            "available": False,
            "profile": PROFILE_NAME,
            "reason": availability.reason or "CalculiX / gmsh not installed",
            "path": str(model_path) if model_path is not None else None,
        }

    if mesh is None:
        model_file = Path(model_path).resolve()  # type: ignore[arg-type]
        if not model_file.is_file():
            raise FileNotFoundError(f"thermal model not found: {model_file}")
        mesh = mesh_solid(model_file, mesh_size_mm=mesh_size_mm, element_type=element_type)

    with tempfile.TemporaryDirectory(prefix="mb_ccx_thermal_") as tmp:
        job_dir = Path(work_dir) if work_dir is not None else Path(tmp)
        job_dir.mkdir(parents=True, exist_ok=True)

        heat_info = write_heat_transfer_deck(job_dir / "heat.inp", mesh, material, case)
        temps = parse_frd_nodal_temperatures(
            _run_ccx(job_dir, "heat", ccx_binary=ccx_binary, timeout_s=timeout_s)
        )
        stress_info = write_thermal_stress_deck(job_dir / "stress.inp", mesh, material, case, temps)
        disps = parse_frd_displacement_vectors(
            _run_ccx(job_dir, "stress", ccx_binary=ccx_binary, timeout_s=timeout_s)
        )

    missing = [nid for nid in mesh.nodes if nid not in disps]
    if missing:
        raise RuntimeError(f"CalculiX returned no displacement for {len(missing)} nodes")
    node_temps = [temps[nid] for nid in mesh.nodes]
    magnitudes = [_norm(disps[nid]) for nid in mesh.nodes]
    if not all(math.isfinite(v) for v in node_temps + magnitudes):
        raise RuntimeError("CalculiX returned non-finite temperatures or displacements")

    return {
        "status": "solved",
        "available": True,
        "profile": PROFILE_NAME,
        "path": str(model_path) if model_path is not None else None,
        "units": {"length": "mm", "temperature": "degC", "displacement": "mm", "power": "W"},
        "thermal": {
            "max_temperature_c": max(node_temps),
            "min_temperature_c": min(node_temps),
            "total_heat_input_w": heat_info["total_heat_input_w"],
        },
        "structural": {"max_displacement_mm": max(magnitudes)},
        "probes": evaluate_probes(mesh, case, temps, disps),
        "diagnostics": {"heat_transfer": heat_info, "thermal_stress": stress_info},
    }
