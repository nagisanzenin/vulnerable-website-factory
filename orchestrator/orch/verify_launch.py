"""Runs the pinned factory verifier so that lab code cannot execute on this host.

The verifier starts the oracle with `sys.executable`; here that is the sandbox. Any other program except
the Docker wrapper is refused, so a changed verifier fails closed instead of running lab code.
Usage: verify_launch.py SANDBOX VERIFIER [ARGS...]. Exit 3: refused. Exit 2: the verifier broke.
"""
from __future__ import annotations

import os
import runpy
import sys
import traceback
from pathlib import Path


class Refused(BaseException):  # not an Exception: the verifier must not catch it
    pass


def guard(sandbox: str, python: str, wrapper: str):
    def allowed(argv) -> bool:
        argv = [os.fsdecode(a) for a in argv]
        return bool(argv) and (argv[0] == sandbox or argv[:2] == [python, wrapper])

    def hook(event: str, args: tuple) -> None:
        if event == "subprocess.Popen":
            executable, argv = args[0], args[1]
            if not isinstance(argv, (list, tuple)) or os.fsdecode(executable) != os.fsdecode(argv[0]) \
                    or not allowed(argv):
                raise Refused(f"refused to start {argv!r}")
        elif event == "os.posix_spawn" and not allowed(args[1]):
            raise Refused(f"refused to spawn {args[1]!r}")
        elif event in ("os.system", "os.exec", "os.spawn", "os.startfile", "pty.spawn"):
            raise Refused(f"refused {event}")

    return hook


def main() -> None:
    sandbox, verifier = sys.argv[1], sys.argv[2]
    python, wrapper = sys.executable, str(Path(__file__).resolve().with_name("dockerwrap.py"))
    sys.argv = [verifier, *sys.argv[3:]]
    sys.path.insert(0, str(Path(verifier).parent))
    sys.executable = sandbox
    sys.addaudithook(guard(sandbox, python, wrapper))
    try:
        runpy.run_path(verifier, run_name="__main__")
    except Refused as exc:
        print(f"verify launcher: {exc}", file=sys.stderr)
        sys.exit(3)
    except Exception:  # Python would exit 1, which means "a check failed"
        traceback.print_exc()
        sys.exit(2)


if __name__ == "__main__":
    main()
