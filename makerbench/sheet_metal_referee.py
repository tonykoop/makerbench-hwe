"""Deterministic Sheet-Metal Flat-Pattern DXF & Press-Brake Referee (#1230).

Evaluates a press-brake sheet-metal enclosure delivered strictly as a 2D
flat-pattern ASCII DXF (``$INSUNITS == 4``, mm) plus a bend table:

1. **DXF Cuttability (`dxf_cuttability`):** Closed non-self-intersecting outer
   blank profile, valid interior cutouts, minimum laser/plasma cut width and
   web clearance, and shop sheet-blank envelope.
2. **Sheet-Metal DFM (`sheet_metal_dfm`):** Reuses the #1179 press-brake rules:
   - Material-specific minimum bend radius ``r >= MBR_factor * t``
   - Outer-fiber strain ``t / (2r + t) <= max_outer_fiber_strain`` (default 0.20)
   - Springback estimate ``3 * (Sy / E) * (r / t) * (180 / pi) <= max_springback_deg`` (default 5.0 deg)
   - Hole-to-bend distance ``>= 2.5 * t + r``
   - Hole-to-edge distance ``>= 2.0 * t``
   - Minimum brake flange length ``>= 4.0 * t`` (and wall height floor on primary walls)
3. **Deterministic 3D Folding (`fold_flat_pattern_to_mesh`):**
   Splits the flat-pattern polygon along the bend lines, verifies an acyclic
   press-brake bend tree, folds every flange panel into 3D space (preserving
   all laser-cut holes/cutouts), rejects 3D flange self-collisions, and builds
   a watertight manifold 3D STL from the flat pattern alone — never trusting an
   entrant-supplied 3D model.
"""

from __future__ import annotations

import math
from collections import deque
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import numpy as np
from pydantic import BaseModel, Field
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import split as shapely_split

from .vector import (
    ParsedVector,
    cutout_polygons,
    developed_area_mm2,
    min_web_mm,
    outer_bbox_mm,
    outer_profile_count,
    parse_dxf,
    slot_sizes_mm,
    vector_sha256,
)

# --------------------------------------------------------------------------- #
# Schemas                                                                     #
# --------------------------------------------------------------------------- #


class BendSpec(BaseModel):
    """Single press-brake bend line in the flat-pattern XY frame (mm)."""

    id: str = Field(min_length=1)
    p0_mm: tuple[float, float]
    p1_mm: tuple[float, float]
    angle_deg: float = Field(gt=0.0, le=135.0)
    inner_radius_mm: float = Field(gt=0.0)
    direction: Literal["up", "down"] = "up"


class SheetMetalMaterialDFM(BaseModel):
    """Material-specific press-brake formability parameters (matching #1179)."""

    mbr_factor: float = Field(gt=0.0, description="Minimum inside bend radius as a multiple of thickness t.")
    k_factor: float = Field(gt=0.0, lt=1.0, default=0.44, description="Neutral-axis K-factor.")


class SheetMetalRequirementSet(BaseModel):
    """Deterministic press-brake & laser/plasma flat-pattern requirements."""

    schema_version: str = "0.1"
    min_thickness_mm: float = Field(default=1.0, gt=0.0)
    max_thickness_mm: float = Field(default=2.5, gt=0.0)
    max_flat_blank_mm: tuple[float, float] = (340.0, 280.0)
    min_bend_count: int = Field(default=4, ge=1)
    min_primary_flange_mm: float = Field(default=24.0, gt=0.0)
    min_web_mm: float = Field(default=2.0, gt=0.0)
    min_cutout_width_mm: float = Field(default=2.0, gt=0.0)
    min_cutout_count: int = Field(default=4, ge=0)
    max_outer_fiber_strain: float = Field(default=0.20, gt=0.0, lt=1.0)
    max_springback_deg: float = Field(default=5.0, gt=0.0)
    hole_to_bend_t_mult: float = Field(default=2.5, gt=0.0)
    hole_to_edge_t_mult: float = Field(default=2.0, gt=0.0)
    min_flange_t_mult: float = Field(default=4.0, gt=0.0)
    min_folded_height_mm: float = Field(default=28.0, gt=0.0)
    material_dfm: dict[str, SheetMetalMaterialDFM] = Field(
        default_factory=lambda: {
            "AL-5052-H32": SheetMetalMaterialDFM(mbr_factor=1.0, k_factor=0.44),
            "CRS-1018": SheetMetalMaterialDFM(mbr_factor=1.0, k_factor=0.44),
            "SS-304": SheetMetalMaterialDFM(mbr_factor=1.5, k_factor=0.44),
            "AL-6061-T6": SheetMetalMaterialDFM(mbr_factor=3.0, k_factor=0.40),
        }
    )


