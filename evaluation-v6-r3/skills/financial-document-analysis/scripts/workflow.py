"""Run from a separate workspace for each question. Only finalize runs calculate.py."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import validate_records as vr

STAGES = ("start", "collect", "resolve", "verify", "finalize", "done")
STATE = Path("workflow.json")
TASK, RECORDS, CHECKED, RESULT = map(Path, ("task.json", "records.json", "validated.json", "result.json"))
CODE = Path("calculate.py")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def signature(path):
    if not path.is_file() or path.is_symlink():
        return None
    return digest(path.read_bytes())


def read(path):
    vr.require(signature(path), f"missing regular file {path}")
    return json.loads(
        path.read_text(encoding="utf-8-sig"),
        object_pairs_hook=vr.unique_keys,
        parse_constant=vr.invalid_number,
    )


def save(path, obj):
    with tempfile.NamedTemporaryFile(dir=".", delete=False) as tmp:
        tmp.write(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf8"))
    os.replace(tmp.name, path)


def evidence():
    rows = read(RECORDS)
    vr.require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), "invalid records")
    base = vr.evidence_rows(rows)
    return digest(json.dumps(base, sort_keys=True).encode())


def validation():
    task, rows = read(TASK), read(RECORDS)
    result = vr.validate(task, rows)
    result["sha256"] = {"task": signature(TASK), "records": signature(RECORDS)}
    return result


def stamp(step):
    if step == 0:
        return signature(TASK)
    if step == 1:
        return evidence()
    if step == 2:
        return signature(RECORDS)
    if step == 3:
        return signature(CHECKED)
    code = None if read(TASK).get("mode") == "direct" else signature(CODE)
    if signature(RESULT):
        return [code, signature(RESULT)]


def current():
    state = read(STATE) if STATE.exists() else {"directory": str(Path.cwd()), "completed": []}
    vr.require(
        isinstance(state, dict) and state.get("directory") == str(Path.cwd()),
        "use the original working directory or a fresh directory",
    )
    marks = state.get("completed")
    vr.require(isinstance(marks, list) and len(marks) <= 5, "invalid workflow")
    for i, old in enumerate(marks):
        try:
            valid = old and stamp(i) == old
        except (OSError, ValueError, RecursionError):
            valid = False
        if not valid:
            del marks[i:]
            state.pop("issues", None)
            state["issue"] = f"{STAGES[i]} input changed, later artifacts invalid"
            save(STATE, state)
            break
    return state


def finish(verified, state, task):
    vr.require(
        verified["status"] in ("ready", "ready_with_limitations") and read(CHECKED) == verified,
        "run verify again",
    )
    code = None
    if task.get("mode") == "direct":
        answer = verified["selected"][task["periods"][0]][task["metrics"][0]]["value"]
    else:
        code = signature(CODE)
        vr.require(code, "write and review calculate.py first")
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(CODE)],
            input=json.dumps(verified["selected"]).encode(),
            capture_output=True,
            timeout=90,
        )
        vr.require(
            proc.returncode == 0, "calculate.py failed: " + proc.stderr.decode("utf8", "replace")[-500:]
        )
        answer = proc.stdout.decode("utf8").strip()
        vr.require(answer, "empty answer")
        vr.require(signature(CODE) == code, "calculator changed")
    vr.require(
        state == read(STATE) and all(stamp(i) == v for i, v in enumerate(state["completed"])),
        "input changed during calculation",
    )
    save(
        RESULT,
        dict(
            answer=answer,
            formula=task["operation"],
            sha256=verified["sha256"],
            calculator_sha256=code,
            validated_sha256=signature(CHECKED),
            limitations=verified["limitations"],
        ),
    )
    return answer


def info(state):
    step = len(state["completed"])
    return dict(
        next=STAGES[step],
        current_stage=step + 1 if step < 5 else None,
        issues=state.get("issues", []),
        issue=state.get("issue"),
    )


def fail(state, issues):
    state["issues"] = issues
    state["issue"] = issues[0]["message"]
    save(STATE, state)
    return dict(
        info(state),
        status="blocked",
        code=issues[0]["code"],
        next_action=STAGES[issues[0]["repair_stage"] - 1],
    )


def run(command):
    state = current()
    marks = state["completed"]
    step = len(marks)
    if command in ("status", "init"):
        if command == "init" and not STATE.exists():
            save(STATE, state)
        return info(state)
    if command == "rollback":
        vr.require(step > 0, "already at start")
        marks.pop()
        state.pop("issue", None)
        state.pop("issues", None)
        save(STATE, state)
        return info(state)
    if step == 5 or command != STAGES[step]:
        return dict(
            info(state),
            status="blocked",
            code="STAGE_ORDER_VIOLATION",
            requested_stage=STAGES.index(command) + 1,
            next_action=STAGES[step],
        )
    reply = {}
    repair = 1
    try:
        task = read(TASK)
        vr.task_scope(task)
        question = digest(task["question"].encode("utf8"))
        vr.require(
            state.setdefault("question", question) == question, "new question requires fresh directory"
        )
        if step == 0:
            scope = {k: value for k, value in task.items() if k != "change_reason"}
            now = digest(json.dumps(scope, sort_keys=True).encode())
            last = state.get("definition")
            if last and now != last:
                reason = task.get("change_reason")
                vr.require(vr.text(reason), "explain task change in change_reason")
                state.setdefault("changes", []).append(dict(before=last, after=now, reason=reason))
            state["definition"] = now
        repair = step + 1
        if step in (1, 2):
            repair = 2
            inspection = vr.inspect_records(task, read(RECORDS), command)
            if inspection["issues"]:
                return fail(state, inspection["issues"])
            if step == 1:
                reply.update({k: inspection[k] for k in ("missing_primary", "limitations", "warnings")})
        if step == 3:
            report = validation()
            save(CHECKED, report)
            if report["issues"]:
                return fail(state, report["issues"])
            reply.update({k: report[k] for k in ("status", "warnings", "limitations")})
        if step == 4:
            reply["answer"] = finish(validation(), state, task)
        mark = stamp(step)
        vr.require(mark, "incomplete stage")
        marks.append(mark)
        state.pop("issue", None)
        state.pop("issues", None)
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired) as exc:
        return fail(state, [vr.problem(str(exc), repair)])
    save(STATE, state)
    return dict(reply, next=STAGES[len(marks)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=STAGES[:-1] + ("init", "status", "rollback"))
    try:
        result = run(parser.parse_args().action)
    except (OSError, ValueError, RecursionError) as exc:
        result = dict(
            status="blocked", code="WORKSPACE_ERROR", issue=str(exc), issues=[vr.problem(str(exc), 1)]
        )
    print(json.dumps(result))
    sys.exit(2 if result.get("status") == "blocked" else 0)
