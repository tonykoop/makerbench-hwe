"""Exhibits must stay aligned with the released public records and remain unranked."""

import hashlib
import json
from pathlib import Path
import re

import pytest

SITE = Path(__file__).resolve().parents[1] / "site"
PACKETS = json.loads(
    re.search(r"const pins = (\{.*?\});", (SITE / "assets/comparison.js").read_text(), re.S)[1]
)
MISSIONS = re.findall(r'<option value="([a-z_]+)">', (SITE / "compare.html").read_text())


def test_coverage():
    assert len(MISSIONS) == len(set(MISSIONS)) == 4
    assert set(PACKETS) == {
        f"data/replays/{m}/{e}.json" for m in MISSIONS for e in ("claude-code", "codex-cli")
    }


@pytest.mark.parametrize("mission", MISSIONS)
def test_record_pairs(mission):
    [row] = [
        x
        for x in json.loads((SITE / "data/challenges.json").read_text())["challenges"]
        if x["challenge_id"] == mission
    ]
    profiles = []
    for entrant in ("claude-code", "codex-cli"):
        [entry] = [x for x in row["entries"] if x["entrant_id"] == entrant]
        assert entry["reporting_tier"] == "self_reported"
        url = entry["replay_json"]
        raw = (SITE / url).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == PACKETS[url]
        packet = json.loads(raw)
        for field in ("model_id", "entrant_id", "verdict", "mission_score"):
            assert packet[field] == entry[field]
        assert packet["challenge_id"] == mission
        rc = entry["run_conditions"]
        assert rc["split"] == "public-dev" and rc["seed"] == 0 and rc["tools"] == "off"
        [turn] = [t for t in rc["turns"] if t["turn"] == rc["published_turn"]]
        assert turn["status"] == "graded" and turn["mission_score"] == entry["mission_score"]
        assert turn["verdict"] == entry["verdict"]
        for call in packet["summary_callouts"]:
            assert entry["gates"][call["gate"]]["status"] == call["severity"]
        profiles.append(
            (
                rc["referee_image"],
                rc["max_turns"],
                rc["confinement"]["mode"],
                packet["timeline_mode"],
                [t["t_norm"] for t in packet["timeline"]],
            )
        )
    assert profiles[0] == profiles[1]


def test_no_illustrations_enter_comparisons():
    assert not set(MISSIONS) & {
        row["id"]
        for group in json.loads((SITE / "grand-challenges.json").read_text()).values()
        for row in group
    }
    for key in ("pcb", "planetary", "grand-challenges"):
        assert "data/replays/" not in (SITE / (key + ".html")).read_text()
    assert (SITE / "grand-challenges.html").read_text().count("data-difficulty=") == 12
    assert "Mission proposal" in (SITE / "pcb.html").read_text()
