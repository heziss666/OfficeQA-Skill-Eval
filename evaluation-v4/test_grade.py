import json
import sys
import tempfile
import unittest
from pathlib import Path
from test_validation import HERE, check, save
sys.path.insert(0, str(HERE))


class Evaluation(unittest.TestCase):

    def test_manual_decision_bound_to_run(self):
        from grade import grade
        answer, _ = self.fixture("T02")
        events = dict(documents=["A.txt", "B.txt"], activation=True, footnotes=["B.txt"],
                      validation_before_computation=True, tools=5)
        first = grade("T02", self.folder, answer, events)
        self.assertTrue(all(first[k] for k in ("answer", "process", "evidence", "calculation")))
        self.assertFalse(first["verified"])
        signoff = dict(fingerprint=first["fingerprint"], sources=True, resolution=True, computation=True)
        self.assertTrue(grade("T02", self.folder, answer, events, signoff)["verified"])
        events["tools"] = 6
        self.assertFalse(grade("T02", self.folder, answer, events, signoff)["verified"])
        for key, value in [("activation", False), ("footnotes", [])]:
            updated = dict(events, **{key:value})
            report = grade("T02", self.folder, answer, updated)
            self.assertFalse(report["process"])
            self.assertTrue(report["evidence"])

    def test_missing_validation_does_not_erase_matching_evidence(self):
        from grade import grade
        answer, _ = self.fixture("T02")
        (self.folder / "validated.json").unlink()
        result = grade("T02", self.folder, answer, {})
        self.assertTrue(result["evidence"])
        self.assertFalse(result["calculation"] or result["verified"])

    def test_different_scope_can_be_explicitly_incomparable(self):
        from grade import grade
        answer, rows = self.fixture("T03")
        rows[0]["followup"]["status"] = "incomparable"
        save(self.folder, "records.json", rows)
        self.assertEqual(check(self.folder).returncode, 0)
        result = grade("T03", self.folder, answer, {})
        self.assertTrue(result["evidence"])
        self.assertEqual(result["coverage"]["required"], 2)
        self.assertEqual(result["coverage"]["comparable"], 1)

    def test_scope_pair_changes_only_footnote(self):
        a, b = [HERE / "cases" / n for n in ("T02", "T03")]
        for name in ("task.json","prompt.txt","A.txt"):
            self.assertEqual((a / name).read_bytes(), (b / name).read_bytes())
        aa, bb = [(x/"B.txt").read_text("utf8").splitlines() for x in (a,b)]
        self.assertEqual(aa[:-1], bb[:-1])
        self.assertNotEqual(aa[-1], bb[-1])

    def test_usage_preserves_missing_cost(self):
        import sqlite3
        from grade import usage
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE message(session_id text, data text)")
        for value in (7, 11):
            db.execute("INSERT INTO message VALUES (?,?)",
                       ("same",json.dumps(dict(role="assistant", tokens=dict(total=value)))))
        metrics = usage(db, "same")
        self.assertEqual(metrics["tokens"], 18)
        self.assertIsNone(metrics["reported_cost"])
        self.assertIsNone(usage(db, "other")["tokens"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def fixture(self, name):
        # Hand-authored expected evidence for scorer tests, never used as model input.
        key = json.loads((HERE / "rubric.json").read_bytes())[name]
        task = json.loads((HERE / "cases" / name / "task.json").read_bytes())
        save(self.folder, "task.json", task)
        records = []
        for i, e in enumerate(key["rows"]):
            p, m = divmod(i, 2)
            def cell(doc, value):
                return dict(doc=doc + ".txt", loc=doc + str(m + 1), value=value, unit="万元")
            rec = dict(period=task["periods"][p], metric=task["metrics"][m],
                       primary=cell("AB"[p], e["primary"]), selected_id=e["choose"])
            if e["alternative"]:
                rec["alternatives"] = {"all": dict(cell("X", e["alternative"]), doc="A.txt")}
            if e["secondary"] or e["gap"]:
                other = dict(status=e["gap"] or "found")
                if e["secondary"]:
                    other.update(cell("BC"[p], e["secondary"]))
                if e["marker"]:
                    other["marker"] = "*"
                if e["marker"] or e["gap"]:
                    other["note"] = "测试占位，语义需人工复核"
                rec["followup"] = other
            if e["kind"] != "matched":
                rec["resolution"] = dict(type=e["kind"], reason="测试样例")
            records.append(rec)
        save(self.folder, "records.json", records)
        self.assertEqual(check(self.folder).returncode, 0)
        v = json.loads((self.folder / "validated.json").read_bytes())
        save(self.folder, "result.json", dict(sha256=v["sha256"], answer=key["answer"]))
        return key["answer"], records

    def test_all_scenarios_need_real_observation(self):
        from grade import grade
        for i in range(1,9):
            with self.subTest(case=i):
                name = f"T{i:02}"
                answer, _ = self.fixture(name)
                report = grade(name, self.folder, answer, {})
                self.assertTrue(report["answer"] and report["evidence"] and report["calculation"], report)
                self.assertFalse(report["process"])
                self.assertFalse(report["verified"])

    def test_same_answer_from_wrong_amounts(self):
        from grade import grade
        answer, rows = self.fixture("T08")
        for row in rows:
            row["selected_id"] = "primary"
            row["resolution"]["type"] = "as_reported"
        save(self.folder, "records.json", rows)
        check(self.folder)
        v = json.loads((self.folder / "validated.json").read_bytes())
        save(self.folder, "result.json", dict(sha256=v["sha256"], answer=answer))
        result = grade("T08", self.folder, answer, {})
        self.assertTrue(result["answer"] and result["calculation"])
        self.assertFalse(result["evidence"])

    def test_missing_outputs_do_not_pass(self):
        from grade import grade
        report = grade("T01", self.folder, "[30.00, 30.40]", {})
        self.assertTrue(report["answer"])
        self.assertFalse(report["verified"])

    def test_reject_edited_export_and_wrong_format(self):
        from grade import grade
        answer, _ = self.fixture("T02")
        v = json.loads((self.folder / "validated.json").read_bytes())
        v["selected"]["甲"]["part"]["value"] = "300"
        save(self.folder, "validated.json", v)
        result = grade("T02", self.folder, "结果是"+answer, {})
        self.assertFalse(result["calculation"])
        self.assertFalse(result["answer"])

    def test_independent_check_rejects_changed_manifest(self):
        from grade import grade
        answer, _ = self.fixture("T02")
        task = json.loads((self.folder / "task.json").read_bytes())
        task["cross_check"] = []
        save(self.folder, "task.json", task)
        self.assertFalse(grade("T02", self.folder, answer, {})["process"])

    def test_check_actual_trace_order(self):
        from grade import observe
        import sqlite3
        db = sqlite3.connect(":memory:")
        db.execute("create table part (id integer, session_id text, time_created integer, data text)")
        def event(n, cmd, output, tool="bash"):
            db.execute("insert into part values (?,?,?,?)", (n, "sid", n, json.dumps(
                dict(type="tool", tool=tool, state=dict(status="completed", input=dict(command=cmd),
                                                      output=output)))))
        event(1, "Get-Content A.txt B.txt", "设备")
        event(2, "python scripts/validate_records.py task.json records.json --out validated.json",
              '{"status":"ready"}')
        event(3, "python -c 'v=Path(\"validated.json\").read_text();Path(\"result.json\").write_text(v)'", "[31.50]")
        self.assertTrue(observe(db,"sid",["A.txt","B.txt"])["validation_before_computation"])
        db.execute("update part set time_created=8 where id=2")
        self.assertFalse(observe(db,"sid",["A.txt","B.txt"])["validation_before_computation"])

    def test_cli_reads_trace_and_detects_skipped_footnote(self):
        import sqlite3
        import subprocess
        run = self.folder
        self.folder = run / "work"
        self.folder.mkdir()
        answer, _ = self.fixture("T02")
        save(run, "run.json", dict(traceId="trial", case="T02", elapsed_ms=5, success=True))
        db = sqlite3.connect(run / "trial.db")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE part (id integer, session_id text, message_id text, time_created integer, data text)")
        db.execute("CREATE TABLE message (id text, session_id text, time_created integer, data text)")
        db.execute("INSERT INTO message VALUES ('msg','trial',1,?)",
                   (json.dumps(dict(role="assistant",tokens=dict(total=500))),))
        def event(i, name, inputs, output):
            obj = dict(type="tool", tool=name, state=dict(status="completed", input=inputs, output=output))
            db.execute("INSERT INTO part VALUES (?, 'trial', 'msg', ?, ?)", (i,i,json.dumps(obj)))
        event(1, "skill", dict(name="financial-document-analysis"), "SKILL.md")
        for i, name in enumerate(("A.txt","B.txt"), 2):
            event(i, "read", dict(filePath=name), (HERE/"cases/T02"/name).read_text("utf8"))
        event(4, "bash", dict(command="python scripts/validate_records.py task.json records.json --out validated.json"),
              '{"status":"ready"}')
        event(5, "bash", dict(command="Path('validated.json').read_bytes()\nPath('result.json').write_text(...)"),
              answer)
        db.execute("INSERT INTO part VALUES (6, 'trial', 'msg', 6, ?)", (json.dumps(dict(type="text",text=answer)),))
        def score():
            db.commit()
            res = subprocess.check_output([sys.executable, "-B", str(HERE/"grade.py"), str(run),
                                           "--db", str(run/"trial.db")])
            return json.loads(res)
        good = score()
        self.assertTrue(good["process"] and good["calculation"], good)
        self.assertFalse(good["verified"])
        self.assertEqual(good["resources"]["tokens"], 500)
        db.execute("DELETE FROM part WHERE id=3")
        event(3, "read", dict(filePath="B.txt"), "设备 152 / 126*")
        poor = score()
        self.assertFalse(poor["process"])
        self.assertTrue(poor["answer"] and poor["evidence"])
        self.assertNotEqual(good["fingerprint"], poor["fingerprint"])
