import argparse
import sys
from pathlib import Path

from . import VERSION
from .analysis import aggregate, diagnose, validate
from .audit import audit
from .extract import artifacts, extract
from .history import discover, load, skill, view
from .io import ROOT, bank, digest, read, save, sha
from .reference import build
from .replay import replay
from .report import finish, report
from .scoring import compliance, outcome, process, summary
from .trace import export


def evaluate(t, entry, case, profile, root, metrics, gold, ref, rules):
    calls, answer, folder, shared = view(t, entry, case, profile, root)
    errors = []
    try:
        art = artifacts(folder)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        art = {"_data": {}, "hashes": {}, "bound": False}
        errors.append({"module": "artifacts", "error": type(exc).__name__})
    version = entry["version"]
    snap = skill(version)
    result = outcome(answer, gold, t["finish"])
    try:
        actual = extract(calls, folder, art, ref["task"] if ref else None)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
        AttributeError,
    ) as exc:
        errors.append({"module": "extract", "error": type(exc).__name__})
        actual = None
    rep = replay(actual, ref)
    p = process(calls, ref, actual, answer, t["final"], rep)
    s = compliance(
        calls,
        version,
        case,
        art,
        actual,
        ref,
        not t["quality"]["warnings"] and t["finish"] == "completed",
    )
    ids = {e["id"] for e in t["events"]}
    if actual and not set(actual["refs"] + actual.get("trial_refs", [])) <= ids:
        raise ValueError("unresolved replay reference")
    diag = diagnose(p, s, calls, rep, t["events"] if not shared else [])
    for x in p + s:
        x.update(rules[x["rule"]])
        if x["rule"].startswith("S") and snap:
            x["policy_ref"] = {
                "version": version,
                "file": "references/verification.md"
                if x["rule"] == "S2"
                else "SKILL.md",
                "section": {
                    "S1": "1",
                    "S2": "cross_check",
                    "S3": "4",
                    "S4": "1–5",
                    "S5": "5",
                }[x["rule"]],
            }
        x["origin"] = "inferred" if x["rule"] in ("P1", "S2") else "derived"
        if not set(x["refs"]) <= ids:
            raise ValueError("invalid event reference")
    if any(not set(x["refs"]) <= ids for x in diag):
        raise ValueError("invalid diagnosis reference")
    res = (
        dict(scope="shared; see sessions", totalTokens=None)
        if shared
        else dict(**metrics, totalTokens=metrics["native"]["totalTokens"])
    )
    signature = digest(
        [
            VERSION,
            case,
            rules,
            snap,
            ref["task"] if ref else None,
            ref["solution_paths"] if ref else None,
            ref["sources"] if ref else None,
            t["file_hash"],
            art["hashes"],
        ]
    )
    return dict(
        key=t["session"] + "_" + case,
        spec=signature,
        case=case,
        version=version,
        model=t["model"],
        effort=t["effort"],
        mode="batch" if shared else "single",
        resumed=len([x for x in t["events"] if x["kind"] == "turn/start"]) > 1,
        session=t["session"],
        skill_files=snap,
        outcome=result,
        module_errors=errors,
        delivery_ref=t["final"],
        process=p,
        skill=s,
        quality=summary(p),
        compliance=summary(s),
        resources=res,
        reference_review=ref["review"]["status"] if ref else "missing",
        artifacts=art["hashes"],
        bound=art["bound"],
        calls=[x["id"] for x in calls],
        shared=shared,
        diagnosis=diag,
        replay=rep,
        event_index={
            x["id"]: {
                "seq": x["seq"],
                "row": x["row"],
                "step": x.get("display_step"),
                "type": x["kind"],
            }
            for x in t["events"]
        },
    )


