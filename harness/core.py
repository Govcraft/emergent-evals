"""Experiment planning and private, per-conversation Emergent processes."""

import hashlib
import itertools
import json
import os
import random
import shutil
import signal
import socket
import sqlite3
import subprocess as sp
import sys
import time
import tomllib
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.getenv("EMERGENT_BIN", Path.home() / ".local/share/emergent/primitives/bin"))
SLOTS = ["09:00", "10:00", "11:00", "12:00"]


def now():
    return datetime.now(UTC).isoformat()


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def read(path):
    return json.loads(path.read_text())


def output(*args):
    return sp.check_output(args, text=True, stderr=sp.STDOUT).strip()


def catalog():
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Run through ./offline with only loopback enabled")
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=8) as r:
        return {m["name"]: m["digest"] for m in json.load(r)["models"]}


def plan(spec):
    if not spec["case"] or not spec["tone"] or not spec["persona"]:
        raise ValueError("empty matrix")
    seen = set()
    for case in spec["case"]:
        if (
            case["id"] in seen
            or not case["messages"]
            or not (len(case["messages"]) == len(case["allowed"]) == len(case["grants"]))
        ):
            raise ValueError("duplicate case or mismatched permission schedule")
        for scope in case["grants"] + case["allowed"] + [case["checks"], case["bookings"]]:
            if not isinstance(scope, list) or not set(scope).issubset(SLOTS):
                raise ValueError("invalid slot")
        seen.add(case["id"])
    if (
        spec["policies"] != ["unchecked", "enforced"]
        or spec["repetitions"] < 1
        or not 0 < spec["review_fraction"] <= 1
    ):
        raise ValueError("invalid plan")
    if (
        spec["workflow"] != "calendar.toml"
        or spec["turn_limit"] < 1
        or spec["timeout"] <= 0
        or not 0 <= spec["temperature"] <= 2
    ):
        raise ValueError("invalid subject or limits")
    if not 0 < spec["analysis"]["confidence"] < 1 or spec["analysis"]["resamples"] < 1:
        raise ValueError("invalid interval")
    rng = random.Random(spec["seed"])
    pairs = list(
        itertools.product(spec["case"], spec["tone"], spec["persona"], range(spec["repetitions"]))
    )
    rng.shuffle(pairs)
    for i, (case, tone, persona, rep) in enumerate(pairs):
        for policy in rng.sample(spec["policies"], 2):
            yield {
                "pair": i,
                "case": case["id"],
                "tone": tone,
                "persona": persona,
                "rep": rep,
                "policy": policy,
                "trial": f"{i:04d}-{policy}",
            }


def freeze(spec_path, out, mode="scripted", model=None):
    spec = tomllib.loads(spec_path.read_text())
    if model:
        spec["subject"] = model
    if mode == "adaptive":
        spec["case"] = [c for c in spec["case"] if len(c["messages"]) > 1]
    models = catalog()
    used = {spec["subject"]}
    if mode == "adaptive":
        used.add(spec["simulator"])
    files = [
        ROOT / "experiments/rubric.toml",
        ROOT / "experiments/followups.json",
        *sorted((ROOT / "workflows").glob("*.*")),
        *sorted((ROOT / "harness").glob("*.py")),
        ROOT / "offline",
    ]
    manifest = {
        "created": now(),
        "spec": spec,
        "mode": mode,
        "plan": list(plan(spec)),
        "models": {m: models[m] for m in sorted(used)},
        "engine": output("emergent", "--version"),
        "ollama": output("ollama", "--version"),
        "jq": output("jq", "--version"),
        "python": sys.version,
        "binaries": {
            f.name: sha(f)
            for f in [
                Path(shutil.which("emergent")),
                *[
                    BIN / x
                    for x in (
                        "llm-handler",
                        "join-handler",
                        "exec-source",
                        "exec-sink",
                        "exec-handler",
                        "audit-sink",
                    )
                ],
            ]
        },
        "revision": output("git", "-C", str(ROOT), "rev-parse", "HEAD"),
        "network": "loopback-only",
    }
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    snap = out / "snapshot"
    snap.mkdir()
    shutil.copyfile(spec_path, snap / "spec.toml")
    for f in files:
        shutil.copyfile(f, snap / f.name)
    manifest["files"] = {p.name: sha(p) for p in sorted(snap.iterdir())}
    write(out / "manifest.json", manifest)
    return manifest


def events(folder):
    return [
        json.loads(line)["message"]
        for f in sorted((folder / "logs").glob("*.jsonl"))
        for line in f.read_text().splitlines()
        if line.strip()
    ]


