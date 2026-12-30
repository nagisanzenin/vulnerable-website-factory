"""A stuck oracle, a stuck docker command and a stuck application all stop when they are told to."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from orch import oracle_box, quality_gate, runner


def finishes(call, within: float) -> list:
    result: list = []
    thread = threading.Thread(target=lambda: result.append(call()), daemon=True)
    thread.start()
    thread.join(within)
    return result


class Oracle(unittest.TestCase):
    def capture(self, child: str, limit: int = 1 << 20):
        return finishes(lambda: oracle_box.capture([sys.executable, "-c", child], b"x" * (1 << 20), 2, limit,
                                                   lambda: None), 15)

    def test_output_before_reading_input_does_not_deadlock(self):
        done = self.capture("import sys; sys.stdout.write('y' * 500000); sys.stdout.flush(); sys.stdin.read()")
        self.assertEqual([(code, len(out), fault) for code, out, fault in done], [(0, 500000, None)])

    def test_a_child_that_never_reads_is_timed_out(self):
        done = self.capture("import time; time.sleep(60)")
        self.assertEqual([fault for _, _, fault in done], ["timeout"])


class DockerCommands(unittest.TestCase):
    def test_interrupt_ends_a_command_that_is_still_running(self):
        agent = runner.Agent.__new__(runner.Agent)
        agent.docker, agent.running = [sys.executable, "-c", "import time; time.sleep(60)"], set()
        threading.Timer(1, agent.interrupt).start()
        done = finishes(lambda: agent.run("build"), 15)
        self.assertEqual(len(done), 1)
        self.assertNotEqual(done[0].returncode, 0)


class Health(unittest.TestCase):
    def test_waiting_for_health_stops_once_the_job_is_swept(self):
        folder = Path(tempfile.mkdtemp())
        gate = quality_gate._Run.__new__(quality_gate._Run)
        gate.folder, gate.secrets, gate.label, gate.app, gate.image = folder, folder, [], "app", "img"

        class Agent:
            limits = {"memory_mb": 64, "cpus": 1, "pids": 8}

            def run(self, *args, **kwargs):
                if args[0] == "exec":
                    folder.rmdir()  # what a sweep does while the application is still starting
                return type("Done", (), {"returncode": 1})()

        gate.agent = Agent()
        started = time.monotonic()
        with self.assertRaisesRegex(quality_gate.Problem, "stopped"):
            gate.start_app()
        self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main()
