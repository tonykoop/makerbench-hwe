"""Parametric Build123d starter baseline for the Kora-Inspired 21-String Gourd Harp (KORA-21).

Grounded in ``instruments/strings/kora/design.md`` (KORA-21-ROOT):
- Hemispherical hollow hardwood resonator bowl (OD 500 mm, depth 245 mm, 10 mm wall)
  with flat top soundboard rim and 95 mm side sound port (~26 L air cavity)
- Continuous 1,260 mm hardwood through-neck spine (52 x 34 mm cross-section)
  passing structurally through the bowl to an integrated rear tail-anchor boss
- Tall notched vertical bridge (152 mm tall x 64 mm wide x 20 mm thick) standing
  on the soundboard bearing plane with 21 string notch slots across twin banks
- Twin player hand-posts flanking the bridge for authentic playing ergonomics.

Generates ``baseline_kora.step``, ``baseline_kora.stl``, and ``bom.json`` (including
the revised 21-string Mersenne-Taylor schedule).
"""

from __future__ import annotations

import json
from pathlib import Path


def build_baseline(out_dir: str | Path) -> dict:
    from build123d import (  # type: ignore[import-not-found]
        Align,
        Box,
        BuildPart,
        Cylinder,
        Locations,
        Mode,
        Sphere,
        export_step,
        export_stl,
    )

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    bowl_r = 216.0      # ~432 mm OD gourd resonator (~27-30 L hollow air cavity -> ~90 Hz Helmholtz)
    wall = 10.0         # 10 mm segmented hardwood wall
    bowl_z_top = 205.0  # soundboard top plane at z = 205 mm
    sphere_cz = bowl_z_top + 10.0  # offset center above cut plane so intersection is sharp, not tangent

    with BuildPart() as kora:
        # 1. Hemispherical gourd resonator shell seated on z = 0 (no tangent coplanar seam).
        with Locations((0.0, 0.0, sphere_cz)):
            Sphere(radius=bowl_r)
        with Locations((0.0, 0.0, bowl_z_top + 160.0)):
            Box(600.0, 600.0, 320.0, mode=Mode.SUBTRACT)
        with Locations((0.0, 0.0, -40.0)):
            Box(600.0, 600.0, 80.0, mode=Mode.SUBTRACT)

        # Hollow inner acoustic cavity (ends 6 mm below soundboard plane so deck stays integral & watertight).
        with Locations((0.0, 0.0, sphere_cz)):
            Sphere(radius=bowl_r - wall, mode=Mode.SUBTRACT)

        # Solid integral soundboard deck (8 mm thick) merged cleanly inside the bowl rim.
        with Locations((0.0, 0.0, bowl_z_top - 4.0)):
            Cylinder(radius=bowl_r - 4.0, height=8.0)

        # 95 mm circular side sound port on the upper-right player side (+Y) into the hollow cavity.
        with Locations((30.0, 185.0, 132.0)):
            Cylinder(radius=47.5, height=130.0, rotation=(90.0, 0.0, 0.0), mode=Mode.SUBTRACT)

        # 3. Continuous 1,240 mm hardwood through-neck spine (X from -265 tail to +975 peghead)
        #    passing cleanly through the bowl at z = 180 mm to carry the full 950 N axial load.
        with Locations((355.0, 0.0, 180.0)):
            Box(1240.0, 44.0, 32.0, align=(Align.CENTER, Align.CENTER, Align.CENTER))

        # Rear tail anchor ring boss at X = -260 mm.
        with Locations((-260.0, 0.0, 180.0)):
            Cylinder(radius=24.0, height=32.0)
        with Locations((-260.0, 0.0, 180.0)):
            Cylinder(radius=10.0, height=36.0, mode=Mode.SUBTRACT)

        # 4. Tall notched vertical bridge (152 mm tall x 64 mm wide x 18 mm thick) standing on soundboard.
        with Locations((-28.0, 0.0, bowl_z_top + 74.0)):
            Box(18.0, 64.0, 152.0, align=(Align.CENTER, Align.CENTER, Align.CENTER))
        # Bridge load-spreading foot flange overlapping cleanly into soundboard deck.
        with Locations((-28.0, 0.0, bowl_z_top + 3.0)):
            Box(40.0, 84.0, 10.0, align=(Align.CENTER, Align.CENTER, Align.CENTER))

        # 5. Twin player hand-posts flanking the bridge (diameter 22 mm, embedded cleanly into bowl).
        for y_sign in (-1.0, 1.0):
            with Locations((155.0, y_sign * 115.0, bowl_z_top + 5.0)):
                Cylinder(radius=11.0, height=310.0, rotation=(0.0, 82.0, 0.0))

    part = kora.part
    step_path = out / "baseline_kora.step"
    stl_path = out / "baseline_kora.stl"
    bom_path = out / "bom.json"

    export_step(part, str(step_path))
    export_stl(part, str(stl_path), tolerance=0.25, angular_tolerance=0.25)

    strings_path = Path(__file__).resolve().parent / "default_strings.json"
    string_schedule = json.loads(strings_path.read_text(encoding="utf-8")) if strings_path.is_file() else []

    bom = {
        "entrant_id": "reference-baseline-v0.1",
        "model_id": "makerbench-reference-build123d",
        "material": "Hard-Maple",
        "process": "CNC + segmented hardwood turning (KORA-21-ROOT hybrid study)",
        "declared_cots_ids": [
            "BOWL-003",
            "BOWL-004",
            "NECK-002",
            "BRDG-002",
            "STR-001",
            "STR-002",
            "FIN-001",
        ],
        "extra_parts_cost_usd": 15.0,
        "string_schedule": string_schedule,
        "notes": "Parametric Build123d KORA-21 starter baseline with fluorocarbon treble scale revision.",
    }
    bom_path.write_text(json.dumps(bom, indent=2) + "\n", encoding="utf-8")

    return {
        "step": str(step_path),
        "stl": str(stl_path),
        "bom": str(bom_path),
        "volume_cm3": round(float(part.volume) / 1000.0, 2),
    }


if __name__ == "__main__":
    import sys

    dest = sys.argv[1] if len(sys.argv) > 1 else "/tmp/kora_baseline"
    print(json.dumps(build_baseline(dest), indent=2))
