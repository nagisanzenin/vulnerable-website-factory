# Sandboxed oracle execution

A lab's `oracle.py` is untrusted code. The factory verifier is unchanged and pinned; the runner starts it
through `orch/verify_launch.py`, which makes the sandbox (`orch/oracle_box.py`) the interpreter the verifier
uses for the oracle, and refuses every other program except the Docker wrapper.

## What the oracle gets
A fresh container on the lab's per-job network: no mounts, user 65534, read-only root, 16 MB `/tmp`, all
capabilities dropped, 128 MB, 1 CPU, 64 processes, 120 s, 1 MB of output, no IPv6. Its source and the flag
arrive on stdin. A forwarder inside keeps the verifier's URL (`http://127.0.0.1:PORT`) working, so requests
still reach the lab from another address, as before.

The lab network is internal **and** has no host address (`gateway_mode_ipv4=isolated`, Docker 28+). Internal
alone let containers reach services on the host. The runner's start-up self-test now checks this and refuses
to run otherwise.

## Verdicts
Pass needs verifier exit 0 and a recorded exit 0 for both oracle runs. Timeout, output or memory limit, a
sandbox that did not start, or no recorded run: **error**, which neither verifies nor rejects.

## Evidence per run
Exit code, fault, seconds, limits, sandbox image ID, SHA-256 of the oracle files and of the output, and of
the verifier log. The flag is random per run, so output hashes differ between runs; the other fields repeat.

## What this does not do
- The oracle's verdict is still only as good as the oracle. One written by the generator can simply pass.
  Independent checks are needed before generated labs count (see `GENERATION-DESIGN.md`).
- Image builds still run on the runner's Docker daemon with network access and no job limits.
- The lab, oracle and forwarder share the host kernel. A dedicated execution VM remains required.

## Tests
`tests/test_oracle_box.py`: a hostile oracle against a real lab, forwarder and host listener; time, output
and memory limits; the launcher's refusals. Real-Docker cases are skipped without Docker.
