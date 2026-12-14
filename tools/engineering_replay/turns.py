"""Offline single-attempt ledger. All public digests are lowercase SHA-256."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing


class Invalid(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def digest(data):
    require(type(data) is bytes, "expected bytes")
    return hashlib.sha256(data).hexdigest()


def fields(obj, names):
    require(type(obj) is dict and set(obj) == set(names.split()), "wrong fields")


def name(value):
    require(
        type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value),
        "invalid identifier",
    )


def number(value):
    require(type(value) is int and value >= 0, "expected nonnegative integer")


def artifact(key, blobs):
    require(
        type(key) is str and key in blobs and digest(blobs[key]) == key,
        "missing or altered artifact",
    )


def initial(c):
    fields(
        c,
        "attempt slot release original change model config evaluator menu tools reviews measurements",
    )
    for k in ("attempt", "slot"):
        name(c[k])
    for k in ("release", "original", "change", "model", "config", "evaluator", "menu"):
        require(type(c[k]) is str and re.fullmatch("[0-9a-f]{64}", c[k]), "bad pin")
    require(c["original"] != c["change"], "identical problems")
    require(type(c["tools"]) is list, "tool list")
    for tool in c["tools"]:
        name(tool)
    require(len(set(c["tools"])) == len(c["tools"]), "duplicate tool")
    for k in ("reviews", "measurements"):
        number(c[k])
    return dict(
        head=digest(canonical(["turns-v1", c])),
        count=0,
        phase="discovery",
        problem=c["original"],
        revisions={},
        last=None,
        frozen={},
        feedback=[],
        requests={},
        resumptions=[],
        calls={},
        active=None,
        interruption=None,
        failures=[],
        cells={},
        totals=dict(
            calls=0,
            elapsed_ms=0,
            tokens=0,
            cpu_ms=0,
            tool_uses=0,
            measurements=0,
            reviews=0,
            measurement_cents=0,
        ),
    )


# Submission -> allowed response class, then next milestone.
FLOW = {
    "discovery": ("clarification", "architecture"),
    "architecture": ("measurement", "A0"),
    "A0": ("trace", "A1"),
    "A1": ("replay", "freeze"),
    "B0": ("prior_service", "B"),
}


def transition(s, e, c, blobs):
    require(type(e) is dict and type(e.get("kind")) is str, "bad event")
    kind, phase, totals = e["kind"], s["phase"], s["totals"]
    require(phase not in ("complete", "stopped"), "terminal")
    if s["interruption"] is not None:
        fields(e, "kind incident authorization")
        number(e["incident"])
        require(kind == "resume" and e["incident"] == s["interruption"], "resume required")
        artifact(e["authorization"], blobs)
        s["resumptions"].append(e)
        s["interruption"] = None
        return
    if kind == "interrupt":
        fields(e, "kind reason evidence")
        require(
            s["active"] is None
            and e["reason"]
            in ("provider", "transport", "quota", "solver", "evaluator", "operator"),
            "finish active call with error first",
        )
        artifact(e["evidence"], blobs)
        s["interruption"] = s["count"] + 1
        s["failures"].append(e)
        return
    if s["active"] is not None:
        fields(e, "kind call status elapsed_ms tokens cpu_ms tools evidence")
        require(kind == "finish" and e["call"] == s["active"], "call mismatch")
        require(
            e["status"] in ("ok", "provider", "quota", "transport", "interrupted"), "bad status"
        )
        artifact(e["evidence"], blobs)
        for key in ("elapsed_ms", "tokens", "cpu_ms"):
            number(e[key])
            totals[key] += e[key]
        require(
            type(e["tools"]) is list and all(t in c["tools"] for t in e["tools"]), "undeclared tool"
        )
        totals["tool_uses"] += len(e["tools"])
        s["calls"][s["active"]] = e
        s["active"] = None
        if e["status"] != "ok":
            s["failures"].append(e)
            s["interruption"] = s["count"] + 1
        return
    if phase == "closed":
        fields(e, "kind design workload revision problem evaluator output")
        d, w = e["design"], e["workload"]
        require(
            kind == "confirm" and d in ("A", "B") and w in ("original", "change"), "invalid cell"
        )
        key = d + "/" + w
        require(
            key not in s["cells"]
            and e["revision"] == s["frozen"][d]
            and e["problem"] == c[w]
            and e["evaluator"] == c["evaluator"],
            "duplicate or mismatched cell",
        )
        artifact(e["output"], blobs)
        s["cells"][key] = e
        if len(s["cells"]) == 4:
            s["phase"] = "complete"
        return
    if kind == "stop":
        fields(e, "kind evidence")
        artifact(e["evidence"], blobs)
        s["phase"] = "stopped"
        return
    if kind == "start":
        fields(e, "kind call request")
        require(phase in (*FLOW, "B"), "no entrant turn")
        name(e["call"])
        require(e["call"] not in s["calls"], "call reused")
        artifact(e["request"], blobs)
        s["requests"][e["call"]] = e["request"]
        s["active"] = e["call"]
        totals["calls"] += 1
        return
    if kind == "freeze":
        fields(e, "kind revision receipt")
        require(phase in ("A1", "freeze") and e["revision"] == s["last"], "freeze latest A")
        artifact(e["receipt"], blobs)
        s["frozen"]["A"] = s["last"]
        s["receipt"] = e["receipt"]
        s["phase"] = "reveal"
        return
    if phase == "reveal":
        fields(e, "kind receipt problem")
        require(
            kind == "reveal" and e["receipt"] == s["receipt"] and e["problem"] == c["change"],
            "wrong reveal",
        )
        artifact(e["problem"], blobs)
        s.update(problem=e["problem"], phase="B0")
        return
    if phase == "feedback":
        stage = s["revisions"][s["last"]]["stage"]
        category, following = FLOW[stage]
        fields(e, "kind revision category evaluator output cents")
        require(
            kind == "feedback"
            and e["revision"] == s["last"]
            and e["evaluator"] == c["evaluator"]
            and e["category"] in (category, "waive"),
            "feedback mismatch",
        )
        number(e["cents"])
        if e["category"] == "waive":
            require(e["output"] is None, "waived output")
        else:
            artifact(e["output"], blobs)
            if category != "clarification":
                budget = "measurements" if category == "measurement" else "reviews"
                require(totals[budget] < c[budget], "budget exhausted")
                totals[budget] += 1
        if e["category"] == "measurement":
            totals["measurement_cents"] += e["cents"]
        else:
            require(e["cents"] == 0, "unexpected cost")
        s["feedback"].append(e)
        s["phase"] = following
        return
    fields(e, "kind stage id parent problem record design unchanged")
    stage = e["stage"]
    require(
        kind == "submit"
        and phase in (*FLOW, "B")
        and (stage == phase or (phase == "B0" and stage == "B" and e["unchanged"] is True)),
        "unexpected milestone",
    )
    name(e["id"])
    require(
        e["id"] not in s["revisions"] and e["parent"] == s["last"] and e["problem"] == s["problem"],
        "revision mismatch",
    )
    artifact(e["record"], blobs)
    design = e["design"]
    same = False
    if stage in ("discovery", "architecture"):
        require(design is None, "premature design")
    else:
        fields(design, "source dependencies bom instructions")
        for key in design.values():
            artifact(key, blobs)
        if stage != "A0":
            base = s["last"] if stage == "A1" else s["frozen"]["A"]
            same = design == s["revisions"][base]["design"]
    require(e["unchanged"] is same, "contradictory unchanged declaration")
    s["last"] = e["id"]
    s["revisions"][s["last"]] = e
    if stage == "B":
        s["frozen"]["B"] = s["last"]
        s["phase"] = "closed"
    else:
        s["phase"] = "feedback"


def advance(s, raw, c, blobs):
    row = json.loads(raw)
    fields(row, "seq prev event")
    number(row["seq"])
    require(
        raw == canonical(row) and row["seq"] == s["count"] + 1 and row["prev"] == s["head"],
        "broken chain",
    )
    transition(s, row["event"], c, blobs)
    s.update(head=digest(raw), count=row["seq"])


class Ledger:
    """Create once. Supply an independently retained head on every operation."""

    def __init__(self, path, contract):
        self.path = path
        self._contract = canonical(contract)
        self.genesis = initial(contract)["head"]

    def create(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE log(seq INTEGER PRIMARY KEY, raw BLOB NOT NULL)")
            db.execute("INSERT INTO log VALUES (0, ?)", (self._contract,))
            for op in ("UPDATE", "DELETE"):
                db.execute(f"""CREATE TRIGGER deny_{op} BEFORE {op} ON log
                               BEGIN SELECT RAISE(ABORT, 'immutable'); END""")
            db.execute("""CREATE TRIGGER consecutive BEFORE INSERT ON log
                          WHEN NEW.seq != (SELECT max(seq)+1 FROM log)
                          BEGIN SELECT RAISE(ABORT, 'sequence'); END""")
        return self.genesis

    def replay(self, head, blobs):
        return self._run(head, blobs, ())

    def append(self, head, blobs, event):
        return self._run(head, blobs, (event,))

    def _run(self, head, blobs, events):
        c = json.loads(self._contract)
        s = initial(c)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE" if events else "BEGIN")
            rows = db.execute("SELECT seq, raw FROM log ORDER BY seq")
            require(next(rows, None) == (0, self._contract), "contract mismatch")
            for seq, raw in rows:
                require(seq == s["count"] + 1, "sequence gap")
                advance(s, raw, c, blobs)
            require(head == s["head"], "stale or unexpected head")
            for event in events:
                raw = canonical(dict(seq=s["count"] + 1, prev=head, event=event))
                advance(s, raw, c, blobs)
                db.execute("INSERT INTO log VALUES (?, ?)", (s["count"], raw))
        return s
