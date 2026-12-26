"""Regression tests: the panel shows agent progress and survives a page reload."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import build_challenge as bc  # noqa: E402
import factory_setup as fs  # noqa: E402
import factory_web as fw  # noqa: E402


class AgentProgressTest(unittest.TestCase):
    def test_claude_template_streams(self) -> None:
        cmd = fs.PROVIDERS["claude"]["template"]
        self.assertIn("--output-format stream-json", cmd)
        self.assertIn("--verbose", cmd)

    def test_plain_output_passes_through(self) -> None:
        self.assertEqual(bc.format_agent_line("building..."), ["building..."])
        self.assertEqual(bc.format_agent_line('{"a": 1}'), ['{"a": 1}'])

    def test_stream_events_become_readable_lines(self) -> None:
        event = {"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "hmm"},
            {"type": "text", "text": "Writing the server."},
            {"type": "tool_use", "name": "Write", "input": {"file_path": "lab/src/server.js"}},
        ]}}
        self.assertEqual(bc.format_agent_line(json.dumps(event)),
                         ["Writing the server.", "> Write: lab/src/server.js"])

    def test_noise_events_are_dropped_and_errors_kept(self) -> None:
        for event in ({"type": "system"}, {"type": "user"}, {"type": "rate_limit_event"}):
            self.assertEqual(bc.format_agent_line(json.dumps(event)), [])
        failed = {"type": "result", "is_error": True, "result": "out of credits"}
        self.assertEqual(bc.format_agent_line(json.dumps(failed)), ["agent failed: out of credits"])


class PanelResumeTest(unittest.TestCase):
    def test_current_job_survives_a_page_reload(self) -> None:
        saved = dict(fw.JOBS)
        fw.JOBS.clear()
        try:
            self.assertEqual(fw.current_job_payload(), {"job_id": None})
            job = fw.Job(["true"])
            fw.JOBS[job.id] = job
            self.assertEqual(fw.current_job_payload(), {"job_id": job.id})
            for terminal in ("done", "error", "stopped"):
                with job._lock:
                    job.status = terminal
                self.assertEqual(fw.current_job_payload(), {"job_id": None}, terminal)
        finally:
            fw.JOBS.clear()
            fw.JOBS.update(saved)


class PanelScriptTest(unittest.TestCase):
    def test_no_string_literal_is_split_across_lines(self) -> None:
        # PAGE is a normal Python string, so a bare backslash-n becomes a real newline inside a
        # JavaScript string and the whole script fails to parse.
        script = fw.PAGE.split("<script>")[1].split("</script>")[0]
        for line in script.splitlines():
            bare = line.replace("\\'", "")
            if "`" not in bare:
                self.assertEqual(bare.count("'") % 2, 0, line[:120])

    def test_script_passes_node_syntax_check(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = fw.render_page().split("<script>")[1].split("</script>")[0]
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
            fh.write(script)
            fh.flush()
            res = subprocess.run([node, "--check", fh.name], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
