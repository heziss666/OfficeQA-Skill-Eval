import json
import tempfile
import unittest
from pathlib import Path

from officeqa_eval.analysis import aggregate, diagnose, template, validate
from officeqa_eval.extract import formula
from officeqa_eval.io import read
from officeqa_eval.pipeline import main
from officeqa_eval.replay import compute, replay
from officeqa_eval.scoring import check, compliance, outcome, process, summary
from officeqa_eval.trace import efficiency, export, parse


def event(i, kind, **fields):
    return dict(
        type=kind, seq=i, time=i * 10, data=dict({"turn": 1, "step": 1}, **fields)
    )


def message(i, usage=None):
    return event(
        i,
        "assistant/message",
        message={"content": [dict(type="text", text="2.00")]},
        usage=usage,
    )


def call(i, name="run"):
    return event(i, "tool/call", name=name, arguments="{}", callId=str(i))


def result(i, j, err=False):
    return event(
        i, "tool/result", message={"toolCallId": str(j), "content": [], "isError": err}
    )


def fixture(nums=("1", "2", "3", "4"), drop=1, output="2.50"):
    values = dict(zip("abcd", nums))
    act = dict(
        values=values,
        formula=dict(drop=drop, arithmetic="decimal", digits=2),
        output=output,
        unit="kg",
        refs=["x:1"],
        path="selected",
        seq=1,
    )
    ref = dict(
        review=dict(status="verified", disputed=False),
        task=dict(unit="kg", columns=["cost", "fees", "total"], periods=list("abcd")),
        facts=[],
        solution_paths=[
            dict(
                status="verified",
                values=dict(zip("abcd", "1234")),
                formula=dict(trim="0.25", arithmetic="decimal", digits=2),
                result="2.50",
                method="difference",
                source="src",
                inputs=[],
            )
        ],
    )
    return act, ref


class Trace(unittest.TestCase):
    def test_resume(self):
        t = parse([event(1, "step/start"), event(3, "step/start", turn=2)], "t")
        self.assertEqual([e["display_step"] for e in t["events"]], [1, 2])

    def test_dup(self):
        t = parse([call(1), call(1), result(2, 1)], "t")
        self.assertEqual((t["quality"]["duplicates"], len(t["_calls"])), (1, 1))

    def test_conflict(self):
        with self.assertRaises(ValueError):
            parse([call(1), call(1, "x")], "t")

    def test_parallel(self):
        t = parse([call(2), result(5, 1), call(1), result(4, 2)], "t")
        m = efficiency(t)
        self.assertEqual([c["result"] for c in t["_calls"]], ["t:5", "t:4"])
        self.assertEqual((m["tool_union_ms"], m["tool_sum_ms"]), (40, 60))

    def test_missing(self):
        t = parse([call(1), result(3, 2)], "t")
        self.assertEqual(t["_calls"][0]["status"], "missing")
        self.assertIsNone(efficiency(t)["tool_union_ms"])
        self.assertEqual(
            set(t["quality"]["warnings"]),
            {"missing_result:t:1", "orphan_return:t:3", "sequence_gap"},
        )

    def test_zero(self):
        t = parse([message(2, {"totalTokens": 0}), event(3, "step/end")], "t")
        self.assertEqual(efficiency(t)["native"]["totalTokens"], 0)
        self.assertIsNone(efficiency(parse([message(1)], "t"))["native"]["totalTokens"])

    def test_diff(self):
        t = parse([message(1, {"totalTokens": 42}), event(2, "step/end")], "t")
        self.assertEqual(
            efficiency(t, [dict(phase="step_end")])["differences"][0]["native"], 42
        )

    def test_error_recovery(self):
        t = parse([call(1), result(2, 1, True), call(3), result(4, 3)], "t")
        self.assertEqual(
            diagnose([], [], t["_calls"], {})[0]["state"], "same_call_recovered"
        )

    def test_export(self):
        t = parse(
            [
                event(
                    1,
                    "tool/call",
                    callId="x",
                    name="shell",
                    arguments='{"foo":"PRIVATE"}',
                )
            ],
            "t",
        )
        self.assertNotIn("PRIVATE", json.dumps(export(t)))

    def test_idle(self):
        m = efficiency(
            parse(
                [
                    event(1, "turn/start"),
                    event(3, "turn/end", reason={"kind": "error"}),
                    event(6, "turn/start", turn=2),
                    event(9, "turn/end", turn=2, reason={"kind": "completed"}),
                ],
                "t",
            )
        )
        self.assertEqual(m["between_turns_ms"], 30)


