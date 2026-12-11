"""An undersized two-leaf fit sample for inspecting the file and joint conventions."""

import json
from pathlib import Path

import trimesh


def build_baseline(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    leaves = [trimesh.creation.box((32, 140, 0.5)).apply_translation((x, 0, 0)) for x in (-18, 18)]
    model = out / "candidate.stl"
    trimesh.util.concatenate(leaves).export(model)
    bom = out / "bom.json"
    data = {
        "entrant_id": "starter",
        "model_id": "fit-sample",
        "material": "opaque_film",
        "mount": "center",
        "angles_deg": [[60, 60], [0, 0]],
    }
    bom.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"model": str(model), "bom": str(bom)}