def run(args):
    import re

    if args.case and not re.fullmatch(r"[A-Za-z0-9_-]+", args.case):
        raise ValueError("invalid case")
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    root = args.history.resolve()
    questions = bank(root)
    conf = ROOT / "configs"
    rules = read(conf / "rules.json")
    profile = read(conf / "batch.json")
    spec = read(args.task)
    case_id = spec["case"]
    entries = [
        e
        for e in discover(root, args.batch, profile)
        if (not args.session or e["session"] == args.session)
        and (not args.case or args.case in e["cases"])
    ]
    if args.trace:
        if not args.case or not args.version or not args.artifacts:
            raise ValueError("provide case, version, artifacts for custom trace")
        entries = [
            dict(
                session="external",
                cases=[args.case],
                version=args.version,
                native=args.trace,
                artifacts=args.artifacts,
            )
        ]
    if not entries:
        raise ValueError("empty selection")
    if args.trace and not args.trace.is_file():
        raise ValueError("missing native trace")
    manifest = dict(
        version=VERSION,
        rules=rules,
        batch=profile,
        task=spec,
        bank_sha256=sha(root / "data/officeqa_pro_v2.csv"),
        grader_sha256=sha(ROOT / "reward.py"),
        source={p.name: sha(p) for p in Path(__file__).parent.glob("*.py")},
        inputs={},
        errors=[],
    )
    rows = []
    ledger = {}
    ref = None
    if any(case_id in e["cases"] for e in entries) and args.case in (None, case_id):
        try:
            ref = build(root, spec, questions[case_id])
            save(out / "reference" / f"{case_id}.json", ref)
        except Exception as ex:
            manifest["errors"].append([case_id, "reference", type(ex).__name__])
            print("reference", type(ex).__name__, file=sys.stderr)
    for e in entries:
        session = e["session"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", session):
            raise ValueError("invalid session")
        try:
            t, metrics = load(e)
            if len(e["cases"]) > 1 and t["file_hash"] != profile["source_hash"]:
                raise ValueError("batch_profile_changed")
            manifest["inputs"][session] = t["file_hash"]
            save(out / "traces" / f"{session}.json", export(t))
            ledger[session] = dict(
                quality=t["quality"],
                metrics=metrics,
                mode="batch" if len(e["cases"]) > 1 else "single",
            )
        except Exception as ex:
            manifest["errors"].append(
                [
                    session,
                    "parse",
                    type(ex).__name__,
                    str(ex)[:60] if isinstance(ex, ValueError) else "input unavailable",
                ]
            )
            continue
        for case in e["cases"]:
            if args.case and case != args.case:
                continue
            try:
                row = evaluate(
                    t,
                    e,
                    case,
                    profile,
                    root,
                    metrics,
                    questions[case]["answer"],
                    ref if case == case_id else None,
                    rules,
                )
                for issue in row["module_errors"]:
                    manifest["errors"].append([session, case, issue])
                report(row, out)
                rows.append(row)
            except Exception as ex:
                manifest["errors"].append([session, case, type(ex).__name__])
                if args.debug:
                    raise
    save(out / "manifest.json", manifest)
    save(out / "sessions.json", ledger)
    audit(out, ledger)
    finish(out, rows, args.labels)
    print("sessions", len(ledger), "reports", len(rows), "errors", manifest["errors"])
    return int(bool(manifest["errors"]))


def main(argv=None):
    cli = argparse.ArgumentParser(description="OfficeQA offline evaluation")
    cmds = cli.add_subparsers(required=True, dest="command")
    p = cmds.add_parser("run")
    for key in ("history", "out", "batch", "trace", "artifacts", "labels"):
        p.add_argument("--" + key, type=Path, required=key in ("history", "out"))
    p.add_argument("--case")
    p.add_argument("--session")
    p.add_argument("--version", choices=["none", "v4", "v5", "v6-r3"])
    p.add_argument("--task", type=Path, default=ROOT / "configs/postal.json")
    p.add_argument("--debug", action="store_true")
    for command in ("replay", "aggregate", "validate"):
        p = cmds.add_parser(command)
        p.add_argument("directory", type=Path)
        if command == "replay":
            p.add_argument("key")
        if command == "validate":
            p.add_argument("labels", type=Path)
        p.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    if args.command == "run":
        return run(args)
    if args.out.exists():
        raise FileExistsError(args.out)
    rows = [read(p) for p in sorted((args.directory / "reports").glob("*.json"))]
    if not rows:
        raise ValueError("no reports")
    if args.command == "replay":
        r = next(x for x in rows if x["key"] == args.key)
        ref = args.directory / "reference" / (r["case"] + ".json")
        data = replay(r["replay"].get("actual"), read(ref) if ref.exists() else None)
    elif args.command == "aggregate":
        data = aggregate(rows)
    else:
        data = validate(rows, read(args.labels))
    save(args.out, data)


if __name__ == "__main__":
    sys.exit(main())
