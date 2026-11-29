"""End-to-end tests: use the public module CLI, never matching internals."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def cli(*args):
    return subprocess.run([sys.executable, "-m", "ledgermatch", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True, check=False,
                          env={**os.environ, "PYTHONHASHSEED": "random"})


class CliTest(unittest.TestCase):
    def run_csv(self, left, right, *extra, ids=True):
        with tempfile.TemporaryDirectory() as temp:
            paths = [Path(temp) / f"{side}.csv" for side in ("left", "right")]
            paths[0].write_text(left, encoding="utf-8")
            paths[1].write_text(right, encoding="utf-8")
            args = ["run", *paths, "--left-amount", "a", "--right-amount", "a",
                    "--left-date", "d", "--right-date", "d"]
            if ids:
                args += ["--left-id", "i", "--right-id", "i"]
            return cli(*args, *extra)

    def test_demo(self):
        p = cli("demo")
        self.assertEqual(p.returncode, 1, p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual(r["summary"], {"left_rows": 9, "right_rows": 7, "pairs": 4,
                         "pairs_with_issues": 1, "ambiguous_left": 4, "ambiguous_right": 2,
                         "unmatched_left": 1, "unmatched_right": 1,
                         "duplicate_groups_left": 1, "duplicate_groups_right": 0})
        self.assertEqual(r["pairs"][1]["left"]["amount_minor"], -500)
        self.assertEqual(r["pairs"][2]["amount_delta_minor"], -50)
        self.assertEqual(r["pairs"][3]["method"], "amount_date")
        self.assertEqual(p.stdout, cli("demo").stdout)

    def test_exact_integer_money_and_id_discrepancy(self):
        p = self.run_csv("i,a,d\nx,9007199254740993.01,2026-01-01\n",
                         "i,a,d\nx,9007199254740993.02,2026-01-03\n", "--window-days", "1")
        self.assertEqual(p.returncode, 1, p.stderr)
        pair = json.loads(p.stdout)["pairs"][0]
        self.assertEqual(pair["amount_delta_minor"], 1)
        self.assertEqual(pair["issues"], ["amount_mismatch", "date_outside_window"])

    def test_scale_and_window_boundary(self):
        p = self.run_csv("i,a,d\n,-0.123,2026-01-02\n", "i,a,d\n,-0.123,2026-01-01\n",
                         "--scale", "3", "--window-days", "1")
        self.assertEqual(p.returncode, 0, p.stderr)
        pair = json.loads(p.stdout)["pairs"][0]
        self.assertEqual(pair["left"]["amount_minor"], -123)
        self.assertEqual(pair["date_delta_days"], -1)
        self.assertEqual(pair["method"], "amount_date")

    def test_not_mutual_no_greedy_or_iterative_choice(self):
        p = self.run_csv("a,d\n5,2026-01-01\n5,2026-01-02\n",
                         "a,d\n5,2026-01-01\n5,2026-01-03\n", "--window-days", "1", ids=False)
        self.assertEqual(p.returncode, 1)
        r = json.loads(p.stdout)
        self.assertEqual(r["pairs"], [])
        self.assertEqual([a["candidate_rows"] for a in r["ambiguous"]["left"]], [[1], [1, 2]])

    def test_duplicate_same_id_and_exact_blank(self):
        p = self.run_csv("i,a,d\nx,5,2026-01-01\nx,6,2026-01-01\n,7,2026-01-01\n,7,2026-01-01\n",
                         "i,a,d\nx,5,2026-01-01\n,7,2026-01-01\n")
        r = json.loads(p.stdout)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(r["pairs"], [])
        self.assertEqual([d["basis"] for d in r["duplicates"]["left"]], ["id", "amount_date"])
        self.assertEqual(r["summary"]["ambiguous_left"], 4)

    def test_conflicting_nonempty_ids_not_matched(self):
        p = self.run_csv("i,a,d\nx,1,2026-01-01\n", "i,a,d\ny,1,2026-01-01\n")
        r = json.loads(p.stdout)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(r["pairs"], [])
        self.assertEqual(r["summary"]["unmatched_left"], 1)
        self.assertEqual(r["summary"]["unmatched_right"], 1)

    def test_id_priority_over_soft_candidate(self):
        p = self.run_csv("i,a,d\nx,10,2026-01-01\n,10,2026-01-01\n",
                         "i,a,d\nx,10,2026-01-01\n,10,2026-01-01\n")
        self.assertEqual(p.returncode, 0)
        self.assertEqual([a["method"] for a in json.loads(p.stdout)["pairs"]], ["id", "amount_date"])

    def test_invalid_data_exits_two_without_partial_report(self):
        for value in ("1.001", "NaN", "1e2", "", "1,000", "1.0.0"):
            with self.subTest(value=value):
                p = self.run_csv(f'i,a,d\nx,"{value}",2026-01-01\n', "i,a,d\n")
                self.assertEqual(p.returncode, 2)
                self.assertEqual(p.stdout, "")
                self.assertIn("data row 1", p.stderr)
        for left in ("i,a,d\nx,1,2026-02-30\n", "i,a,d\nx,1,20260101\n",
                     "i,a,d\nx,1\n", "i,a,a,d\n", "i,a,b\n"):
            with self.subTest(left=left):
                p = self.run_csv(left, "i,a,d\n")
                self.assertEqual(p.returncode, 2)
                self.assertEqual(p.stdout, "")

    def test_empty_header_only_and_version(self):
        p = self.run_csv("i,a,d\n", "i,a,d\n")
        self.assertEqual(p.returncode, 0)
        self.assertTrue(json.loads(p.stdout)["clean"])
        self.assertEqual(cli("--version").stdout.strip(), "0.1.0")

    def test_missing_input_and_invalid_options(self):
        p = cli("run", "no-such-file.csv", "no-such-file.csv", "--left-amount", "a",
                "--right-amount", "a", "--left-date", "d", "--right-date", "d")
        self.assertEqual(p.returncode, 2)
        for flag, value in (("--scale", "-1"), ("--scale", "10"), ("--window-days", "-1")):
            p = self.run_csv("i,a,d\n", "i,a,d\n", flag, value)
            self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
