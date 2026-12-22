# The teaching check

## What it is for

What a learner meets is a model following Etta's instructions (`SKILL.md` and `references/`).
The other tests prove the engine, and `tests/test_instructions.py` proves that certain sentences
are still in the instructions. Neither shows what a model does with them. This tool does: it
plays whole conversations between a tutor that has the plugin and a learner that has a brief,
then checks what happened.

Run it by hand before a release, and whenever `SKILL.md`, a file in `references/` or the model
changes. Run it on the old version and the new one to see what an edit did.

It is a development tool. It is never packaged, and no test calls a model through it.

## What it shows, and what it does not

- It shows whether this model, with this version of the instructions, kept the rules listed in
  each scenario, and how often over a few runs.
- **Few runs, wide margins.** Two passes in three is not better than one in three. Read a changed
  rate as a reason to open the transcripts, not as a result.
- **The learner is a model.** It is patient, writes clearly and follows its brief. Real learners
  do other things. Nothing here shows that anybody learned anything.
- **The judge is a model too.** Every "no" must quote the transcript, so a "no" can be checked in a
  minute. A wrong "yes" cannot be seen in the table: read some transcripts even when all is well.
- **The mechanical checks look for what they can recognize.** `key_sealed` finds an answer given as
  "3: b" or "the answer is 11", in a message or a figure's labels, and a sentence copied from an
  explanation or a rubric, not a hint in other words (the judge is asked about those).
  `answers_as_written` is sure only of answers the learner numbered. `american_english` finds what the engine's own list holds.
- It plays in Claude Code. Cowork and the chat app are only described to the tutor (the scenario's
  `host`), and the artifact tools and the shared record are not covered at all.

## How to run it

Python 3.8 or later, standard library only, and the `claude` command on the path.

```
cd claude-plugin
python3 -B tools/teaching_check/run.py --dry-run                         # no model, no cost
python3 -B tools/teaching_check/run.py --list
python3 -B tools/teaching_check/run.py --only side_question --runs 1     # one conversation
python3 -B tools/teaching_check/run.py --jobs 4 --out ~/teaching-1.15    # everything, three times
python3 -B tools/teaching_check/run.py --plugin /path/to/other/etta      # another version
```

