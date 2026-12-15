"""Bind private experiment paths without storing them in the public configuration."""

import json
import os
import re
from pathlib import Path

from .io import ROOT, read, sha
from .trace import efficiency, native, parse

SKILL = "financial-document-analysis"


def skill(version):
    if version == "none":
        return {}
    directory = (
        {"v4": ROOT, "v5": ROOT / "evaluation-v5", "v6-r3": ROOT / "evaluation-v6-r3"}[
            version
        ]
        / "skills"
        / SKILL
    )
    return {
        f.relative_to(directory).as_posix(): sha(f)
        for f in directory.rglob("*")
        if f.suffix in (".md", ".py")
    }


def discover(root, batch, profile):
    ab = root / "ab-20261213"
    for f in sorted((ab / "runs").glob("Q*-*")):
        d = ab / "continued" / f.name
        if not (d / "run.json").exists():
            d = f
        yield dict(
            session=f.name,
            cases=[f.name.split("-")[0]],
            version=f.name.split("-")[1],
            directory=d,
        )
    if batch:
        yield dict(
            session="batch",
            cases=profile["cases"],
            version=profile["version"],
            native=batch,
        )


def load(entry):
    d = entry.get("directory")
    old = None
    elapsed = None
    meta = {}
    if d:
        meta = read(d / "run.json")
        if "Q" + str(meta["q"]) != entry["cases"][0] or meta["arm"] != entry["version"]:
            raise ValueError("metadata_mismatch")
        work = Path(meta["work"])
        if os.name == "nt" and not str(work).startswith("\\\\?\\"):
            work = Path("\\\\?\\" + str(work))
        portable = d / "session.v4.jsonl.zstd"
        logs = (
            [portable]
            if portable.exists()
            else list((work.parent / "dsh/sessions").rglob("*.zstd"))
        )
        (path,) = logs
        old = [
            json.loads(s)
            for s in (d / "events.jsonl").read_bytes().splitlines()
            if s.strip()
        ]
        elapsed = meta.get("elapsed")
    else:
        path = Path(entry["native"])
    raw = native(path)
    if d and meta["session"] != raw[0]["id"]:
        raise ValueError("session_identity")
    t = parse(raw, entry["session"])
    t["file_hash"] = sha(path)
    metrics = efficiency(t, old, elapsed)
    if d:
        aligned = [k["callId"] for k in old if k["type"] == "tool_call"] == [
            x["call_id"] for x in t["_calls"]
        ]
        t["quality"].update(
            order_matches=aligned,
            answer_matches=t["answer"] == meta.get("answer"),
            legacy_hash=sha(d / "events.jsonl"),
            step_count_matches=metrics["steps"] == meta.get("steps"),
            legacy_usage_matches=metrics["legacy"]["totalTokens"]
            == meta.get("usage", {}).get("totalTokens"),
        )
        if not aligned:
            t["quality"]["warnings"].append("legacy_order")
    return t, metrics


def view(t, entry, case, profile, root):
    if len(entry["cases"]) == 1:
        return (
            t["_calls"],
            t["answer"],
            entry["directory"] / "work"
            if entry.get("directory")
            else Path(entry["artifacts"]),
            [],
        )
    prompt = t["_prompts"][0]
    keys = list(dict.fromkeys(re.findall(r"\bQ\d+\b", prompt)))
    if keys[: len(entry["cases"])] != entry["cases"]:
        raise ValueError("batch_order_unverified")
    ans = t["answer"].strip().splitlines()
    low, high = profile["steps"][case]
    shared = [
        c
        for c in t["_calls"]
        if any(a <= c["display_step"] <= b for a, b in profile["shared"])
    ]
    calls = [c for c in t["_calls"] if low <= c["display_step"] <= high or c in shared]
    reply = ans[entry["cases"].index(case)] if len(ans) == len(entry["cases"]) else None
    return calls, reply, root / profile["folder"] / case, [x["id"] for x in shared]
