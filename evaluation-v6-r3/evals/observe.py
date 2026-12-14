"""Evaluation adapter only. Invoke from an isolated per-question directory."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

SKILL = Path(__file__).resolve().parent / "financial-document-analysis"
if not SKILL.is_dir():
    SKILL = SKILL.parent.parent / "skills" / SKILL.name


def emit(event):
    event["at"] = datetime.now(timezone.utc).isoformat()
    event["case"] = Path.cwd().name
    with Path("events.jsonl").open("a", encoding="utf8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def main(args):
    if args[0] == "read":
        for label in args[1:]:
            if label in ("retrieval", "extraction"):
                text = (SKILL / "references" / (label + ".md")).read_text(encoding="utf8")
            else:
                text = (SKILL / "references/verification.md").read_text(encoding="utf8")
                part = text.split('<a id="' + label + '"></a>')
                if len(part) != 2:
                    raise SystemExit("unknown section " + label)
                text = part[1].split('<a id="')[0]
            print(text, flush=True)
            emit(dict(kind="read", section=label, sha256=hashlib.sha256(text.encode()).hexdigest()))
        return 0
    cmd = [sys.executable, "-B", str(SKILL / "scripts/workflow.py"), *args]
    result = subprocess.run(cmd, capture_output=True)
    data = json.loads(result.stdout)
    event = dict(
        kind="run",
        action=args[0],
        exit=result.returncode,
        next=data.get("next"),
        status=data.get("status"),
        code=data.get("code"),
    )
    if args[0] == "finalize" and result.returncode == 0:
        event["result_sha256"] = hashlib.sha256(Path("result.json").read_bytes()).hexdigest()
    emit(event)
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    sys.exit(main(sys.argv[1:]))
