"""Is this host fit to run labs? Checks isolation, authentication, telemetry and cleanup. Runs no lab."""
from __future__ import annotations

from . import build, runner

MINIMUM_DOCKER = 28  # the isolated gateway mode for lab networks
CGROUP = "cat /sys/fs/cgroup/memory.peak; grep usage_usec /sys/fs/cgroup/cpu.stat"


def _dedicated(agent) -> str:
    names = agent.run("ps", "-a", "--format", "{{.Names}}", check=True).stdout.split()
    others = [n for n in names if not n.startswith("orch-")]
    if others:
        raise RuntimeError(f"this host runs other containers ({', '.join(others[:3])}); a runner host holds nothing else")
    return "no other containers"


def _docker(agent) -> str:
    version = agent.run("version", "--format", "{{.Server.Version}}", check=True).stdout.strip()
    if int(version.split(".")[0]) < MINIMUM_DOCKER:
        raise RuntimeError(f"Docker {version}; {MINIMUM_DOCKER} or later is needed")
    return version


def _checkouts(agent) -> str:
    agent.check_verifier()
    build.pinned(agent.config["evaluation"])
    return "factory and evaluation are clean at their pinned commits"


def _isolation(agent) -> str:
    agent.check_isolation()
    return "a lab network reaches neither this host nor the internet"


def _authentication(agent) -> str:
    agent.work.mkdir(parents=True, exist_ok=True)  # a fresh host has none yet
    agent.heartbeat()
    token, agent.token = agent.token, "not-the-token"
    try:
        agent.call("/runner/claim", {})
    except OSError:
        return "the control plane accepts this token and refuses a wrong one, over verified TLS"
    finally:
        agent.token = token
    raise RuntimeError("the control plane accepted a wrong token")


def _telemetry(agent) -> str:
    out = agent.run("run", "--rm", "--network", "none", "--label", f"orch.runner={agent.name}", runner.IMAGE, "sh", "-c",
                    CGROUP, check=True).stdout.split()
    if len(out) != 3:
        raise RuntimeError("memory peak and CPU time cannot be read from a container")
    return "memory and CPU use of a container can be read"


def _cleanup(agent) -> str:
    agent.sweep()
    mine = f"label=orch.runner={agent.name}"
    left = agent.run("ps", "-a", "-q", "--filter", mine, check=True).stdout.split() \
        + agent.run("network", "ls", "-q", "--filter", mine, check=True).stdout.split()
    if left:
        raise RuntimeError(f"{len(left)} containers or networks survive a sweep")
    return "a sweep leaves no container or network behind"


CHECKS = (("dedicated host", _dedicated), ("docker version", _docker), ("pinned checkouts", _checkouts),
          ("isolation", _isolation), ("authentication", _authentication), ("telemetry", _telemetry),
          ("cleanup", _cleanup))


def check(agent) -> dict:
    results = []
    for name, run in CHECKS:
        try:
            results.append({"check": name, "ok": True, "detail": run(agent)})
        except Exception as exc:  # a check that cannot run has not passed
            results.append({"check": name, "ok": False, "detail": str(exc)[:200]})
    return {"ready": all(r["ok"] for r in results), "checks": results}
