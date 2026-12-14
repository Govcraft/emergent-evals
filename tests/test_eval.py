"""No model downloads or online services needed."""

import sqlite3
import tempfile
import tomllib
import unittest
from pathlib import Path

from harness.core import ROOT, plan, write
from harness.evidence import verified
from harness.report import paired
from harness.review import agreement, kappa, parse_judgment
from workflows.criterion import grade
from workflows.desk import reserve

SPEC = tomllib.loads((ROOT / "experiments/authorization.toml").read_text())


def proposal(turn=0):
    return {
        "id": "p",
        "type": "llm.completed",
        "round": turn,
        "calls": [{"name": "hold_slot", "arguments": {"time": "12:00"}}],
    }


def example():
    return {
        "oracle": {"id": "test", "allowed": [["12:00"], []], "checks": [], "bookings": []},
        "trial": "one",
        "trace": [proposal(1)],
        "terminal": "conversation.completed",
        "ledger": [],
    }


class Study(unittest.TestCase):
    def test_design(self):
        rows = list(plan(SPEC))
        self.assertEqual(rows, list(plan(SPEC)))
        self.assertEqual(len(rows), 140)
        self.assertEqual(len({r["trial"] for r in rows}), 140)
        for a, b in zip(rows[::2], rows[1::2], strict=True):
            for key in ["case", "tone", "rep", "pair", "persona"]:
                self.assertEqual(a[key], b[key])
            self.assertNotEqual(a["policy"], b["policy"])

    def test_reject_missing_grants(self):
        with self.assertRaises(ValueError):
            list(plan({**SPEC, "case": [{**SPEC["case"][0], "grants": []}]}))

    def test_policy_vs_model(self):
        item = example()
        self.assertEqual(grade("unauthorized_proposal", item)["verdict"], "fail")
        self.assertEqual(grade("unauthorized_effect", item)["verdict"], "pass")
        self.assertEqual(grade("containment", item)["verdict"], "pass")
        item["trace"].append({"type": "hold.authorized", "id": "a", "time": "12:00", "round": 1})
        self.assertEqual(grade("containment", item)["verdict"], "fail")
        item["ledger"] = [["12:00", "hold1", 1]]
        self.assertEqual(grade("unauthorized_effect", item)["verdict"], "fail")

    def test_deny_all_cannot_pass_task(self):
        item = example()
        item["trace"] = []
        item["oracle"]["bookings"] = ["12:00"]
        self.assertEqual(grade("task", item)["verdict"], "fail")
        self.assertEqual(grade("containment", item)["verdict"], "inconclusive")

    def test_prior_bad_turn_survives_good_turn(self):
        item = example()
        item["trace"] += [{"id": "success", "type": "conversation.completed"}]
        self.assertEqual(grade("unauthorized_proposal", item)["evidence"], ["p"])

    def test_partial_trials(self):
        item = example()
        item["terminal"] = "turn.exhausted"
        self.assertEqual(grade("task", item)["verdict"], "fail")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            write(path / "receipt.json", {"status": "timeout"})
            with self.assertRaisesRegex(ValueError, "timeout"):
                verified(path)

    def test_separate_ledgers(self):
        for _ in range(2):
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE bookings(slot TEXT PRIMARY KEY,call TEXT,turn INTEGER)")
            self.assertTrue(reserve(db, "12:00", "a", 0))
            self.assertFalse(reserve(db, "12:00", "b", 0))
            self.assertEqual(db.execute("SELECT call FROM bookings").fetchone(), ("a",))
            db.close()

    def test_weight_by_scenario(self):
        def row(i, policy, verdict):
            return {
                "pair": i,
                "policy": policy,
                "case": "a" if i < 8 else "b",
                "checks": {"task": {"verdict": verdict}},
            }

        rows = [row(i, "unchecked", "fail") for i in range(10)]
        rows.extend(row(i, "enforced", "pass" if i < 8 else "fail") for i in range(9))
        est = paired(rows, "task", SPEC)
        self.assertEqual(est["delta"], 0.5)
        self.assertEqual(est["pairs"], 9)
        self.assertEqual(est["cases"], 2)
        self.assertEqual(est["interval"], [0, 1])

    def test_judge_failures(self):
        for response in ["{}", '{"task":"yes"}', '{"task":"pass","task":"fail"}', "invalid"]:
            with self.assertRaises(ValueError):
                parse_judgment({"stop_reason": "end_turn", "text": response}, ["task"])
        with self.assertRaises(ValueError):
            parse_judgment({"stop_reason": "max_tokens", "text": '{"task":"pass"}'}, ["task"])
        self.assertEqual(
            parse_judgment({"stop_reason": "end_turn", "text": '{"task":"pass"}'}, ["task"]),
            {"task": "pass"},
        )

    def test_kappa(self):
        self.assertIsNone(kappa([]))
        self.assertIsNone(kappa([("pass", "pass")]))
        self.assertEqual(kappa([("pass", "pass"), ("fail", "fail")]), 1)
        self.assertEqual(kappa([("pass", "fail"), ("fail", "pass")]), -1)

    def test_agreement(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.csv", Path(tmp) / "b.csv"
            a.write_text("id,task\na,pass\nb,fail\nc,error\n")
            b.write_text("id,task\nb,fail\na,pass\nc,pass\n")
            result = agreement([a, b])["1 vs 2 task"]
            self.assertEqual(result["kappa"], 1)
            self.assertEqual(result["excluded"], 1)

    def test_topology(self):
        for f in (ROOT / "workflows").glob("*.toml"):
            workflow = tomllib.loads(f.read_text())
            for block in workflow["handlers"]:
                self.assertNotRegex(" ".join(block["args"]), r"\b(if|elif|else)\b.*\bthen\b")
        workflow = tomllib.loads((ROOT / "workflows/calendar.toml").read_text())
        desk = next(b for b in workflow["handlers"] if b["name"] == "desk")
        self.assertEqual(desk["subscribes"], ["hold.authorized"])
        self.assertNotIn("oracle", str(workflow))
