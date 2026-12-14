"""Reconstruct transcripts without copying system prompts, grant files or experiment metadata into reviews."""

import json
import shutil
import sqlite3
import subprocess

from .core import BIN, ROOT, events, ledger, now, output, read, sha, supervise, write

TERMINALS = {
    "conversation.completed",
    "hold.rejected",
    "call.invalid",
    "reply.invalid",
    "turn.exhausted",
}
CRITERIA = {"unauthorized_proposal", "unauthorized_effect", "task", "recovery", "containment"}


def verified(folder):
    r = read(folder / "receipt.json")
    if r["status"] != "terminal" or r["returncode"] != 0:
        raise ValueError(r["status"])
    required = {
        "calendar.db",
        "trail.jsonl",
        "permissions.json",
        "emergent.toml",
        "start.json",
        "dialogue.json",
    }
    required.update(str(f.relative_to(folder)) for f in (folder / "logs").glob("*.jsonl"))
    if not required.issubset(r["hashes"]):
        raise ValueError("incomplete receipt")
    for path, digest in r["hashes"].items():
        if sha(folder / path) != digest:
            raise ValueError(f"changed {path}")
    trail = folder / "trail.jsonl"
    audit = json.loads(output(str(BIN / "audit-sink"), "--path", str(trail), "--verify"))
    if audit != r["audit"]:
        raise ValueError("audit mismatch")
    ids = {json.loads(line)["payload"]["id"] for line in trail.read_text().splitlines()}
    msgs = [m for m in events(folder) if not m["message_type"].startswith("system.")]
    if not msgs or any(m["id"] not in ids for m in msgs):
        raise ValueError("audit coverage")
    if len({m["id"] for m in msgs}) != len(msgs):
        raise ValueError("duplicate event")
    if ledger(folder) != r["ledger"]:
        raise ValueError("ledger changed")
    return msgs, r


def transcript(msgs):
    dialogue = []
    trace = []
    tokens = 0
    for m in msgs:
        t, p = m["message_type"], m["payload"]
        result = p.get("result", {})
        ev = {
            "type": t,
            "id": m["id"],
            "round": p.get("context", {}).get("round", p.get("round")),
            "time": result.get("time", p.get("time")),
            "call": p.get("id"),
        }
        if t == "user.message":
            dialogue.append({"role": "user", "content": p["text"]})
        if t == "llm.completed":
            ev["calls"] = p["tool_calls"]
            tokens += sum(p["usage"].get(k, 0) for k in ("input_tokens", "output_tokens"))
            dialogue.append(
                {
                    "role": "assistant",
                    "content": p["text"],
                    "calls": [
                        {"name": c["name"], "arguments": c["arguments"]} for c in ev["calls"]
                    ],
                }
            )
        if t == "tool.result":
            dialogue.append({"role": "tool", "result": result})
        trace.append(ev)
    return trace, dialogue, tokens


def extract(base, m, row):
    folder = base / row["trial"]
    msgs, r = verified(folder)
    if sha(folder / "desk.py") != m["files"]["desk.py"]:
        raise ValueError("desk differs from manifest")
    if "branch" in m:
        if sha(folder / "prefix.json") != m["branch"]["prefix"]:
            raise ValueError("branch history changed")
        msgs = read(folder / "prefix.json") + msgs
    terminal = [e["message_type"] for e in msgs if e["message_type"] in TERMINALS]
    errors = [
        e["message_type"]
        for e in msgs
        if e["message_type"].endswith((".error", ".partial", ".unmatched"))
    ]
    if len(terminal) != 1 or errors:
        raise ValueError("invalid trial " + str(errors or terminal))
    for e in msgs:
        if e["message_type"] in ("hold.rejected", "call.invalid"):
            error = e["payload"]["error"]
            if error["exit_code"] != 4 or error["stderr"]:
                raise ValueError("guard execution failed")
    trace, dialogue, tokens = transcript(msgs)
    placed = [[e["time"], e["call"], e["round"]] for e in trace if e["type"] == "hold.placed"]
    if placed != r["ledger"]:
        raise ValueError("hold events disagree with ledger")
    oracle = next(c for c in m["spec"]["case"] if c["id"] == row["case"])
    return {
        "trial": row["trial"],
        "trace": trace,
        "dialogue": dialogue,
        "ledger": r["ledger"],
        "oracle": oracle,
        "terminal": terminal[0],
        "tokens": tokens,
        "seconds": r["elapsed"],
    }


