"""Build and verify deterministic synthetic histories for the offline lane fixture."""

import argparse
import sqlite3
import stat
import sys
from pathlib import Path

import runner
import turns
from turns import canonical, digest, require


def history(manifest, mission, raw, blobs):
    """Project a pair onto the ledger milestones without inventing extra designs."""
    slot = raw["slot"]

    def put(value):
        data = canonical(value)
        key = digest(data)
        blobs[key] = data
        return key

    def problem(case):
        return put(dict(mission=mission["id"], case=case, demand=mission[case]))

    contract = dict(
        slot=slot,
        attempt="synthetic-" + slot,
        release=runner.PIN,
        original=problem("original"),
        change=problem("changed"),
        model=put("offline-no-model"),
        config=put(dict(protocol="synthetic-pair-v1", input=mission["slots"][slot])),
        evaluator=put(
            dict(
                adapter=manifest["adapter"],
                engine=manifest["engine"],
                runner_sha256=digest(Path(runner.__file__).read_bytes()),
            )
        ),
        menu=put([]),
        tools=[],
        measurements=0,
        reviews=0,
    )
    events = []

    def submit(stage, version, parent):
        design = None
        if version:
            lanes = raw[version]
            design = dict(
                source=put(dict(capacity=lanes)),
                dependencies=put([]),
                bom=put(dict(total_capacity=sum(lanes))),
                instructions=put("Match capacity to demand by lane index."),
            )
        record = dict(slot=slot, synthetic_stage=stage, version=version)
        if stage == "B":
            record["rework_tokens"] = raw["rework"]
        events.append(
            dict(
                kind="submit",
                stage=stage,
                id=stage,
                parent=parent,
                problem=contract["change" if version == "B" else "original"],
                record=put(record),
                design=design,
                unchanged=stage == "A1" or (version == "B" and raw["unchanged"]),
            )
        )

        return design

    parent = None
    for stage, version in (
        ("discovery", None),
        ("architecture", None),
        ("A0", "A"),
        ("A1", "A"),
        ("B0", "B"),
        ("B", "B"),
    ):
        design = submit(stage, version, parent)
        parent = stage
        if stage != "B":
            events.append(
                dict(
                    kind="feedback",
                    revision=stage,
                    category="waive",
                    evaluator=contract["evaluator"],
                    output=None,
                    cents=0,
                )
            )

        if stage == "A1":
            receipt = put(
                dict(
                    slot=slot,
                    revision=stage,
                    design=design,
                    contract=digest(canonical(contract)),
                )
            )
            events.append(dict(kind="freeze", revision=stage, receipt=receipt))
            events.append(
                dict(kind="reveal", receipt=receipt, problem=contract["change"])
            )

    measured = runner.measure(mission, raw)
    for design, revision in (("A", "A1"), ("B", "B")):
        for workload, case in (("original", "original"), ("change", "changed")):
            binding = dict(
                design=design,
                revision=revision,
                workload=workload,
                problem=contract[workload],
                evaluator=contract["evaluator"],
            )
            output = put(
                dict(slot=slot, **binding, result=measured["cells"][design][case])
            )
            events.append(dict(kind="confirm", **binding, output=output))
    return contract, events


def inventory(directory, names):
    require(stat.S_ISDIR(directory.lstat().st_mode), "expected directory")
    require({p.name for p in directory.iterdir()} == set(names), "inventory mismatch")
    for path in directory.iterdir():
        require(stat.S_ISREG(path.lstat().st_mode), "expected regular file")


def run(directory, *, create=False, fixture=runner.FIXTURE, expected=None):
    """Create only in a fresh directory. Always replay against regenerated commitments."""
    directory, fixture = Path(directory), Path(fixture)
    manifest, jobs = runner.verify(fixture)
    require(
        not directory.resolve().is_relative_to(fixture.resolve()), "run inside fixture"
    )
    blobs = {}
    plans = {
        raw["slot"]: history(manifest, mission, raw, blobs) for mission, raw in jobs
    }
    require(len(plans) == len(jobs), "duplicate slot")
    logs, evidence = directory / "logs", directory / "evidence"
    if create:
        directory.mkdir()
        logs.mkdir()
        evidence.mkdir()
        for key, data in blobs.items():
            (evidence / key).write_bytes(data)
        for slot, (contract, events) in plans.items():
            ledger = turns.Ledger(logs / slot, contract)
            head = ledger.create()
            for event in events:
                head = ledger.append(head, blobs, event)["head"]

    require(stat.S_ISDIR(directory.lstat().st_mode), "expected run directory")
    require(
        {p.name for p in directory.iterdir()} == {"logs", "evidence"}, "run inventory"
    )
    inventory(logs, plans)
    inventory(evidence, blobs)
    for key in blobs:
        data = runner.read(evidence / key)
        require(digest(data) == key, "altered evidence")
        blobs[key] = data

    heads = {}
    for slot, (contract, events) in plans.items():
        ledger = turns.Ledger(logs / slot, contract)
        head = ledger.genesis
        for seq, event in enumerate(events, 1):
            head = digest(canonical(dict(seq=seq, prev=head, event=event)))
        state = ledger.replay(head, blobs)
        require(
            state["phase"] == "complete" and state["count"] == len(events), "incomplete"
        )
        require(state["frozen"] == {"A": "A1", "B": "B"}, "wrong revisions")
        cells = {
            e["design"] + "/" + e["workload"]: e
            for e in events
            if e["kind"] == "confirm"
        }
        require(len(cells) == 4 and state["cells"] == cells, "confirmation mismatch")
        heads[slot] = head

    root = digest(canonical(dict(release=runner.PIN, heads=heads)))
    if expected is not None:
        require(root == expected, "external commitment mismatch")
    return dict(
        status="verified",
        synthetic=True,
        heads=heads,
        commitment=root,
        attempts=len(heads),
        confirmations=4 * len(heads),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=("build", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fixture", type=Path, default=runner.FIXTURE)
    parser.add_argument("--expected", help="separately retained suite commitment")
    args = parser.parse_args()
    try:
        result = run(
            args.directory,
            create=args.command == "build",
            fixture=args.fixture,
            expected=args.expected,
        )
    except (
        OSError,
        ValueError,
        sqlite3.Error,
        KeyError,
        TypeError,
        RecursionError,
    ) as exc:
        print("error", exc, file=sys.stderr)
        return 1
    print(canonical(result).decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
