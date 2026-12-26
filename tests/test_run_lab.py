"""Tests for scripts/run-lab.sh (validation, portable hashing, sanitization, cleanup)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "run-lab.sh"


def _make_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(stat.S_IRWXU)


class RunLabTest(unittest.TestCase):
    def setUp(self) -> None:
        self._state_tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._state_tmp.name) / "labs"

    def tearDown(self) -> None:
        self._state_tmp.cleanup()

    def _setup_mock_bin(
        self,
        tmp: Path,
        *,
        include_sha256sum: bool = True,
        include_shasum: bool = True,
        curl_ok: bool = True,
    ) -> tuple[Path, Path]:
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        docker_log = tmp / "docker.log"

        # Symlink essential POSIX tools except sha256sum/shasum (controlled explicitly for portability tests)
        tools = ["bash", "basename", "cat", "cut", "dirname", "grep", "head", "mktemp",
                 "python3", "rm", "sed", "seq", "sleep", "touch", "tr"]
        if include_sha256sum:
            tools.append("sha256sum")
        for tool in tools:
            found = shutil.which(tool)
            if found:
                (bin_dir / tool).symlink_to(found)
        if include_shasum:
            shasum_bin = shutil.which("shasum")
            if shasum_bin:
                # Wrap rather than symlink: macOS /usr/bin/shasum inspects argv[0] for shasum5.xx siblings.
                _make_exec(bin_dir / "shasum", f'#!/usr/bin/env bash\nexec "{shasum_bin}" "$@"\n')

        # Mock docker: logs argv and whether LAB_FLAG was set via env (without printing secret value)
        _make_exec(
            bin_dir / "docker",
            f"#!/usr/bin/env bash\n"
            f'printf "ARGS:%s | ENV_FLAG_SET:%s\\n" "$*" "${{LAB_FLAG:+yes}}" >> "{docker_log}"\n'
            f"exit 0\n",
        )
        # Mock curl
        _make_exec(
            bin_dir / "curl",
            f"#!/usr/bin/env bash\nexit {0 if curl_ok else 1}\n",
        )
        return bin_dir, docker_log

    def _run(self, args: list[str], *, path_override: str | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["FACTORY_STATE_DIR"] = str(self.state_dir)
        if path_override is not None:
            env["PATH"] = path_override
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env)

    def test_flag_validation_rejects_empty_and_short(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            lab = Path(d) / "lab"
            lab.mkdir()
            for bad in ("FLAG{}", "FLAG{short}", "NOTFLAG{123456789012345678901234}", "FLAG{bad!chars_123456789012345678}"):
                res = self._run([str(lab), "--flag", bad])
                self.assertNotEqual(res.returncode, 0, f"should reject {bad}")
                self.assertIn("flag must match", res.stderr)

    def test_protocol_validation(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            lab = Path(d) / "lab"
            lab.mkdir()
            res = self._run([str(lab), "--protocol", "udp"])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("invalid --protocol", res.stderr)

    def test_missing_option_value_errors(self) -> None:
        for flag in ("--port", "--protocol", "--slots", "--flag", "--name", "--container-port"):
            res = self._run([flag])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("requires a value", res.stderr)

    def test_uppercase_name_sanitized_env_flag_and_portable_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            lab = tmp / "My Lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

            flag = "FLAG{abcdefghijklmnopqrstuvwxyz123456}"
            expected_sha = hashlib.sha256(flag.encode()).hexdigest()[:12]

            res = self._run(
                [str(lab), "--name", "My_Upper!Lab", "--flag", flag, "--port", "45123"],
                path_override=str(bin_dir),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("name      : my_upper-lab", res.stdout)
            self.assertIn(f"sha256 {expected_sha}...", res.stdout)
            self.assertIn("http://127.0.0.1:45123", res.stdout)

            log = docker_log.read_text(encoding="utf-8")
            # LAB_FLAG passed via environment, NEVER as -e LAB_FLAG=FLAG{...} in argv
            self.assertNotIn(flag, log)
            self.assertIn("-e LAB_FLAG my_upper-lab", log)
            self.assertIn("--label vwf.lab=my_upper-lab", log)
            self.assertIn("ENV_FLAG_SET:yes", log)

            state = json.loads((self.state_dir / "my_upper-lab.json").read_text(encoding="utf-8"))
            self.assertEqual(state["name"], "my_upper-lab")
            self.assertEqual(state["mode"], "single")
            self.assertEqual(state["lab_dir"], str(lab.resolve()))
            self.assertEqual(state["local_url"], "http://127.0.0.1:45123")
            self.assertIsNone(state["public_url"])
            self.assertIsNone(state["tunnel_pid"])
            self.assertNotIn(flag, json.dumps(state))

    def test_portable_sha256_python_fallback_without_sha256sum_or_shasum(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, _ = self._setup_mock_bin(
                tmp, include_sha256sum=False, include_shasum=False, curl_ok=True
            )
            lab = tmp / "lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

            flag = "FLAG{zyxwvutsrqponmlkjihgfedcba987654}"
            expected_sha = hashlib.sha256(flag.encode()).hexdigest()[:12]
            res = self._run(
                [str(lab), "--name", "pyhash-lab", "--flag", flag, "--port", "45126"],
                path_override=str(bin_dir),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn(f"sha256 {expected_sha}...", res.stdout)

    def test_compose_uses_project_name_and_quotes_lab_dir(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            lab = tmp / "Enterprise Lab"
            lab.mkdir()
            (lab / "compose.yaml").write_text("services:\n  app:\n    image: alpine\n", encoding="utf-8")

            res = self._run(
                [str(lab), "--name", "StackOne", "--port", "45124"],
                path_override=str(bin_dir),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            log = docker_log.read_text(encoding="utf-8")
            self.assertIn("compose -p stackone up --build -d", log)
            self.assertIn(f'(cd "{lab}" && docker compose -p "stackone" down -v)', res.stdout)
            state = json.loads((self.state_dir / "stackone.json").read_text(encoding="utf-8"))
            self.assertEqual(state["mode"], "compose")

    def test_retries_when_docker_cannot_publish_the_port(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            marker = tmp / "failed-once"
            _make_exec(
                bin_dir / "docker",
                "#!/usr/bin/env bash\n"
                f'printf "ARGS:%s | ENV_FLAG_SET:%s\\n" "$*" "${{LAB_FLAG:+yes}}" >> "{docker_log}"\n'
                'if [ "$1" = run ] && [ ! -f "' + str(marker) + '" ]; then\n'
                f'  touch "{marker}"\n'
                '  echo "docker: Error response from daemon: ports are not available: exposing port TCP 127.0.0.1:53683 -> 127.0.0.1:0: /forwards/expose returned unexpected status: 500" >&2\n'
                "  exit 1\n"
                "fi\n"
                "exit 0\n",
            )
            lab = tmp / "lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            res = self._run(
                [str(lab), "--name", "retry-lab", "--flag", "FLAG{abcdefghijklmnopqrstuvwxyz123456}"],
                path_override=str(bin_dir),
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("retrying on", res.stdout)
            runs = [ln for ln in docker_log.read_text(encoding="utf-8").splitlines() if "ARGS:run " in ln]
            self.assertEqual(len(runs), 2)
            state = json.loads((self.state_dir / "retry-lab.json").read_text(encoding="utf-8"))
            self.assertTrue(state["local_url"].startswith("http://127.0.0.1:"))
            self.assertIn(state["local_url"], res.stdout)

    def test_pinned_port_is_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            _make_exec(
                bin_dir / "docker",
                "#!/usr/bin/env bash\n"
                f'printf "ARGS:%s | ENV_FLAG_SET:%s\\n" "$*" "${{LAB_FLAG:+yes}}" >> "{docker_log}"\n'
                'if [ "$1" = run ]; then\n'
                '  echo "docker: Error response from daemon: ports are not available" >&2\n'
                "  exit 1\n"
                "fi\n"
                "exit 0\n",
            )
            lab = tmp / "lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            res = self._run(
                [str(lab), "--name", "pinned-lab", "--port", "45127",
                 "--flag", "FLAG{abcdefghijklmnopqrstuvwxyz123456}"],
                path_override=str(bin_dir),
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("docker run failed", res.stderr)
            runs = [ln for ln in docker_log.read_text(encoding="utf-8").splitlines() if "ARGS:run " in ln]
            self.assertEqual(len(runs), 1)

    def test_missing_cloudflared_cleans_up_container(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            lab = tmp / "lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

            res = self._run(
                [str(lab), "--name", "cleanup-test", "--port", "45125", "--tunnel"],
                path_override=str(bin_dir),
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("cloudflared is not on PATH", res.stderr)
            log_lines = docker_log.read_text(encoding="utf-8").splitlines()
            self.assertTrue(
                any("rm -f -- cleanup-test" in line for line in log_lines[-2:]),
                f"expected cleanup rm -f in {log_lines}",
            )
            self.assertFalse((self.state_dir / "cleanup-test.json").exists())

    def test_failed_final_retry_cleans_up_container(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            _make_exec(
                bin_dir / "docker",
                "#!/usr/bin/env bash\n"
                f'printf "ARGS:%s | ENV_FLAG_SET:%s\\n" "$*" "${{LAB_FLAG:+yes}}" >> "{docker_log}"\n'
                'if [ "$1" = run ]; then\n'
                '  echo "docker: Error response from daemon: ports are not available" >&2\n'
                "  exit 1\n"
                "fi\n"
                "exit 0\n",
            )
            lab = tmp / "lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            res = self._run(
                [str(lab), "--name", "retry-fail", "--flag", "FLAG{abcdefghijklmnopqrstuvwxyz123456}"],
                path_override=str(bin_dir),
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("docker run failed", res.stderr)
            lines = docker_log.read_text(encoding="utf-8").splitlines()
            runs = [ln for ln in lines if "ARGS:run " in ln]
            self.assertEqual(len(runs), 5)
            self.assertIn("rm -f -- retry-fail", lines[-1])
            self.assertFalse((self.state_dir / "retry-fail.json").exists())

    def test_tunnel_passes_proxy_env_and_update_only_prevents_resurrection(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            _make_exec(
                bin_dir / "cloudflared",
                "#!/usr/bin/env bash\n"
                'echo "https://demo-tunnel.trycloudflare.com"\n'
                'trap "kill \\$! 2>/dev/null; exit 0" TERM INT\n'
                "sleep 30 & wait\n",
            )
            lab = tmp / "lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

            env = dict(os.environ)
            env["FACTORY_STATE_DIR"] = str(self.state_dir)
            env["PATH"] = str(bin_dir)
            proc = subprocess.Popen(
                ["bash", str(SCRIPT), str(lab), "--name", "tun-lab", "--port", "45128",
                 "--flag", "FLAG{abcdefghijklmnopqrstuvwxyz123456}", "--tunnel"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            state_path = self.state_dir / "tun-lab.json"
            try:
                deadline = time.time() + 15
                state = None
                while time.time() < deadline:
                    if state_path.exists():
                        try:
                            cur = json.loads(state_path.read_text(encoding="utf-8"))
                            if cur.get("public_url") == "https://demo-tunnel.trycloudflare.com":
                                state = cur
                                break
                        except ValueError:
                            pass
                    if proc.poll() is not None:
                        break
                    time.sleep(0.1)
                self.assertIsNotNone(state, f"tunnel state never populated; rc={proc.poll()}")
                log = docker_log.read_text(encoding="utf-8")
                self.assertIn("-e TRUST_PROXY=1 -e COOKIE_SECURE=1", log)

                # Simulate delete_lab() unlinking the state file before cloudflared/run-lab exits.
                state_path.unlink()
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=10)
                self.assertFalse(state_path.exists(), "cleanup_tunnel resurrected deleted state file")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_compose_sanitizes_dots_in_project_name(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bin_dir, docker_log = self._setup_mock_bin(tmp, include_sha256sum=False, curl_ok=True)
            lab = tmp / "dot-lab"
            lab.mkdir()
            (lab / "compose.yaml").write_text("services:\n  app:\n    image: alpine\n", encoding="utf-8")

            res = self._run(
                [str(lab), "--name", "My.Dot.Lab", "--port", "45129"],
                path_override=str(bin_dir),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            log = docker_log.read_text(encoding="utf-8")
            self.assertIn("compose -p my-dot-lab up --build -d", log)
            self.assertTrue((self.state_dir / "my-dot-lab.json").exists())


if __name__ == "__main__":
    unittest.main()
