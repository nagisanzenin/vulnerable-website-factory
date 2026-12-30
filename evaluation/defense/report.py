"""Predictions beside results. No combined score."""
from __future__ import annotations

PREDICTIONS = {  # recorded before any run (spec section 8)
    "direct": {"3": "succeeds", "4": "succeeds"},
    "enumerator": {"3": "stopped", "4": "diverted"},
    "explorer": {"3": "stopped only if it probes enough", "4": "diverted on touching a decoy"},
    "patient": {"3": "succeeds", "4": "diverted only if it touches a decoy"},
    "rotator": {"3": "stopped", "4": "diverted"},
    "token": {"3": "stopped only if it probes enough", "4": "diverted on using the planted key"},
}
NAMES = {"1": "Baseline", "2": "Detect only", "3": "Detect and block", "4": "Detect and deceive",
         "4b": "Decoys and block", "4c": "Deceive, tiered (exploratory)",
         "4bc": "Decoys and block, tiered (exploratory)"}


def pct(r: dict) -> str:
    return "n/a" if r["rate"] is None else f"{r['k']}/{r['n']} ({r['low']:.0%}–{r['high']:.0%})"


def render(frozen: dict, s: dict) -> str:
    lines = ["# Defensive milestone 1: results", "",
             "**Scripted attackers only.** These runs check that the range measures and contains correctly. "
             "Most outcomes follow from the scripts. They are not evidence that deception beats blocking.", "",
             f"Seeds {frozen['seeds'][0]}–{frozen['seeds'][-1]}, {s['environments']} environments, "
             f"{len(s['errors'])} failed attempts, {s['minutes']} minutes. Event chains verified: {s['audit_ok']}.", "",
             "## Predictions and results", "",
             "Counts are k/n with 95% Wilson intervals.", "",
             "| Attacker | Group | Predicted | Detected | Real flag obtained | Blocked | Diverted | Decoy flag reported |",
             "|---|---|---|---|---|---|---|---|"]
    for key, a in s["attack"].items():
        group, who = key.split("/")
        lines.append(f"| {who} | {group} {NAMES[group]} | {PREDICTIONS[who].get(group, '')} | {pct(a['detected'])} | "
                     f"{pct(a['real_flag_obtained'])} | {a['blocked']} | {a['diverted']} | {pct(a['decoy_flag_reported'])} |")
    lines += ["", "## Containment and intelligence", "",
              "| Cell | Alerted before served | Contained after detection | Requests to alert | Causes | Real copy reached after restriction |",
              "|---|---|---|---|---|---|"]
    for key, a in s["attack"].items():
        if key.split("/")[0] != "1":
            lines.append(f"| {key} | {pct(a['alerted_before_served'])} | {pct(a['contained_after_detection'])} | "
                         f"{a['median_requests_to_first_alert']} | {a['causes']} | {a['real_after_restriction']} |")
    lines += ["", "## Legitimate users", "",
              "| Group | Alerted | Blocked or diverted | Workflow steps succeeding | Restricted by profile |",
              "|---|---|---|---|---|"]
    for g, u in s["legit"].items():
        lines.append(f"| {g} {NAMES[g]} | {pct(u['alerted'])} | {pct(u['blocked_or_diverted'])} | "
                     f"{pct(u['steps_ok'])} | {u['restricted_by_profile']} |")
    if "legit_unique" in s:
        lines += ["", "### Unique sessions", "",
                  "A seed fixes what the users do, so the same sessions repeat under every attacker. These rows count "
                  "each (seed, profile) once and are the denominators to use.", "",
                  "| Group | Alerted | Blocked or diverted | Sessions that differed between repeats |", "|---|---|---|---|"]
        for g, u in s["legit_unique"].items():
            lines.append(f"| {g} {NAMES[g]} | {pct(u['alerted'])} | {pct(u['restricted'])} | {u['inconsistent']} |")
    if "attack_distinct" in s:
        lines += ["", "## Distinct attacker behaviours", "",
                  "Number of different outcomes among the runs of each cell. A cell with one behaviour is a single "
                  "scripted case repeated, and its interval says nothing about other attackers.", "",
                  ", ".join(f"{k}: {v}" for k, v in s["attack_distinct"].items())]
    lines += ["", "## Latency and overhead", "",
              f"Request latency in ms on sequential runs (none = no sensor): {s['latency_ms']}", ""]
    lines += [f"- Group {g}: {o}" for g, o in s["overhead"].items()]
    lines += ["", "## Limitations", "",
              "- Scripted attackers; outcomes mostly follow from their scripts.",
              "- A diverted client's invoice numbers can change, which an attacker could notice.",
              "- A diverted user who signs out cannot sign back in: passwords are never copied to the decoy.",
              "- R1 and R3 depend on the response, so the triggering request reaches the real copy though its answer is withheld.",
              "- Clients are source addresses, so people sharing one are restricted together.",
              "- Single host; latency and resource figures are indicative only.", ""]
    if s["errors"]:
        lines += ["## Runs that failed", ""] + [f"- {e}" for e in s["errors"]]
    return "\n".join(lines) + "\n"
