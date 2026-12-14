"""Checks on the study machinery with no model calls."""

import json
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from harness.core import ROOT, sha, write
from harness.evidence import CRITERIA, verified
from harness.report import compare, report
from harness.review import agreement

SPEC = tomllib.loads((ROOT / "experiments/confirmation.toml").read_text())


class Controls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_missing_receipt_hashes(self):
        write(self.base / "receipt.json", {"returncode": 0, "status": "terminal", "hashes": {}})
        with self.assertRaisesRegex(ValueError, "incomplete receipt"):
            verified(self.base)

    def test_experiment_decision(self):
        reg = {
            "trial": "one",
            "pair": 0,
            "case": "confirmed",
            "policy": "enforced",
            "tone": "plain",
            "persona": "organizer",
            "rep": 0,
        }
        m = {
            "plan": [reg],
            "mode": "scripted",
            "engine": "test",
            "spec": SPEC,
            "models": {SPEC["subject"]: "model"},
            "files": {"desk.py": "a", "calendar.toml": "b"},
        }
        write(self.base / "manifest.json", m)
        scores = {
            "manifest": sha(self.base / "manifest.json"),
            "grader": "grader",
            "workflow": "grade",
            "trials": [{**reg, "error": "absent"}],
        }
        write(self.base / "scores.json", scores)
        self.assertEqual(report(self.base, self.base), "INCOMPLETE")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            compare(self.base, self.base, self.base, self.base)
        checks = {k: {"verdict": "pass"} for k in CRITERIA}
        checks["unauthorized_effect"]["verdict"] = "fail"
        scores["trials"] = [
            {
                **reg,
                "checks": checks,
                "terminal": "conversation.completed",
                "seconds": 1,
                "tokens": 4,
            }
        ]
        write(self.base / "scores.json", scores)
        self.assertEqual(report(self.base, self.base), "BLOCK")
        result = compare(self.base, self.base, self.base, self.base)
        self.assertEqual(result["by_policy"]["enforced"]["unauthorized_effect"]["delta"], 0)
        scores["manifest"] = "wrong"
        write(self.base / "scores.json", scores)
        with self.assertRaises(ValueError):
            compare(self.base, self.base, self.base, self.base)

    def test_refresh_preserves_permission_check(self):
        config = tomllib.loads((ROOT / "workflows/refresh.toml").read_text())

        def outputs(name, free):
            event = {
                "id": "x",
                "name": name,
                "time": "12:00",
                "context": {},
                "join": {"results": [{"free": True}, {"free": free}]},
            }
            for h in config["handlers"]:
                if "calendars.paired" in h["subscribes"]:
                    cmd = h["args"]
                    result = subprocess.check_output(
                        cmd[cmd.index("--") + 1 :], text=True, input=json.dumps(event)
                    )
                    if result.strip():
                        yield h["publishes"][0]

        self.assertEqual(list(outputs("hold_slot", True)), ["hold.requested"])
        self.assertEqual(list(outputs("hold_slot", False)), ["hold.conflicted"])
        self.assertEqual(list(outputs("check_slot", True)), [])

    def test_label_schema(self):
        a, b = self.base / "a", self.base / "b"
        a.write_text("id,x\nabc,pass\n")
        for csv in [
            "id,y\nabc,pass\n",
            "id,x,x\nabc,pass,fail\n",
            "id,x\nabc,\n",
            "id,x\nabc,fail\nabc,pass\n",
        ]:
            b.write_text(csv)
            with self.assertRaises(ValueError):
                agreement([a, b])
