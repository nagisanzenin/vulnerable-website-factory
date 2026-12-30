"""What an experiment makes readable: the range tools' own source, yes; the flag, never."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orch import experiment, registry


class Stop(Exception):
    pass


class Agent:
    name = "r1"

    def __init__(self, work):
        self.work, self.config = work, {"evaluation": {}}
        self.calls, self.env_files, self.modes = [], [], []

    def network(self, name):
        pass

    def run(self, *args, **kwargs):
        self.calls.append(args)
        if "--env-file" in args:
            path = Path(args[args.index("--env-file") + 1])
            self.env_files.append((path, path.read_text(encoding="utf-8")))
            self.modes.append(path.stat().st_mode & 0o777)
        if args[0] == "create":
            raise Stop()
        return mock.Mock(returncode=0, stdout="", stderr="")


def private_umask(case):
    """The umask a hardened service may hand the runner."""
    case.addCleanup(os.umask, os.umask(0o077))


@unittest.skipUnless(os.name == "posix", "POSIX permissions")
class RangeContext(unittest.TestCase):
    def test_the_range_tools_can_read_their_source_under_a_private_umask(self):
        private_umask(self)
        with tempfile.TemporaryDirectory() as tmp:
            tree, checkout = Path(tmp) / "range", Path(tmp) / "evaluation"
            for path in [tree / "profiles" / "observe.json", tree / "bank_sensor.py", checkout / "defense" / "m2" / "a.py",
                         *[checkout / name for name in experiment.FROM_EVALUATION]]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x\n", encoding="utf-8")
            seen = {}

            def run(*args, **kwargs):  # the context only exists while the image is being built
                context = Path(args[-1])
                for path in (context, *context.rglob("*")):
                    seen[path.relative_to(context).as_posix()] = (path.is_dir(), path.stat().st_mode & 0o777)

            agent = mock.Mock(config={"evaluation": {}}, oracle={"image": "tools"}, run=run)
            with mock.patch.object(experiment, "RANGE", tree), \
                    mock.patch.object(experiment.build, "pinned", lambda spec: checkout):
                experiment.range_image(agent)
            self.assertIn("Dockerfile", seen)
            self.assertIn("m2/a.py", seen)
            self.assertEqual({name: oct(mode) for name, (folder, mode) in seen.items()
                              if mode != (0o755 if folder else 0o644)}, {})


class ExperimentFlag(unittest.TestCase):
    def test_the_flag_is_given_in_a_private_file_that_is_removed(self):
        private_umask(self)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.mkdir()
            (source / "Dockerfile").write_text("FROM scratch\n")
            agent = Agent(Path(tmp) / "work")
            job = {"id": 1, "payload": {"sha256": registry.tree_hash(source), "app_id": "a",
                                        "experiment": {"id": "e", "spec": {}}}}
            with mock.patch.object(experiment, "validate", lambda spec: {"profile": experiment.PROFILES[0], "seed": 0}), \
                    mock.patch.object(experiment, "_chain_check"), mock.patch.object(experiment.build, "pinned"), \
                    mock.patch.object(experiment, "range_image", lambda a: ("tools", "sha")), self.assertRaises(Stop):
                experiment.run(agent, job, source)
            self.assertNotIn("FLAG{", " ".join(str(a) for call in agent.calls for a in call))
            (path, text), = agent.env_files
            self.assertRegex(text, r"^LAB_FLAG=FLAG\{[A-Za-z0-9_-]{24,}\}\n$")
            self.assertFalse(path.exists())
            if Path("/proc").is_dir() and not str(path).startswith("/mnt/"):
                self.assertEqual(agent.modes, [0o600])
