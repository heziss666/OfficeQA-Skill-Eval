import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def save(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def sha(p):
    h = hashlib.sha256()
    with Path(p).open("rb") as f:
        for buf in iter(lambda: f.read(1048576), b""):
            h.update(buf)
    return h.hexdigest()


def bank(root):
    with (root / "data/officeqa_pro_v2.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return {"Q" + x["uid"]: x for x in csv.DictReader(f)}


def ratio(a, b):
    return a / b if b else None


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
