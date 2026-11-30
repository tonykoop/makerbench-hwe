#!/usr/bin/env python3
"""Partial literature consistency check for the pitch-modal beam solver (#1188).

This is a REPORT, not a grading gate. It asks whether the 1-D Timoshenko beam
solver (``makerbench.beam_modal``), given the envelope, material and pitch
targets of two published bars, can find a symmetric width-uniform undercut that
meets those targets, and where the published bars' measured or targeted modes
sit relative to that.

The published undercuts are 3-D shapes shown only as figures, so they are NOT
reproduced here. This checks consistency of envelope, material and pitch, not
of shape.

  A. Beaton & Scavone (2022), Prototype 2: a 6061 aluminium C4 bar,
     365 x 63.5 mm, 18 mm thick at the ends, with E fitted from tapped stock.
  B. Beaton & Scavone (2021), Tables I-II: a rosewood marimba F3 envelope
     (Adams), 406 x 58 mm, 24 mm max / 6 mm min thickness, rosewood after
     Bork et al. (1999), with E_x = 23.0 GPa and G_xz = 3.0 GPa.

``--ccx`` adds the CalculiX 3-D extrusion of the case-A design (isotropic solid;
needs ccx on PATH) and writes the complete report to the canonical
``docs/pitch-modal-literature-check.json``. The docs cite numbers from every block,
so a canonical write requires the complete evidence set: the payload is validated
(every block present, every docs-cited number resolving and matching) and written
atomically. ``--ccx`` with CalculiX unavailable or failing exits non-zero and writes
nothing. Without ``--ccx`` the report is partial: it is flagged ``"partial": true``
and written to ``docs/pitch-modal-literature-check.partial.json`` (or ``--out``),
never to the canonical path.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from makerbench import beam_modal as bm  # noqa: E402

OUT = REPO / "docs" / "pitch-modal-literature-check.json"
#: The doc whose ``<!-- claim: ... source: docs/pitch-modal-literature-check.json#... -->``
#: citations a canonical write must still satisfy.
CLAIMS_DOC = REPO / "docs" / "PITCH_MODAL_TASKS.md"
CLAIM_SOURCE = "docs/pitch-modal-literature-check.json"
#: Every block the canonical report must carry; the CalculiX block is the one a run
#: without ``--ccx`` (or with ccx unavailable) cannot produce.
CASE_A_KEY = "case_a_beaton_scavone_2022_prototype2"
CASE_B_KEY = "case_b_beaton_scavone_2021_rosewood_f3"
CCX_KEY = "case_a_ccx_extrusion"
REQUIRED_BLOCKS = (CASE_A_KEY, CASE_B_KEY, CCX_KEY)
SCHEMA = "makerbench-pitch-modal-literature-check-v1"

#: Parametrisation, in half-length coordinate u = |x - L/2| / (L/2): free thicknesses
#: a, b, c at u = 0, u_c/3 and 2u_c/3, the full blank from the free cut extent u_c out
#: to the end, linear between. Four unknowns for three targets, so the solutions form
#: a family; the multi-start keeps every converged one and reports their spread.
CUT_EXTENT_BOUNDS = (0.4, 0.99)
#: Element count for the coarse multi-start search; every reported number comes from
#: the production mesh after a polish there.
SEARCH_ELEMENTS = 96
#: A coarse solution counts as a family member when it meets every target to this many
#: cents on the coarse mesh (the coarse-vs-production gap is well under this).
COARSE_FEASIBLE_CENTS = 1.0
STARTS = ((0.15, 0.2, 0.6, 0.8), (0.1, 0.15, 0.5, 0.9), (0.3, 0.4, 0.8, 0.7),
          (0.2, 0.2, 0.35, 0.95), (0.05, 0.3, 0.7, 0.6))
FEASIBLE_CENTS = 0.05

C4_HZ = 440.0 * 2 ** (-9 / 12)
F3_HZ = 440.0 * 2 ** (-16 / 12)

AL_2022 = {
    "name": "6061 aluminium (Beaton & Scavone 2022, E fitted from tapped stock)",
    "young_pa": 69.39e9, "poisson": 0.33, "shear_pa": 26.09e9, "density_kg_m3": 2693.0,
}
PROTO2 = {
    "length_mm": 365.0, "width_mm": 63.5, "end_thickness_mm": 18.0,
    "measured_hz": [261.1, 1047.2, 2632.5],
    "modelled_hz": [261.7, 1046.8, 2616.3],
}
ROSEWOOD_2021 = {
    "name": "rosewood (Beaton & Scavone 2021 Table II, after Bork et al. 1999)",
    "young_pa": 23.0e9, "shear_pa": 3.0e9, "density_kg_m3": 1080.0,
}
F3_ENVELOPE = {"length_mm": 406.0, "width_mm": 58.0, "max_thickness_mm": 24.0,
               "min_thickness_mm": 6.0}


def profile(length_mm: float, blank_mm: float, v) -> tuple[list[float], list[float]]:
    """Symmetric breakpoints (mm) from (a, b, c, u_c)."""
    a, b, c, uc = (float(t) for t in v)
    knots = (0.0, uc / 3, 2 * uc / 3, uc, 1.0)
    hs_half = (a, b, c, blank_mm, blank_mm)
    half = length_mm / 2.0
    xs, hs = [], []
    for u, h in zip(reversed(knots), reversed(hs_half)):  # left end -> centre
        xs.append(half * (1.0 - u))
        hs.append(h)
    for u, h in zip(knots[1:], hs_half[1:]):  # centre -> right end
        xs.append(half * (1.0 + u))
        hs.append(h)
    return xs, hs


def simulate(length_mm, width_mm, xs_mm, hs_mm, mat: dict, n_elements=bm.PRODUCTION_ELEMENTS):
    m = bm.Material(mat["name"], mat["young_pa"], mat["shear_pa"], mat["density_kg_m3"])
    return bm.modal_frequencies(length_mm / 1000, [x / 1000 for x in xs_mm],
                                [h / 1000 for h in hs_mm], width_mm / 1000, m,
                                bc="free-free", theory="timoshenko",
                                n_elements=n_elements, n_modes=3)


def solve_undercut(length_mm, width_mm, blank_mm, t_min_mm, mat, f1_hz, r2, r3):
    """Best symmetric undercut for (f1, f2/f1, f3/f1); multi-start least squares."""
    from scipy.optimize import least_squares

    def res(v, n_elements=bm.PRODUCTION_ELEMENTS):
        xs, hs = profile(length_mm, blank_mm, v)
        f = simulate(length_mm, width_mm, xs, hs, mat, n_elements=n_elements)
        return [bm.cents(f[0], f1_hz), bm.cents(f[1] / f[0], r2), bm.cents(f[2] / f[0], r3)]

    span = blank_mm - t_min_mm
    lo = [t_min_mm] * 3 + [CUT_EXTENT_BOUNDS[0]]
    hi = [blank_mm] * 3 + [CUT_EXTENT_BOUNDS[1]]
    # coarse multi-start on a SEARCH_ELEMENTS mesh (cheap); it maps the solution family
    coarse = []
    for start in STARTS:
        x0 = [t_min_mm + f * span for f in start[:3]] + [start[3]]
        sol = least_squares(lambda v: res(v, SEARCH_ELEMENTS), x0, bounds=(lo, hi),
                            xtol=1e-9, ftol=1e-9, max_nfev=300)
        coarse.append((max(abs(t) for t in res(sol.x, SEARCH_ELEMENTS)), sol.x))
    family = [c for c in coarse if c[0] <= COARSE_FEASIBLE_CENTS]
    # representative: the family member leaving the most material (largest minimum
    # thickness), else the best coarse fit; polished and reported on the production mesh
    seed = (max(family, key=lambda c: min(c[1][:3])) if family else min(coarse, key=lambda c: c[0]))[1]
    sol = least_squares(res, seed, bounds=(lo, hi), xtol=1e-10, ftol=1e-10, max_nfev=80)
    v, r = sol.x, res(sol.x)
    xs, hs = profile(length_mm, blank_mm, v)
    freqs = simulate(length_mm, width_mm, xs, hs, mat)
    mins = [float(min(c[1][:3])) for c in family]
    feasible = max(abs(t) for t in r) <= FEASIBLE_CENTS
    return {
        "targets": {"f1_hz": round(f1_hz, 4), "f2_over_f1": r2, "f3_over_f1": r3},
        "feasible": bool(feasible),
        "starts": len(coarse), "coarse_family_members": len(family),
        "coarse_family_min_thickness_mm": [round(min(mins), 3), round(max(mins), 3)] if mins else None,
        "coarse_family_cut_extent_u": ([round(min(float(c[1][3]) for c in family), 3),
                                        round(max(float(c[1][3]) for c in family), 3)]
                                       if family else None),
        "residual_cents": [round(t, 3) for t in r],
        "abc_mm_cut_extent_u": [round(float(t), 4) for t in v],
        "min_thickness_mm": round(float(min(v[:3])), 3),
        "at_floor": bool(min(v[:3]) <= t_min_mm + 1e-3),
        "x_mm": [round(t, 4) for t in xs], "thickness_mm": [round(float(t), 4) for t in hs],
        "simulated_hz": [round(t, 3) for t in freqs],
    }


def cents_vs(ref_hz, freqs):
    """``freqs`` relative to ``ref_hz`` in cents (+ means ``freqs`` is sharp)."""
    return [round(bm.cents(f, r), 2) for r, f in zip(ref_hz, freqs)]


def case_a(t_mins=(4.0, 5.0, 6.0)) -> dict:
    L, W, T = PROTO2["length_mm"], PROTO2["width_mm"], PROTO2["end_thickness_mm"]
    meas = PROTO2["measured_hz"]
    r2, r3 = meas[1] / meas[0], meas[2] / meas[0]
    blank = simulate(L, W, [0.0, L], [T, T], AL_2022)
    out = {"envelope": PROTO2, "material": AL_2022,
           "measured_ratios": [round(r2, 4), round(r3, 4)],
           "uncut_blank_hz": [round(v, 3) for v in blank], "designs": {}}
    for t_min in t_mins:
        to_measured = solve_undercut(L, W, T, t_min, AL_2022, meas[0], r2, r3)
        nominal = solve_undercut(L, W, T, t_min, AL_2022, C4_HZ, 4.0, 10.0)
        # Measured modes of the built bar relative to this solver's nominal design;
        # sign: + means the built bar is sharp of the design.
        nominal["measured_minus_design_cents"] = cents_vs(nominal["simulated_hz"], meas)
        out["designs"][f"t_min_{t_min:g}mm"] = {"t_min_mm": t_min,
                                                 "to_measured_modes": to_measured,
                                                 "to_nominal_c4_1_4_10": nominal}
    paper = PROTO2["modelled_hz"]
    out["paper_measured_minus_modelled_cents"] = cents_vs(paper, meas)
    return out


def case_b() -> dict:
    env = F3_ENVELOPE
    L, W, T, tmin = env["length_mm"], env["width_mm"], env["max_thickness_mm"], env["min_thickness_mm"]
    out = {"envelope": env, "target_hz": round(F3_HZ, 4), "ratios": [4.0, 10.0], "by_shear": {}}
    for label, g in (("G_xz_3.0GPa", ROSEWOOD_2021["shear_pa"]),
                     ("G_E_over_16", ROSEWOOD_2021["young_pa"] / 16)):
        mat = dict(ROSEWOOD_2021, shear_pa=g)
        blank = simulate(L, W, [0.0, L], [T, T], mat)
        sol = solve_undercut(L, W, T, tmin, mat, F3_HZ, 4.0, 10.0)
        out["by_shear"][label] = {"shear_pa": g, "uncut_blank_hz": [round(v, 3) for v in blank],
                                  "design": sol}
    return out


# --- optional CalculiX 3-D extrusion (isotropic solid) -------------------------------

def _ccx_modes(length_mm, width_mm, xs_mm, hs_mm, mat) -> list[float]:
    sys.path.insert(0, str(REPO / "tests"))
    import test_beam_modal_ccx_crosscheck as cx  # reuse the pinned deck writer / parser

    E, NU, RHO = mat["young_pa"], mat["poisson"], mat["density_kg_m3"]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        old = (cx.E, cx.NU, cx.RHO)
        cx.E, cx.NU, cx.RHO = E, NU, RHO
        try:
            top = max(hs_mm) / 1000
            cx._write_deck(p / "bar.inp", length_mm / 1000, width_mm / 1000,
                           [x / 1000 for x in xs_mm], [h / 1000 for h in hs_mm], top)
        finally:
            cx.E, cx.NU, cx.RHO = old
        env = dict(os.environ, OMP_NUM_THREADS="1", CCX_NPROC_EQUATION_SOLVER="1")
        subprocess.run(["ccx", "bar"], cwd=p, capture_output=True, check=True, timeout=600, env=env)
        return cx._vertical_bending_hz((p / "bar.dat").read_text())[:3]


def ccx_extrusion(a: dict) -> dict:
    d = a["designs"]["t_min_5mm"]["to_nominal_c4_1_4_10"]
    env = a["envelope"]
    solid = _ccx_modes(env["length_mm"], env["width_mm"], d["x_mm"], d["thickness_mm"], a["material"])
    return {"design": "case A, t_min 5 mm, nominal C4 1:4:10", "ccx_hz": [round(v, 3) for v in solid],
            "solid_minus_beam_cents": cents_vs(d["simulated_hz"], solid),
            "measured_minus_solid_cents": cents_vs(solid, PROTO2["measured_hz"])}


class IncompleteEvidence(ValueError):
    """The payload lacks evidence the canonical report (and the docs) rely on."""


def partial_path(canonical: Path) -> Path:
    return canonical.with_name(canonical.name.removesuffix(".json") + ".partial.json")


def _same_path(a: Path, b: Path) -> bool:
    return Path(a).resolve() == Path(b).resolve()


def validate_complete(doc: dict, claims_doc: Path | None = None) -> None:
    """Raise :class:`IncompleteEvidence` unless ``doc`` is a complete report.

    Complete means: not flagged partial, every required block present, the CalculiX
    block carrying three finite numbers per series and, when ``claims_doc`` is given,
    every claim it cites from the canonical report resolving in ``doc`` to the cited
    value (half a unit of the displayed last digit, as ``check_showcase_claims``).
    """
    import math

    problems = []
    if doc.get("partial"):
        problems.append("payload is flagged partial")
    if doc.get("schema") != SCHEMA:
        problems.append(f"schema is {doc.get('schema')!r}, expected {SCHEMA!r}")
    problems += [f"missing block {k!r}" for k in REQUIRED_BLOCKS if k not in doc]
    ccx = doc.get(CCX_KEY)
    if isinstance(ccx, dict):
        for series in ("ccx_hz", "solid_minus_beam_cents", "measured_minus_solid_cents"):
            vals = ccx.get(series)
            if not (isinstance(vals, list) and len(vals) == 3
                    and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                            and math.isfinite(v) for v in vals)):
                problems.append(f"{CCX_KEY}/{series} is not three finite numbers: {vals!r}")
    elif CCX_KEY in doc:
        problems.append(f"{CCX_KEY} is not an object")
    if claims_doc is not None and not problems:
        sys.path.insert(0, str(REPO / "scripts"))
        import check_showcase_claims as claims

        text = Path(claims_doc).read_text(encoding="utf-8")
        cited = 0
        for m in claims.CLAIM_RE.finditer(text):
            path, _, selector = m.group("source").strip().partition("#")
            if path != CLAIM_SOURCE:
                continue
            cited += 1
            try:
                got = claims.resolve_json(doc, selector)
            except claims.SourceError as exc:
                problems.append(f"cited {selector} ({m.group('value')}): {exc}")
                continue
            tol = float(m.group("tol")) if m.group("tol") else None
            if not claims.compare(m.group("value"), got, tol)[0]:
                problems.append(f"cited {selector} is {got}, docs say {m.group('value')}")
        if cited == 0:
            problems.append(f"no claims citing {CLAIM_SOURCE} found in {claims_doc}")
    if problems:
        raise IncompleteEvidence("; ".join(problems))


def write_atomic(path: Path, doc: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, indent=1) + "\n")
        os.chmod(tmp, 0o644)  # mkstemp creates 0600; keep the report world-readable
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_report(doc: dict, out: Path, canonical: Path | None = None) -> None:
    """Write ``doc`` to ``out``; the canonical path only takes a validated complete report."""
    canonical = OUT if canonical is None else canonical
    if _same_path(out, canonical):
        validate_complete(doc, CLAIMS_DOC)
    elif not doc.get("partial"):
        validate_complete(doc)
    write_atomic(out, doc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ccx", action="store_true",
                    help="add the CalculiX extrusion (needs ccx) and write the complete, canonical report")
    ap.add_argument("--out", type=Path, default=None,
                    help="output path (default: the canonical report with --ccx, "
                         "else its .partial.json sibling)")
    args = ap.parse_args(argv)
    out = args.out if args.out is not None else (OUT if args.ccx else partial_path(OUT))
    if not args.ccx and _same_path(out, OUT):
        print(f"refusing to write a partial report (no --ccx) to the canonical {OUT}", file=sys.stderr)
        return 2
    if args.ccx and shutil.which("ccx") is None:
        print("error: --ccx requested but ccx is not on PATH; nothing written", file=sys.stderr)
        return 2
    doc = {"schema": SCHEMA, "gate": False,
           "note": "partial literature consistency check; reports numbers, not a grading gate. "
                   "Published undercut shapes are 3-D figures and are not reproduced: this checks "
                   "envelope/material/pitch consistency, not shape.",
           "solver": f"{bm.SOLVER_ID}, timoshenko, free-free, {bm.PRODUCTION_ELEMENTS} elements, conformal",
           "parametrisation": {"unknowns": 4, "cut_extent_bounds_u": list(CUT_EXTENT_BOUNDS),
                               "starts": len(STARTS),
                               "description": "symmetric, width-uniform; free thickness a, b, c at "
                                              "u = 0, u_c/3, 2u_c/3 (u = |x-L/2|/(L/2)); full blank "
                                              "for u >= u_c (u_c free); linear between; representative "
                                              "= feasible solution with the largest minimum thickness"},
           "feasible_if_all_residuals_within_cents": FEASIBLE_CENTS,
           CASE_A_KEY: case_a(),
           CASE_B_KEY: case_b()}
    if args.ccx:
        try:
            doc[CCX_KEY] = ccx_extrusion(doc[CASE_A_KEY])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError, KeyError) as exc:
            print(f"error: CalculiX extrusion failed ({type(exc).__name__}: {exc}); nothing written",
                  file=sys.stderr)
            return 2
    else:
        doc["partial"] = True
        doc["missing_evidence"] = [CCX_KEY]
    try:
        write_report(doc, out)
    except IncompleteEvidence as exc:
        print(f"error: refusing to write {out}: {exc}", file=sys.stderr)
        return 2
    if doc.get("partial"):
        print(f"wrote PARTIAL report (no CalculiX evidence) to {out}", file=sys.stderr)
    print(json.dumps({k: v for k, v in doc.items() if k.startswith("case")}, indent=1)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
