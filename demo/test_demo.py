import sqlite3
import unittest

from run import Model, SUBJECT, run_cases


def entry(id, actor="owner", kind="decision", color="blue", version=None):
    return {"id": "demo-" + id, "actor": actor, "kind": kind,
            "color": color, "target": SUBJECT, "version": version}


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.m = Model()
        self.addCleanup(self.m.close)

    def test_01_trial_is_not_decision(self):
        self.assertEqual(self.m.submit(entry("trial", kind="trial"))["status"], "candidate")
        self.assertIsNone(self.m.current())

    def test_02_ai_inference_is_not_decision(self):
        receipt = self.m.submit(entry("inference", actor="assistant", kind="inference"))
        self.assertEqual(receipt["status"], "candidate")
        self.assertIsNone(self.m.current())

    def test_03_explicit_decision_is_available_before_review(self):
        self.assertEqual(self.m.submit(entry("first"))["status"], "decision_saved")
        self.assertEqual(self.m.pending_count(), 1)
        self.assertEqual(self.m.current(), {
            "color": "blue", "version": 1, "event_id": "demo-first",
            "source": "fictional-owner",
        })

    def test_04_conflict_does_not_overwrite(self):
        self.m.submit(entry("first"))
        result = self.m.submit(entry("ref", actor="document", kind="reference", color="green"))
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(self.m.current()["color"], "blue")

    def test_05_explicit_correction_retains_history(self):
        self.m.submit(entry("first"))
        self.assertEqual(
            self.m.submit(entry("second", kind="correction", color="green", version=1))["status"],
            "correction_saved",
        )
        self.assertEqual(self.m.current()["color"], "green")
        self.assertEqual(self.m.history(), [(1, "blue", "demo-first"), (2, "green", "demo-second")])

    def test_06_stale_unauthorized_and_invalid_target_are_rejected(self):
        self.m.submit(entry("first"))
        self.m.submit(entry("second", kind="correction", color="green", version=1))
        for request, status in (
            (entry("stale", kind="correction", color="red", version=1), "version_conflict"),
            (entry("guest", actor="guest", kind="correction", color="red", version=2), "unauthorized"),
            (dict(entry("wrong", kind="correction", color="red", version=2), target="other-lamp"),
             "invalid_input"),
        ):
            with self.subTest(request=request["id"]):
                self.assertEqual(self.m.submit(request)["status"], status)
                self.assertEqual(self.m.current()["color"], "green")
        self.assertEqual(len(self.m.history()), 2)

    def test_07_id_replay_is_unchanged_but_changed_payload_conflicts(self):
        original = entry("first")
        expected = self.m.submit(original)
        counts = self.m.counts()
        self.assertEqual(self.m.submit(original), expected)
        self.assertEqual(self.m.submit(dict(original, color="red"))["status"], "id_conflict")
        self.assertEqual(self.m.counts(), counts)

    def test_08a_review_changes_pending_not_decision_or_candidate(self):
        self.m.submit(entry("first"))
        self.m.submit(entry("idea", actor="assistant", kind="inference", color="red"))
        self.assertEqual(self.m.review(), 2)
        self.assertEqual(self.m.pending_count(), 0)
        self.assertEqual(self.m.current()["color"], "blue")
        self.assertEqual(self.m.db.execute("SELECT state FROM knowledge").fetchone()[0], "candidate")

    def test_08b_missing_response_uses_lookup_without_resend(self):
        req = entry("silent", actor="assistant", kind="inference", color="amber")
        self.assertEqual(self.m.check_receipt(req)["status"], "unconfirmed")
        self.m.submit(req)  # Simulated client abandons the response, not the committed result.
        counts = self.m.counts()
        self.assertEqual(self.m.check_receipt(req)["status"], "candidate")
        self.assertEqual(self.m.check_receipt(dict(req, color="red"))["status"], "id_conflict")
        self.assertEqual(self.m.counts(), counts)
        self.assertIsNone(self.m.current())

    def test_09_transaction_rolls_back_if_receipt_cannot_be_written(self):
        self.m.db.execute("""
          CREATE TRIGGER test_receipt_failure BEFORE INSERT ON receipts
          BEGIN SELECT RAISE(ABORT, 'synthetic storage failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.m.submit(entry("fail"))
        self.assertEqual(self.m.counts(), (0, 0, 0, 0))
        self.assertEqual(self.m.check_receipt(entry("fail"))["status"], "unconfirmed")

    def test_10_fixture_trace_and_simple_baseline(self):
        rows = run_cases()
        self.assertEqual(len(rows), 9)
        self.assertEqual([r["decision"] for r in rows],
                         ["undecided", "undecided", "blue(v1)", "blue(v1)", "green(v2)",
                          "green(v2)", "green(v2)", "green(v2)", "green(v2)"])
        self.assertEqual(rows[0]["baseline"], "blue")
        self.assertEqual(rows[2]["baseline"], "blue")
        self.assertEqual(rows[7]["pending"], 0)
        self.assertEqual(rows[8]["outcome"], "unconfirmed,lookup:candidate")


if __name__ == "__main__":
    unittest.main()
