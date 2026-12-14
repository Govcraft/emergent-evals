"""Run with python3 -m harness, or ./offline for inference."""

import argparse
import json
import os
from pathlib import Path

from .core import read, run, sha
from .evidence import branch, grade
from .form import form
from .report import compare, report
from .review import agreement, judge, packet


def path(p):
    return Path(p).resolve()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    commands = p.add_subparsers(dest="command", required=True)
    r = commands.add_parser("run", help="run paired trials")
    r.add_argument("directory", type=path)
    r.add_argument("--spec", type=path, default=Path("experiments/authorization.toml"))
    r.add_argument("--subject")
    r.add_argument(
        "--adaptive", action="store_true", help="use the simulated user for multi-turn cases only"
    )
    b = commands.add_parser("branch", help="resume a scripted conversation at a model request")
    b.add_argument("base", type=path)
    b.add_argument("trial")
    b.add_argument("turn", type=int)
    b.add_argument("dest", type=path)
    b.add_argument("--subject")
    b.add_argument("--policy", choices=["unchecked", "enforced"])
    g = commands.add_parser("grade", help="independent replay graders and report")
    g.add_argument("base", type=path)
    g.add_argument("dest", type=path)
    v = commands.add_parser("sample", help="blind human review packet")
    v.add_argument("base", type=path)
    v.add_argument("assessment", type=path)
    v.add_argument("dest", type=path)
    v.add_argument("--fraction", type=float)
    j = commands.add_parser("judge", help="review blind transcripts with another model")
    j.add_argument("blind", type=path)
    j.add_argument("dest", type=path)
    j.add_argument("--model", default="qwen3:14b")
    k = commands.add_parser("agreement", help="pairwise agreement and Cohen's kappa")
    k.add_argument("labels", type=path, nargs="+")
    c = commands.add_parser("compare", help="pair matching studies by scenario within policy")
    for key in ("left", "first_assessment", "right", "second_assessment"):
        c.add_argument(key, type=path)
    f = commands.add_parser("form", help="render a standalone, blinded reviewer form")
    f.add_argument("blind", type=path)
    f.add_argument("dest", type=path)
    a = p.parse_args()
    match a.command:
        case "form":
            form(a.blind, a.dest)
        case "compare":
            print(
                json.dumps(
                    compare(a.left, a.first_assessment, a.right, a.second_assessment), indent=2
                )
            )
        case "run":
            run(a.spec, a.directory, "adaptive" if a.adaptive else "scripted", a.subject)
        case "branch":
            branch(a.base, a.trial, a.turn, a.dest, a.subject, a.policy)
        case "grade":
            grade(a.base, a.dest)
            status = report(a.base, a.dest)
            print(status)
            return int(status in {"BLOCK", "INCOMPLETE"})
        case "sample":
            if sha(a.base / "manifest.json") != read(a.assessment / "scores.json")["manifest"]:
                raise ValueError("wrong experiment")
            spec = read(a.base / "manifest.json")["spec"]
            packet(
                a.assessment,
                a.dest,
                a.fraction if a.fraction is not None else spec["review_fraction"],
                spec["seed"],
            )
        case "judge":
            judge(a.blind, a.dest, a.model)
        case "agreement":
            print(json.dumps(agreement(a.labels), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
