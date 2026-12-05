"""Starter baseline for THERM-FIX-01 (metrology fixture that passes cold and fails hot).

An editable build123d script, in the same form an entrant submits: it defines
``build_candidate(out_dir)`` and writes one solid to ``candidate.step`` plus a
``bom.json`` naming a material and a process from the locked tables.

Layout (mm, table plane z = 0, target plane z = 80):

* six clamp pads, the only things that touch the table;
* a **motor deck** on the +x side that carries the motor pad and conducts its
  heat into the four nearest clamp pads (B1, B2, C1, C2);
* a separate **target frame** on the -x side: a deck on pads A1 and A2 with two
  links to the middle pads B1 and B2, and a hollow tower up to the target pad.

The two halves meet only at the two middle clamp pads. The motor gets four pads
to cool through; the target frame gets a wide four-pad stance; and the only heat
that reaches the target frame is what leaks through the shared pads.

Every dimension below is a parameter. Needs ``build123d`` (it is in the Referee
image; ``pip install build123d`` elsewhere).
"""

from __future__ import annotations

import json
from pathlib import Path

# --- fixed interfaces (from challenge.json; do not move these) ---------------
BOLTS_XY = [(-68.0, -38.0), (-68.0, 38.0), (0.0, -38.0), (0.0, 38.0), (68.0, -38.0), (68.0, 38.0)]
HOLE_DIAMETER = 6.6
PAD_DIAMETER = 14.0
PAD_SEAT_Z = 8.0
TOOL_ACCESS_DIAMETER = 16.0
RELIEF_Z = 1.0
MOTOR_PAD_TOP_Z = 12.0
TARGET_Z = 80.0
TARGET_PAD_BOX = (-44.0, -16.0, -12.0, 12.0)  # x_min, x_max, y_min, y_max

# --- design parameters (edit these) ------------------------------------------
DESIGN = {
    # motor deck: x range, y range; its top is the motor pad plane
    "motor_deck_x": (0.0, 80.0),
    "motor_deck_y": (-50.0, 50.0),
    # target frame deck: x range, y range, top z
    "frame_deck_x": (-76.0, -12.0),
    "frame_deck_y": (-46.0, 46.0),
    "frame_deck_top_z": 8.0,
    # links from the frame deck to the middle pads: they span |y| from this value to the deck edge
    "link_inner_y": 30.0,
    "link_end_x": -5.0,
    # tower: x range, y range, wall and cap thickness (wall 0 = solid)
    "tower_x": (-56.0, -12.0),
    "tower_y": (-24.0, 24.0),
    "tower_wall": 4.0,
    "tower_cap": 5.0,
    # optional extra bar joining the two decks along y = 0: (half_width_y, top_z), or None
    "bridge": None,
    # optional lightening pockets: boxes (x0, x1, y0, y1, z0, z1) cut out before the interfaces are added
    "pockets": (),
}

MATERIAL = "AL6061-T6"
PROCESS = "cnc_milling"


def _box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float):
    from build123d import Box, Pos

    return Pos((x0 + x1) / 2.0, (y0 + y1) / 2.0, (z0 + z1) / 2.0) * Box(x1 - x0, y1 - y0, z1 - z0)


def fixture_solid(**overrides):
    """Build the fixture as one build123d solid. ``overrides`` replace entries of ``DESIGN``."""
    from build123d import Cylinder, Pos

    d = {**DESIGN, **overrides}
    fx0, fx1 = d["frame_deck_x"]
    fy0, fy1 = d["frame_deck_y"]
    ftop = d["frame_deck_top_z"]
    mx0, mx1 = d["motor_deck_x"]
    my0, my1 = d["motor_deck_y"]
    tx0, tx1 = d["tower_x"]
    ty0, ty1 = d["tower_y"]
    wall, cap = d["tower_wall"], d["tower_cap"]

    # target frame: deck, links to the middle pads, tower with a capped top
    part = _box(fx0, fx1, fy0, fy1, RELIEF_Z, ftop)
    for sign in (-1.0, 1.0):
        ya, yb = sorted((sign * d["link_inner_y"], sign * abs(fy1)))
        part += _box(fx1 - 1.0, d["link_end_x"], ya, yb, RELIEF_Z, min(ftop, PAD_SEAT_Z))
    tower = _box(tx0, tx1, ty0, ty1, ftop - 0.5, TARGET_Z)
    part += tower
    px0, px1, py0, py1 = TARGET_PAD_BOX
    part += _box(px0, px1, py0, py1, TARGET_Z - cap, TARGET_Z)

    # motor deck
    part += _box(mx0, mx1, my0, my1, RELIEF_Z, MOTOR_PAD_TOP_Z)
    if d["bridge"] is not None:
        half_w, top_z = d["bridge"]
        part += _box(fx1 - 1.0, mx0 + 1.0, -half_w, half_w, RELIEF_Z, top_z)
    if wall > 0.0:
        # the tower is hollowed from the underside, straight through the deck, so the
        # cavity is open and can be machined (the Referee rejects enclosed voids)
        part -= _box(tx0 + wall, tx1 - wall, ty0 + wall, ty1 - wall, -1.0, TARGET_Z - cap)
    for pocket in d["pockets"]:
        part -= _box(*pocket)

    # fixed interfaces last, so no design edit can bury them
    for bx, by in BOLTS_XY:
        part += Pos(bx, by, PAD_SEAT_Z / 2.0) * Cylinder(PAD_DIAMETER / 2.0, PAD_SEAT_Z)
    for bx, by in BOLTS_XY:
        part -= Pos(bx, by, TARGET_Z / 2.0) * Cylinder(HOLE_DIAMETER / 2.0, TARGET_Z + 2.0)
        part -= Pos(bx, by, PAD_SEAT_Z + TARGET_Z / 2.0) * Cylinder(TOOL_ACCESS_DIAMETER / 2.0, TARGET_Z)
    return part


def build_candidate(out_dir) -> dict:
    """Write ``candidate.step`` and ``bom.json`` into ``out_dir``."""
    from build123d import export_step

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    part = fixture_solid()
    export_step(part, str(out / "candidate.step"))
    bom = {
        "entrant_id": "reference-baseline",
        "model_id": "THERM-FIX-01 starter baseline",
        "material": MATERIAL,
        "process": PROCESS,
    }
    (out / "bom.json").write_text(json.dumps(bom, indent=2) + "\n", encoding="utf-8")
    return {
        "challenge_id": "therm_fix_01_metrology_fixture",
        "model": "candidate.step",
        "bom": "bom.json",
        "volume_cm3": round(float(part.volume) / 1000.0, 2),
    }


build_baseline = build_candidate  # the name `referee_cli build-baseline` calls
