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
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=vr.unique_keys)


def save(path, obj):
    with tempfile.NamedTemporaryFile(dir=".", delete=False) as tmp:
        tmp.write(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf8"))
    os.replace(tmp.name, path)


def evidence():
    rows = read(RECORDS)
    vr.require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), "invalid records")
    base = [{k: v for k, v in r.items() if k not in ("selected_id", "resolution", "repeat_review")}
            for r in rows]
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
    if signature(CODE) and signature(RESULT):
        return [signature(CODE), signature(RESULT)]


def current():
    state = read(STATE) if STATE.exists() else {"directory": str(Path.cwd()), "completed": []}
    vr.require(isinstance(state, dict) and state.get("directory") == str(Path.cwd()),
               "use the original working directory or a fresh directory")
    marks = state.get("completed")
    vr.require(isinstance(marks, list) and len(marks) <= 5, "invalid workflow")
    for i, old in enumerate(marks):
        try:
            valid = old and stamp(i) == old
        except (OSError, ValueError):
            valid = False
        if not valid:
            del marks[i:]
            state["issue"] = f"{STAGES[i]} input changed, later artifacts invalid"
            save(STATE, state)
            break
    return state


def calculate(verified, state):
    # Only the explicitly requested final stage can run the reviewed local program.
    vr.require(verified["status"] in ("ready", "ready_with_limitations")
               and read(CHECKED) == verified, "run verify again")
    code = signature(CODE)
    vr.require(code, "write and review calculate.py first")
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(CODE)],
                          input=json.dumps(verified["selected"]).encode(),
                          capture_output=True, timeout=90)
    vr.require(proc.returncode == 0, "calculate.py failed: " + proc.stderr.decode("utf8", "replace")[-500:])
    answer = proc.stdout.decode("utf8").strip()
    vr.require(answer, "empty answer")
    vr.require(signature(CODE) == code and state == read(STATE)
               and all(stamp(i) == v for i, v in enumerate(state["completed"])),
               "input changed during calculation")
    save(RESULT, {"answer": answer, "formula": read(TASK)["operation"], "sha256": verified["sha256"],
                  "calculator_sha256": code, "validated_sha256": signature(CHECKED),
                  "limitations": verified["limitations"]})
    return answer


def run(command):
    state = current()
    marks = state["completed"]
    step = len(marks)
    if command == "status":
        return {"next": STAGES[step], "issue": state.get("issue")}
    if command == "rollback":
        vr.require(step > 0, "already at start")
        marks.pop()
        state.pop("issue", None)
        save(STATE, state)
        return {"next": STAGES[len(marks)]}
    vr.require(step < 5 and command == STAGES[step], f"expected {STAGES[step]}, use status")
    reply = {}
    try:
        task = read(TASK)
        vr.task_scope(task)
        question = digest(task["question"].encode("utf8"))
        vr.require(state.setdefault("question", question) == question, "new question requires fresh directory")
        if step in (1, 2):
            inspection = vr.inspect_records(task, read(RECORDS), command)
            vr.require(not inspection["issues"], json.dumps(inspection["issues"], ensure_ascii=False))
        if step == 3:
            report = validation()
            save(CHECKED, report)
            vr.require(report["status"] != "blocked", json.dumps(report["issues"], ensure_ascii=False))
            reply.update({k: report[k] for k in ("status", "warnings", "limitations")})
        if step == 4:
            reply["answer"] = calculate(validation(), state)
        mark = stamp(step)
        vr.require(mark, "incomplete stage")
        marks.append(mark)
        state.pop("issue", None)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        state["issue"] = str(e)
        save(STATE, state)
        raise
    save(STATE, state)
    return dict(reply, next=STAGES[len(marks)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=STAGES[:-1] + ("status", "rollback"))
    try:
        print(json.dumps(run(parser.parse_args().action)))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "blocked", "issue": str(exc)}))
        sys.exit(2)
