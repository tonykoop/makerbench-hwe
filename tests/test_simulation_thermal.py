"""Sequential thermo-mechanical solve: deck generation, parsing, probes, rigid-motion fit.

Everything except the ``live`` section is pure Python and runs in public CI. The
live section runs CalculiX against closed-form solutions and is skipped when the
solver is not installed (it is in the Referee Docker image).
"""

from __future__ import annotations

import math
import shutil

import numpy as np
import pytest

from makerbench import simulation_thermal as st
from makerbench.simulation_fea import SolverAvailability, solver_availability
from makerbench.simulation_thermal import (
    BoxSelector,
    ConvectionFilm,
    FixedTemperature,
    HeatSource,
    MechanicalLoad,
    MechanicalSupport,
    ProbePoint,
    TetMesh,
    ThermoMechCase,
    ThermoMechMaterial,
    boundary_faces,
    evaluate_probes,
    fiducial_rigid_motion,
    locate_probe,
    parse_frd_displacement_vectors,
    parse_frd_nodal_temperatures,
    promote_to_quadratic,
    select_faces,
    solve_thermo_mechanical,
    structured_box_mesh,
    write_heat_transfer_deck,
    write_thermal_stress_deck,
)

L, W, H = 100.0, 10.0, 10.0
ALPHA = 2.3e-5
K_W_MK = 167.0
ALU = ThermoMechMaterial(
    name="Al 6061-T6",
    youngs_modulus_mpa=69000.0,
    poissons_ratio=0.33,
    density_kg_m3=2700.0,
    thermal_conductivity_w_mk=K_W_MK,
    thermal_expansion_per_k=ALPHA,
    specific_heat_j_kgk=896.0,
)


def _kinematic(length=L, width=W):
    """3-2-1 mount: removes rigid-body motion without resisting thermal growth."""
    return [
        MechanicalSupport(name="origin", point_mm=(0.0, 0.0, 0.0), dofs=(1, 2, 3)),
        MechanicalSupport(name="x_end", point_mm=(length, 0.0, 0.0), dofs=(2, 3)),
        MechanicalSupport(name="y_end", point_mm=(0.0, width, 0.0), dofs=(3,)),
    ]


def _case(**kw) -> ThermoMechCase:
    kw.setdefault("name", "case")
    kw.setdefault("supports", _kinematic())
    kw.setdefault(
        "fixed_temperatures",
        [FixedTemperature(name="cold", region=BoxSelector(x_max=0.0), temperature_c=20.0)],
    )
    return ThermoMechCase(**kw)


def _section(deck: str, keyword: str) -> list[str]:
    """Data lines following the first card that starts with ``keyword``."""
    lines = deck.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.upper().startswith(keyword.upper()))
    out = []
    for ln in lines[start + 1 :]:
        if ln.startswith("*"):
            break
        out.append(ln)
    return out


# --------------------------------------------------------------------------- #
# Mesh helpers                                                                 #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("element_type", ["C3D4", "C3D10"])
def test_structured_box_mesh_is_conforming_and_positively_oriented(element_type):
    mesh = structured_box_mesh((L, W, H), (4, 2, 3), element_type=element_type)
    vols = [st._tet_signed_volume(*(mesh.nodes[n] for n in e[:4])) for e in mesh.elements]
    assert min(vols) > 0.0
    assert math.isclose(sum(vols), L * W * H, rel_tol=1e-12)
    faces = boundary_faces(mesh)
    # Conforming mesh: the free surface is exactly the box surface, nothing internal leaks out.
    assert math.isclose(sum(f.area_mm2 for f in faces), 2 * (L * W + W * H + L * H), rel_tol=1e-12)
    end = select_faces(mesh, faces, BoxSelector(x_min=L), what="end")
    assert math.isclose(sum(f.area_mm2 for f in end), W * H, rel_tol=1e-12)
    assert all(1 <= f.face_no <= 4 for f in faces)


def test_promote_to_quadratic_adds_edge_midpoints_in_calculix_order():
    lin = structured_box_mesh((L, W, H), (2, 1, 1), element_type="C3D4")
    quad = promote_to_quadratic(lin)
    assert quad.element_type == "C3D10" and len(quad.elements) == len(lin.elements)
    assert {n: quad.nodes[n] for n in lin.nodes} == lin.nodes  # corner nodes untouched
    pairs = [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]  # CalculiX C3D10 nodes 5..10
    for le, qe in zip(lin.elements, quad.elements):
        assert qe[:4] == le
        for mid, (a, b) in zip(qe[4:], pairs):
            expect = tuple(0.5 * (p + q) for p, q in zip(quad.nodes[qe[a]], quad.nodes[qe[b]]))
            assert quad.nodes[mid] == pytest.approx(expect, abs=1e-12)
    edges = {tuple(sorted((e[a], e[b]))) for e in lin.elements for a, b in pairs}
    assert len(quad.nodes) == len(lin.nodes) + len(edges)  # shared edges share one midside node
    assert promote_to_quadratic(quad) is quad
    for f in boundary_faces(quad):
        assert len(f.midside_nodes) == 3
        tri = [quad.nodes[n] for n in f.corner_nodes]
        for mid, (i, j) in zip(f.midside_nodes, [(0, 1), (1, 2), (0, 2)]):
            assert quad.nodes[mid] == pytest.approx([0.5 * (p + q) for p, q in zip(tri[i], tri[j])], abs=1e-12)


def test_tet_mesh_rejects_wrong_node_count_and_selector_rejects_bad_bounds():
    with pytest.raises(ValueError):
        TetMesh(nodes={1: (0, 0, 0)}, elements=[(1, 2, 3)], element_type="C3D4")
    with pytest.raises(ValueError):
        BoxSelector(x_min=2.0, x_max=1.0)
    box = BoxSelector(z_max=0.0)
    assert box.contains((5.0, 5.0, 0.0)) and not box.contains((5.0, 5.0, 0.01))


# --------------------------------------------------------------------------- #
# Case validation                                                              #
# --------------------------------------------------------------------------- #


