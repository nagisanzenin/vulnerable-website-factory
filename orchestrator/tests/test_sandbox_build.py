"""The verifier's image build has no network, reads only this job's lab and names only its own images."""
import unittest

from orch import dockerwrap

LAB = "/work/jobs/job-r1-1/job-r1-1"
BOX = {"job": "1", "runner": "r1", "expires": 0, "lab": LAB}
GOOD = ["build", "-q", "--build-arg", "LAB_VARIANT=secure", "-t", "vwf-verify-job-r1-1-ab12:secure", LAB]


class Build(unittest.TestCase):
    def test_the_verifiers_build_runs_without_a_network(self):
        [command] = dockerwrap.translate(GOOD, BOX)
        self.assertEqual(command[:3], ["build", "--network", "none"])
        self.assertEqual(command[-1], LAB)

    def test_anything_else_is_refused(self):
        for argv in (GOOD[:-1] + ["/etc"], GOOD[:-1] + [LAB + "/.."], GOOD[:-1] + ["https://example.test/repo.git"],
                     GOOD[:-2] + ["node:22-bookworm-slim", LAB], GOOD[:-2] + ["vwf-chassis:2", LAB],
                     ["build", LAB], ["build", "--label", "orch.runner=other", *GOOD[1:]],
                     ["build", "--network", "host", *GOOD[1:]]):
            with self.assertRaises(dockerwrap.Refused, msg=argv):
                dockerwrap.translate(argv, BOX)


if __name__ == "__main__":
    unittest.main()
