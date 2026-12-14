"""Run with python -B -m unittest discover -s evals."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "skills/financial-document-analysis/scripts"))
from validate_records import validate


def cell(loc, value, **more):
    return dict(doc="报告", loc=loc, unit="元", value=value, **more)


def check(primary, **more):
    task = dict(
        question="扣减后的净额",
        metric_definitions={"净额": "本期净额"},
        exemptions={"净额": "仅有原表"},
        periods=["甲"],
        metrics=["净额"],
        scope="甲期",
        operation="扣减",
        output_format="数字",
        cross_check=[],
        allow_gaps=False,
    )
    row = dict(
        period="甲",
        metric="净额",
        primary=primary,
        selected_id="primary",
        resolution={"type": "single_source", "reason": "单一原表披露"},
    )
    row.update(more)
    return validate(task, [row])


class EvidenceTests(unittest.TestCase):
    def blocked(self, result):
        self.assertEqual(result["status"], "blocked", result)
        self.assertEqual(result["selected"], {})

    def test_unsubstantiated_zero(self):
        for zero in ("0", "-0.00", 0):
            self.blocked(check(cell("合计", zero)))

    def test_printed_zero(self):
        self.assertEqual(check(cell("合计", "0", note="原表明确列示0.00"))["status"], "ready")

    def test_missing_row_is_not_proof_of_zero(self):
        self.blocked(check(cell("合计", "0", note="  ")))

    def test_signed_parts(self):
        r = check(cell("净额", "45.79", components=[cell("合计", "50.01"), cell("扣回", "-4.22")]))
        self.assertEqual(r["selected"]["甲"]["净额"]["value"], "45.79")

    def test_exact_zero_by_cancellation(self):
        r = check(cell("净额", "0", components=[cell("合计", "50"), cell("扣回", "-50")]))
        self.assertEqual(r["status"], "ready")

    def test_reject_inconsistent_sum_and_cent(self):
        for value in ("104", "9.99"):
            self.blocked(check(cell("合计", value, components=[cell("甲", "6"), cell("乙", "4")])))

    def test_reject_duplicate_and_nested_parts(self):
        for item in [cell("同一格", "2"), cell("其他", "2", components=[])]:
            self.blocked(check(cell("合计", "4", components=[cell("同一格", "2"), item])))

    def test_invalid_or_mixed_components(self):
        for end in [
            dict(cell("另一格", "2"), unit="万元"),
            cell("另一格", "2", marker="*"),
            cell("另一格", "NaN"),
            cell("", "2"),
            None,
            {},
            cell("另一格", "0"),
        ]:
            self.blocked(
                check(
                    cell(
                        "合计",
                        "2" if end and end.get("value") == "0" else "4",
                        components=[cell("首格", "2"), end],
                    )
                )
            )

    def test_invalid_container(self):
        for parts in [None, {}, [], [cell("一格", "1")]]:
            self.blocked(check(cell("合计", "1", components=parts)))

    def test_selected_alternative(self):
        fix = cell("另一表合计", "10", components=[cell("甲", "5"), cell("乙", "4")])
        params = dict(
            alternatives={"detail": fix},
            selected_id="detail",
            resolution={"type": "scope", "reason": "原表多含了一个类别"},
        )
        self.blocked(check(cell("原表", "12"), **params))
        fix["value"] = "9"
        self.assertEqual(check(cell("原表", "12"), **params)["status"], "ready")

    def test_cannot_bypass_zero_in_followup(self):
        self.blocked(
            check(
                cell("合计", "3"),
                followup=dict(cell("更正", "0"), doc="乙", status="found"),
                selected_id="followup",
                resolution={"type": "corrected", "reason": "复查"},
            )
        )

    def test_large_decimals_keep_cents(self):
        huge = "1" + "0" * 46
        parts = [cell("合计", huge + ".02"), cell("扣除", "-" + huge + ".01")]
        self.assertEqual(check(cell("净额", "0.01", components=parts))["status"], "ready")
        self.blocked(check(cell("净额", "0.02", components=parts)))


if __name__ == "__main__":
    unittest.main()
