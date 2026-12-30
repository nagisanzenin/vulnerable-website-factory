"""Restore replaces live data completely or not at all, and never stages in the small memory /tmp."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orch import backup

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


def tree(root: Path, text: str) -> None:
    (root / "artifacts").mkdir(parents=True)
    (root / "evidence").mkdir()
    (root / "state.db").write_text(f"{text} state")
    (root / "artifacts" / "a").write_text(f"{text} artifact")


def contents(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file()}


class Swap(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.live = Path(made.name) / "data"
        self.staged = self.live / "staging" / "out"
        tree(self.live, "old")
        tree(self.staged, "new")

    def test_the_staged_copy_replaces_live_data_and_the_old_data_is_kept(self):
        kept = backup.swap(self.staged, self.live)
        self.assertEqual((self.live / "state.db").read_text(), "new state")
        self.assertEqual((self.live / "artifacts" / "a").read_text(), "new artifact")
        self.assertEqual((kept / "state.db").read_text(), "old state")
        self.assertFalse((self.live / backup.MARKER).exists())

    def test_a_failure_part_way_leaves_live_data_as_it_was(self):
        before = contents(self.live)
        real = os.replace

        def fail_on_new_state(source, target):
            if Path(source) == self.staged / "state.db":
                raise OSError("no space left on device")
            real(source, target)

        with mock.patch("os.replace", fail_on_new_state), self.assertRaises(OSError):
            backup.swap(self.staged, self.live)
        self.assertEqual(contents(self.live), before)
        self.assertFalse((self.live / backup.MARKER).exists())

    def test_a_failed_roll_back_leaves_the_marker_that_keeps_services_stopped(self):
        def fail_from_the_second_move(source, target, seen=[], real=os.replace):
            seen.append(source)
            if len(seen) > 1:
                raise OSError("device gone")
            real(source, target)

        with mock.patch("os.replace", fail_from_the_second_move), self.assertRaises(OSError):
            backup.swap(self.staged, self.live)
        self.assertTrue((self.live / backup.MARKER).exists())

    def test_a_staged_folder_without_a_database_is_refused(self):
        (self.staged / "state.db").unlink()
        with self.assertRaises(ValueError):
            backup.swap(self.staged, self.live)
        self.assertEqual((self.live / "state.db").read_text(), "old state")

    def test_the_command_the_script_runs_does_the_same(self):
        done = subprocess.run([sys.executable, "-m", "orch", "--data", str(self.live), "swap", str(self.staged)],
                              cwd=DEPLOY.parent, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.live / "state.db").read_text(), "new state")


class Scripts(unittest.TestCase):
    """The deployment scripts against a stand-in docker that only records what it was asked."""

    def run_restore(self, *, marker: bool):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        root = Path(made.name)
        (root / "data").mkdir()
        if marker:
            (root / "data" / backup.MARKER).touch()
        stub = root / "bin" / "docker"
        stub.parent.mkdir()
        stub.write_text('#!/bin/sh\necho "$@" >> "$ORCH_HOME/calls"\ncase "$*" in *" run "*) exit 1;; esac\n')
        stub.chmod(0o755)
        release = root / "release"
        (release / "deploy").mkdir(parents=True)
        for name in ("restore.sh", "env.sh"):
            (release / "deploy" / name).write_bytes((DEPLOY / name).read_bytes())
        (release / "VERSION").write_text("test")
        env = {**os.environ, "ORCH_HOME": str(root), "PATH": f"{stub.parent}:{os.environ['PATH']}"}
        done = subprocess.run(["sh", str(release / "deploy" / "restore.sh"), "--apply"], input="", env=env,
                              capture_output=True, text=True)
        return done, (root / "calls").read_text()

    def test_a_failed_restore_that_left_live_data_whole_restarts_the_services(self):
        done, calls = self.run_restore(marker=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(" up -d", calls)

    def test_a_restore_that_left_live_data_partial_keeps_the_services_stopped(self):
        done, calls = self.run_restore(marker=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn(" up -d", calls)
        self.assertIn("left stopped", done.stderr)

    def test_no_backup_or_restore_stages_in_the_memory_tmp(self):
        for name in ("backup.sh", "restore.sh"):
            code = [l for l in (DEPLOY / name).read_text().splitlines() if not l.lstrip().startswith("#")]
            self.assertEqual([l for l in code if "/tmp/$" in l or "-C /tmp" in l or "/tmp/in" in l], [], name)


if __name__ == "__main__":
    unittest.main()
