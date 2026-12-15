"""Read-only regression checks on a locally authorized historical run; no scoring logic."""

import csv
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def get(p):
    return json.loads(p.read_text(encoding="utf-8"))


def verify(out):
    rows = [get(p) for p in (out / "reports").glob("*.json")]
    assert not get(out / "manifest.json")["errors"]
    assert len(rows) == 30
    ledger = get(out / "sessions.json")
    assert len(ledger) == 28
    with (root / "docs/dsh-20261213-metrics.csv").open(encoding="utf-8-sig") as f:
        old = list(csv.reader(f))[1:]
    assert len(old) == 27
    for line in old:
        case = "Q" + line[0]
        arm = "none" if line[2] == "无 Skill" else line[2]
        (row,) = [x for x in rows if x["case"] == case and x["version"] == arm]
        assert row["outcome"]["score"] == int(line[3])
        m = row["resources"]
        assert (m["steps"], m["call_count"], m["paired"]) == (
            int(line[7]),
            int(line[8]),
            int(line[8]),
        )
        assert m["legacy_seconds"] == float(line[6])
        assert all(
            value
            for k, value in ledger[row["session"]]["quality"].items()
            if k.endswith("matches")
        )
    # Derive the expected value from the independently scored successful runs.
    expected = {
        row["outcome"]["answer"].replace(",", "")
        for row in rows
        if row["case"] == "Q67" and row["outcome"]["score"] == 1
    }
    assert len(expected) == 1
    for r in rows:
        t = get(out / "traces" / (r["session"] + ".json"))
        ids = {x["id"] for x in t["events"]}
        assert set(r["calls"] + r["shared"] + [r["delivery_ref"]]) <= ids
        assert all(
            set(z["refs"]) <= ids for z in r["process"] + r["skill"] + r["diagnosis"]
        )
        assert all(
            x["result"] in ids and x["request"] in ids
            for x in t["events"]
            if x["kind"] == "tool/call"
        )
        if r["mode"] == "batch":
            assert r["resources"]["totalTokens"] is None
        if r["case"] == "Q67":
            a = r["replay"]
            assert a["status"] == "ok"
            assert a["arms"]["A"]["value"] == r["outcome"]["answer"].replace(",", "")
            assert a["arms"]["D"]["value"] == a["arms"]["B"]["value"] in expected
            assert float(a["arms"]["D"]["absolute_error"]) == 0
            assert a["arms"]["A"]["value"] == a["arms"]["C"]["value"]
            assert a["input_sufficient"] == (r["outcome"]["score"] == 0)
        else:
            assert r["replay"]["status"] == "unsupported"
    print(
        "Historical regression passed: 27 metrics rows; 30 reports; 4 matched replays. No human validation implied."
    )


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
