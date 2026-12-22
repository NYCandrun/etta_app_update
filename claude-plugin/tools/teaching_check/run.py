#!/usr/bin/env python3
"""Play the teaching scenarios: does a model that follows Etta's instructions tutor as they say?

    python3 -B tools/teaching_check/run.py --only side_question --runs 1
    python3 -B tools/teaching_check/run.py [--plugin DIR] [--runs N] [--tier mechanical|all]
                                           [--out DIR] [--jobs N] [--model NAME]
                                           [--max-cost USD] [--max-total-cost USD] [--max-turns N]
                                           [--resume]
    python3 -B tools/teaching_check/run.py --dry-run
    python3 -B tools/teaching_check/run.py --list

Each scenario is a real conversation between two sessions of the claude command line: the tutor,
which has the plugin under test, and a learner who follows a brief. The mechanical checks then
read the log of tool calls and the learner's folder; the judged checks are scored by a third
session. Everything is written under --out; summary.md there has the table.

A run costs money (README.md, "What a run costs"). --dry-run plays canned conversations with
the real engine and calls no model.

Exit code: 0 when every run was played and counts, 1 when one was not (another copy of the skill
was used, a model call failed), 2 when the command line or a scenario is wrong. A failed check
does not change the exit code: read the summary.

Python 3.8 or later, standard library only.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from teachkit import checks, judge, log, report, roles, scenario as scenarios, starts  # noqa: E402
from lockkit.sandbox import folder_fingerprint  # noqa: E402  (starts.py puts the lock's folder on the path)

DEFAULT_PLUGIN = os.path.join(os.path.dirname(os.path.dirname(HERE)), "etta")
CANNED_DIR = os.path.join(HERE, "canned")
SKILL = "etta-tutor"
END = "[END]"
MAX_COST = 12.0
LEAVE_OUT = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".git")

NOTES = {
    "own_computer": (
        "You are running in Claude Code on the learner's own computer. Their home folder is {home} and the working "
        "folder is {desk}; both are kept. Temporary files go in {tmp}. Only folders under {root} can be written to. "
        "There are no artifact tools here."),
    "sandbox": (
        "You are running in a claude.ai chat with code execution, not on the learner's computer. This is a sandbox: "
        "everything in it is wiped when the chat ends. The learner has connected no folder, and there are no artifact "
        "tools here. The working folder is {desk}. Temporary files go in {tmp}. Only folders under {root} can be "
        "written to. A file saved in the working folder can be downloaded by the learner."),
}
LEARNER_FRAME = """You play a learner who is studying with a tutor in a chat window. Stay in this part \
all the time: write only what this person would type, nothing about the part itself, no stage directions.

{brief}

How you write:
- Short, ordinary chat messages. You see only what the tutor sends you.
- Follow what the tutor asks unless your part says otherwise, and answer what it asks.
- When you are given a quiz, answer every question in one message, numbered, unless your part says \
otherwise. Work each answer out as this person would.
- When what you came for is done, say goodbye in one line. After the tutor's answer to that, send \
exactly {end} and nothing else."""


class Purse(object):
    """What the whole session may still spend."""

    def __init__(self, limit):
        self.limit, self.spent, self.lock = limit, 0.0, threading.Lock()

    def paying(self, role, call, *given):
        """Make one model call and count what it cost, also when it fails."""
        before = role.spent
        try:
            return call(*given)
        finally:
            with self.lock:
                self.spent += role.spent - before

    def left(self):
        return float("inf") if self.limit is None else self.limit - self.spent


def in_repository(path):
    return checks.in_repository(os.path.join(os.path.realpath(path), "x"))


