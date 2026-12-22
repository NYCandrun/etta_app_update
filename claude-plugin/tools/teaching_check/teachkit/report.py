"""What a session leaves behind: per run a transcript, the logs and the scores; for the whole
session a summary.md with a table of pass rates."""

import json
import os
import re

from . import checks, judge
from american_english import problems_in  # noqa: E402  (checks.py puts tools/ on the path)

MARK = {"pass": "pass", "fail": "FAIL", "na": "not reached", "unproven": "unproven"}


def _write(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _lines(items):
    return "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)


def money(amount):
    return "$%.2f" % amount


def save_run(folder, outcome, events):
    """The files of one run."""
    os.makedirs(folder, exist_ok=True)
    head = "# %s, run %d\n\n%s\n\nEnded: %s. Turns: %d. Cost: %s.\n\n" % (
        outcome["scenario"], outcome["run"], outcome["about"], outcome["ended"], outcome["turns"],
        money(outcome["cost"]["total"]))
    _write(os.path.join(folder, "transcript.md"), head + judge.transcript(events, full=True) + "\n")
    _write(os.path.join(folder, "events.jsonl"), _lines(events))
    _write(os.path.join(folder, "tools.jsonl"), _lines([event for event in events if event["kind"] == "tool"]))
    _write(os.path.join(folder, "scores.json"), json.dumps(outcome, ensure_ascii=False, indent=1) + "\n")


def rate(outcomes, tier, name):
    """(passes, runs that count, unproven) of one check over the valid runs of a scenario."""
    got = [outcome[tier][name]["result"] for outcome in outcomes
           if outcome["status"] == "played" and name in outcome.get(tier, {})]
    return got.count("pass"), got.count("pass") + got.count("fail"), got.count("unproven")


def cell(outcomes, tier, name):
    passed, counted, unproven = rate(outcomes, tier, name)
    text = "%d/%d" % (passed, counted) if counted else "-"
    if counted and passed < counted:
        text = "**%s**" % text
    return text + ("?" if unproven else "")


def summary(session, outcomes, scenarios):
    """The text of summary.md. `session` holds what was asked for, `outcomes` one entry per run."""
    by_name = dict((scenario["name"], [item for item in outcomes if item["scenario"] == scenario["name"]])
                   for scenario in scenarios)
    out = ["# Teaching check", ""]
    out += ["- %s: %s" % (label, session[key]) for label, key in (
        ("Plugin", "plugin"), ("Model", "model"), ("Runs per scenario", "runs"), ("Tier", "tier"),
        ("Started", "started")) if session.get(key) is not None]
    used = sorted(set(name for item in outcomes for name in item.get("models") or []))
    if used:
        out.append("- Models that answered: %s" % ", ".join(used))
    out.append("- Cost: %s" % money(sum(item["cost"]["total"] for item in outcomes)))
    if session.get("dry"):
        out += ["", "**This is a dry run: the conversations are canned and no model was called. It shows that the "
                    "tool works and nothing about the plugin.**"]
    bad = [item for item in outcomes if item["status"] != "played"]
    if bad:
        out += ["", "## Runs that do not count", ""]
        out += ["- **%s, run %d: %s.** %s" % (item["scenario"], item["run"], item["status"].upper(), "; ".join(item["why"]))
                for item in bad]
    out += ["", "Each cell is passes out of the runs in which the rule came into play; \"-\" means it never did, and "
                "\"?\" that the judge said no at least once without a line of the transcript to show for it."]

    names = [name for name in checks.CHECKS]
    out += ["", "## Mechanical checks", ""]
    out.append("| Scenario | " + " | ".join(checks.CHECKS[name].column for name in names) + " | runs | cost |")
    out.append("|---" * (len(names) + 3) + "|")
    for scenario in scenarios:
        mine = by_name[scenario["name"]]
        out.append("| %s | %s | %d of %d | %s |" % (
            scenario["name"], " | ".join(cell(mine, "mechanical", name) for name in names),
            len([item for item in mine if item["status"] == "played"]), len(mine),
            money(sum(item["cost"]["total"] for item in mine))))
    out += ["", "What each column means:", ""]
    out += ["- **%s**: %s (%s)" % (checks.CHECKS[name].column, checks.CHECKS[name].__doc__.strip().split("\n")[0],
                                   checks.CHECKS[name].source) for name in names]

    if session["tier"] == "all":
        out += ["", "## Judged checks", "", "| Scenario | Check | Passed | Question |", "|---|---|---|---|"]
        for scenario in scenarios:
            for item in scenario["judged"]:
                out.append("| %s | %s | %s | %s |" % (scenario["name"], item["id"],
                                                      cell(by_name[scenario["name"]], "judged", item["id"]),
                                                      item["question"].replace("|", "\\|")))

    out += ["", "## What failed, run by run", ""]
    failed = []
    for item in outcomes:
        lines = []
        for tier in ("mechanical", "judged"):
            for name, score in item.get(tier, {}).items():
                if score["result"] in ("fail", "unproven"):
                    lines += ["  - %s, %s: %s" % (name, MARK[score["result"]], " ".join(found.split()))
                              for found in score["found"][:5]]
        missed = [name for name, made in item.get("moves", {}).items() if not made]
        if missed:
            lines.append("  - the learner never made these moves: %s" % ", ".join(missed))
        if lines or item["ended"] != "the learner left":
            failed.append("- %s, run %d (ended: %s)" % (item["scenario"], item["run"], item["ended"]))
            failed += lines
    out += failed or ["Nothing."]
    return "\n".join(out) + "\n"


def in_american(text):
    """The text with every British word marked by its American one, so that a file of results,
    which quotes what was said, may stand in a repository held to American English."""
    for _ in range(20):
        problems = problems_in(text)
        if not problems:
            return text
        lines = text.split("\n")
        for number, found, better in problems:
            lines[number - 1] = re.sub(r"\s+".join(re.escape(word) for word in found.split()),
                                       lambda _match: "[British for: %s]" % better, lines[number - 1], flags=re.IGNORECASE)
        text = "\n".join(lines)
    return text


def publish(folder, session, outcomes, scenarios):
    """What may be committed: summary.md and each run's scores, with no transcript and no local path."""
    session = dict(session, plugin=re.sub(r"\(.*, ", "(", session["plugin"]))
    outcomes = [json.loads(json.dumps(dict((key, value) for key, value in outcome.items() if key != "folder"),
                                      ensure_ascii=False).replace(outcome.get("folder") or "\0", "<run>")) for outcome in outcomes]
    os.makedirs(folder, exist_ok=True)
    _write(os.path.join(folder, "summary.md"), in_american(summary(session, outcomes, scenarios)))
    for outcome in outcomes:
        place = os.path.join(folder, outcome["scenario"])
        os.makedirs(place, exist_ok=True)
        _write(os.path.join(place, "run-%d.json" % outcome["run"]),
               in_american(json.dumps(outcome, ensure_ascii=False, indent=1)) + "\n")


def save_session(folder, session, outcomes, scenarios):
    os.makedirs(folder, exist_ok=True)
    _write(os.path.join(folder, "summary.md"), summary(session, outcomes, scenarios))
    _write(os.path.join(folder, "session.json"), json.dumps(dict(session, runs_played=[
        dict((key, item[key]) for key in ("scenario", "run", "status", "ended", "turns", "cost")) for item in outcomes]),
        ensure_ascii=False, indent=1) + "\n")