def test_case_validation_fails_closed():
    with pytest.raises(ValueError, match="temperature anchor"):
        ThermoMechCase(name="x", supports=_kinematic())
    with pytest.raises(ValueError, match="support"):
        ThermoMechCase(name="x", films=[ConvectionFilm(name="f", region=BoxSelector(), film_coefficient_w_m2k=10.0)])
    with pytest.raises(ValueError, match="exactly one"):
        HeatSource(name="q", region=BoxSelector())
    with pytest.raises(ValueError, match="exactly one"):
        HeatSource(name="q", region=BoxSelector(), power_w=1.0, flux_w_m2=1.0)
    with pytest.raises(ValueError, match="exactly one"):
        MechanicalSupport(name="s", region=BoxSelector(), point_mm=(0, 0, 0))
    with pytest.raises(ValueError, match="dofs"):
        MechanicalSupport(name="s", region=BoxSelector(), dofs=(1, 4))
    with pytest.raises(ValueError, match="duplicate"):
        _case(probes=[ProbePoint(name="p", position_mm=(0, 0, 0)), ProbePoint(name="p", position_mm=(1, 0, 0))])
    assert _case(reference_temperature_c=22.0).ambient_c == 22.0
    assert _case(reference_temperature_c=22.0, ambient_temperature_c=35.0).ambient_c == 35.0


# --------------------------------------------------------------------------- #
# Deck generation                                                              #
# --------------------------------------------------------------------------- #


def test_heat_transfer_deck_keywords_and_unit_conversion(tmp_path):
    mesh = structured_box_mesh((L, W, H), (4, 1, 1))
    case = _case(
        ambient_temperature_c=25.0,
        heat_sources=[HeatSource(name="chip", region=BoxSelector(x_min=L), power_w=1.0)],
        films=[ConvectionFilm(name="air", region=BoxSelector(z_min=H), film_coefficient_w_m2k=500.0)],
    )
    info = write_heat_transfer_deck(tmp_path / "heat.inp", mesh, ALU, case)
    deck = (tmp_path / "heat.inp").read_text(encoding="utf-8")

    assert "*ELEMENT, TYPE=C3D10, ELSET=EALL" in deck
    assert deck.count("*STEP") == 1 and "*HEAT TRANSFER, STEADY STATE" in deck and deck.rstrip().endswith("*END STEP")
    assert _section(deck, "*NODE FILE") == ["NT"]
    for forbidden in ("*STATIC", "*ELASTIC", "*EXPANSION", "*TEMPERATURE"):
        assert forbidden not in deck

    # W/(m K) == mW/(mm K); J/(kg K) -> mJ/(tonne K); kg/m^3 -> tonne/mm^3.
    assert float(_section(deck, "*CONDUCTIVITY")[0]) == pytest.approx(167.0)
    assert float(_section(deck, "*SPECIFIC HEAT")[0]) == pytest.approx(896.0e6)
    assert float(_section(deck, "*DENSITY")[0]) == pytest.approx(2.7e-9)
    # The field starts at ambient, not at the reference temperature.
    assert _section(deck, "*INITIAL CONDITIONS")[0].split(",")[0] == "NALL"
    assert float(_section(deck, "*INITIAL CONDITIONS")[0].split(",")[1]) == pytest.approx(25.0)

    # 1 W over the 10 x 10 mm end face = 1000 mW / 100 mm^2 = 10 mW/mm^2 (= 1e4 W/m^2).
    dflux = [ln.split(",") for ln in _section(deck, "*DFLUX")]
    assert len(dflux) == info["heat_sources"]["chip"]["n_faces"] == 2
    assert all(row[1].strip() in {"S1", "S2", "S3", "S4"} for row in dflux)
    assert all(float(row[2]) == pytest.approx(10.0) for row in dflux)
    assert info["heat_sources"]["chip"]["area_mm2"] == pytest.approx(W * H)
    assert info["heat_sources"]["chip"]["flux_w_m2"] == pytest.approx(1.0e4)
    assert info["total_heat_input_w"] == pytest.approx(1.0)

    # 500 W/(m^2 K) = 0.5 mW/(mm^2 K); sink defaults to ambient.
    film = [ln.split(",") for ln in _section(deck, "*FILM")]
    assert len(film) == info["films"]["air"]["n_faces"] == 8
    assert all(row[1].strip().startswith("F") for row in film)
    assert all(float(row[2]) == pytest.approx(25.0) and float(row[3]) == pytest.approx(0.5) for row in film)
    assert info["films"]["air"]["area_mm2"] == pytest.approx(L * W)

    # Fixed temperature goes on DOF 11 of exactly the x = 0 nodes (corners and midsides).
    boundary = [ln.split(",") for ln in _section(deck, "*BOUNDARY")]
    x0 = {nid for nid, xyz in mesh.nodes.items() if xyz[0] == 0.0}
    assert {int(r[0]) for r in boundary} == x0 and len(x0) == 9
    assert all(int(r[1]) == 11 and int(r[2]) == 11 and float(r[3]) == pytest.approx(20.0) for r in boundary)


def test_flux_given_as_w_per_m2_and_overlapping_sources_add(tmp_path):
    mesh = structured_box_mesh((L, W, H), (2, 1, 1), element_type="C3D4")
    case = _case(
        heat_sources=[
            HeatSource(name="a", region=BoxSelector(x_min=L), flux_w_m2=2000.0),
            HeatSource(name="b", region=BoxSelector(x_min=L), power_w=0.3),
        ]
    )
    info = write_heat_transfer_deck(tmp_path / "h.inp", mesh, ALU, case)
    deck = (tmp_path / "h.inp").read_text(encoding="utf-8")
    assert "*ELEMENT, TYPE=C3D4, ELSET=EALL" in deck and "*SPECIFIC HEAT" in deck
    values = [float(ln.split(",")[2]) for ln in _section(deck, "*DFLUX")]
    assert values == pytest.approx([2.0 + 3.0] * 2)  # 2000 W/m^2 = 2 mW/mm^2, plus 300 mW / 100 mm^2
    assert info["total_heat_input_w"] == pytest.approx(0.2 + 0.3)