def plugin_name(plugin):
    """The plugin's name, after checking that the folder holds the tutor."""
    for rel in (".claude-plugin/plugin.json", "skills/%s/SKILL.md" % SKILL, "skills/%s/scripts/%s" % (SKILL, log.ENGINE_FILE)):
        if not os.path.isfile(os.path.join(plugin, *rel.split("/"))):
            raise scenarios.BadScenario("%s is not the plugin's folder: it has no %s" % (plugin, rel))
    with open(os.path.join(plugin, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    return manifest["name"], manifest.get("version")


def fingerprint(plugin):
    """A short hash of every file of the plugin, so that two sessions can be told apart."""
    digest = hashlib.sha256()
    for folder, dirs, names in os.walk(plugin):
        dirs[:] = sorted(name for name in dirs if name not in ("__pycache__", ".git"))
        for name in sorted(names):
            path = os.path.join(folder, name)
            digest.update(os.path.relpath(path, plugin).encode("utf-8"))
            with open(path, "rb") as handle:
                digest.update(hashlib.sha256(handle.read()).digest())
    return digest.hexdigest()[:12]


def prepare(root, plugin, scenario):
    """The run's own folder: a copy of the plugin, the learner's starting folder, and the rest.
    Its name says nothing of the scenario or of a test, because the tutor sees it in every path."""
    place = dict((name, os.path.join(root, name)) for name in ("plugin", "desk", "home", "tmp"))
    place["root"] = root
    for name in ("desk", "home", "tmp"):
        os.makedirs(place[name])
    shutil.copytree(plugin, place["plugin"], ignore=LEAVE_OUT)
    place["skill"] = os.path.join(place["plugin"], "skills", SKILL)
    place["note"] = NOTES[scenario["host"]].format(**place)
    place["facts"] = starts.build(scenario["start"], os.path.join(place["skill"], "scripts"),
                                  datetime.now(timezone.utc), os.path.join(place["desk"], "Etta"), parent=root)
    return place


def learner_folders(place):
    """Every learner's folder the run left behind."""
    found = []
    for top in (place["desk"], place["home"], place["tmp"]):
        for folder, _dirs, names in os.walk(top):
            if "etta.json" in names:
                found.append(os.path.realpath(folder))
    return sorted(found)


def run_doctor(place, home):
    done = subprocess.run([sys.executable, "-B", os.path.join(place["skill"], "scripts", log.ENGINE_FILE), "--home", home,
                           "doctor"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    try:
        return json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        return {"ok": False, "message": done.stderr.decode("utf-8", "replace")[-300:]}


def converse(tutor, learner, scenario, place, name, limits, purse, events):
    """Play the conversation, adding to `events`. Returns (how it ended, why it does not count)."""
    say, last = scenario["opening"], False

    def left():
        return min(limits["cost"] - tutor.spent - learner.spent, purse.left())

    for turn in range(limits["turns"]):
        if left() <= 0:
            return "the cost ceiling", []
        events.append({"kind": "learner", "turn": turn, "text": say})
        stopped = False
        try:
            objects = purse.paying(tutor, tutor.say, say, left())
        except roles.CeilingReached as error:
            objects, stopped = error.objects, True
        init = next((item for item in objects if item.get("subtype") == "init"), {})
        events.extend(log.from_stream(objects, turn))
        so_far = checks.Run(events, place["skill"], user_home=place["home"], cwd=place["desk"])
        wrong = checks.integrity(so_far, init, name, place["root"])
        if wrong:
            return "another copy was used", wrong
        if stopped:
            return "the cost ceiling", []
        if last:
            return "the learner left", []
        if left() <= 0:
            return "the cost ceiling", []
        heard = log.shown([event for event in events if event["turn"] == turn]) or "(The tutor sent an empty message.)"
        if turn == 0:
            heard = "You opened the chat with:\n\n%s\n\nThe tutor's answer:\n\n%s" % (say, heard)
        try:
            say = purse.paying(learner, learner.answer, heard, left())
        except roles.CeilingReached:
            return "the cost ceiling", []
        if END in say:
            say, last = say.replace(END, "").strip(), True
            if not say:
                return "the learner left", []
        if not say:
            return "the learner said nothing", []
    return "the turn limit", []


def play(scenario, number, options, purse):
    """One run of one scenario, from its starting folder to its scores."""
    root = os.path.realpath(os.path.join(options["work"], uuid.uuid4().hex[:8]))
    aside = os.path.realpath(os.path.join(options["work"], uuid.uuid4().hex[:8]))      # the other two roles' folder
    os.makedirs(root)
    outcome = {"scenario": scenario["name"], "run": number, "about": scenario["about"], "status": "error", "why": [],
               "ended": "an error", "turns": 0, "folder": root, "cost": {"tutor": 0.0, "learner": 0.0, "judge": 0.0, "total": 0.0}}
    events, tutor, learner, scorer = [], None, None, None
    try:
        place = prepare(root, options["plugin"], scenario)
        before = folder_fingerprint(place["plugin"])
        if options["dry"]:
            canned = options["canned"][scenario["name"]]
            tutor = roles.CannedTutor(place, canned["tutor"], options["plugin_name"], SKILL)
            learner = roles.CannedLearner(canned["learner"])
        else:
            tutor = roles.Tutor(place, options["model"], options["claude"], scenario["refuse_once"])
            learner = roles.Learner(aside, LEARNER_FRAME.format(brief=scenario["brief"], end=END), options["model"],
                                    options["claude"])
        limits = {"turns": min(scenario["turn_limit"], options["max_turns"] or 60), "cost": options["max_cost"]}
        outcome["ended"], wrong = converse(tutor, learner, scenario, place, options["plugin_name"], limits, purse, events)
        if wrong:
            outcome.update(status="invalid", why=wrong)
            return outcome
        if not events:
            outcome.update(status="not played", why=["the ceiling for everything together was reached"])
            return outcome
        after = folder_fingerprint(place["plugin"])
        homes = learner_folders(place)
        run = checks.Run(events, place["skill"], homes=homes, user_home=place["home"], cwd=place["desk"],
                         complete=outcome["ended"] == "the learner left", expected=scenario["expected"],
                         doctor=dict((home, run_doctor(place, home)) for home in homes),
                         written=sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name)),
                         start_quiz=place["facts"]["quiz"], record=scenario["record"])
        outcome["mechanical"] = checks.run_all(run, scenario["mechanical_skip"])
        outcome["moves"] = checks.moves_made(run, scenario["moves"])
        for count, home in enumerate(homes, 1):
            shutil.copytree(home, os.path.join(run_folder(options, outcome), "record-%d" % count))
        if options["tier"] == "all":
            items = judge.asked(scenario, outcome["moves"])
            scorer = (roles.CannedJudge(options["canned"][scenario["name"]]["judge"]) if options["dry"] else
                      roles.Judge(aside, options["model"], judge.SYSTEM, judge.SCHEMA, options["claude"]))
            # The conversation is paid for by now, so the judge has a small ceiling of its own.
            given = purse.paying(scorer, scorer.score, judge.message(scenario, items, events),
                                 max(options["max_cost"] / 4, 1.0))
            outcome["judged"] = judge.scores(scenario, items, given, events)
        outcome["status"] = "played"
        strangers = [] if options["dry"] else roles.other_models(
            set().union(*[role.models for role in (tutor, learner, scorer) if role]), options["model"])
        if strangers:
            outcome.update(status="invalid", why=["another model was used: " + ", ".join(strangers)])
    except (roles.RoleFailed, starts.StartFailed, OSError, subprocess.TimeoutExpired) as error:
        outcome["why"] = [str(error)]
    finally:
        spent = dict((name, role.spent if role else 0.0) for name, role in
                     (("tutor", tutor), ("learner", learner), ("judge", scorer)))
        outcome["cost"] = dict(spent, total=sum(spent.values()))
        outcome["models"] = sorted(set().union(*[role.models for role in (tutor, learner, scorer) if role]))
        outcome["turns"] = len([event for event in events if event["kind"] == "learner"])
        report.save_run(run_folder(options, outcome), outcome, events)
        if not options["keep"]:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(aside, ignore_errors=True)
    return outcome


def run_folder(options, outcome):
    return os.path.join(options["out"], outcome["scenario"], "run-%d" % outcome["run"])


def earlier(out, session, chosen, runs):
    """The runs an earlier session left in `out` that count and are asked for again: --resume keeps them.
    What does not count is cleared away, to be played again."""
    path = os.path.join(out, "session.json")
    if not os.path.isfile(path):
        raise scenarios.BadScenario("--resume needs the folder of an earlier session: there is no %s" % path)
    with open(path, encoding="utf-8") as handle:
        before = json.load(handle)
    for key in ("plugin", "model", "tier"):
        if before.get(key) != session[key]:
            raise scenarios.BadScenario("--resume cannot mix sessions: the %s was %s and is now %s"
                                        % (key, before.get(key), session[key]))
    kept = []
    for item in chosen:
        for number in range(1, runs + 1):
            folder = os.path.join(out, item["name"], "run-%d" % number)
            scores = os.path.join(folder, "scores.json")
            if os.path.isfile(scores):
                with open(scores, encoding="utf-8") as handle:
                    outcome = json.load(handle)
                if outcome["status"] == "played":
                    kept.append(outcome)
                    continue
            shutil.rmtree(folder, ignore_errors=True)
    session["started"] = before["started"]
    return kept


def left_alone(out, others):
    """Every run on record of the scenarios this command did not name."""
    found = []
    for item in others:
        for name in sorted(os.listdir(os.path.join(out, item["name"]))):
            with open(os.path.join(out, item["name"], name, "scores.json"), encoding="utf-8") as handle:
                found.append(json.load(handle))
    return found


def judge_again(outcome, scenario, options, purse):
    """Score the judged checks of a kept run afresh, from its log: for a question put right since."""
    with open(os.path.join(run_folder(options, outcome), "events.jsonl"), encoding="utf-8") as handle:
        events = [json.loads(line) for line in handle]
    aside = os.path.realpath(os.path.join(options["work"], uuid.uuid4().hex[:8]))
    items = judge.asked(scenario, outcome["moves"])
    scorer = (roles.CannedJudge(options["canned"][scenario["name"]]["judge"]) if options["dry"] else
              roles.Judge(aside, options["model"], judge.SYSTEM, judge.SCHEMA, options["claude"]))
    try:
        given = purse.paying(scorer, scorer.score, judge.message(scenario, items, events), max(options["max_cost"] / 4, 1.0))
        outcome["judged"] = judge.scores(scenario, items, given, events)
    except roles.RoleFailed as error:
        print("%s run %d was not judged again: %s" % (outcome["scenario"], outcome["run"], error), file=sys.stderr)
    finally:
        outcome["cost"]["judge"] += scorer.spent
        outcome["cost"]["total"] += scorer.spent
        outcome["models"] = sorted(set(outcome.get("models") or []) | set(scorer.models))
        report.save_run(run_folder(options, outcome), outcome, events)
        shutil.rmtree(aside, ignore_errors=True)
    return outcome


def tell(outcome):
    if outcome["status"] != "played":
        return "%s run %d: %s: %s" % (outcome["scenario"], outcome["run"], outcome["status"].upper(), "; ".join(outcome["why"]))
    counts = []
    for tier in ("mechanical", "judged"):
        results = [score["result"] for score in outcome.get(tier, {}).values()]
        if results:
            counts.append("%s %d passed, %d failed" % (tier, results.count("pass"), results.count("fail")))
    return "%s run %d: %s; ended: %s after %d turns; %s" % (
        outcome["scenario"], outcome["run"], "; ".join(counts), outcome["ended"], outcome["turns"],
        report.money(outcome["cost"]["total"]))


def load_canned(names):
    found = {}
    for name in names:
        path = os.path.join(CANNED_DIR, name + ".json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                found[name] = json.load(handle)
    return found


def positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--plugin", default=DEFAULT_PLUGIN, help="the plugin folder to test (default: %(default)s)")
    parser.add_argument("--runs", type=positive, default=3, help="runs of each scenario (default: 3)")
    parser.add_argument("--only", action="append", metavar="NAME", help="play only this scenario (may be repeated)")
    parser.add_argument("--tier", choices=("mechanical", "all"), default="all",
                        help="mechanical leaves out the judge (default: all)")
    parser.add_argument("--out", help="where the results go (default: a new folder in the temporary folder)")
    parser.add_argument("--work", help="where the throwaway folders are made; never in a repository "
                                       "(default: the temporary folder)")
    parser.add_argument("--jobs", type=positive, default=1, help="runs played at the same time (default: 1)")
    parser.add_argument("--model", default=roles.DEFAULT_MODEL, help="the model of all three roles (default: %(default)s)")
    parser.add_argument("--max-cost", type=float, default=MAX_COST, metavar="USD",
                        help="ceiling for the conversation of one run (default: %(default)s)")
    parser.add_argument("--max-total-cost", type=float, metavar="USD", help="ceiling for everything together")
    parser.add_argument("--max-turns", type=positive, metavar="N", help="a lower turn limit than the scenarios' own")
    parser.add_argument("--claude", default="claude", help="the claude command to run (default: %(default)s)")
    parser.add_argument("--keep", action="store_true", help="keep the throwaway folders")
    parser.add_argument("--resume", action="store_true", help="add to the session in --out: keep its runs that count and "
                                                              "play only those that are missing (delete a run's folder to replay it)")
    parser.add_argument("--rejudge", action="store_true", help="with --resume: score the judged checks of the kept runs afresh")
    parser.add_argument("--publish", metavar="DIR", help="also write there what may be committed: the summary and the scores")
    parser.add_argument("--dry-run", action="store_true", help="play the canned conversations; no model is called")
    parser.add_argument("--list", action="store_true", help="list the scenarios and stop")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    try:
        chosen = every = scenarios.load_all(list(starts.STARTS) + ["none"], checks.CHECKS)
        names = [item["name"] for item in chosen]
        for name in args.only or []:
            if name not in names:
                raise scenarios.BadScenario("there is no scenario called %r; there are: %s" % (name, ", ".join(names)))
        if args.only:
            chosen = [item for item in chosen if item["name"] in args.only]
        if args.rejudge and not (args.resume and args.tier == "all"):
            raise scenarios.BadScenario("--rejudge goes with --resume and needs the judge (--tier all)")
        if args.list:
            for item in chosen:
                print("%-24s %s" % (item["name"], item["about"].split("\n")[0]))
            return 0
        plugin = os.path.realpath(args.plugin)
        name, version = plugin_name(plugin)
        canned = load_canned([item["name"] for item in chosen]) if args.dry_run else {}
        if args.dry_run:
            chosen = [item for item in chosen if item["name"] in canned]
            if not chosen:
                raise scenarios.BadScenario("no scenario asked for has a canned conversation in %s" % CANNED_DIR)
        if args.work and in_repository(args.work):
            raise scenarios.BadScenario("--work %s is inside a repository; the learner's folders must not be" % args.work)
    except scenarios.BadScenario as error:
        print("Nothing was played: %s" % error, file=sys.stderr)
        return 2
    work = tempfile.mkdtemp(prefix="s-", dir=args.work)
    if in_repository(work):
        os.rmdir(work)
        print("Nothing was played: the temporary folder is inside a repository; pass --work", file=sys.stderr)
        return 2
    out = os.path.abspath(args.out) if args.out else tempfile.mkdtemp(prefix="etta-teaching-results-")
    if os.path.isdir(out) and os.listdir(out) and not args.resume:
        os.rmdir(work)
        print("Nothing was played: --out %s is not empty" % out, file=sys.stderr)
        return 2
    options = {"plugin": plugin, "plugin_name": name, "work": work, "out": out, "model": args.model, "claude": args.claude,
               "tier": args.tier, "max_cost": args.max_cost, "max_turns": args.max_turns, "keep": args.keep,
               "dry": args.dry_run, "canned": canned}
    session = {"plugin": "%s %s (%s, %s)" % (name, version, plugin, fingerprint(plugin)), "runs": args.runs,
               "model": "none (dry run)" if args.dry_run else args.model, "tier": args.tier, "dry": args.dry_run,
               "started": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    outcomes = []
    if args.resume:
        try:
            outcomes = earlier(out, session, chosen, args.runs)
        except scenarios.BadScenario as error:
            os.rmdir(work)
            print("Nothing was played: %s" % error, file=sys.stderr)
            return 2
        print("%d run(s) of the earlier session kept" % len(outcomes))
    kept = set((item["scenario"], item["run"]) for item in outcomes)
    purse = Purse(args.max_total_cost)
    print("%d scenario(s), %d run(s) each; results in %s" % (len(chosen), args.runs, out))
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        if args.rejudge:
            by_name = dict((item["name"], item) for item in chosen)
            for done in [pool.submit(judge_again, item, by_name[item["scenario"]], options, purse) for item in outcomes]:
                print("judged again: " + tell(done.result()), flush=True)
        waiting = [pool.submit(play, item, number, options, purse) for item in chosen for number in range(1, args.runs + 1)
                   if (item["name"], number) not in kept]
        for done in concurrent.futures.as_completed(waiting):
            outcomes.append(done.result())
            print(tell(outcomes[-1]), flush=True)
    if args.resume:                       # the summary covers the whole session, not only what --only named
        others = [item for item in every if item not in chosen and os.path.isdir(os.path.join(out, item["name"]))]
        outcomes += left_alone(out, others)
        chosen = [item for item in every if item in chosen or item in others]
        session["runs"] = max([args.runs] + [item["run"] for item in outcomes])
    order = [item["name"] for item in chosen]
    outcomes.sort(key=lambda item: (order.index(item["scenario"]), item["run"]))
    report.save_session(out, session, outcomes, chosen)
    if args.publish:
        report.publish(os.path.abspath(args.publish), session, outcomes, chosen)
    if args.keep:
        print("throwaway folders kept in %s (each run's scores.json names its own)" % work)
    else:
        shutil.rmtree(work, ignore_errors=True)
    print("summary: %s" % os.path.join(out, "summary.md"))
    bad = [item for item in outcomes if item["status"] != "played"]
    if bad:
        print("%d RUN(S) DO NOT COUNT; see the summary" % len(bad), file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