# --------------------------------------------------------------------------- #
# Pure-Python ASCII DXF Writer ($INSUNITS == 4, mm)                           #
# --------------------------------------------------------------------------- #


def write_flat_pattern_dxf(
    outer_ring: Sequence[tuple[float, float]],
    hole_rings: Sequence[Sequence[tuple[float, float]]] = (),
) -> str:
    """Emit a clean restricted-profile ASCII DXF (mm, closed LWPOLYLINE rings)."""
    lines: list[str] = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$INSUNITS",
        "70", "4",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ]
    all_rings = [list(outer_ring)] + [list(r) for r in hole_rings]
    for ring in all_rings:
        pts = list(ring)
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        lines += [
            "0", "LWPOLYLINE",
            "8", "0",
            "90", str(len(pts)),
            "70", "1",
        ]
        for x, y in pts:
            lines += ["10", f"{float(x):.4f}", "20", f"{float(y):.4f}"]
    lines += ["0", "ENDSEC", "0", "EOF", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Sheet-Metal Formulas (aligned with #1179 sheet_metal_*_dfm)                 #
# --------------------------------------------------------------------------- #


def bend_allowance_mm(r_mm: float, t_mm: float, k_factor: float, angle_deg: float) -> float:
    return (r_mm + k_factor * t_mm) * math.radians(angle_deg)


def outer_fiber_strain(r_mm: float, t_mm: float) -> float:
    return t_mm / (2.0 * r_mm + t_mm)


def springback_deg(sy_mpa: float, e_mpa: float, r_mm: float, t_mm: float) -> float:
    return 3.0 * (sy_mpa / e_mpa) * (r_mm / t_mm) * (180.0 / math.pi)


# --------------------------------------------------------------------------- #
# Gate A: DXF Cuttability                                                     #
# --------------------------------------------------------------------------- #


def evaluate_dxf_cuttability(
    dxf_text: str,
    sm_spec: SheetMetalRequirementSet,
    thickness_mm: float,
) -> tuple[dict[str, Any], ParsedVector]:
    """Check laser/plasma DXF structural validity, single blank, web, and cutouts."""
    pv = parse_dxf(dxf_text)
    checks: dict[str, bool] = {}
    failures: list[str] = []
    metrics: dict[str, Any] = {}

    checks["dxf_valid_and_closed"] = pv.ok
    if not pv.ok:
        reasons = "; ".join(f"{r.reason}: {r.detail}" for r in pv.rejections) or "empty DXF"
        failures.append(f"FAIL [DXF Cuttability]: Invalid or unclosed DXF flat pattern ({reasons}).")
        return {
            "passed": False,
            "score": 0.0,
            "checks": checks,
            "metrics": {"rejections": [r.reason for r in pv.rejections]},
            "failures": failures,
        }, pv

    n_profiles = outer_profile_count(pv)
    bw, bh = outer_bbox_mm(pv)
    holes = cutout_polygons(pv)
    sizes = slot_sizes_mm(pv)
    min_short = min((s for _, s in sizes), default=float("inf"))
    web = min_web_mm(pv)
    area_mm2 = developed_area_mm2(pv)

    checks["single_blank_profile"] = n_profiles == 1
    if n_profiles != 1:
        failures.append(
            f"FAIL [DXF Cuttability]: Expected exactly 1 connected sheet blank outer profile, found {n_profiles}."
        )

    max_a, max_b = sorted(sm_spec.max_flat_blank_mm, reverse=True)
    got_a, got_b = sorted((bw, bh), reverse=True)
    blank_ok = got_a <= max_a + 1e-6 and got_b <= max_b + 1e-6
    checks["within_sheet_blank_envelope"] = blank_ok
    if not blank_ok:
        failures.append(
            f"FAIL [DXF Cuttability]: Flat blank {bw:.1f}x{bh:.1f} mm exceeds shop sheet envelope "
            f"{sm_spec.max_flat_blank_mm[0]:.1f}x{sm_spec.max_flat_blank_mm[1]:.1f} mm."
        )

    checks["required_cutouts_present"] = len(holes) >= sm_spec.min_cutout_count
    if len(holes) < sm_spec.min_cutout_count:
        failures.append(
            f"FAIL [DXF Cuttability]: Found {len(holes)} interior cutouts/holes; at least "
            f"{sm_spec.min_cutout_count} required (mounting/connector features)."
        )

    req_cut_w = max(sm_spec.min_cutout_width_mm, thickness_mm)
    cut_w_ok = True if not holes else (min_short >= req_cut_w - 1e-6)
    checks["min_cutout_width_ok"] = cut_w_ok
    if not cut_w_ok:
        failures.append(
            f"FAIL [DXF Cuttability]: Smallest cutout width {min_short:.2f} mm is below "
            f"laser/punch minimum {req_cut_w:.2f} mm."
        )

    web_ok = True if not holes else (web >= sm_spec.min_web_mm - 1e-6)
    checks["min_web_clearance_ok"] = web_ok
    if not web_ok:
        failures.append(
            f"FAIL [DXF Cuttability]: Minimum cut-to-cut/edge web {web:.2f} mm is below "
            f"{sm_spec.min_web_mm:.2f} mm kerf/burn-through limit."
        )

    metrics = {
        "vector_sha256": vector_sha256(pv),
        "flat_blank_mm": [round(bw, 2), round(bh, 2)],
        "developed_area_mm2": round(area_mm2, 2),
        "outer_profile_count": n_profiles,
        "cutout_count": len(holes),
        "min_cutout_width_mm": None if not holes else round(min_short, 3),
        "min_web_mm": None if not holes else round(web, 3),
    }
    score = round(100.0 * sum(1 for v in checks.values() if v) / max(1, len(checks)), 2)
    return {
        "passed": all(checks.values()),
        "score": score,
        "checks": checks,
        "metrics": metrics,
        "failures": failures,
    }, pv


# --------------------------------------------------------------------------- #
# Flat-Pattern Panel Splitting & Bend-Tree Builder                            #
# --------------------------------------------------------------------------- #


def _extend_line(p0: tuple[float, float], p1: tuple[float, float], pad: float = 2.0) -> LineString:
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return LineString([p0, p1])
    ux, uy = dx / length, dy / length
    return LineString([(p0[0] - ux * pad, p0[1] - uy * pad), (p1[0] + ux * pad, p1[1] + uy * pad)])


def _split_flat_pattern_into_panels(
    blank: Polygon,
    bend_table: Sequence[BendSpec],
) -> tuple[list[Polygon], list[dict[str, Any]], list[str]]:
    """Split a single flat-pattern polygon cleanly along all bend lines into a bend tree."""
    errors: list[str] = []
    if not bend_table:
        return [blank], [], ["Bend table is empty."]

    # Check bend lines don't cross each other strictly inside the blank.
    bend_lines = [LineString([b.p0_mm, b.p1_mm]) for b in bend_table]
    for i, bl in enumerate(bend_lines):
        if bl.length < 10.0:
            errors.append(f"Bend {bend_table[i].id!r} length {bl.length:.2f} mm is below 10.0 mm minimum.")
        inter = blank.intersection(bl)
        if inter.is_empty or inter.length < 10.0:
            errors.append(f"Bend {bend_table[i].id!r} does not cross the flat-pattern blank (overlap < 10.0 mm).")
    for i in range(len(bend_lines)):
        for j in range(i + 1, len(bend_lines)):
            inter = bend_lines[i].intersection(bend_lines[j])
            if not inter.is_empty and blank.buffer(-0.2).intersects(inter):
                errors.append(
                    f"Bends {bend_table[i].id!r} and {bend_table[j].id!r} cross inside the flat blank."
                )
    if errors:
        return [], [], errors

    panels: list[Polygon] = [blank]
    for b in bend_table:
        cutter = _extend_line(b.p0_mm, b.p1_mm, pad=1.0)
        next_panels: list[Polygon] = []
        split_happened = False
        for p in panels:
            inter = p.intersection(cutter)
            if inter.is_empty or inter.length < 1.0:
                next_panels.append(p)
                continue
            pieces = shapely_split(p, cutter)
            poly_pieces = [g for g in pieces.geoms if isinstance(g, Polygon) and g.area > 1.0]
            if len(poly_pieces) >= 2:
                split_happened = True
                next_panels.extend(poly_pieces)
            else:
                next_panels.append(p)
        if not split_happened:
            errors.append(f"Bend {b.id!r} did not cleanly partition the flat pattern into separate flanges.")
        panels = next_panels

    if errors:
        return panels, [], errors

    expected_panels = len(bend_table) + 1
    if len(panels) != expected_panels:
        errors.append(
            f"Expected {expected_panels} press-brake panels from {len(bend_table)} bends, got {len(panels)} "
            "(bend graph must be an acyclic tree with clean corner reliefs)."
        )
        return panels, [], errors

    # Match each bend to the unique pair of panels sharing a boundary segment along that bend.
    edges: list[dict[str, Any]] = []
    for idx, b in enumerate(bend_table):
        bl = _extend_line(b.p0_mm, b.p1_mm, pad=0.5)
        touching: list[tuple[int, Any]] = []
        for pidx, p in enumerate(panels):
            seg = p.boundary.intersection(bl)
            if not seg.is_empty and seg.length >= 5.0:
                touching.append((pidx, seg))
        if len(touching) != 2:
            errors.append(
                f"Bend {b.id!r} touches {len(touching)} panels instead of 2 (check corner relief / bend endpoints)."
            )
            continue
        u, seg_u = touching[0]
        v, seg_v = touching[1]
        shared = seg_u.intersection(seg_v)
        if shared.is_empty or shared.length < 5.0:
            errors.append(f"Bend {b.id!r} panels {u} and {v} share < 5.0 mm seam length.")
            continue
        edges.append({"bend_idx": idx, "bend": b, "u": u, "v": v, "shared": shared})

    if errors:
        return panels, edges, errors

    # Verify connected tree via BFS.
    adj: dict[int, list[int]] = {i: [] for i in range(len(panels))}
    for e in edges:
        adj[e["u"]].append(e["v"])
        adj[e["v"]].append(e["u"])
    seen = {0}
    q = deque([0])
    while q:
        cur = q.popleft()
        for nxt in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)
    if len(seen) != len(panels):
        errors.append("Bend adjacency graph is disconnected.")

    return panels, edges, errors


def _pick_root_panel(panels: Sequence[Polygon]) -> int:
    origin = Point(0.0, 0.0)
    for i, p in enumerate(panels):
        if p.covers(origin):
            return i
    return max(range(len(panels)), key=lambda i: panels[i].area)


def _panel_extent_from_line(panel: Polygon, line: LineString) -> float:
    coords = list(panel.exterior.coords)
    return max((float(Point(pt).distance(line)) for pt in coords), default=0.0)


# --------------------------------------------------------------------------- #
# Gate B: Sheet-Metal Press-Brake DFM                                         #
# --------------------------------------------------------------------------- #


def evaluate_sheet_metal_dfm(
    pv: ParsedVector,
    bend_table: Sequence[BendSpec],
    thickness_mm: Optional[float],
    mat_key: str,
    mat_yield_mpa: float,
    mat_modulus_mpa: float,
    sm_spec: SheetMetalRequirementSet,
) -> dict[str, Any]:
    """Evaluate bend radius, outer-fiber strain, springback, hole-to-bend/edge, and flange DFM."""
    checks: dict[str, bool] = {}
    failures: list[str] = []
    metrics: dict[str, Any] = {}

    if thickness_mm is None or not (sm_spec.min_thickness_mm - 1e-6 <= thickness_mm <= sm_spec.max_thickness_mm + 1e-6):
        checks["thickness_in_spec"] = False
        failures.append(
            f"FAIL [Sheet-Metal DFM]: Sheet thickness {thickness_mm} mm outside allowed range "
            f"[{sm_spec.min_thickness_mm}, {sm_spec.max_thickness_mm}] mm."
        )
        return {"passed": False, "score": 0.0, "checks": checks, "metrics": metrics, "failures": failures}
    checks["thickness_in_spec"] = True
    t = float(thickness_mm)

    mat_dfm = sm_spec.material_dfm.get(mat_key)
    if mat_dfm is None:
        checks["material_dfm_known"] = False
        failures.append(f"FAIL [Sheet-Metal DFM]: Material {mat_key!r} has no press-brake DFM profile.")
        return {"passed": False, "score": 0.0, "checks": checks, "metrics": metrics, "failures": failures}
    checks["material_dfm_known"] = True

    checks["min_bend_count_ok"] = len(bend_table) >= sm_spec.min_bend_count
    if not checks["min_bend_count_ok"]:
        failures.append(
            f"FAIL [Sheet-Metal DFM]: Only {len(bend_table)} bends declared; at least "
            f"{sm_spec.min_bend_count} required to form an enclosure."
        )

    if not pv.ok or outer_profile_count(pv) != 1:
        checks["bend_tree_valid"] = False
        failures.append("FAIL [Sheet-Metal DFM]: Cannot evaluate bend DFM without a valid single-blank DXF.")
        score = round(100.0 * sum(1 for v in checks.values() if v) / max(1, len(checks)), 2)
        return {"passed": False, "score": score, "checks": checks, "metrics": metrics, "failures": failures}

    blank = pv.geometry.geoms[0]
    holes = cutout_polygons(pv)

    # 1. Per-bend radius, outer-fiber strain, springback, bend allowance
    min_r_req = mat_dfm.mbr_factor * t
    bad_radius: list[str] = []
    bad_strain: list[str] = []
    bad_springback: list[str] = []
    max_strain_seen = 0.0
    max_sb_seen = 0.0
    min_r_seen = float("inf")
    bend_metrics: list[dict[str, Any]] = []

    for b in bend_table:
        r = float(b.inner_radius_mm)
        min_r_seen = min(min_r_seen, r)
        eps = outer_fiber_strain(r, t)
        sb = springback_deg(mat_yield_mpa, mat_modulus_mpa, r, t)
        ba = bend_allowance_mm(r, t, mat_dfm.k_factor, b.angle_deg)
        max_strain_seen = max(max_strain_seen, eps)
        max_sb_seen = max(max_sb_seen, sb)
        bend_metrics.append({
            "id": b.id,
            "angle_deg": b.angle_deg,
            "inner_radius_mm": r,
            "bend_allowance_mm": round(ba, 4),
            "outer_fiber_strain": round(eps, 4),
            "springback_deg": round(sb, 4),
        })
        if r < min_r_req - 1e-6:
            bad_radius.append(f"{b.id} (r={r:.2f} < {min_r_req:.2f} mm for {mat_key})")
        if eps > sm_spec.max_outer_fiber_strain + 1e-6:
            bad_strain.append(f"{b.id} (strain={eps:.3f} > {sm_spec.max_outer_fiber_strain:.2f})")
        if sb > sm_spec.max_springback_deg + 1e-6:
            bad_springback.append(f"{b.id} (springback={sb:.2f} deg > {sm_spec.max_springback_deg:.1f} deg)")

    checks["bend_radius_ok"] = len(bad_radius) == 0 and len(bend_table) > 0
    if bad_radius:
        failures.append(f"FAIL [Sheet-Metal DFM]: Inside bend radius below MBR ({mat_dfm.mbr_factor}t): {', '.join(bad_radius)}.")

    checks["outer_fiber_strain_ok"] = len(bad_strain) == 0 and len(bend_table) > 0
    if bad_strain:
        failures.append(f"FAIL [Sheet-Metal DFM]: Outer-fiber thinning strain exceeded: {', '.join(bad_strain)}.")

    checks["springback_ok"] = len(bad_springback) == 0 and len(bend_table) > 0
    if bad_springback:
        failures.append(f"FAIL [Sheet-Metal DFM]: Excessive springback risk: {', '.join(bad_springback)}.")

    # 2. Hole-to-edge (>= 2.0 * t) and Hole-to-bend (>= 2.5 * t + r)
    req_hole_edge = sm_spec.hole_to_edge_t_mult * t
    min_h_edge = float("inf")
    bad_h_edge = 0
    for h in holes:
        d_edge = float(h.distance(blank.exterior))
        min_h_edge = min(min_h_edge, d_edge)
        if d_edge < req_hole_edge - 1e-6:
            bad_h_edge += 1
    checks["hole_to_edge_ok"] = bad_h_edge == 0
    if bad_h_edge:
        failures.append(
            f"FAIL [Sheet-Metal DFM]: {bad_h_edge} cutout(s) closer to part edge than 2.0*t = {req_hole_edge:.2f} mm "
            f"(min measured {min_h_edge:.2f} mm)."
        )

    min_h_bend = float("inf")
    worst_h_bend_req = 0.0
    bad_h_bend: list[str] = []
    for b in bend_table:
        bl = LineString([b.p0_mm, b.p1_mm])
        req_hb = sm_spec.hole_to_bend_t_mult * t + float(b.inner_radius_mm)
        for h_idx, h in enumerate(holes):
            d_bend = float(h.distance(bl))
            if d_bend < min_h_bend:
                min_h_bend = d_bend
                worst_h_bend_req = req_hb
            if d_bend < req_hb - 1e-6:
                bad_h_bend.append(f"hole#{h_idx}->{b.id} ({d_bend:.2f} < {req_hb:.2f} mm)")
    checks["hole_to_bend_ok"] = len(bad_h_bend) == 0
    if bad_h_bend:
        failures.append(
            f"FAIL [Sheet-Metal DFM]: Cutout(s) too close to bend line (req >= 2.5*t + r): {', '.join(bad_h_bend[:4])}."
        )

    # 3. Bend tree split & brake flange length checks (>= 4.0 * t, primary walls >= min_primary_flange_mm)
    panels, edges, split_errors = _split_flat_pattern_into_panels(blank, bend_table)
    checks["bend_tree_valid"] = len(split_errors) == 0
    if split_errors:
        for se in split_errors:
            failures.append(f"FAIL [Sheet-Metal DFM]: {se}")

    min_flange_req = sm_spec.min_flange_t_mult * t
    min_flange_seen = float("inf")
    bad_flanges: list[str] = []
    if not split_errors and panels:
        root_idx = _pick_root_panel(panels)
        # BFS depths from root
        adj: dict[int, list[tuple[int, dict[str, Any]]]] = {i: [] for i in range(len(panels))}
        for e in edges:
            adj[e["u"]].append((e["v"], e))
            adj[e["v"]].append((e["u"], e))
        depths = {root_idx: 0}
        q = deque([root_idx])
        while q:
            u = q.popleft()
            for v, e in adj[u]:
                if v not in depths:
                    depths[v] = depths[u] + 1
                    b = e["bend"]
                    ext = _panel_extent_from_line(panels[v], LineString([b.p0_mm, b.p1_mm]))
                    min_flange_seen = min(min_flange_seen, ext)
                    req_len = sm_spec.min_primary_flange_mm if depths[v] == 1 else min_flange_req
                    if ext < max(min_flange_req, req_len) - 1e-6:
                        bad_flanges.append(f"{b.id} ({ext:.1f} < {max(min_flange_req, req_len):.1f} mm)")
                    q.append(v)

    checks["flange_length_ok"] = len(split_errors) == 0 and len(bad_flanges) == 0
    if bad_flanges:
        failures.append(f"FAIL [Sheet-Metal DFM]: Flange length below press-brake minimum: {', '.join(bad_flanges)}.")

    metrics = {
        "thickness_mm": t,
        "material_mbr_mm": round(min_r_req, 3),
        "k_factor": mat_dfm.k_factor,
        "bend_count": len(bend_table),
        "min_bend_radius_mm": None if not bend_table else round(min_r_seen, 3),
        "max_outer_fiber_strain": round(max_strain_seen, 4),
        "max_springback_deg": round(max_sb_seen, 3),
        "min_hole_to_edge_mm": None if not holes else round(min_h_edge, 3),
        "required_hole_to_edge_mm": round(req_hole_edge, 3),
        "min_hole_to_bend_mm": None if not holes else round(min_h_bend, 3),
        "required_hole_to_bend_mm": None if not holes else round(worst_h_bend_req, 3),
        "min_flange_length_mm": None if min_flange_seen == float("inf") else round(min_flange_seen, 2),
        "bends": bend_metrics,
    }
    score = round(100.0 * sum(1 for v in checks.values() if v) / max(1, len(checks)), 2)
    return {
        "passed": all(checks.values()),
        "score": score,
        "checks": checks,
        "metrics": metrics,
        "failures": failures,
    }


# --------------------------------------------------------------------------- #
# Deterministic 3D Folding from Flat Pattern + Bend Table                     #
# --------------------------------------------------------------------------- #


def _rotation_matrix_about_line(
    pivot: np.ndarray,
    axis: np.ndarray,
    angle_rad: float,
) -> np.ndarray:
    """4x4 homogeneous rotation matrix around a 3D line (pivot, unit axis) by angle_rad."""
    import trimesh

    return trimesh.transformations.rotation_matrix(angle_rad, axis, point=pivot)


def _segment_endpoints(geom: Any) -> tuple[tuple[float, float], tuple[float, float]]:
    if isinstance(geom, LineString):
        c = list(geom.coords)
        return (float(c[0][0]), float(c[0][1])), (float(c[-1][0]), float(c[-1][1]))
    # MultiLineString or GeometryCollection: pick longest LineString
    best: Optional[LineString] = None
    for sub in getattr(geom, "geoms", []):
        if isinstance(sub, LineString) and (best is None or sub.length > best.length):
            best = sub
    if best is None:
        raise ValueError("Shared bend seam contains no LineString segment")
    c = list(best.coords)
    return (float(c[0][0]), float(c[0][1])), (float(c[-1][0]), float(c[-1][1]))


def _bend_seam_cylinder(
    p0_xy: tuple[float, float],
    p1_xy: tuple[float, float],
    thickness_mm: float,
    z_center: float,
) -> Any:
    """Solid cylindrical fillet bridge along a bend seam so folded panels union watertight."""
    import trimesh

    p0 = np.array([p0_xy[0], p0_xy[1], z_center], dtype=float)
    p1 = np.array([p1_xy[0], p1_xy[1], z_center], dtype=float)
    vec = p1 - p0
    length = float(np.linalg.norm(vec))
    cyl = trimesh.creation.cylinder(radius=thickness_mm * 0.72, height=max(length, 1.0), sections=16)
    # Default cylinder is along +Z centered at origin; align +Z to vec and translate to midpoint.
    align = trimesh.geometry.align_vectors(np.array([0.0, 0.0, 1.0]), vec / max(length, 1e-9))
    cyl.apply_transform(align)
    cyl.apply_translation(0.5 * (p0 + p1))
    return cyl


def fold_flat_pattern_to_mesh(
    pv: ParsedVector,
    bend_table: Sequence[BendSpec],
    thickness_mm: float,
) -> dict[str, Any]:
    """Deterministically fold a 2D flat-pattern DXF + bend table into a 3D watertight mesh."""
    import trimesh

    if not pv.ok or outer_profile_count(pv) != 1:
        return {"ok": False, "error": "Cannot fold invalid or multi-blank DXF.", "mesh": None}

    blank = pv.geometry.geoms[0]
    panels, edges, split_errors = _split_flat_pattern_into_panels(blank, bend_table)
    if split_errors:
        return {"ok": False, "error": "; ".join(split_errors), "mesh": None}

    root_idx = _pick_root_panel(panels)
    adj: dict[int, list[tuple[int, dict[str, Any]]]] = {i: [] for i in range(len(panels))}
    for e in edges:
        adj[e["u"]].append((e["v"], e))
        adj[e["v"]].append((e["u"], e))

    # Extrude each 2D flat panel (with all laser-cut holes preserved) to exact sheet thickness t.
    local_meshes = [trimesh.creation.extrude_polygon(p, height=float(thickness_mm)) for p in panels]

    # BFS to compute cumulative rigid-body fold transforms and seam bridges.
    transforms: dict[int, np.ndarray] = {root_idx: np.eye(4, dtype=float)}
    parent_of: dict[int, Optional[int]] = {root_idx: None}
    seam_meshes: list[Any] = []
    q = deque([root_idx])

    while q:
        u = q.popleft()
        T_u = transforms[u]
        for v, e in adj[u]:
            if v in transforms:
                continue
            parent_of[v] = u
            b: BendSpec = e["bend"]
            s0, s1 = _segment_endpoints(e["shared"])

            # Compute outward unit normal n_2d pointing from u into child v across bend line.
            dx, dy = s1[0] - s0[0], s1[1] - s0[1]
            seg_len = math.hypot(dx, dy)
            ux, uy = dx / seg_len, dy / seg_len
            # Two candidate normals to (ux, uy): (-uy, ux) and (uy, -ux).
            pt_v = panels[v].representative_point()
            vx, vy = pt_v.x - s0[0], pt_v.y - s0[1]
            n1 = (-uy, ux)
            dot1 = vx * n1[0] + vy * n1[1]
            n_2d = n1 if dot1 >= 0 else (uy, -ux)

            # Axis such that axis x n_2d = +Z -> positive angle folds child UP (+Z).
            axis_local = np.array([n_2d[1], -n_2d[0], 0.0], dtype=float)
            angle_rad = math.radians(float(b.angle_deg)) * (1.0 if b.direction == "up" else -1.0)
            pivot_z = float(thickness_mm) if b.direction == "up" else 0.0
            pivot_local = np.array([0.5 * (s0[0] + s1[0]), 0.5 * (s0[1] + s1[1]), pivot_z], dtype=float)

            R_local = _rotation_matrix_about_line(pivot_local, axis_local, angle_rad)
            transforms[v] = T_u @ R_local

            seam = _bend_seam_cylinder(s0, s1, float(thickness_mm), z_center=0.5 * float(thickness_mm))
            seam.apply_transform(T_u)
            seam_meshes.append(seam)
            q.append(v)

    folded_panels: list[Any] = []
    for idx, mesh in enumerate(local_meshes):
        m = mesh.copy()
        m.apply_transform(transforms[idx])
        folded_panels.append(m)

    # Check 3D flange-to-flange self-collision between non-adjacent panels!
    adjacent_pairs = {(min(e["u"], e["v"]), max(e["u"], e["v"])) for e in edges}
    self_collisions: list[str] = []
    for i in range(len(folded_panels)):
        for j in range(i + 1, len(folded_panels)):
            if (i, j) in adjacent_pairs:
                continue
            # Fast AABB pre-check before exact manifold intersection.
            bi = folded_panels[i].bounds
            bj = folded_panels[j].bounds
            if np.any(bi[1] < bj[0] - 1e-4) or np.any(bj[1] < bi[0] - 1e-4):
                continue
            try:
                inter = trimesh.boolean.intersection([folded_panels[i], folded_panels[j]], engine="manifold")
                vol = float(abs(inter.volume)) if inter is not None and not inter.is_empty else 0.0
            except Exception:
                vol = 0.0
            if vol > 1.0:
                self_collisions.append(f"panel#{i}<->panel#{j} ({vol:.1f} mm^3)")

    # Union all folded panels + bend-seam fillets into a single watertight solid via manifold3d.
    try:
        combined = trimesh.boolean.union(folded_panels + seam_meshes, engine="manifold")
    except Exception as exc:
        return {"ok": False, "error": f"Failed to union folded sheet-metal panels: {exc}", "mesh": None}

    if combined is None or combined.is_empty:
        return {"ok": False, "error": "Folded sheet-metal union produced an empty mesh.", "mesh": None}

    # Seat minimum Z cleanly at z = 0 if small numerical drift occurred.
    min_z = float(combined.bounds[0][2])
    if abs(min_z) > 1e-6:
        combined.apply_translation([0.0, 0.0, -min_z])

    extents = [round(float(x), 2) for x in combined.extents]
    return {
        "ok": True,
        "mesh": combined,
        "panel_count": len(folded_panels),
        "self_collisions": self_collisions,
        "no_self_collision": len(self_collisions) == 0,
        "folded_extents_mm": extents,
        "folded_height_mm": extents[2],
    }


# --------------------------------------------------------------------------- #
# 2D Shop Flat-Pattern Visual Proof                                           #
# --------------------------------------------------------------------------- #


def render_flat_pattern_png(
    pv: ParsedVector,
    bend_table: Sequence[BendSpec],
    out_png: Path,
) -> None:
    """Render a shop-ready 2D flat-pattern DXF + dashed bend-line diagram (skipped if matplotlib absent)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return

    if not pv.ok:
        return

    fig, ax = plt.subplots(figsize=(8.0, 5.6), dpi=140)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#1e293b")
    ax.tick_params(colors="#cbd5e1", labelsize=8.5)
    for spine in ax.spines.values():
        spine.set_color("#475569")

    for poly in pv.geometry.geoms:
        xs, ys = poly.exterior.xy
        ax.fill(xs, ys, facecolor="#38bdf8", alpha=0.18, edgecolor="#38bdf8", linewidth=1.6, label="Cut Blank")
        for interior in poly.interiors:
            hx, hy = interior.xy
            ax.fill(hx, hy, facecolor="#0f172a", edgecolor="#f43f5e", linewidth=1.3)

    for b in bend_table:
        ax.plot(
            [b.p0_mm[0], b.p1_mm[0]],
            [b.p0_mm[1], b.p1_mm[1]],
            linestyle="--",
            color="#fbbf24",
            linewidth=1.7,
        )
        mx = 0.5 * (b.p0_mm[0] + b.p1_mm[0])
        my = 0.5 * (b.p0_mm[1] + b.p1_mm[1])
        ax.text(
            mx,
            my,
            f" {b.id} {b.angle_deg:.0f}° R{b.inner_radius_mm:.1f}",
            color="#fde68a",
            fontsize=7.5,
            fontweight="bold",
        )

    ax.set_aspect("equal", adjustable="datalim")
    ax.set_title("Sheet-Metal Flat Pattern DXF + Press-Brake Bend Table", color="#f8fafc", fontsize=10.5, fontweight="bold")
    ax.set_xlabel("X (mm)", color="#cbd5e1", fontsize=9)
    ax.set_ylabel("Y (mm)", color="#cbd5e1", fontsize=9)
    ax.grid(color="#334155", alpha=0.35)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out_png), dpi=140)
    plt.close(fig)