def test_heat_deck_refuses_regions_that_select_nothing_or_conflict(tmp_path):
    mesh = structured_box_mesh((L, W, H), (2, 1, 1))
    inp = tmp_path / "h.inp"
    off_part = BoxSelector(x_min=L + 50.0)
    with pytest.raises(ValueError, match="heat source 'q'.*no surface faces"):
        write_heat_transfer_deck(inp, mesh, ALU, _case(heat_sources=[HeatSource(name="q", region=off_part, power_w=1.0)]))
    with pytest.raises(ValueError, match="film 'f'.*no surface faces"):
        write_heat_transfer_deck(
            inp, mesh, ALU, _case(films=[ConvectionFilm(name="f", region=off_part, film_coefficient_w_m2k=5.0)])
        )
    with pytest.raises(ValueError, match="fixed temperature 't'.*no nodes"):
        write_heat_transfer_deck(
            inp, mesh, ALU, _case(fixed_temperatures=[FixedTemperature(name="t", region=off_part, temperature_c=1.0)])
        )
    # A box strictly inside the body touches no *surface* face: heat cannot be injected there.
    inside = BoxSelector(x_min=10.0, x_max=90.0, y_min=4.0, y_max=6.0, z_min=4.0, z_max=6.0)
    with pytest.raises(ValueError, match="no surface faces"):
        write_heat_transfer_deck(inp, mesh, ALU, _case(heat_sources=[HeatSource(name="q", region=inside, power_w=1.0)]))
    clash = [
        FixedTemperature(name="a", region=BoxSelector(x_max=0.0), temperature_c=20.0),
        FixedTemperature(name="b", region=BoxSelector(z_max=0.0), temperature_c=30.0),
    ]
    with pytest.raises(ValueError, match="already fixed"):
        write_heat_transfer_deck(inp, mesh, ALU, _case(fixed_temperatures=clash))
    twice = [
        ConvectionFilm(name="a", region=BoxSelector(z_min=H), film_coefficient_w_m2k=5.0),
        ConvectionFilm(name="b", region=BoxSelector(z_min=H), film_coefficient_w_m2k=9.0),
    ]
    with pytest.raises(ValueError, match="already has a film"):
        write_heat_transfer_deck(inp, mesh, ALU, _case(films=twice))


def test_thermal_stress_deck_applies_solved_temperatures_about_the_reference(tmp_path):
    mesh = structured_box_mesh((L, W, H), (2, 1, 1))
    temps = {nid: 20.0 + xyz[0] for nid, xyz in mesh.nodes.items()}
    case = _case(reference_temperature_c=22.5, ambient_temperature_c=40.0)
    info = write_thermal_stress_deck(tmp_path / "s.inp", mesh, ALU, case, temps)
    deck = (tmp_path / "s.inp").read_text(encoding="utf-8")

    assert "*STATIC" in deck and "*HEAT TRANSFER" not in deck and "*CONDUCTIVITY" not in deck
    assert "NLGEOM" not in deck
    assert [float(v) for v in _section(deck, "*ELASTIC")[0].split(",")] == pytest.approx([69000.0, 0.33])
    exp_card = next(ln for ln in deck.splitlines() if ln.startswith("*EXPANSION"))
    assert float(exp_card.split("ZERO=")[1]) == pytest.approx(22.5)
    assert float(_section(deck, "*EXPANSION")[0]) == pytest.approx(ALPHA)
    # Stress-free state is the REFERENCE temperature (not ambient) and is model data, before *STEP.
    init = _section(deck, "*INITIAL CONDITIONS")[0].split(",")
    assert init[0] == "NALL" and float(init[1]) == pytest.approx(22.5)
    assert deck.index("*INITIAL CONDITIONS, TYPE=TEMPERATURE") < deck.index("*STEP") < deck.index("*TEMPERATURE")

    rows = [ln.split(",") for ln in _section(deck, "*TEMPERATURE")]
    assert {int(r[0]): float(r[1]) for r in rows} == pytest.approx(temps)
    assert len(rows) == len(mesh.nodes)  # every node, corners and midsides

    by_xyz = {xyz: nid for nid, xyz in mesh.nodes.items()}
    boundary = {(int(r.split(",")[0]), int(r.split(",")[1])) for r in _section(deck, "*BOUNDARY")}
    assert boundary == (
        {(by_xyz[(0.0, 0.0, 0.0)], d) for d in (1, 2, 3)}
        | {(by_xyz[(L, 0.0, 0.0)], d) for d in (2, 3)}
        | {(by_xyz[(0.0, W, 0.0)], 3)}
    )
    assert info["n_constrained_dofs"] == 6
    assert _section(deck, "*NODE FILE") == ["U, NT"] and _section(deck, "*EL FILE") == ["S"]
    assert "*CLOAD" not in deck and "*DLOAD" not in deck


def test_thermal_stress_deck_refuses_missing_temperatures_and_floating_parts(tmp_path):
    mesh = structured_box_mesh((L, W, H), (2, 1, 1))
    temps = {nid: 30.0 for nid in mesh.nodes}
    inp = tmp_path / "s.inp"

    partial = dict(temps)
    del partial[max(partial)]
    with pytest.raises(ValueError, match="no solved temperature"):
        write_thermal_stress_deck(inp, mesh, ALU, _case(), partial)
    with pytest.raises(ValueError, match="non-finite"):
        write_thermal_stress_deck(inp, mesh, ALU, _case(), {**temps, 1: float("nan")})

    floating = [MechanicalSupport(name="pin", point_mm=(0.0, 0.0, 0.0), dofs=(1, 2, 3))]
    with pytest.raises(ValueError, match="only 3 degrees of freedom"):
        write_thermal_stress_deck(inp, mesh, ALU, _case(supports=floating), temps)
    in_air = [MechanicalSupport(name="ghost", point_mm=(0.0, 0.0, -25.0), dofs=(1, 2, 3))] + _kinematic()[1:]
    with pytest.raises(ValueError, match="no material there"):
        write_thermal_stress_deck(inp, mesh, ALU, _case(supports=in_air), temps)
    nowhere = [MechanicalSupport(name="clamp", region=BoxSelector(x_max=-5.0))]
    with pytest.raises(ValueError, match="no nodes"):
        write_thermal_stress_deck(inp, mesh, ALU, _case(supports=nowhere), temps)