class Replay(unittest.TestCase):
    def test_correct(self):
        self.assertEqual(replay(*fixture())["status"], "ok")

    def test_bad_values(self):
        r = replay(*fixture(("1", "2", "2", "4"), output="2"))
        self.assertTrue(r["input_sufficient"])
        self.assertFalse(r["formula_sufficient"])

    def test_bad_formula(self):
        a, r = fixture(("1", "2", "3", "6"), drop=0, output="3")
        r["solution_paths"][0]["values"] = a["values"]
        self.assertTrue(replay(a, r)["formula_sufficient"])

    def test_interaction(self):
        r = replay(*fixture(("1", "2", "2", "8"), 0, "3.25"))
        self.assertTrue(
            r["input_sufficient"]
        )  # symmetric control masks skipped trimming
        a, r = fixture(("1", "2", "2", "8"), 0, "3.25")
        r["solution_paths"][0]["values"]["d"] = "6"
        result = replay(a, r)
        self.assertFalse(result["input_sufficient"] or result["formula_sufficient"])

    def test_original_mismatch(self):
        r = replay(*fixture(output="9"))
        self.assertEqual(set(r["arms"]), {"A"})

    def test_incompatible(self):
        a, r = fixture()
        a["unit"] = "g"
        self.assertEqual(replay(a, r)["reason"], "incompatible_scope")

    def test_pending(self):
        a, r = fixture()
        r["review"]["disputed"] = True
        self.assertNotIn("B", replay(a, r)["arms"])

    def test_wrong_reference(self):
        a, r = fixture()
        r["solution_paths"][0]["result"] = "100"
        self.assertEqual(replay(a, r)["reason"], "reference_not_reproduced")

    def test_unsafe(self):
        self.assertIsNone(formula("import os; os.system('should-not-run')"))

    def test_rounding(self):
        self.assertEqual(
            compute([1, 1.01], dict(digits=2, arithmetic="decimal"))["value"], "1.01"
        )