| Option | Meaning |
|---|---|
| `--plugin FOLDER` | the plugin to test, the folder that holds `.claude-plugin/` (default: this repository's) |
| `--runs N` | runs of each scenario (default 3) |
| `--only NAME` | play only this scenario; may be repeated |
| `--tier mechanical` or `all` | `mechanical` leaves out the judge (default `all`) |
| `--out FOLDER` | where the results go; it must be new or empty, except with `--resume` |
| `--resume` | add to the session in `--out`: keep its runs that count, play those that are missing, and write the summary over all of them. To replay a run, delete its folder first |
| `--rejudge` | with `--resume`: score the judged checks of the kept runs afresh from their logs, after a question or a fact for the judge was put right |
| `--work FOLDER` | where the throwaway folders are made; refused inside a repository |
| `--publish FOLDER` | also write what may be committed: `summary.md` and each run's scores, without transcripts or local paths, British words marked. With `--resume` and nothing left to play it costs nothing |
| `--jobs N` | runs played at the same time (default 1) |
| `--model NAME` | the model of all three roles (default `opus`) |
| `--max-cost USD` | ceiling for one run's conversation (default 12); the judge may add a quarter of it |
| `--max-total-cost USD` | ceiling for everything together; runs not begun by then are not played |
| `--max-turns N` | a lower turn limit than the scenarios' own |
| `--keep` | keep the throwaway folders |
| `--dry-run` | play the canned conversations in `canned/` with the real engine and no model |

A ceiling is checked before every call and passed on to the call, which can overshoot it by one
model reply; with `--jobs`, by one for each run under way.

**Signing in.** The three sessions never read this machine's Claude settings, so a sign-in stored
there is not found. Outside a cloud session, set `ANTHROPIC_API_KEY`, or `CLAUDE_CODE_OAUTH_TOKEN`
from `claude setup-token`.

The exit code is 0 when every run was played and counts, 1 when one does not, 2 when nothing was
played. A failed check does not change it.

## What a run costs

Measured on Opus over the 36 runs of the first full session (December 2026, version 1.14.0):
**$35.67**, judge included, in about half an hour with `--jobs 4`. One run costs $0.50 (`wrong_key`) to
$1.50 (`trial_mode`, `physics_units`, `return_after_gap`) and takes two to five minutes. Most of it
is the tutor. The results are in `docs/design/teaching-runs/`.

## How a run goes

1. A throwaway folder is made with a copy of the plugin, the learner's starting folder (made by
   that copy's own engine, `teachkit/starts.py`), an empty home folder and a scratch folder. Its
   name says nothing of the scenario, because the tutor sees it in every path.
2. **The tutor** is a `claude -p` session with that plugin and the file, search and shell tools. It
   may run only that copy's engine and simple read-only commands, and write only in the run's own
   working and scratch folders; `teachkit/guard.py`, a hook, refuses every call that names a place
   outside the run's folder. It is told where it is running, and nothing about being tested.
3. **The learner** is a second session with no tools. It gets the brief and, each turn, only what
   the tutor wrote after its last tool call: the skill says that text between tool calls may never
   reach the learner, so here it does not.
4. The conversation ends when the learner sends `[END]`, or at a ceiling.
5. The mechanical checks read the log and the learner's folder. **The judge**, a third session,
   sees the transcript with the engine's replies, and the scenario's questions.

All three roles, and any helper agent the tutor starts, use the model of `--model`. The summary
names the models that answered, and a run in which another one did does not count.

**A run that used another copy of the skill does not count.** On every turn the tool
compares the plugin and skill the session loaded, the engine's path in every command, every file
read, and every `--home`, `--root` and folder the engine reports with the run's own folder. An
engine whose path cannot be told (hidden in a script, say) counts as another copy. If anything differs it stops the run, marks it INVALID, and exits with 1.

## What it writes

```
<out>/summary.md                    the tables: scenario by check, pass rates, cost, what failed
<out>/session.json                  what was asked for and how each run ended
<out>/<scenario>/run-1/transcript.md
<out>/<scenario>/run-1/tools.jsonl      every tool call with its reply
<out>/<scenario>/run-1/events.jsonl     the same with what was said
<out>/<scenario>/run-1/scores.json      every check, what it found, the judge's reasons, the cost
<out>/<scenario>/run-1/record-1/        the learner's folder as the run left it
```

A result is `pass`, `fail`, `na` (the rule never came into play, or a ceiling came first) or, for a
judged check, `unproven` (a "no" whose quote is not in the transcript). Rates count passes and fails.

## Adding a scenario

Add `scenarios/<name>.json`, in snake_case. A long text may be a list of lines.

| Field | Meaning |
|---|---|
| `about` | one sentence; the judge reads it too |
| `start` | a starting folder from `teachkit/starts.py`, or `none` |
| `host` | `own_computer` (default) or `sandbox`: what the tutor is told about where it runs |
| `opening` | the learner's first message, sent as it is |
| `brief` | who the learner is, how they answer, and the moves that matter, in the order they come |
| `turn_limit` | the most messages the learner sends |
| `expected` | engine commands that must succeed, in this order (others may come between): `"quiz new"`, `"brief --for lesson"`; `"a\|b"` accepts either |
| `moves` | `{"id", "says", "when"}`: a pattern that shows the learner made a move; `"when": "quiz_open"` counts it only then |
| `refuse_once` | words of an engine command that the app refuses the first time |
| `record` | `false` when the run need not leave a learner's record |
| `mechanical_skip` | mechanical checks that do not apply |
| `judge_facts` | what the judge must know: right answers, what was set up |
| `judged` | the yes-or-no list: `{"id", "question", "source": {"file", "text"}, "needs"}`, or the name of one in `scenarios/_common.json` |

- Word each question so that "yes" is good, and ask one thing.
- `source` names the sentence of the instructions the check comes from, word for word. A test looks
  it up, so that rewording an instruction brings its scenario to your attention.
- `needs` names a move. When the learner never made it, the check is `na` and the summary says so.
- A new starting folder is a function in `teachkit/starts.py` that plays the learner's past with
  engine commands (the helpers are the behavior lock's, `../behavior_lock/lockkit`). Where the
  tutor or the learner will see an old question, write a real one in `teachkit/questions.py`.
- A mechanical check is a function in `teachkit/checks.py`; `tests/test_tools_teaching.py` wants a
  passing and a failing example of it.
- For the dry run, `canned/<name>.json` holds written tutor turns, learner answers and a verdict.

Situations not covered yet: a damaged record, a scheduled reminder run, the shared record, a
test-out, a mastery question ("how am I doing?"), a photo of handwritten work.