@pytest.mark.parametrize("element_type", ["C3D4", "C3D10"])
def test_mechanical_load_is_a_consistent_traction_and_gravity_uses_mm_s2(tmp_path, element_type):
    mesh = structured_box_mesh((L, W, H), (2, 2, 2), element_type=element_type)
    temps = {nid: 20.0 for nid in mesh.nodes}
    case = _case(
        supports=[MechanicalSupport(name="clamp", region=BoxSelector(x_max=0.0))],
        loads=[MechanicalLoad(name="tip", region=BoxSelector(x_min=L), force_n=(0.0, 3.0, -12.0))],
        accel_g=(0.0, 0.0, -2.0),
    )
    info = write_thermal_stress_deck(tmp_path / "s.inp", mesh, ALU, case, temps)
    deck = (tmp_path / "s.inp").read_text(encoding="utf-8")
    total = {1: 0.0, 2: 0.0, 3: 0.0}
    loaded = set()
    for ln in _section(deck, "*CLOAD"):
        nid, dof, val = ln.split(",")
        total[int(dof)] += float(val)
        loaded.add(int(nid))
    assert total[1] == 0.0 and total[2] == pytest.approx(3.0) and total[3] == pytest.approx(-12.0)
    assert all(mesh.nodes[n][0] == L for n in loaded)
    corners = {n for e in mesh.elements for n in e[:4]}
    if element_type == "C3D10":
        assert loaded.isdisjoint(corners)  # quadratic faces: midside nodes carry the traction
    else:
        assert loaded <= corners
    assert info["loads"]["tip"]["area_mm2"] == pytest.approx(W * H)
    grav = _section(deck, "*DLOAD")[0].split(",")
    assert grav[:2] == ["EALL", " GRAV"] and float(grav[2]) == pytest.approx(2 * 9810.0)
    assert [float(v) for v in grav[3:]] == pytest.approx([0.0, 0.0, -1.0])
    assert info["supports"]["clamp"]["n_nodes"] == sum(1 for xyz in mesh.nodes.values() if xyz[0] == 0.0)


# --------------------------------------------------------------------------- #
# .frd parsing                                                                 #
# --------------------------------------------------------------------------- #

# Trimmed from a real CalculiX 2.21 result file (node block, DISP, NDTEMP, STRESS).
SAMPLE_FRD = """\
    1C
    2C                             4                                     1
 -1         1 0.00000E+00 0.00000E+00 0.00000E+00
 -1         2 1.00000E+01 0.00000E+00 0.00000E+00
 -1         3 0.00000E+00 1.00000E+01 0.00000E+00
 -1         4 0.00000E+00 0.00000E+00 1.00000E+01
 -3
    1PSTEP                         1           1           1
  100CL  101 1.000000000           4                     0    1           1
 -4  DISP        4    1
 -5  D1          1    2    1    0
 -5  D2          1    2    2    0
 -5  D3          1    2    3    0
 -5  ALL         1    2    0    0    1ALL
 -1         1 0.00000E+00 0.00000E+00 0.00000E+00
 -1         2 2.30000E-02 0.00000E+00-1.50000E-03
 -1         3 0.00000E+00 2.30000E-02 0.00000E+00
 -1         4-4.00000E-04 0.00000E+00 2.30000E-02
 -3
  100CL  101 1.000000000           4                     0    1           1
 -4  NDTEMP      1    1
 -5  T           1    1    0    0
 -1         1 4.75102E+01
 -1         2 1.20000E+02
 -1         3-1.25000E+01
 -1         4 1.00000-100
 -3
  100CL  101 1.000000000           4                     0    1           1
 -4  STRESS      6    1
 -5  SXX         1    4    1    1
 -1         1-4.36750E-14-6.61742E-14-6.61742E-14 0.00000E+00 0.00000E+00 0.00000E+00
 -3
 9999
"""


def test_parse_frd_temperatures_and_displacement_vectors():
    temps = parse_frd_nodal_temperatures(SAMPLE_FRD)
    assert temps == {1: 47.5102, 2: 120.0, 3: -12.5, 4: pytest.approx(1e-100)}
    disps = parse_frd_displacement_vectors(SAMPLE_FRD)
    # Signed components survive (no blank between adjacent fixed-width fields), and the
    # node-coordinate block at the top is not mistaken for a result.
    assert disps == {
        1: (0.0, 0.0, 0.0),
        2: (0.023, 0.0, -0.0015),
        3: (0.0, 0.023, 0.0),
        4: (-0.0004, 0.0, 0.023),
    }
    assert parse_frd_nodal_temperatures("") == {} and parse_frd_displacement_vectors("no results") == {}


def test_parse_frd_last_increment_wins_and_truncated_record_raises():
    later = SAMPLE_FRD + " -4  NDTEMP      1    1\n -5  T           1    1    0    0\n -1         1 9.90000E+01\n -3\n"
    assert parse_frd_nodal_temperatures(later) == {1: 99.0}
    broken = SAMPLE_FRD.replace(" -1         2 2.30000E-02 0.00000E+00-1.50000E-03", " -1         2 2.30000E-02")
    with pytest.raises(ValueError, match="truncated DISP"):
        parse_frd_displacement_vectors(broken)


# --------------------------------------------------------------------------- #
# Probes                                                                       #
# --------------------------------------------------------------------------- #

PROBE_POINTS = [(37.3, 4.1, 6.2), (0.0, 0.0, 0.0), (L, W, H), (50.0, 5.0, 5.0), (12.5, 10.0, 3.3)]


def _fields(mesh, quadratic: bool):
    def temp(p):
        return 20.0 + 0.7 * p[0] - 1.1 * p[1] + 0.3 * p[2] + (0.01 * p[0] * p[0] - 0.02 * p[1] * p[2] if quadratic else 0.0)

    def disp(p):
        if quadratic:
            return (1e-4 * p[0] * p[0], -2e-4 * p[0] * p[1], 3e-4 * p[2] * p[2] + 1e-3 * p[1])
        return (1e-3 * p[0], -2e-3 * p[1] + 5e-4 * p[2], 3e-3 * p[2] - 1e-3 * p[0])

    return temp, disp, {n: temp(p) for n, p in mesh.nodes.items()}, {n: disp(p) for n, p in mesh.nodes.items()}


