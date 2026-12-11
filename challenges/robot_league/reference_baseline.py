"""Fit-check starter. Both robots remain parked."""

import json
from pathlib import Path


def build_baseline(out_dir):
    import trimesh

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for i in range(2):
        deck = trimesh.creation.box(extents=(320, 320, 10))
        deck.apply_translation((0, 0, 5))
        deck.export(out / f"deck{i}.stl")
    parked = {"material": "ply", "cells": 2, "rules": [{"when": "always", "target": "stay"}]}
    (out / "bom.json").write_text(json.dumps({"robots": [parked, parked]}, indent=2))
    return {"model": str(out / "deck0.stl"), "bom": str(out / "bom.json")}