class Decisions(unittest.TestCase):
    def test_correct_with_bad_inputs(self):
        a, r = fixture(("0", "2", "3", "5"))
        p = process([], r, a, "2.50", "x:1", replay(a, r))
        self.assertEqual(
            (
                outcome("2.50", "2.50", "completed")["score"],
                p[3]["verdict"],
                p[5]["verdict"],
            ),
            (1, "FAIL", "PASS"),
        )

    def test_alternate(self):
        a, r = fixture()
        a["path"] = "another"
        p = process([], r, a, "2.5", "x:1", replay(a, r))
        self.assertEqual(p[3]["verdict"], "PASS")
        self.assertEqual(p[1]["verdict"], "UNKNOWN")

    def test_delivery(self):
        a, r = fixture()
        p = process([], r, a, "3", "x:1", replay(a, r))
        self.assertEqual((p[5]["verdict"], p[6]["verdict"]), ("PASS", "FAIL"))

    def test_na(self):
        self.assertIsNone(
            summary(compliance([], "none", "X", {}, None, None, True))["coverage"]
        )

    def test_rates(self):
        s = summary([check("x", v, "") for v in [True, None, False, "N/A"]])
        self.assertEqual((s["pass_rate"], s["coverage"]), (0.5, 2 / 3))

    def test_empty(self):
        self.assertIsNone(summary([])["pass_rate"])

    def test_outcomes(self):
        for s, a, expected in [
            ("completed", "", "parse_failure"),
            ("timeout", None, "timeout"),
            ("error", "2", "execution_failure"),
        ]:
            self.assertEqual(outcome(a, "2", s)["status"], expected)

    def test_no_evidence(self):
        self.assertTrue(
            all(x["verdict"] == "UNKNOWN" for x in process([], None, None, "", "", {}))
        )

    def test_synthetic_meta(self):
        row = dict(
            key="x",
            spec="a",
            process=[
                check(str(i), v, "", ["x:1"])
                for i, v in enumerate([True, True, False, False, None])
            ],
            skill=[],
            diagnosis=[],
            replay={},
        )
        labels = template([row])
        labels["source"] = "synthetic"
        for x, v in zip(labels["labels"], ["PASS", "FAIL", "FAIL", "PASS", "FAIL"]):
            x["verdict"] = v
        m = validate([row], labels)
        self.assertEqual(
            (m["precision"], m["recall"], m["f1"], m["coverage"], m["fpr"]),
            (0.5, 0.5, 0.5, 0.8, 0.5),
        )

    def test_missing_labels(self):
        self.assertEqual(validate([], None)["status"], "no_independent_labels")

    def test_comparable(self):
        a = dict(
            key="a",
            case="X",
            version="v",
            mode="single",
            effort="hi",
            model="f",
            resumed=False,
            process=[],
            skill=[],
            diagnosis=[],
            resources={},
            outcome=dict(status="completed", score=0),
        )
        x = aggregate(
            [a, dict(a, key="b", version="b"), dict(a, key="c", mode="batch")]
        )
        self.assertEqual(len(x["pairs"]), 1)
        self.assertIsNone(x["groups"][0]["resources"]["totalTokens"]["per_success"])