@pytest.mark.parametrize("element_type,quadratic", [("C3D4", False), ("C3D10", False), ("C3D10", True)])
def test_probe_shape_function_interpolation_is_exact_for_the_element_order(element_type, quadratic):
    mesh = structured_box_mesh((L, W, H), (5, 2, 2), element_type=element_type)
    temp, disp, temps, disps = _fields(mesh, quadratic)
    case = _case(probes=[ProbePoint(name=f"p{i}", position_mm=p) for i, p in enumerate(PROBE_POINTS)])
    out = evaluate_probes(mesh, case, temps, disps)
    for i, p in enumerate(PROBE_POINTS):
        res = out[f"p{i}"]
        assert res["method"] == "shape_function" and res["snap_distance_mm"] == 0.0
        assert res["temperature_c"] == pytest.approx(temp(p), rel=1e-10, abs=1e-9)
        assert res["temperature_rise_c"] == pytest.approx(temp(p) - 20.0, rel=1e-10, abs=1e-9)
        assert res["displacement_mm"] == pytest.approx(disp(p), rel=1e-10, abs=1e-12)
        assert res["displacement_magnitude_mm"] == pytest.approx(math.sqrt(sum(c * c for c in disp(p))), abs=1e-12)


def test_linear_elements_cannot_reproduce_a_quadratic_field_between_nodes():
    """Why nearest-node/linear lookups are not good enough for a bowed part."""
    mesh = structured_box_mesh((L, W, H), (5, 2, 2), element_type="C3D4")
    temp, _, temps, disps = _fields(mesh, quadratic=True)
    case = _case(probes=[ProbePoint(name="p", position_mm=PROBE_POINTS[0])])
    got = evaluate_probes(mesh, case, temps, disps)["p"]["temperature_c"]
    assert abs(got - temp(PROBE_POINTS[0])) > 0.1


def test_probe_off_the_part_snaps_only_within_tolerance():
    mesh = structured_box_mesh((L, W, H), (5, 2, 2))
    near = locate_probe(mesh, (L + 0.2, W, H), max_snap_mm=0.5)
    assert near["method"] == "nearest_node"
    assert near["snap_distance_mm"] == pytest.approx(0.2)
    assert mesh.nodes[near["node_id"]] == (L, W, H) and near["weights"] == {near["node_id"]: 1.0}
    with pytest.raises(ValueError, match="outside the part"):
        locate_probe(mesh, (L + 5.0, W, H), max_snap_mm=0.5)
    # A fiducial hanging in a hole / off the candidate's geometry is an error, not another node's value.
    case = _case(probes=[ProbePoint(name="ghost", position_mm=(50.0, 5.0, H + 30.0))])
    zeros_t = {n: 20.0 for n in mesh.nodes}
    zeros_u = {n: (0.0, 0.0, 0.0) for n in mesh.nodes}
    with pytest.raises(ValueError, match="outside the part"):
        evaluate_probes(mesh, case, zeros_t, zeros_u)


# --------------------------------------------------------------------------- #
# Fiducial rigid-motion fit                                                    #
# --------------------------------------------------------------------------- #

FIDUCIALS = [(10.0, 5.0, 4.0), (90.0, 2.0, 4.0), (90.0, 8.0, 4.0)]


def _rigid(points, translation, theta):
    c = np.mean(np.asarray(points, dtype=float), axis=0)
    return [tuple(np.asarray(translation) + np.cross(theta, np.asarray(p) - c)) for p in points]


def test_rigid_motion_pure_translation_and_datum_subtraction():
    disp = [(0.01, -0.02, 0.03)] * 3
    fit = fiducial_rigid_motion(FIDUCIALS, disp)
    assert fit["translation_mm"] == pytest.approx([0.01, -0.02, 0.03])
    assert fit["tilt_rad"] == pytest.approx(0.0, abs=1e-15) and fit["spin_rad"] == pytest.approx(0.0, abs=1e-15)
    assert fit["residual_rms_mm"] == pytest.approx(0.0, abs=1e-15)
    assert fit["plane_normal"] == pytest.approx([0.0, 0.0, 1.0]) and fit["n_fiducials"] == 3
    # The whole part riding along with its base datum is not drift.
    rel = fiducial_rigid_motion(FIDUCIALS, disp, datum_displacement_mm=(0.01, -0.02, 0.03))
    assert rel["translation_mm"] == pytest.approx([0.0, 0.0, 0.0], abs=1e-15)
    assert rel["tilt_rad"] == pytest.approx(0.0, abs=1e-15)


def test_rigid_motion_tilt_sign_convention_is_right_handed():
    theta = 2.0e-4
    # +Y tilt lowers the +X side: u_z = -theta * (x - xc).
    about_y = fiducial_rigid_motion(FIDUCIALS, _rigid(FIDUCIALS, (0, 0, 0), (0.0, theta, 0.0)))
    assert about_y["tilt_vector_rad"] == pytest.approx([0.0, theta, 0.0], abs=1e-12)
    hand = [(0.0, 0.0, -theta * (p[0] - 190.0 / 3.0)) for p in FIDUCIALS]
    assert fiducial_rigid_motion(FIDUCIALS, hand)["tilt_vector_rad"] == pytest.approx([0.0, theta, 0.0], abs=1e-12)
    # +X tilt raises the +Y side: u_z = +theta * (y - yc).
    hand_x = [(0.0, 0.0, theta * (p[1] - 5.0)) for p in FIDUCIALS]
    about_x = fiducial_rigid_motion(FIDUCIALS, hand_x)
    assert about_x["tilt_vector_rad"] == pytest.approx([theta, 0.0, 0.0], abs=1e-12)
    assert about_x["tilt_rad"] == pytest.approx(theta) and about_x["tilt_arcsec"] == pytest.approx(theta * 206264.806, rel=1e-6)
    # Reversing the rotation reverses the vector; fiducial order does not matter.
    neg = fiducial_rigid_motion(FIDUCIALS[::-1], _rigid(FIDUCIALS[::-1], (0, 0, 0), (0.0, -theta, 0.0)))
    assert neg["tilt_vector_rad"] == pytest.approx([0.0, -theta, 0.0], abs=1e-12)
    assert neg["plane_normal"] == pytest.approx([0.0, 0.0, 1.0])


