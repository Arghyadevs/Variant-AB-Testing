import json
import subprocess
import sys
import unittest

from engine.calibration import simulate


class TestCalibration(unittest.TestCase):
    def test_same_seed_repeats_and_cli_matches(self):
        expected = simulate(5, 17)
        self.assertEqual(expected, simulate(5, 17))
        output = subprocess.check_output(
            [sys.executable, "-m", "engine.calibration", "--trials", "5", "--seed", "17"],
            text=True,
        )
        self.assertEqual(expected, json.loads(output))

    def test_summaries_keep_trials_with_no_decision(self):
        rows = simulate(12, 9)["scenarios"]
        sparse = next(row for row in rows if row["scenario"] == "sparse_null")
        self.assertGreater(sparse["no_decision"], 0)
        for row in rows:
            self.assertLessEqual(row["rejections"] + row["no_decision"], 12)
            self.assertEqual(row["rejection_rate"], row["rejections"] / 12)
            low, high = row["mc_interval_95"]
            self.assertLessEqual(low, row["rejection_rate"])
            self.assertGreaterEqual(high, row["rejection_rate"])
            self.assertTrue(0 <= low <= high <= 1)

    def test_trial_bounds(self):
        for trials in (0, -1, 10001):
            with self.subTest(trials=trials), self.assertRaises(ValueError):
                simulate(trials, 0)