class Pipeline(unittest.TestCase):
    def test_synthetic_dsh_other_case(self):
        import zstandard

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data/officeqa_pro_v2.csv").write_text(
                "uid,question,answer\n999,Unseen,2.00\n", encoding="utf8"
            )
            log = root / "log.zstd"
            events = [
                event(0, "turn/start"),
                event(1, "step/start"),
                message(2, {"totalTokens": 13}),
                event(3, "step/end"),
                event(4, "turn/end", reason={"kind": "completed"}),
            ]
            log.write_bytes(
                zstandard.ZstdCompressor().compress(
                    b"\n".join(json.dumps(x).encode() for x in events)
                )
            )
            out = root / "evaluation"
            self.assertEqual(
                main(
                    [
                        "run",
                        "--trace",
                        str(log),
                        "--artifacts",
                        tmp,
                        "--history",
                        tmp,
                        "--out",
                        str(out),
                        "--case",
                        "Q999",
                        "--version",
                        "none",
                    ]
                ),
                0,
            )
            item = read(out / "reports/external_Q999.json")
            self.assertEqual(item["outcome"]["score"], 1)
            self.assertEqual(item["resources"]["totalTokens"], 13)
            self.assertEqual(item["quality"]["coverage"], 0)
            self.assertTrue((out / "comparison.md").exists())
            self.assertEqual(
                read(out / "traces/external.json")["events"][2]["id"],
                item["delivery_ref"],
            )
            main(["aggregate", str(out), "--out", str(root / "agg.json")])
            self.assertEqual(read(root / "agg.json"), read(out / "comparison.json"))

    def test_untrusted_nonzero(self):
        t = parse([call(1, "pwsh"), result(2, 1, True)], "t")
        t["_calls"][0]["_args"]["command"] = (
            "python validate_records.py task.json records.json"
        )
        s = compliance(
            t["_calls"], "v5", "X", {"_data": {}, "bound": False}, None, None, True
        )
        self.assertEqual(s[2]["verdict"], "FAIL")

    def test_missing_skill_evidence(self):
        s = compliance([], "v5", "X", {"_data": {}, "bound": False}, None, None, False)
        self.assertEqual(s[2]["verdict"], "UNKNOWN")

    def test_wrong_answer_with_observed_validator(self):
        t = parse([call(1, "pwsh"), result(2, 1)], "t")
        t["_calls"][0].update(
            _args={"command": "python validate_records.py task.json records.json"},
            _out='{"status":"ready","sha256":["hash1","hash2"]}',
        )
        a, r = fixture(("1", "2", "2", "4"), output="2")
        a.update(used=True, seq=3)
        s = compliance(
            t["_calls"],
            "v5",
            "X",
            {
                "_data": {},
                "bound": True,
                "hashes": {"task.json": "hash1", "records.json": "hash2"},
            },
            a,
            r,
            True,
        )
        self.assertEqual([x["verdict"] for x in s[2:]], ["PASS", "PASS", "PASS"])
        self.assertEqual(outcome("2", "2.50", "completed")["score"], 0)

    def test_before_verification(self):
        t = parse([call(3, "pwsh"), result(4, 3)], "t")
        t["_calls"][0].update(
            _args={"command": "python validate_records.py task.json records.json"},
            _out='{"status":"ready","sha256":["hash1","hash2"]}',
        )
        a, r = fixture()
        a.update(used=False)
        s = compliance(
            t["_calls"], "v4", "X", {"_data": {}, "bound": False}, a, r, True
        )
        self.assertEqual(s[3]["verdict"], "FAIL")

    def test_bypass(self):
        a, r = fixture()
        a.update(used=False, path="difference", pairs={"a": ["3", "2"]})
        s = compliance([], "v5", "X", {"_data": {}, "bound": False}, a, r, True)
        self.assertEqual(s[4]["verdict"], "FAIL")
        self.assertEqual(outcome("2.50", "2.50", "completed")["score"], 1)

    def test_conflicting_input(self):
        a, r = fixture()
        a["values"] = {"xx": "2.50"}
        a["formula"]["drop"] = 0
        self.assertEqual(replay(a, r)["reason"], "incompatible_scope")

    def test_batch_order(self):
        from officeqa_eval.history import view

        t = parse([event(1, "step/start"), call(2)], "t")
        t.update(_prompts=["Q1 and Q2"], answer="a\nb")
        entry = dict(cases=["Q1", "Q2"])
        cfg = dict(steps={"Q2": [4, 5]}, shared=[[1, 2]], folder="d")
        _, a, _, shared = view(t, entry, "Q2", cfg, Path("."))
        self.assertEqual((a, shared), ("b", ["t:2"]))
        t["answer"] = "a"
        self.assertIsNone(view(t, entry, "Q2", cfg, Path("."))[1])

    def test_meta_diagnosis(self):
        row = dict(
            key="key",
            spec="s",
            process=[check("r", False, "", ["e"])],
            skill=[],
            diagnosis=[{"rule": "r", "type": "Extraction"}],
            replay={"arms": {"D": {"value": "1"}}},
        )
        labels = template([row])
        labels["source"] = "synthetic"
        labels["labels"][0].update(
            verdict="FAIL", refs=["e"], error_type="Extraction", replay={"D": "1"}
        )
        data = validate([row], labels)
        for k in ["classification", "localization", "replay_agreement"]:
            self.assertEqual(data[k], 1)

    def test_early_replay_stop(self):
        self.assertEqual(replay(None, None)["status"], "unsupported")

    def test_batch_aggregate_is_order_independent(self):
        base = dict(
            key="a",
            case="X",
            version="v",
            mode="single",
            effort="hi",
            model="m",
            resumed=False,
            process=[],
            skill=[],
            diagnosis=[],
            resources={},
            outcome=dict(status="completed", score=0),
        )
        other = dict(base, key="b", mode="batch")
        self.assertEqual(aggregate([base, other]), aggregate([other, base]))