def test_rigid_motion_recovers_combined_motion_and_separates_spin_and_growth():
    t, theta = (0.004, -0.001, 0.012), np.array([3.0e-5, -7.0e-5, 1.1e-4])
    fit = fiducial_rigid_motion(FIDUCIALS, _rigid(FIDUCIALS, t, theta))
    assert fit["translation_mm"] == pytest.approx(t, abs=1e-12)
    assert fit["tilt_vector_rad"] == pytest.approx([3.0e-5, -7.0e-5, 0.0], abs=1e-12)
    assert fit["spin_rad"] == pytest.approx(1.1e-4, abs=1e-12)
    assert fit["residual_rms_mm"] == pytest.approx(0.0, abs=1e-12)

    # Uniform thermal growth of the fiducial pattern is neither tilt nor translation.
    c = np.mean(np.asarray(FIDUCIALS), axis=0)
    growth = [tuple(1.0e-3 * (np.asarray(p) - c)) for p in FIDUCIALS]
    grown = fiducial_rigid_motion(FIDUCIALS, growth)
    assert grown["tilt_rad"] == pytest.approx(0.0, abs=1e-15) and grown["spin_rad"] == pytest.approx(0.0, abs=1e-15)
    assert grown["translation_mm"] == pytest.approx([0.0, 0.0, 0.0], abs=1e-15)
    assert grown["residual_rms_mm"] > 0.01


def test_rigid_motion_on_an_inclined_plane_and_with_four_fiducials():
    pts = [(0.0, 0.0, 0.0), (40.0, 0.0, 40.0), (0.0, 30.0, 0.0), (40.0, 30.0, 40.0)]  # 45 deg plane
    n = np.array([-1.0, 0.0, 1.0]) / math.sqrt(2.0)
    in_plane = np.array([0.0, 1.0, 0.0]) * 5.0e-5
    fit = fiducial_rigid_motion(pts, _rigid(pts, (0.0, 0.0, 0.002), in_plane + 2.0e-5 * n))
    assert np.abs(np.asarray(fit["plane_normal"])) == pytest.approx(np.abs(n))
    assert fit["tilt_vector_rad"] == pytest.approx(list(in_plane), abs=1e-12)
    assert fit["spin_rad"] * np.asarray(fit["plane_normal"]) == pytest.approx(2.0e-5 * n, abs=1e-12)
    assert fit["n_fiducials"] == 4 and fit["residual_rms_mm"] == pytest.approx(0.0, abs=1e-12)


def test_rigid_motion_rejects_degenerate_input():
    with pytest.raises(ValueError, match="collinear"):
        fiducial_rigid_motion([(0, 0, 0), (1, 0, 0), (2, 0, 0)], [(0, 0, 0)] * 3)
    with pytest.raises(ValueError, match="collinear"):
        fiducial_rigid_motion([(1, 1, 1)] * 3, [(0, 0, 0)] * 3)
    with pytest.raises(ValueError, match="n >= 3"):
        fiducial_rigid_motion(FIDUCIALS[:2], [(0, 0, 0)] * 2)
    with pytest.raises(ValueError, match="n >= 3"):
        fiducial_rigid_motion(FIDUCIALS, [(0, 0, 0)] * 2)
    with pytest.raises(ValueError, match="finite"):
        fiducial_rigid_motion(FIDUCIALS, [(0, 0, float("nan"))] * 3)
    with pytest.raises(ValueError, match="coplanar"):
        fiducial_rigid_motion([(0, 0, 0), (10, 0, 0), (0, 10, 0), (10, 10, 5)], [(0, 0, 0)] * 4)


# --------------------------------------------------------------------------- #
# Solver gating                                                                #
# --------------------------------------------------------------------------- #


def test_solve_reports_unavailable_instead_of_guessing_when_solver_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(
        st,
        "solver_availability",
        lambda **_: SolverAvailability(
            available=False, status="unavailable", gmsh=True, calculix=False, reason="CalculiX (ccx) not installed"
        ),
    )
    mesh = structured_box_mesh((L, W, H), (2, 1, 1))
    res = solve_thermo_mechanical(None, ALU, _case(), mesh=mesh)
    assert res["status"] == "unavailable" and res["available"] is False
    assert "CalculiX" in res["reason"] and "probes" not in res and "thermal" not in res

    # ccx present but gmsh absent: a supplied mesh is enough, a STEP path is not.
    monkeypatch.setattr(
        st,
        "solver_availability",
        lambda **_: SolverAvailability(
            available=False, status="unavailable", gmsh=False, calculix=True, reason="gmsh not installed"
        ),
    )
    step = tmp_path / "part.step"
    step.write_text("not read", encoding="utf-8")
    assert solve_thermo_mechanical(step, ALU, _case())["status"] == "unavailable"

    with pytest.raises(ValueError, match="exactly one"):
        solve_thermo_mechanical(None, ALU, _case())
    with pytest.raises(ValueError, match="exactly one"):
        solve_thermo_mechanical(step, ALU, _case(), mesh=mesh)


def test_missing_solver_becomes_a_skipped_gate():
    from makerbench.mission_referee import GateVerdict, run_gate_requiring_solver

    avail = solver_availability(ccx_binary="ccx-definitely-not-installed")
    assert avail.available is False

    def _run() -> GateVerdict:  # pragma: no cover - must not execute
        raise AssertionError("solver gate ran without a solver")

    gate = run_gate_requiring_solver("thermal_drift", solver="CalculiX", availability=avail, run=_run)
    assert gate.status == "skipped" and "CalculiX" in gate.metrics["reason"]


# --------------------------------------------------------------------------- #
# Live CalculiX validation against closed-form solutions                       #
# --------------------------------------------------------------------------- #

needs_ccx = pytest.mark.skipif(shutil.which("ccx") is None, reason="optional: CalculiX ccx not installed")
needs_ccx_and_gmsh = pytest.mark.skipif(not solver_availability().available, reason="gmsh/ccx not installed")


