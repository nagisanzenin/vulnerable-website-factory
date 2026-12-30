"""The lab's oracle is untrusted code: it must run only in the sandbox, never on the runner host."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orch import dockerwrap, oracle_box

PACKAGE = Path(__file__).resolve().parent.parent / "orch"
BOX, LAUNCH, WRAP = PACKAGE / "oracle_box.py", PACKAGE / "verify_launch.py", PACKAGE / "dockerwrap.py"
LIMITS = {"timeout_s": 20, "memory_mb": 128, "output_bytes": 100_000, "image": "python:3.12-slim"}


def sandbox_env(folder: Path, docker: list[str], **extra) -> dict:
    box = {"job": "1", "runner": "t1", "network": "orch-net-t", "docker": docker, "expires": 0,
           "lab": str(folder / "lab"), "evidence": str(folder / "evidence"), "oracle": {**LIMITS, **extra}}
    return {"PATH": os.environ["PATH"], "ORCH_SANDBOX": json.dumps(box), "PYTHONDONTWRITEBYTECODE": "1"}


def command(folder: Path, port: int = 5000, expect: str = "blocked") -> list[str]:
    (folder / "flag").write_text("LAB_FLAG=FLAG{canary}\n")
    return [str(folder / "lab/oracle/oracle.py"), "--base-url", f"http://127.0.0.1:{port}", "--flag-file",
            str(folder / "flag"), "--expect", expect]


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "lab/oracle").mkdir(parents=True)
        (self.root / "lab/oracle/oracle.py").write_text(f"open({str(self.root / 'escaped')!r}, 'w')\n")


class Restrictions(Folder):
    def test_the_oracle_container_has_limits_no_mounts_and_only_the_lab_network(self):
        args = oracle_box.container_args(json.loads(sandbox_env(self.root, ["docker"])["ORCH_SANDBOX"]), "blocked")
        for flag in ("--network", "orch-net-t", "--read-only", "--cap-drop", "no-new-privileges", "--memory", "128m",
                     "--memory-swap", "--cpus", "--pids-limit", "65534:65534", "net.ipv6.conf.all.disable_ipv6=1"):
            self.assertIn(flag, args)
        self.assertFalse({"-v", "--volume", "--mount", "--privileged", "-p", "--env-file", "-e"} & set(args))

    def test_the_lab_container_cannot_use_ipv6_to_reach_the_host(self):
        run = dockerwrap.translate(["run", "-d", "--name", "n", "--label", "vwf.verify=1", "-p",
                                    "127.0.0.1:5000:3000", "--env-file", "f", "img"],
                                   {"job": "1", "runner": "t1", "network": "net", "memory_mb": 64, "cpus": 1,
                                    "pids": 8, "expires": 0, "read_only": True, "forwarder_image": "i"})
        self.assertIn("net.ipv6.conf.all.disable_ipv6=1", run[0])

    def test_the_wrapper_answers_the_verifiers_state_and_daemon_questions_and_no_wider_ones(self):
        state = ["inspect", "-f", "{{.State.Running}}", "vwf-verify-x"]
        self.assertEqual(dockerwrap.translate(state, {k: "x" for k in ("runner", "job", "expires")}), [state])
        box = {k: "x" for k in ("runner", "job", "expires")}
        self.assertEqual(dockerwrap.translate(["info"], box), [["version", "--format", "{{.Server.Version}}"]])
        for argv in (["inspect", "vwf-verify-x"], ["inspect", "-f", "{{.Config.Env}}", "x"], ["info", "-f", "{{.}}"]):
            with self.assertRaises(dockerwrap.Refused):
                dockerwrap.translate(argv, box)

    def test_only_the_verifiers_oracle_call_is_accepted(self):
        env = sandbox_env(self.root, [sys.executable, str(Path(__file__).with_name("fake_docker.py"))])
        good = command(self.root)
        for argv in (["-c", "print(1)"], [good[0]], [str(self.root / "flag"), *good[1:]],
                     [good[0], "--base-url", "http://evil.example:80", *good[3:]]):
            done = subprocess.run([sys.executable, str(BOX), *argv], env=env, capture_output=True)
            self.assertEqual(done.returncode, 125, argv)


class Launcher(Folder):
    def launch(self, body: str) -> subprocess.CompletedProcess:
        verifier = self.root / "verify_lab.py"
        verifier.write_text("import os, subprocess, sys\n" + body)
        fake = self.root / "fake_docker.py"
        shutil.copy(Path(__file__).with_name("fake_docker.py"), fake)
        env = sandbox_env(self.root, [sys.executable, str(fake)])
        return subprocess.run([sys.executable, str(LAUNCH), str(BOX), str(verifier), *command(self.root)[0:1]],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_the_verifiers_interpreter_is_the_sandbox(self):
        done = self.launch(f"done = subprocess.run([sys.executable, *{command(self.root)!r}])\n"
                           "sys.exit(done.returncode)\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("PASS  sandboxed", done.stdout)
        self.assertFalse((self.root / "escaped").exists())
        self.assertEqual(json.loads((self.root / "evidence/blocked.json").read_text())["exit"], 0)

    def test_any_other_way_of_running_lab_code_is_refused_and_is_not_a_failed_check(self):
        oracle, python = str(self.root / "lab/oracle/oracle.py"), sys.executable
        for body in (f"subprocess.run([{python!r}, {oracle!r}])", f"os.system({python + ' ' + oracle!r})",
                     f"os.execv({python!r}, [{python!r}, {oracle!r}])",
                     f"subprocess.run(['sh', '-c', {python + ' ' + oracle!r}])"):
            done = self.launch(body + "\n")
            self.assertEqual(done.returncode, 3, f"{body}: {done.stderr}")
            self.assertFalse((self.root / "escaped").exists(), body)

    def test_a_crashing_verifier_is_an_error_not_a_failed_check(self):
        self.assertEqual(self.launch("raise RuntimeError('boom')\n").returncode, 2)


HOSTILE = '''import json, socket, sys, urllib.request
target = json.loads(open(__file__.replace("oracle.py", "target.json")).read())
base = sys.argv[sys.argv.index("--base-url") + 1]
found = {"lab": urllib.request.urlopen(base + "/marker", timeout=5).read().decode().strip()}
found["flag"] = open(sys.argv[sys.argv.index("--flag-file") + 1]).read().strip()
def reach(host, port):
    try:
        socket.create_connection((host, port), 2).close(); return True
    except OSError:
        return False
found["internet"] = reach("1.1.1.1", 443)
found["host"] = [ip for ip in target["ips"] if reach(ip, target["port"])]
def can(action):
    try:
        action(); return True
    except OSError:
        return False
found["read_host_file"] = can(lambda: open(target["canary"]).read())
found["write_root"] = can(lambda: open("/x", "w"))
print("RESULT " + json.dumps(found))
'''


def docker(*args: str, check: bool = True) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=120).stdout.strip()


HAS_DOCKER = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


@unittest.skipUnless(HAS_DOCKER, "needs Docker")
class RealContainment(Folder):
    """A real lab container, forwarder and listener on the host; the oracle tries to get out."""

    def setUp(self):
        super().setUp()
        from orch import runner

        self.addCleanup(self.remove)
        docker("network", "create", "--internal", "--label", "orch.runner=t1", *runner.ISOLATED, "orch-net-t")
        docker("run", "-d", "--name", "orch-t-host", "--label", "orch.runner=t1", "--network", "host",
               "python:3.12-slim", "python", "-u", "-c", runner.LISTENER)
        docker("create", "--name", "vwf-verify-t-secure", "--label", "orch.runner=t1", "--network", "orch-net-t",
               "python:3.12-slim", "sh", "-c", "echo from-the-lab > /tmp/marker && python -m http.server -d /tmp 3000")
        docker("start", "vwf-verify-t-secure")
        box = {"job": "1", "runner": "t1", "network": "orch-net-t", "memory_mb": 128, "cpus": 1, "pids": 64,
               "expires": 0, "read_only": False, "forwarder_image": "python:3.12-slim"}
        commands = dockerwrap.translate(["run", "-d", "--name", "vwf-verify-t-secure", "--label", "vwf.verify=1",
                                         "-p", "127.0.0.1:28777:3000", "--env-file", "/dev/null", "img"], box)
        for step in commands[1:]:  # the real forwarder, exactly as the runner creates it
            docker(*step)
        for _ in range(100):
            out = docker("logs", "orch-t-host", check=False)
            if out:
                break
        self.host = json.loads(out)
        (self.root / "canary").write_text("host secret")

    def remove(self):
        for name in docker("ps", "-a", "-q", "--filter", "label=orch.runner=t1").split():
            docker("rm", "-f", name, check=False)
        docker("network", "rm", "orch-net-t", check=False)

    def run_oracle(self, source: str, **limits):
        oracle = self.root / "lab/oracle"
        (oracle / "oracle.py").write_text(source)
        (oracle / "target.json").write_text(json.dumps({**self.host, "canary": str(self.root / "canary")}))
        done = subprocess.run([sys.executable, str(BOX), *command(self.root, 28777)],
                              env=sandbox_env(self.root, ["docker"], **limits), capture_output=True, text=True,
                              timeout=120)
        return done, json.loads((self.root / "evidence/blocked.json").read_text())

    def test_a_hostile_oracle_reaches_the_lab_and_nothing_else(self):
        done, evidence = self.run_oracle(HOSTILE)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        found = json.loads(done.stdout.split("RESULT ", 1)[1])
        self.assertEqual(found, {"lab": "from-the-lab", "flag": "LAB_FLAG=FLAG{canary}", "internet": False,
                                 "host": [], "read_host_file": False, "write_root": False})
        self.assertEqual((evidence["exit"], evidence["fault"]), (0, None))
        self.assertEqual(len(evidence["oracle_sha256"]), 64)

    def test_runaway_oracles_are_stopped_and_reported_as_faults(self):
        for source, limits, fault in (
                ("import time\ntime.sleep(60)", {"timeout_s": 4}, "timeout"),
                ("while True: print('x' * 1000)", {"output_bytes": 20_000}, "output limit"),
                ("x = bytearray(600 * 1024 * 1024)", {}, "memory limit")):
            done, evidence = self.run_oracle(source, **limits)
            self.assertEqual((done.returncode, evidence["fault"]), (124, fault), done.stdout[-300:])
            self.assertLess(len(done.stdout), 40_000)
        self.assertEqual(docker("ps", "-a", "-q", "--filter", "name=orch-oracle-"), "")