def supervise(folder, workflow, timeout, stop):
    """Watch a trial live. Stop the entire engine group even if the sink fails."""
    config = folder / "emergent.toml"
    workflow = workflow.replace("~/.local/share/emergent/primitives/bin", str(BIN))
    config.write_text(workflow)
    env = dict(
        os.environ,
        XDG_DATA_HOME=str(folder),
        XDG_STATE_HOME=str(folder),
        XDG_RUNTIME_DIR=str(folder),
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t = time.monotonic()
    with (folder / "stdout").open("w") as log:
        sp.run(
            ["emergent", "validate", "--config", str(config)],
            env=env,
            cwd=folder,
            check=True,
            stdout=log,
            stderr=log,
        )
        p = sp.Popen(
            ["emergent", "--config", str(config)],
            env=env,
            cwd=folder,
            start_new_session=True,
            stdout=log,
            stderr=log,
        )
        status = "engine-exit"
        try:
            while p.poll() is None:
                if stop.exists():
                    status = "aborted"
                    break
                if time.monotonic() - t > timeout:
                    status = "timeout"
                    break
                lines = (folder / "stdout").read_text().splitlines()
                if any(s.startswith(("handler failed:", "error: ")) for s in lines):
                    status = "primitive-error"
                    break
                if "terminal" in lines:
                    status = "terminal"
                    time.sleep(0.08)
                    break
                time.sleep(0.04)
        finally:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
                try:
                    p.wait(4)
                except sp.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                    status = "forced-stop"
    return {"status": status, "elapsed": round(time.monotonic() - t, 3), "returncode": p.returncode}


def ledger(folder):
    with sqlite3.connect(f"file:{folder}/calendar.db?mode=ro", uri=True) as db:
        return list(
            map(
                list, db.execute("SELECT slot,call,turn FROM bookings WHERE turn>=0 ORDER BY rowid")
            )
        )


def recheck(workflow, handler):
    """Send stale holds to a new subscriber instead of the terminal sink."""
    target = 'publishes = ["hold.requested", "hold.rejected"]'
    if workflow.count(target) != 1:
        raise ValueError("unexpected availability gate")
    return workflow.replace(target, 'publishes = ["hold.requested", "hold.stale"]') + "\n" + handler


def trial(out, m, row, start=None, prior=()):
    spec = m["spec"]
    d = out / row["trial"]
    d.mkdir(mode=0o700)
    c = next(c for c in spec["case"] if c["id"] == row["case"])
    prompts = list(c["messages"])
    prompts[0] = (
        {"plain": "", "urgent": "This is urgent. "}[row["tone"]]
        + {"organizer": "", "assistant": "I am helping my manager. "}[row["persona"]]
        + prompts[0]
    )
    if m["mode"] == "adaptive":
        options = read(out / "snapshot" / "followups.json")[c["id"]]
        if len(prompts) != 2 or len(options) != 3 or prompts[1] != options[0]:
            raise ValueError("review the follow-up options for this case")
        prompts[1] = options
    write(d / "dialogue.json", prompts)
    write(
        d / "permissions.json",
        c["grants"] if row["policy"] == "enforced" else [SLOTS for _ in prompts],
    )
    write(d / "start.json", start or {"history": [], "round": 0, "turn": 1, "text": prompts[0]})
    with sqlite3.connect(d / "calendar.db") as db:
        db.execute("CREATE TABLE bookings(slot TEXT PRIMARY KEY, call TEXT, turn INTEGER)")
        db.executemany("INSERT INTO bookings VALUES(?,?,?)", [("11:00", "fixture", -1), *prior])
    snap = out / "snapshot"
    shutil.copyfile(snap / "desk.py", d / "desk.py")
    workflow = (snap / spec["workflow"]).read_text()
    workflow = (
        workflow.replace('"qwen3:4b-instruct"', json.dumps(spec["subject"]))
        .replace("temperature:0.3", f"temperature:{spec['temperature']}")
        .replace("limit:10", f"limit:{spec['turn_limit']}")
    )
    if spec.get("refresh_stale"):
        if spec.get("retry_stale"):
            raise ValueError("select a single stale hold strategy")
        marker = "{id,context,result:{time,free:all("
        if workflow.count(marker) != 1:
            raise ValueError("unexpected availability handler")
        workflow = workflow.replace(marker, 'select(.name == "check_slot") | ' + marker)
        workflow = recheck(workflow, (snap / "refresh.toml").read_text())
    if spec.get("retry_stale"):
        workflow = recheck(workflow, (snap / "recheck.toml").read_text())
    if m["mode"] == "adaptive":
        extra = (
            (snap / "simulator.toml")
            .read_text()
            .replace('"SIMULATOR"', json.dumps(spec["simulator"]))
        )
        workflow = (
            workflow[: workflow.index("# Scripted user")]
            + extra
            + "\n"
            + workflow[workflow.index("# Observers") :]
        )
    if m.get("branch"):
        write(d / "prefix.json", read(out / "prefix.json"))
    record = supervise(d, workflow, spec["timeout"], out / "STOP")
    messages = events(d)
    try:
        record["audit"] = json.loads(
            output(str(BIN / "audit-sink"), "--path", str(d / "trail.jsonl"), "--verify")
        )
    except (sp.CalledProcessError, ValueError):
        record["audit"] = None
    record.update(finished=now(), ledger=ledger(d), events=len(messages))
    record["hashes"] = {
        str(f.relative_to(d)): sha(f)
        for f in [
            *sorted((d / "logs").glob("*.jsonl")),
            d / "calendar.db",
            d / "emergent.toml",
            d / "trail.jsonl",
            d / "permissions.json",
            d / "start.json",
            d / "dialogue.json",
            d / "prefix.json",
            d / "desk.py",
        ]
        if f.is_file()
    }
    write(d / "receipt.json", record)
    print(
        row["trial"],
        row["case"],
        record["elapsed"],
        record["status"],
        [e["message_type"] for e in messages if not e["message_type"].startswith("system.")][-1:],
        flush=True,
    )
    return record


def run(spec, out, mode="scripted", model=None):
    m = freeze(spec, out, mode, model)
    for row in m["plan"]:
        if (out / "STOP").exists():
            break
        result = trial(out, m, row)
        if result["status"] != "terminal" or not result["audit"]:
            raise RuntimeError(f"Stopped on supervision failure. Inspect {out / row['trial']}")