def _report(label: str, got: float, expected: float) -> None:
    print(f"\n[ccx thermal validation] {label}: solved={got:.6g} analytic={expected:.6g} "
          f"rel_err={abs(got - expected) / max(abs(expected), 1e-30):.2e}")


@needs_ccx
@pytest.mark.parametrize("element_type", ["C3D4", "C3D10"])
def test_live_bar_with_fixed_end_temperatures_has_a_linear_profile(element_type):
    mesh = structured_box_mesh((L, W, H), (10, 2, 2), element_type=element_type)
    probes = [ProbePoint(name=f"x{int(x)}", position_mm=(x, 4.1, 6.2)) for x in (0.0, 12.0, 37.0, 50.0, 88.0, 100.0)]
    case = ThermoMechCase(
        name="linear",
        fixed_temperatures=[
            FixedTemperature(name="cold", region=BoxSelector(x_max=0.0), temperature_c=20.0),
            FixedTemperature(name="hot", region=BoxSelector(x_min=L), temperature_c=120.0),
        ],
        supports=_kinematic(),
        probes=probes + [ProbePoint(name="tip", position_mm=(L, W, H))],
    )
    res = solve_thermo_mechanical(None, ALU, case, mesh=mesh)
    assert res["status"] == "solved"
    assert res["thermal"]["max_temperature_c"] == pytest.approx(120.0, abs=1e-3)
    assert res["thermal"]["min_temperature_c"] == pytest.approx(20.0, abs=1e-3)
    for p in probes:
        expected = 20.0 + p.position_mm[0]  # T = 20 + (100 K / 100 mm) x
        assert res["probes"][p.name]["temperature_c"] == pytest.approx(expected, abs=2e-3)
    _report(f"{element_type} linear profile T(37 mm)", res["probes"]["x37"]["temperature_c"], 57.0)

    # A linear temperature field is stress-free; with T - Tref = a*x the exact field is
    # u_x = alpha*a*(x^2 - y^2 - z^2)/2, u_y = alpha*a*x*y. Quadratic elements hold it exactly.
    a = 1.0
    ux, uy = ALPHA * a * (L * L - W * W - H * H) / 2.0, ALPHA * a * L * W
    tip = res["probes"]["tip"]["displacement_mm"]
    tol = 1e-3 if element_type == "C3D10" else 3e-2
    assert tip[0] == pytest.approx(ux, rel=tol) and tip[1] == pytest.approx(uy, rel=tol)
    _report(f"{element_type} linear profile tip u_x (mm)", tip[0], ux)


@needs_ccx
@pytest.mark.parametrize("element_type", ["C3D4", "C3D10"])
def test_live_free_uniform_heating_gives_strain_alpha_delta_t(element_type):
    mesh = structured_box_mesh((L, W, H), (10, 2, 2), element_type=element_type)
    d_t = 50.0
    case = ThermoMechCase(
        name="uniform",
        reference_temperature_c=20.0,
        fixed_temperatures=[FixedTemperature(name="soak", region=BoxSelector(), temperature_c=20.0 + d_t)],
        supports=_kinematic(),
        probes=[ProbePoint(name="tip", position_mm=(L, W, H)), ProbePoint(name="mid", position_mm=(50.0, 5.0, 5.0))],
    )
    res = solve_thermo_mechanical(None, ALU, case, mesh=mesh)
    assert res["thermal"]["max_temperature_c"] == pytest.approx(70.0, abs=1e-6)
    assert res["thermal"]["min_temperature_c"] == pytest.approx(70.0, abs=1e-6)
    tip = res["probes"]["tip"]["displacement_mm"]
    expected = [ALPHA * d_t * L, ALPHA * d_t * W, ALPHA * d_t * H]  # strain = alpha * dT in every direction
    assert tip == pytest.approx(expected, rel=1e-4)
    assert res["probes"]["mid"]["displacement_mm"] == pytest.approx([e / 2 for e in expected], rel=1e-4)
    assert res["probes"]["tip"]["temperature_rise_c"] == pytest.approx(d_t, abs=1e-6)
    assert res["structural"]["max_displacement_mm"] == pytest.approx(math.sqrt(sum(e * e for e in expected)), rel=1e-4)
    _report(f"{element_type} uniform heating strain", tip[0] / L, ALPHA * d_t)

    # Reference temperature matters: the same soak about a 70 degC stress-free state moves nothing.
    at_ref = case.model_copy(update={"reference_temperature_c": 70.0})
    still = solve_thermo_mechanical(None, ALU, at_ref, mesh=mesh)
    assert still["structural"]["max_displacement_mm"] == pytest.approx(0.0, abs=1e-9)


@needs_ccx
def test_live_surface_flux_and_film_match_one_dimensional_conduction():
    mesh = structured_box_mesh((L, W, H), (10, 2, 2))
    power_w = 1.0
    q = power_w / (W * H * 1e-6)  # W/m^2 through the 10 x 10 mm end face
    rise = q * (L * 1e-3) / K_W_MK  # q L / k

    flux = ThermoMechCase(
        name="flux",
        fixed_temperatures=[FixedTemperature(name="sink", region=BoxSelector(x_max=0.0), temperature_c=20.0)],
        heat_sources=[HeatSource(name="heater", region=BoxSelector(x_min=L), power_w=power_w)],
        supports=_kinematic(),
        probes=[ProbePoint(name="mid", position_mm=(50.0, 5.0, 5.0))],
    )
    res = solve_thermo_mechanical(None, ALU, flux, mesh=mesh)
    assert res["thermal"]["total_heat_input_w"] == pytest.approx(power_w)
    assert res["thermal"]["min_temperature_c"] == pytest.approx(20.0, abs=1e-3)
    assert res["thermal"]["max_temperature_c"] == pytest.approx(20.0 + rise, rel=1e-4)
    assert res["probes"]["mid"]["temperature_c"] == pytest.approx(20.0 + rise / 2, rel=1e-4)
    _report("flux: hot-end rise q*L/k (K)", res["thermal"]["max_temperature_c"] - 20.0, rise)

    h = 500.0
    film = ThermoMechCase(
        name="film",
        ambient_temperature_c=25.0,
        films=[ConvectionFilm(name="coolant", region=BoxSelector(x_max=0.0), film_coefficient_w_m2k=h)],
        heat_sources=[HeatSource(name="heater", region=BoxSelector(x_min=L), flux_w_m2=q)],
        supports=_kinematic(),
    )
    res = solve_thermo_mechanical(None, ALU, film, mesh=mesh)
    assert res["thermal"]["min_temperature_c"] == pytest.approx(25.0 + q / h, rel=1e-4)  # wall = sink + q/h
    assert res["thermal"]["max_temperature_c"] == pytest.approx(25.0 + q / h + rise, rel=1e-4)
    _report("film: wall temperature sink + q/h (degC)", res["thermal"]["min_temperature_c"], 25.0 + q / h)


