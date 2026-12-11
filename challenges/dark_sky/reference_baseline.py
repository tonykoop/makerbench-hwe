"""One unmodified stock head for checking the artifact pipeline."""

import json
from pathlib import Path

import trimesh


def build_baseline(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    model, bom = out / "candidate.stl", out / "bom.json"
    blank = trimesh.creation.box(extents=[60, 40, 20])
    blank.apply_translation([0, 800, 0])
    blank.export(model)
    data = dict(
        entrant_id="starter",
        model_id="blank",
        material="sealed_aluminium",
        market=[1],
        detour=[1],
        closing=[1],
    )
    bom.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"model": str(model), "bom": str(bom)}