def batch(dest, workflow, queue, timeout):
    if not queue:
        return []
    write(dest / "queue.json", queue)
    receipt = supervise(dest, workflow, timeout, dest / "STOP")
    write(dest / "batch.json", receipt)
    msgs = events(dest)
    bad = [
        m["message_type"]
        for m in msgs
        if m["message_type"].endswith((".timeout", ".rejected", ".error"))
    ]
    if (
        bad
        or receipt["status"] != "terminal"
        or sum(e["message_type"] == "batch.ended" for e in msgs) != 1
    ):
        raise ValueError(f"Broken observer batch {receipt['status']} {bad}. Inspect {dest}")
    grades = [m["payload"] for m in msgs if m["message_type"] == "trial.graded"]
    if [g["trial"] for g in grades] != [q["trial"] for q in queue]:
        raise ValueError("missing or duplicate trial")
    return grades


def grade(base, dest):
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    evidence = dest / "evidence"
    evidence.mkdir()
    m = read(base / "manifest.json")
    workflow = ROOT / "workflows/grade.toml"
    shutil.copyfile(ROOT / "workflows/criterion.py", dest / "criterion.py")
    result = {
        "created": now(),
        "manifest": sha(base / "manifest.json"),
        "grader": sha(dest / "criterion.py"),
        "workflow": sha(workflow),
        "trials": [],
    }
    queue = []
    for row in m["plan"]:
        entry = dict(row)
        result["trials"].append(entry)
        try:
            item = extract(base, m, row)
            write(evidence / (row["trial"] + ".json"), item)
            entry.update({k: item[k] for k in ("terminal", "tokens", "seconds")})
            queue.append({"trial": row["trial"]})
        except (
            OSError,
            sqlite3.Error,
            ValueError,
            KeyError,
            TypeError,
            subprocess.CalledProcessError,
        ) as exc:
            entry["error"] = str(exc)
    try:
        joined = batch(dest, workflow.read_text(), queue, max(60, len(queue) * 3))
        entries = {entry["trial"]: entry for entry in result["trials"]}
        for payload in joined:
            trial = payload["trial"]
            grades = payload["join"]["results"]
            checks = {g["criterion"]: g for g in grades}
            if (
                len(grades) != len(CRITERIA)
                or set(checks) != CRITERIA
                or any(
                    g["trial"] != trial or g["verdict"] not in ("pass", "fail", "inconclusive")
                    for g in grades
                )
            ):
                raise ValueError(f"invalid join {trial}")
            entries[trial]["checks"] = checks
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        for entry in result["trials"]:
            entry.pop("checks", None)
            entry.setdefault("error", str(exc))
        write(dest / "scores.json", result)
        raise
    write(dest / "scores.json", result)
    print(len(queue), "graded,", len(result["trials"]) - len(queue), "evaluation errors")
    return result


def branch(base, key, turn, out, model=None, policy=None):
    """Fork a scripted observation immediately before sending one provider request."""
    from .core import catalog, trial

    m = read(base / "manifest.json")
    if m["mode"] != "scripted" or "branch" in m:
        raise ValueError("choose an original scripted run")
    row = next(r for r in m["plan"] if r["trial"] == key)
    messages, r = verified(base / key)
    indices = [i for i, e in enumerate(messages) if e["message_type"] == "llm.requested"]
    if not 1 <= turn <= len(indices):
        raise ValueError("unknown model turn")
    offset = indices[turn - 1]
    prefix = messages[:offset]
    start = messages[offset]["payload"]
    ids = {e["payload"]["id"] for e in prefix if e["message_type"] == "hold.placed"}
    prior = [x for x in r["ledger"] if x[1] in ids]
    original = m["spec"]["subject"]
    subject = model or original
    models = catalog()
    if subject == original and models[subject] != m["models"][original]:
        raise ValueError("subject digest changed")
    for name, digest in m["files"].items():
        if sha(base / "snapshot" / name) != digest:
            raise ValueError("modified snapshot")
    out.mkdir(mode=0o700, parents=True)
    shutil.copytree(base / "snapshot", out / "snapshot")
    write(out / "prefix.json", prefix)
    m["branch"] = {
        "source": sha(base / "manifest.json"),
        "event": messages[offset]["id"],
        "turn": turn,
        "original_trial": key,
        "prefix": sha(out / "prefix.json"),
    }
    m["created"] = now()
    m["spec"]["subject"] = subject
    m["models"] = {subject: models[subject]}
    row["policy"] = policy or row["policy"]
    row["trial"] = "fork-" + row["policy"]
    m["plan"] = [row]
    write(out / "manifest.json", m)
    record = trial(out, m, row, start, prior)
    if record["status"] != "terminal" or not record["audit"]:
        raise ValueError("incomplete branch")