def _bow_case(thickness: float) -> ThermoMechCase:
    fid = [(80.0, 2.0, thickness), (80.0, 8.0, thickness), (100.0, 5.0, thickness)]
    return ThermoMechCase(
        name="bow",
        fixed_temperatures=[
            FixedTemperature(name="bottom", region=BoxSelector(z_max=0.0), temperature_c=20.0),
            FixedTemperature(name="top", region=BoxSelector(z_min=thickness), temperature_c=40.0),
        ],
        supports=_kinematic(),
        probes=[ProbePoint(name=f"f{i}", position_mm=p) for i, p in enumerate(fid)]
        + [ProbePoint(name="mid", position_mm=(50.0, 0.0, 0.0))],
    )


@needs_ccx
def test_live_through_thickness_gradient_bows_the_plate_and_tilts_the_fiducials():
    """The "passes cold, fails hot" mechanism: a free plate hotter on top bows to curvature
    kappa = alpha * dT / h with no stress. Checks the chained solve and the tilt sign."""
    thickness, d_t = 4.0, 20.0
    kappa = ALPHA * d_t / thickness
    case = _bow_case(thickness)
    mesh = structured_box_mesh((L, W, thickness), (20, 2, 2))
    res = solve_thermo_mechanical(None, ALU, case, mesh=mesh)

    # On z = 0: w = -kappa (x^2 + y^2)/2 + kappa L x/2 + kappa W y/2 (zero at the three supports).
    def w(x, y):
        return -kappa * (x * x + y * y) / 2.0 + kappa * L * x / 2.0 + kappa * W * y / 2.0

    mid = res["probes"]["mid"]["displacement_mm"][2]
    assert mid == pytest.approx(w(50.0, 0.0), rel=1e-3)  # kappa L^2 / 8 = 0.14375 mm
    _report("C3D10 thermal bow, mid-span sag (mm)", mid, w(50.0, 0.0))

    fid = [p.position_mm for p in case.probes[:3]]
    fit = fiducial_rigid_motion(fid, [res["probes"][f"f{i}"]["displacement_mm"] for i in range(3)])
    # Independent expectation: exact plane through the analytic normal displacements.
    a = np.array([[1.0, x, y] for x, y, _ in fid])
    _, slope_x, slope_y = np.linalg.solve(a, np.array([w(x, y) for x, y, _ in fid]))
    assert slope_x < 0.0  # the free end droops, so the tilt about +Y must come out positive
    assert fit["tilt_vector_rad"] == pytest.approx([slope_y, -slope_x, 0.0], rel=2e-3, abs=1e-8)
    assert fit["tilt_vector_rad"][1] > 4.0e-3
    _report("C3D10 thermal bow, fiducial tilt about +Y (rad)", fit["tilt_vector_rad"][1], -slope_x)

    # Cold (everything at the reference temperature) the same fixture does not move at all.
    cold = case.model_copy(
        update={"fixed_temperatures": [FixedTemperature(name="soak", region=BoxSelector(), temperature_c=20.0)]}
    )
    cold_res = solve_thermo_mechanical(None, ALU, cold, mesh=mesh)
    assert cold_res["structural"]["max_displacement_mm"] == pytest.approx(0.0, abs=1e-9)


@needs_ccx
def test_live_linear_tets_underpredict_thermal_bowing():
    """Documents the C3D4 limitation that makes C3D10 the default for this solve."""
    thickness, d_t = 4.0, 20.0
    expected = ALPHA * d_t / thickness * L * L / 8.0
    mesh = structured_box_mesh((L, W, thickness), (20, 2, 2), element_type="C3D4")
    res = solve_thermo_mechanical(None, ALU, _bow_case(thickness), mesh=mesh, element_type="C3D4")
    sag = res["probes"]["mid"]["displacement_mm"][2]
    _report("C3D4 thermal bow, mid-span sag (mm)", sag, expected)
    assert 0.0 < sag < 0.8 * expected


@needs_ccx_and_gmsh
def test_live_step_geometry_through_the_shared_gmsh_mesher(tmp_path):
    import gmsh

    step = tmp_path / "bar.step"
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("bar")
        gmsh.model.occ.addBox(0.0, 0.0, 0.0, L, W, H)
        gmsh.model.occ.synchronize()
        gmsh.write(str(step))
    finally:
        gmsh.finalize()

    case = ThermoMechCase(
        name="step-linear",
        fixed_temperatures=[
            FixedTemperature(name="cold", region=BoxSelector(x_max=0.0), temperature_c=20.0),
            FixedTemperature(name="hot", region=BoxSelector(x_min=L), temperature_c=120.0),
        ],
        supports=_kinematic(),
        probes=[ProbePoint(name="p", position_mm=(37.0, 4.0, 6.0)), ProbePoint(name="tip", position_mm=(L, W, H))],
    )
    res = solve_thermo_mechanical(step, ALU, case, mesh_size_mm=5.0, work_dir=tmp_path / "job")
    assert res["status"] == "solved"
    assert res["diagnostics"]["heat_transfer"]["element_type"] == "C3D10"
    assert res["probes"]["p"]["temperature_c"] == pytest.approx(57.0, abs=5e-3)
    assert res["probes"]["tip"]["displacement_mm"][0] == pytest.approx(ALPHA * (L * L - W * W - H * H) / 2.0, rel=2e-3)
    assert (tmp_path / "job" / "heat.inp").is_file() and (tmp_path / "job" / "stress.frd").is_file()
    _report("STEP->gmsh->C3D10 linear profile T(37 mm)", res["probes"]["p"]["temperature_c"], 57.0)
