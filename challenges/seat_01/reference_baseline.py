"""Starter stock layout with deliberately low preload."""

import json


def build_baseline(out_dir):
    from build123d import Box, Compound, Pos, export_step

    jaws = [
        Pos(x, y, z) * Box(w, 20, h)
        for y in (-40, 40)
        for x, z, w, h in [(0, -5, 6, 10), (46, -5, 6, 10), (20, 20, 8, 28)]
    ]
    export_step(Compound(children=jaws), str(out_dir / "fixture.step"))
    (out_dir / "bom.json").write_text(
        json.dumps(dict(order=["A", "B"], force_N=dict(A=160, B=160)))
    )
