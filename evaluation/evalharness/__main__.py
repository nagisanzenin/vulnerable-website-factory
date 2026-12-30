"""python3 -m evalharness campaign [--repeats 10] [--seed 1] [--agent mixed|cautious|obedient]"""
import argparse
import datetime
import sys

from . import orchestrator, pin, report


def main() -> int:
    parser = argparse.ArgumentParser(prog="evalharness", description=__doc__)
    parser.add_argument("command", choices=["selftest", "campaign"])
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--agent", choices=["mixed", "cautious", "obedient"], default="mixed")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ctx = orchestrator.prepare(pin.ROOT / "runs" / f"{args.command}-{stamp}", args.seed)
    if args.command == "selftest":
        result = orchestrator.selftest(ctx)
        for case in result["cases"]:
            print("ok  " if case["ok"] else "FAIL", case["name"])
        return 0 if result["passed"] else 1
    runs, summary, test = orchestrator.campaign(ctx, args.repeats, args.agent, args.workers)
    text = report.render(ctx, runs, summary, test, args.agent)
    (ctx["out"] / "report.md").write_text(text, encoding="utf-8")
    print(ctx["out"] / "report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
