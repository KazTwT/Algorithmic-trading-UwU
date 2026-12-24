"""Offline guards for tools/loop/result_io.py. Run as a script."""

import json
import os
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

import result_io as R


@contextmanager
def _chdir(path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True)


def _repo(tmp):
    """A throwaway repo with one committed result file."""
    root = Path(tmp)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "results").mkdir()
    (root / "results" / "lab.json").write_text(
        json.dumps({"generated_utc": "2026-01-01T00:00:00Z", "cagr": 0.21}, indent=2),
        encoding="utf-8",
    )
    (root / "results" / "leaderboard.csv").write_text(
        "generated_utc,mechanism,cagr\n2026-01-01T00:00:00Z,MOM12,0.7\n", encoding="utf-8"
    )
    _git(root, "add", "results")
    _git(root, "commit", "-q", "-m", "seed")
    return root


class AppendLeaderboard(unittest.TestCase):
    def test_first_write_creates_the_file_with_a_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            frame = pd.DataFrame(
                [{"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7}]
            )
            self.assertEqual(R.append_leaderboard(path, frame), 1)
            self.assertEqual(len(pd.read_csv(path)), 1)

    def test_repeat_run_with_a_new_timestamp_adds_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            first = pd.DataFrame([{"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7}])
            R.append_leaderboard(path, first)
            again = pd.DataFrame([{"generated_utc": "t2", "mechanism": "MOM12", "cagr": 0.7}])
            self.assertEqual(R.append_leaderboard(path, again), 0)
            self.assertEqual(len(pd.read_csv(path)), 1)

    def test_a_changed_number_is_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            R.append_leaderboard(
                path, pd.DataFrame([{"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7}])
            )
            moved = pd.DataFrame([{"generated_utc": "t2", "mechanism": "MOM12", "cagr": 0.71}])
            self.assertEqual(R.append_leaderboard(path, moved), 1)
            self.assertEqual(len(pd.read_csv(path)), 2)

    def test_only_the_new_rows_of_a_mixed_frame_are_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            R.append_leaderboard(
                path, pd.DataFrame([{"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7}])
            )
            mixed = pd.DataFrame(
                [
                    {"generated_utc": "t2", "mechanism": "MOM12", "cagr": 0.7},
                    {"generated_utc": "t2", "mechanism": "QUALITY", "cagr": 0.3},
                ]
            )
            self.assertEqual(R.append_leaderboard(path, mixed), 1)
            self.assertEqual(list(pd.read_csv(path)["mechanism"]), ["MOM12", "QUALITY"])

    def test_a_schema_change_rewrites_instead_of_appending_mismatched_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            R.append_leaderboard(
                path, pd.DataFrame([{"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7}])
            )
            wider = pd.DataFrame(
                [{"generated_utc": "t2", "mechanism": "MOM12", "cagr": 0.7, "sharpe": 1.2}]
            )
            self.assertEqual(R.append_leaderboard(path, wider), 1)
            out = pd.read_csv(path)
            self.assertEqual(list(out.columns), ["generated_utc", "mechanism", "cagr", "sharpe"])
            self.assertEqual(len(out), 1)


class DedupeLeaderboard(unittest.TestCase):
    def test_repeated_payloads_collapse_to_the_first_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            pd.DataFrame(
                [
                    {"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7},
                    {"generated_utc": "t2", "mechanism": "MOM12", "cagr": 0.7},
                    {"generated_utc": "t3", "mechanism": "QUALITY", "cagr": 0.3},
                ]
            ).to_csv(path, index=False)
            self.assertEqual(R.dedupe_leaderboard(path), 1)
            out = pd.read_csv(path)
            self.assertEqual(list(out["generated_utc"]), ["t1", "t3"])

    def test_a_clean_leaderboard_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leaderboard.csv"
            pd.DataFrame([{"generated_utc": "t1", "mechanism": "MOM12", "cagr": 0.7}]).to_csv(
                path, index=False
            )
            self.assertEqual(R.dedupe_leaderboard(path), 0)


class DropTimestampOnly(unittest.TestCase):
    def test_a_timestamp_only_json_change_is_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo(tmp)
            path = root / "results" / "lab.json"
            path.write_text(
                json.dumps({"generated_utc": "2026-02-02T00:00:00Z", "cagr": 0.21}, indent=2),
                encoding="utf-8",
            )
            _git(root, "add", "results")
            with _chdir(root):
                self.assertEqual(R.drop_timestamp_only(["results"]), ["results/lab.json"])
            self.assertIn("2026-01-01T00:00:00Z", path.read_text(encoding="utf-8"))
            self.assertEqual(
                subprocess.run(
                    ["git", "diff", "--cached", "--quiet"], cwd=root, check=False
                ).returncode,
                0,
            )

    def test_a_real_change_is_left_staged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo(tmp)
            path = root / "results" / "lab.json"
            path.write_text(
                json.dumps({"generated_utc": "2026-02-02T00:00:00Z", "cagr": 0.22}, indent=2),
                encoding="utf-8",
            )
            _git(root, "add", "results")
            with _chdir(root):
                self.assertEqual(R.drop_timestamp_only(["results"]), [])
            self.assertIn("0.22", path.read_text(encoding="utf-8"))

    def test_appended_leaderboard_rows_are_left_staged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo(tmp)
            path = root / "results" / "leaderboard.csv"
            path.write_text(
                path.read_text(encoding="utf-8") + "2026-02-02T00:00:00Z,QUALITY,0.3\n",
                encoding="utf-8",
            )
            _git(root, "add", "results")
            with _chdir(root):
                self.assertEqual(R.drop_timestamp_only(["results"]), [])
            self.assertIn("QUALITY", path.read_text(encoding="utf-8"))

    def test_an_untracked_file_is_never_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo(tmp)
            (root / "results" / "new.json").write_text(
                json.dumps({"generated_utc": "2026-02-02T00:00:00Z"}, indent=2), encoding="utf-8"
            )
            _git(root, "add", "results")
            with _chdir(root):
                self.assertEqual(R.drop_timestamp_only(["results"]), [])
            self.assertTrue((root / "results" / "new.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
