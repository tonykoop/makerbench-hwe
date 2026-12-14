import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from turns import Ledger, Invalid, canonical, digest


class Turns(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ledger"
        self.blobs = {}
        self.c = {
            k: self.put(k) for k in "release original change model config evaluator menu".split()
        }
        self.c.update(slot="s1", attempt="a1", tools=["cad"], measurements=1, reviews=3)
        self.log = Ledger(self.path, self.c)
        self.s = self.log.replay(self.log.create(), self.blobs)
        self.events = []

    def put(self, label):
        data = label.encode()
        self.blobs[digest(data)] = data
        return digest(data)

    def send(self, **event):
        self.s = self.log.append(self.s["head"], self.blobs, event)
        self.events.append(event)

    def reject(self, **event):
        with self.assertRaises(Invalid):
            self.send(**event)
        self.assertEqual(self.s, self.log.replay(self.s["head"], self.blobs))

    def submission(self, stage, source=None, same=False):
        design = None
        if source:
            design = dict(
                source=self.put(source),
                dependencies=self.put("deps"),
                bom=self.put("parts"),
                instructions=self.put("build"),
            )
        return dict(
            kind="submit",
            stage=stage,
            id="r" + stage,
            parent=self.s["last"],
            problem=self.s["problem"],
            record=self.put("record" + stage),
            design=design,
            unchanged=same,
        )

    def response(self, category):
        return dict(
            kind="feedback",
            revision=self.s["last"],
            category=category,
            output=None if category == "waive" else self.put(category),
            evaluator=self.c["evaluator"],
            cents=17 if category == "measurement" else 0,
        )

    def through_a0(self):
        for stage, category in [
            ("discovery", "clarification"),
            ("architecture", "measurement"),
            ("A0", "trace"),
        ]:
            self.send(**self.submission(stage, "first" if stage == "A0" else None))
            self.send(**self.response(category))

    def freeze(self):
        self.send(kind="freeze", revision=self.s["last"], receipt=self.put("signed"))
        self.send(kind="reveal", problem=self.c["change"], receipt=self.put("signed"))

    def cell(self, design="A", workload="original"):
        return dict(
            kind="confirm",
            design=design,
            workload=workload,
            revision=self.s["frozen"].get(design),
            problem=self.c[workload],
            evaluator=self.c["evaluator"],
            output=self.put(design + workload),
        )

    def test_complete_replay(self):
        self.through_a0()
        self.send(**self.submission("A1", "corrected"))
        self.send(**self.response("replay"))
        self.reject(kind="freeze", revision="rA0", receipt=self.put("signed"))
        self.freeze()
        self.send(**self.submission("B0", "candidate"))
        self.send(**self.response("prior_service"))
        self.reject(**self.cell())
        self.send(**self.submission("B", "last"))
        self.reject(**dict(self.cell(), revision="rA0"))
        self.reject(**dict(self.cell(), problem=self.c["change"]))
        self.reject(**dict(self.cell(), evaluator=self.put("other")))
        for design in ("A", "B"):
            for workload in ("original", "change"):
                self.send(**self.cell(design, workload))
                self.reject(**self.cell(design, workload))
        self.assertEqual(self.s["phase"], "complete")
        self.assertEqual(self.s["frozen"], {"A": "rA1", "B": "rB"})
        self.assertEqual(len(self.s["cells"]), 4)
        self.assertEqual(
            [self.s["totals"][k] for k in ("reviews", "measurements", "measurement_cents")],
            [3, 1, 17],
        )
        copy = Ledger(self.path.with_name("copy"), self.c)
        head = copy.create()
        for event in self.events:
            head = copy.append(head, self.blobs, event)["head"]
        self.assertEqual(canonical(self.s), canonical(copy.replay(self.s["head"], self.blobs)))

    def test_unchanged_and_reveal(self):
        self.through_a0()
        reveal = dict(kind="reveal", receipt=self.put("signed"), problem=self.c["change"])
        self.reject(**reveal)
        self.reject(**self.submission("A1", "first"))
        self.send(kind="freeze", revision="rA0", receipt=reveal["receipt"])
        self.reject(**dict(reveal, receipt=self.put("other")))
        self.reject(**dict(reveal, problem=self.c["original"]))
        self.send(**reveal)
        self.reject(**reveal)
        self.reject(**self.submission("B", "different", True))
        self.reject(**self.submission("B", "first"))
        self.send(**self.submission("B", "first", True))
        self.assertEqual(self.s["phase"], "closed")
        self.reject(kind="stop", evidence=self.put("stop"))

    def test_interrupted_call(self):
        self.through_a0()
        start = dict(kind="start", call="x", request=self.put("prompt"))
        self.send(**start)
        self.log = Ledger(self.path, self.c)
        self.assertEqual(self.log.replay(self.s["head"], self.blobs)["active"], "x")
        self.reject(**dict(start, call="y"))
        self.reject(**self.submission("A1", "new"))
        finish = dict(
            kind="finish",
            call="x",
            status="quota",
            elapsed_ms=10**12,
            tokens=8,
            cpu_ms=4,
            tools=["cad", "cad"],
            evidence=self.put("failure"),
        )
        for edit in [dict(call="y"), dict(tokens=True), dict(cpu_ms=-1), dict(tools=["other"])]:
            self.reject(**dict(finish, **edit))
        self.send(**finish)
        self.reject(**start)
        self.reject(kind="resume", incident=1, authorization=self.put("ok"))
        self.send(kind="resume", incident=self.s["interruption"], authorization=self.put("ok"))
        self.reject(**start)
        self.send(**dict(start, call="y"))
        self.send(**dict(finish, call="y", status="ok", evidence=self.put("result")))
        self.assertEqual(self.s["phase"], "A1")
        self.assertEqual(self.s["requests"], {"x": start["request"], "y": start["request"]})
        self.assertEqual(self.s["resumptions"][0]["authorization"], self.put("ok"))
        self.assertEqual(len(self.s["failures"]), 1)
        self.assertEqual(
            self.s["totals"],
            dict(
                calls=2,
                elapsed_ms=2 * 10**12,
                tokens=16,
                cpu_ms=8,
                tool_uses=4,
                measurements=1,
                reviews=1,
                measurement_cents=17,
            ),
        )

    def test_confirmation_outage(self):
        self.through_a0()
        self.freeze()
        self.send(**self.submission("B", "first", True))
        self.send(**self.cell())
        self.send(kind="interrupt", reason="solver", evidence=self.put("outage"))
        self.reject(**self.cell("B"))
        self.send(kind="resume", incident=self.s["count"], authorization=self.put("ok"))
        self.reject(**self.cell())
        self.send(**self.cell("B"))
        self.assertEqual(len(self.s["cells"]), 2)

    def test_limits(self):
        log = Ledger(self.path.with_name("limited"), dict(self.c, reviews=0, measurements=0))
        self.log = log
        self.s = log.replay(log.create(), self.blobs)
        for stage, category in [
            ("discovery", "ranking"),
            ("architecture", "measurement"),
            ("A0", "trace"),
        ]:
            self.send(**self.submission(stage, "a" if stage == "A0" else None))
            self.reject(**self.response(category))
            self.reject(**dict(self.response("waive"), output=self.put("leak")))
            self.send(**self.response("waive"))
            self.reject(**self.response("waive"))
        self.assertEqual(sum(self.s["totals"].values()), 0)

    def test_invalid_revision_and_stop(self):
        self.reject(**self.submission("B0", "future"))
        self.through_a0()
        e = self.submission("A1", "next")
        for edit in [
            dict(id="rA0"),
            dict(parent=None),
            dict(problem=self.c["change"]),
            dict(extra=1),
            dict(design={}),
            dict(record="missing"),
        ]:
            self.reject(**dict(e, **edit))
        self.send(kind="stop", evidence=self.put("stop"))
        self.reject(**e)
        self.assertEqual(self.s["cells"], {})

    def test_binding(self):
        self.through_a0()
        with self.assertRaises(Invalid):
            self.log.append(self.log.genesis, self.blobs, self.submission("A1", "next"))
        with self.assertRaises(Invalid):
            Ledger(self.path, dict(self.c, attempt="a2")).replay(self.s["head"], self.blobs)
        for label in ("first", "deps", "parts", "build", "recordA0", "trace"):
            with self.assertRaises(Invalid):
                self.log.replay(self.s["head"], {**self.blobs, self.put(label): b"altered"})

    def test_storage(self):
        self.through_a0()
        with closing(sqlite3.connect(self.path)) as db:
            for sql in [
                "DELETE FROM log",
                "UPDATE log SET raw=NULL",
                "INSERT OR REPLACE INTO log VALUES (1, X'00')",
            ]:
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
                db.rollback()
            db.execute("DROP TRIGGER deny_DELETE")
            db.execute("DELETE FROM log WHERE seq=?", (self.s["count"],))
            db.commit()
        with self.assertRaises(Invalid):
            self.log.replay(self.s["head"], self.blobs)

    def test_uncommitted_write_lost_on_disconnect(self):
        self.through_a0()
        e = self.submission("A1", "second")
        seq = self.s["count"] + 1
        raw = canonical(dict(seq=seq, prev=self.s["head"], event=e))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO log VALUES (?, ?)", (seq, raw))
            self.assertEqual(db.execute("SELECT max(seq) FROM log").fetchone(), (seq,))
        self.assertEqual(self.log.replay(self.s["head"], self.blobs), self.s)
        self.send(**e)
        self.assertEqual(self.s["head"], digest(raw))
