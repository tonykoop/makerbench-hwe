"""Fixed-design evidence controls. All replies and reports are synthetic."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest

from makerbench import grading_evidence as ev
from makerbench.canary import CANARY


def digest(data):
    return sha256(data).hexdigest()


INPUT = b"dummy-input"
REPLY = b"dummy-reply"
CASES = (ev.Instance(0, digest(b"zero")), ev.Instance(1, digest(b"one")))
PLAN = ev.Schedule(
    task="dummy",
    version="1",
    spec_sha256=digest(b"spec"),
    split="public-dev",
    instances=CASES,
    protocol="dummy-v1",
    max_turns=3,
    model="dummy-model",
    config_sha256=digest(b"config"),
    evaluator_revision="a" * 40,
    image_sha256=digest(b"image"),
    tools=(("dummy", "1.2"),),
    input_sha256=digest(INPUT),
)


def start(root, plan=PLAN):
    run = ev.Attempt(root, plan, INPUT)
    run.begin(b"prompt")
    return run


def grade(binding, verdicts=("PASS", "PASS"), score=70, **kwargs):
    cells = tuple(
        ev.Cell(case, binding.candidate_sha256, binding.key_sha256, verdict, score)
        for case, verdict in zip(CASES, verdicts)
    )
    verdict = "PASS" if all(v == "PASS" for v in verdicts) else "FAIL"
    return ev.Grade(binding, cells, verdict, score, **kwargs)


def success(root):
    run = start(root)
    run.record(grade(run.bind(REPLY, PLAN.model)))
    return run.finish()


def test_reused_root_is_not_a_reused_attempt(tmp_path):
    old = success(tmp_path)
    run = start(tmp_path)
    run.fail("oversize")
    new = run.finish()
    assert new.path.parent != old.path.parent
    assert old.read()["status"] == "PASS"
    row = new.read()
    assert row["attempt_id"] != old.read()["attempt_id"]
    assert row["status"] == "INCOMPLETE"
    assert row["selected_turn"] is None
    assert row["turns"][0]["candidate_sha256"] is None
    assert row["turns"][0]["reason"] == "oversize"
    assert not list(new.path.parent.rglob("candidate*"))


def test_interrupt_before_commit_has_no_manifest(tmp_path, monkeypatch):
    run = start(tmp_path)
    run.record(grade(run.bind(REPLY, PLAN.model)))

    def interrupt(source, dest):
        assert Path(source).parent == Path(dest).parent
        assert json.loads(Path(source).read_bytes())["status"] == "PASS"
        assert not Path(dest).exists()
        raise OSError("interrupted")

    monkeypatch.setattr(ev.os, "replace", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        run.finish()
    assert not list(tmp_path.rglob("*json"))


def test_wrong_input_and_swapped_manifest(tmp_path):
    with pytest.raises(ValueError):
        ev.Attempt(tmp_path, PLAN, b"dummy-inpuT")
    a, b = success(tmp_path), success(tmp_path)
    a.path.write_bytes(b.path.read_bytes())
    with pytest.raises(ValueError):
        a.export(tmp_path / "public")
    a.path.write_bytes(b"{")
    with pytest.raises(ValueError):
        a.read()


@pytest.mark.parametrize(
    "name",
    [
        "rubble_lifeline/turn_1/candidate.json",
        "two_way_crossing/all_seeds/turn_1/crossing.json",
        "fire_below/seed_0/turn_1/controller.json",
        "fire_below/seed_0/turn_1/grade/referee_report.json",
        "last_voyage/candidate.json",
        "renamed.json",
        "stderr.log",
        "replay.dat",
    ],
)
def test_reject_extra_files_by_default(tmp_path, name):
    receipt = success(tmp_path)
    public = tmp_path / "results/sample"
    receipt.export(public)
    leak = public / name
    leak.parent.mkdir(parents=True, exist_ok=True)
    leak.write_text('{"nested":[{"demo":"DUMMY-ONLY"}]}')
    with pytest.raises(ValueError):
        receipt.audit_export(public)


@pytest.mark.parametrize("location", ["top", "cell", "duplicate", "status", "attested", "model"])
def test_deny_embedded_material_and_metadata_changes(tmp_path, location):
    receipt = success(tmp_path)
    public = tmp_path / "public"
    receipt.export(public)
    receipt.audit_export(public)
    path = public / "summary.json"
    assert REPLY not in path.read_bytes()
    row = json.loads(path.read_bytes())
    assert row["canary"] == CANARY and row["attested"] is False
    assert row["reporting_tier"] == "self_reported"
    assert row["schedule"]["instances"][0]["seed"] == 0
    assert row["turns"][0]["candidate_sha256"] == digest(REPLY)
    if location == "cell":
        row["turns"][0]["cells"][1]["log"] = {"nested": ["DUMMY-ONLY"]}
    elif location == "top":
        row["extra"] = "DUMMY-ONLY"
    elif location == "model":
        row["schedule"]["model"] = "DUMMY-ONLY"
    elif location != "duplicate":
        row[location] = True
    if location == "duplicate":
        path.write_bytes(b'{"status":"DUMMY-ONLY",' + path.read_bytes()[1:])
    else:
        path.write_text(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    with pytest.raises(ValueError):
        receipt.audit_export(public)
    with pytest.raises(FileExistsError):
        receipt.export(public)


def test_cannot_use_another_attempt_or_turn(tmp_path):
    first = start(tmp_path)
    report = grade(first.bind(REPLY, PLAN.model))
    first.record(report)
    second = start(tmp_path)
    first.begin(b"prompt")
    for run in first, second:
        assert run.bind(REPLY, PLAN.model) != report.binding
        with pytest.raises(ValueError):
            run.record(report)
        with pytest.raises(ValueError):
            run.finish()


@pytest.mark.parametrize(
    "fault",
    [
        "digest",
        "seed",
        "fingerprint",
        "short",
        "duplicate",
        "reversed",
        "bad_pass",
        "score",
        "nan",
        "nested",
        "bool",
    ],
)
def test_wrong_cell_cannot_complete_a_grade(tmp_path, fault):
    run = start(tmp_path)
    report = grade(run.bind(REPLY, PLAN.model))
    a, b = report.cells
    bad = {
        "digest": (a, replace(b, candidate_sha256=digest(b"dummy-replY"))),
        "seed": (a, replace(b, instance=replace(b.instance, seed=2))),
        "fingerprint": (a, replace(b, instance=replace(b.instance, fingerprint_sha256="f" * 64))),
        "short": (a,),
        "duplicate": (a, a),
        "reversed": (b, a),
        "bad_pass": (a, replace(b, verdict="FAIL")),
        "score": (a, replace(b, score=True)),
        "nan": (a, replace(b, score=float("nan"))),
        "nested": (a, replace(b, verdict={"reply": "DUMMY-ONLY"})),
        "bool": (a, replace(b, instance=replace(b.instance, seed=True))),
    }
    with pytest.raises(ValueError):
        run.record(replace(report, cells=bad[fault]))
    run.fail("identity")
    assert run.finish().read()["status"] == "NOT_COMPARABLE"


def test_whole_turn_selection_no_stitching_and_earliest_tie(tmp_path):
    run = start(tmp_path)
    run.record(grade(run.bind(b"a", PLAN.model), ("PASS", "FAIL"), efficiency=1))
    for reply in (b"b", b"c"):
        path = run.begin(b"retry")
        assert path.is_dir() and not list(path.iterdir())
        run.record(grade(run.bind(reply, PLAN.model), ("FAIL", "PASS"), efficiency=2))
    with pytest.raises(ValueError):
        run.begin(b"too many")
    row = run.finish().read()
    assert row["status"] == "FAIL"
    assert row["selected_turn"] == row["best_turn"] == 2
    assert [t["candidate_sha256"] for t in row["turns"]] == [digest(x) for x in (b"a", b"b", b"c")]


@pytest.mark.parametrize(
    "reason,status,selected",
    [
        ("launch", "AGENT_ERROR", None),
        ("timeout", "AGENT_ERROR", None),
        ("referee", "AGENT_ERROR", None),
        ("identity", "NOT_COMPARABLE", None),
        ("invalid", "FAIL", 1),
    ],
)
def test_previous_grade_then_error(tmp_path, reason, status, selected):
    run = start(tmp_path)
    run.record(grade(run.bind(REPLY, PLAN.model), ("PASS", "FAIL")))
    run.begin(b"retry")
    run.fail(reason)
    row = run.finish().read()
    assert row["best_turn"] == 1 and row["selected_turn"] == selected
    assert row["status"] == status
    assert row["turns"][1]["score"] is None and row["turns"][1]["cells"] == []


def test_observed_identity_drift_blocks_selection(tmp_path):
    run = start(tmp_path)
    run.record(grade(run.bind(REPLY, PLAN.model)))
    run.begin(b"retry")
    run.record(grade(run.bind(REPLY, "unexpected-model")))
    receipt = run.finish()
    assert receipt.read()["status"] == "NOT_COMPARABLE"
    assert receipt.read()["selected_turn"] is None
    assert b"unexpected-model" not in receipt.path.read_bytes()


@pytest.mark.parametrize(
    "bad",
    [
        {"split": "other"},
        {"instances": ()},
        {"instances": CASES[:1] * 2},
        {"max_turns": True},
        {"image_sha256": "latest"},
        {"task": "../dummy"},
        {"protocol": '{"x":[]}'},
        {"tools": (("log", "/tmp/dummy"),)},
        {"config_sha256": "bad"},
        {"model": ["dummy"]},
    ],
)
def test_schedule_allowlist(tmp_path, bad):
    with pytest.raises(ValueError):
        start(tmp_path, replace(PLAN, **bad))


def test_identity_change_overrides_later_invalid_reply(tmp_path):
    run = start(tmp_path)
    run.record(grade(run.bind(REPLY, PLAN.model)))
    run.begin(b"retry")
    run.bind(b"bad", "wrong")
    run.fail("invalid")
    row = run.finish().read()
    assert row["status"] == "NOT_COMPARABLE"
    assert row["selected_turn"] is None


@pytest.mark.parametrize("fault", ["top", "nested", "status", "digest", "selection", "schedule"])
def test_even_rehashing_does_not_bypass_schema(tmp_path, fault):
    receipt = success(tmp_path)
    row = receipt.read()
    turn = row["turns"][0]
    if fault == "top":
        row["replay"] = "DUMMY-ONLY"
    if fault == "nested":
        turn["cells"][0]["instance"]["opaque"] = "DUMMY-ONLY"
    if fault == "status":
        turn["status"] = "DUMMY-ONLY"
    if fault == "digest":
        turn["cells"][1]["candidate_sha256"] = "0" * 64
    if fault == "selection":
        row["selected_turn"] = 2
    if fault == "schedule":
        row["schedule"]["model"] = "DUMMY-ONLY"
    data = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()
    receipt.path.write_bytes(data)
    repinned = replace(receipt, sha256=digest(data))
    with pytest.raises(ValueError):
        repinned.export(tmp_path / "public")
    assert not (tmp_path / "public").exists()


def test_failed_flush_is_not_a_commit(monkeypatch, tmp_path):
    def fail_flush(fd):
        raise OSError("flush")

    monkeypatch.setattr(ev.os, "fsync", fail_flush)
    with pytest.raises(OSError, match="flush"):
        success(tmp_path)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "directory"])
def test_only_regular_summary_files(tmp_path, kind):
    receipt = success(tmp_path)
    root = tmp_path / "public"
    root.mkdir()
    path = root / "summary.json"
    if kind == "symlink":
        path.symlink_to(receipt.path)
    elif kind == "hardlink":
        path.hardlink_to(receipt.path)
    else:
        path.mkdir()
    with pytest.raises(ValueError):
        receipt.audit_export(root)


def test_priority_then_score_and_pass_first(tmp_path):
    run = start(tmp_path)
    run.record(grade(run.bind(b"a", None), ("FAIL", "FAIL"), score=90))
    run.begin(b"retry")
    run.record(grade(run.bind(b"b", None), ("PASS", "FAIL"), score=50, priority=1))
    assert run.finish().read()["selected_turn"] == 2
    run = start(tmp_path)
    run.record(grade(run.bind(b"a", None), ("PASS", "FAIL"), score=90, priority=1))
    run.begin(b"retry")
    run.record(grade(run.bind(b"b", None), score=0))
    row = run.finish().read()
    assert row["selected_turn"] == 2 and row["status"] == "PASS"
    assert row["turns"][1]["observed_model"] is None


def test_lifecycle_guards_and_untrusted_values(tmp_path):
    run = ev.Attempt(tmp_path, PLAN, INPUT)
    with pytest.raises(ValueError):
        run.finish()
    run.begin(b"prompt")
    with pytest.raises(ValueError):
        run.begin(b"retry")
    with pytest.raises(ValueError):
        run.fail("DUMMY-ONLY")
    binding = run.bind(REPLY, PLAN.model)
    with pytest.raises(ValueError):
        run.bind(REPLY, PLAN.model)
    with pytest.raises(ValueError):
        run.record(grade(binding, score=float("inf")))
    run.record(grade(binding))
    receipt = run.finish()
    with pytest.raises(ValueError):
        run.finish()
    with pytest.raises(ValueError):
        run.begin(b"retry")
    assert receipt.read()["turns"][0]["observed_model"] == PLAN.model


def test_cannot_attach_cells_from_another_attempt_to_new_binding(tmp_path):
    first = start(tmp_path)
    earlier = grade(first.bind(REPLY, PLAN.model))
    first.record(earlier)
    first.finish()
    second = start(tmp_path, replace(PLAN, version="2"))
    new = grade(second.bind(REPLY, PLAN.model))
    with pytest.raises(ValueError):
        second.record(replace(new, cells=(new.cells[0], earlier.cells[1])))


@pytest.mark.parametrize(
    "field,value",
    [
        ("task", "dummy2"),
        ("version", "2"),
        ("spec_sha256", "f" * 64),
        ("instances", CASES[::-1]),
        ("protocol", "other"),
        ("max_turns", 1),
        ("model", "different"),
        ("config_sha256", "1" * 64),
        ("evaluator_revision", "0" * 40),
        ("image_sha256", None),
        ("tools", (("dummy", "2.0"),)),
        ("input_sha256", "2" * 64),
    ],
)
def test_receipt_requires_exact_independent_schedule(tmp_path, field, value):
    receipt = success(tmp_path)
    with pytest.raises(ValueError):
        replace(receipt, schedule=replace(PLAN, **{field: value})).read()
    with pytest.raises(ValueError):
        replace(receipt, attempt_id="f" * 32).read()


def test_short_write_never_commits(tmp_path, monkeypatch):
    make_file = ev.NamedTemporaryFile

    def short_writer(**kwargs):
        tmp = make_file(**kwargs)
        write = tmp.write
        tmp.write = lambda data: write(data[:6])
        return tmp

    monkeypatch.setattr(ev, "NamedTemporaryFile", short_writer)
    with pytest.raises(OSError, match="partial"):
        success(tmp_path)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_private_turn_sidecars_stay_private(tmp_path):
    run = ev.Attempt(tmp_path / "private", PLAN, INPUT)
    turn = run.begin(b"prompt")
    (turn / "renamed.json").write_text('{"demo":"DUMMY-ONLY"}')
    (turn / "runner.log").write_text("DUMMY-ONLY")
    run.record(grade(run.bind(REPLY, PLAN.model)))
    receipt = run.finish()
    root = tmp_path / "public"
    receipt.export(root)
    assert list(root.iterdir()) == [root / "summary.json"]
    assert b"DUMMY-ONLY" not in (root / "summary.json").read_bytes()
    assert receipt.sha256 == digest((root / "summary.json").read_bytes())


@pytest.mark.parametrize("observed", [PLAN.model, "alternate"])
def test_observation_without_candidate(tmp_path, observed):
    run = start(tmp_path)
    run.fail("invalid", observed)
    receipt = run.finish()
    (row,) = receipt.read()["turns"]
    assert row["observed_model_sha256"] == digest(observed.encode())
    assert row["observed_model"] == (observed if observed == PLAN.model else None)
    assert row["candidate_sha256"] is row["key_sha256"] is None
    assert row["reason"] == ("invalid" if observed == PLAN.model else "identity")
    assert receipt.read()["selected_turn"] is None
