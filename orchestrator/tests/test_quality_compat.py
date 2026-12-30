"""Old and new runners against the old (deployed) and new control plane, each side in its own process with its
own code. Docker is a stub and the verifier a stand-in: nothing is built or run."""
import json
import socket
import subprocess
import sys
import time
import unittest

from orch import registry
from tests import releases
from tests.test_orch import Base
from tests.test_quality_gate import STUB, TESTER, portal
from tests.test_runner import FAKE_DOCKER, VERIFIER


class Compatibility(Base):
    def control_plane(self, ref):
        ref = releases.CONTROL_PLANE_RELEASE if ref == "new" else ref
        self.cp = releases.checkout(ref, self.root)
        self.data = self.root / f"data-{ref}"
        token = self.root / "token"
        token.write_text(self.orch("runner", "add", "r1").strip())
        token.chmod(0o600)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = subprocess.Popen([sys.executable, "-m", "orch", "--data", str(self.data), "console", "--port",
                                   str(port)], cwd=self.cp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.terminate)
        for _ in range(100):
            with socket.socket() as s:
                if not s.connect_ex(("127.0.0.1", port)):
                    break
            time.sleep(0.1)
        return port

    def orch(self, *args):
        done = releases.python(self.cp, "-m", "orch", "--data", str(self.data), *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def reconcile(self):
        done = releases.python(self.cp, "-c", "import sys; from orch import db, workflow; "
                               "workflow.reconcile(db.Store(sys.argv[1]))", str(self.data))
        self.assertEqual(done.returncode, 0, done.stderr)

    def runner(self, ref, port):
        """A runner holding a lab to verify and a composed artifact marked for the quality gate."""
        tree = releases.ROOT if ref == "new" else releases.checkout(ref, self.root)
        verifier = self.root / "verifier"
        axe = verifier / "tests/ui/node_modules/axe-core/axe.min.js"
        axe.parent.mkdir(parents=True)
        axe.write_text("//")
        (verifier / "scripts").mkdir()
        (verifier / "scripts/verify_lab.py").write_text(VERIFIER)
        (verifier / ".gitignore").write_text("tests/ui/node_modules/\n")
        git = lambda *a: subprocess.run(["git", "-C", str(verifier), "-c", "user.email=t@example.test", "-c",
                                         "user.name=t", *a], check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "v")
        artifacts = {}
        for name in ("lab", "composed"):
            folder = self.root / name
            (folder / "oracle").mkdir(parents=True)
            (folder / "mode").write_text("pass")
            (folder / "oracle/oracle.py").write_text("raise SystemExit('never on the host')\n")
            (folder / "Dockerfile").write_text(f"# {name}\nARG CHASSIS_IMAGE=vwf-chassis:2\n")
            artifacts[name] = {"path": str(folder), "sha256": registry.tree_hash(folder)}
        artifacts["composed"]["gate"] = "quality"
        (self.root / "lab-docker.py").write_text(FAKE_DOCKER)
        (self.root / "gate-docker.py").write_text(STUB)
        (self.root / "gate-docker.mode").write_text(json.dumps({"tester": TESTER, "portal": portal()}))
        config = {"name": "r1", "lab_execution": True, "server": f"http://127.0.0.1:{port}", "token_file": str(self.root / "token"),
                  "workdir": str(self.root / "work"), "tester_image": TESTER,
                  "verifier": {"path": str(verifier), "commit": git("rev-parse", "HEAD")}, "artifacts": artifacts}

        def once(docker):
            path = self.root / "runner.json"
            path.write_text(json.dumps({**config, "docker": [sys.executable, str(self.root / docker)]}))
            done = releases.python(tree, "-m", "orch", "runner-agent", str(path), "--once")
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout.splitlines()[-1])["ran"]

        once("lab-docker.py")  # nothing queued yet: this reports the artifacts
        for name in ("lab", "composed"):
            self.orch("register-remote", name)
            self.orch("app", "locate", name, "r1", name)
        return once

    def rows(self, sql):
        import sqlite3
        db = sqlite3.connect(self.data / "state.db")
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def state(self, app_id):
        return self.rows(f"SELECT state FROM apps WHERE app_id='{app_id}'")[0][0]

    def work(self, once, docker, app_id, kind):
        """Start a workflow and let the runner take every attempt."""
        self.orch("start", app_id, "--kind", kind)
        for _ in range(3):
            if not once(docker):
                break
        self.reconcile()
        return self.rows("SELECT state, error FROM jobs ORDER BY id DESC LIMIT 1")[0]

    def old_runner_on_new_control_plane(self, ref):
        once = self.runner(ref, self.control_plane("new"))
        self.assertEqual(self.work(once, "lab-docker.py", "lab", "existing")[0], "succeeded")
        self.assertEqual(self.state("lab"), "verified")
        state, error = self.work(once, "lab-docker.py", "composed", "quality")
        self.assertEqual((state, error), ("failed", "unknown job kind"))
        self.assertEqual(self.state("composed"), "candidate")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM quality_checks"), [(0,)])

    def test_the_deployed_runner_on_the_new_control_plane(self):
        self.old_runner_on_new_control_plane(releases.DEPLOYED_RUNNER)

    def test_the_first_runner_release_on_the_new_control_plane(self):
        self.old_runner_on_new_control_plane(releases.DEPLOYED_CONTROL_PLANE)

    def test_the_new_runner_on_the_new_control_plane(self):
        once = self.runner("new", self.control_plane("new"))
        self.assertEqual(self.work(once, "lab-docker.py", "lab", "existing")[0], "succeeded")
        self.assertEqual(self.state("lab"), "verified")
        self.assertEqual(self.work(once, "gate-docker.py", "composed", "quality")[0], "succeeded")
        self.assertEqual(self.state("composed"), "candidate")
        self.assertEqual(self.rows("SELECT app_id, passed FROM quality_checks"), [("composed", 1)])

    def test_the_new_runner_on_the_deployed_control_plane(self):
        once = self.runner("new", self.control_plane(releases.DEPLOYED_CONTROL_PLANE))
        self.assertEqual(self.work(once, "lab-docker.py", "lab", "existing")[0], "succeeded")
        self.assertEqual(self.state("lab"), "verified")
        state, error = self.work(once, "lab-docker.py", "composed", "existing")
        self.assertEqual(state, "failed")
        self.assertIn("quality gate only", error)
        self.assertEqual(self.state("composed"), "candidate")


if __name__ == "__main__":
    unittest.main()
