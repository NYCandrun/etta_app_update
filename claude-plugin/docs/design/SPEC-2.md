# Etta plugin: build spec, part 2 (full scope)

> **Read this first.** This document records decisions in the order they were made, so a
> rule stated here may have been changed by a later one. For what the engine does now, read
> `references/engine.md` (mastery, the review schedule, unlocking, the daily plan, XP), the
> description at the top of each module, and `docs/ARCHITECTURE.md`. Where this document and
> the tests differ, the tests are right.

> **Note (final integration).** The `exact` engine profile and both desktop-app imports
> (`import-astrolabe`, `import-etta`, the import map) were removed: the two desktop apps were
> prototypes with no users. The sections that described them are struck through below. There is
> now one engine, called simply "the engine" (its old profile name survives only inside a few
> function and constant names, such as `update_etta2` and `W_ACCURACY_ETTA2`, which are kept); a
> record that still carries `settings.engine_profile` loads and the field is ignored. The rule that concept and project ids never
> change subject or meaning stays (`TESTS/fixtures/legacy_ids.json`). Decisions taken at final
> integration are marked "(final)". Notes marked "after the pace study" come from a simulation
> study of how fast learners of different abilities progress: 300 simulated days on the real
> curriculum, at each daily goal, studying every day or four days a week, run to choose how the
> plan holds new material back for weak concepts and how it offers something new each week.

Part 1 (`SPEC.md`) produced a working engine. This part closes the gaps found by
(a) the scope audit of both apps (`audits/scope-audit.md`), (b) the build agents' own
reports, and (c) the comparison of the two apps' curricula. Where this document and
`SPEC.md` disagree, **this document wins**. Priority order is unchanged:
1 pedagogical quality, 2 an honest and durable learner record, 3 token efficiency.

The deliverable is a Claude plugin named `etta` that carries the `etta-tutor` skill.

## 0. Layout (final)

```
/home/user/etta_app_update/
  .claude-plugin/marketplace.json          marketplace entry, source ./claude-plugin/etta
  claude-plugin/
    etta/                                  THE PLUGIN (this folder is zipped)
      .claude-plugin/plugin.json
      commands/*.md   agents/*.md   README.md
      skills/etta-tutor/                   THE SKILL (also shipped alone as etta-tutor.skill)
        SKILL.md  references/*.md
        scripts/etta.py  scripts/ettalib/*.py
        data/curriculum/{index.json,<domain>.json}  data/placement.json
    tests/test_*.py                        run them all from claude-plugin/: python3 -B tools/check.py
    tools/build_curriculum.py  tools/curriculum_src/*.json  tools/package.py
    docs/design/...                        specs, research, audits
```
That is where everything ends up. **While part 2 is being built the files stay where part 1 put
them**, and they are moved at packaging time:
`SKILL` = `/home/user/etta_app_update/claude-plugin/etta/skills/etta-tutor`, `TESTS` = `/home/user/etta_app_update/claude-plugin/tests`,
`TOOLS` = `/home/user/etta_app_update/claude-plugin/tools`, docs in `/home/user/etta_app_update/claude-plugin/docs/design`,
plugin wrapper (commands, agents, README, manifest) already in `/home/user/etta_app_update/claude-plugin/etta`.
To make the move a one-line change, every test finds the skill through one helper,
`TESTS/_paths.py` (`SKILL_DIR`, `SCRIPTS_DIR`, `DATA_DIR`, `TOOLS_DIR`, `PLUGIN_DIR`, `CURRICULUM_SRC_DIR`,
`LEGACY_IDS`; each overridable by an environment variable of the same name prefixed `ETTA_`), and nothing
else in the tests or tools spells out a repository path.

Rules from part 1 still hold: Python 3.8 syntax, standard library only, no network, never
write inside the skill folder at runtime, every number in `constants.py` (the constants named
below are already there: import them, do not re-declare them), every actionable
failure is an `EttaError(code, message, fix)`, learner text never travels in argv, tests never
use the real clock. Each agent edits only the files it owns plus its own tests; everyone
keeps the whole suite green for the files they own and reports anything they could not do.
New state fields are additive and optional: a state written by part 1 code must still load.

## 1. Curriculum: owned by the plugin, revised

The owner asked for the findings of the independent curriculum audit
(`audits/curriculum-quality-audit.md`) to be fixed in the skill. So the curriculum is no longer a
verbatim copy of the older app's. Its source of truth is now

    TOOLS/curriculum_src/<domain>.json      (pretty-printed; the older app's file format, plus an
                                             optional per-concept "kind" and a per-domain "prerequisites" list)

seeded from the older app's 421 hand-authored concepts and 38 projects plus the newer app's missing
topics (these were staged in `TOOLS/additions` by the curriculum-union workflow; once they were merged
into `TOOLS/curriculum_src` that folder had no reader and it was removed, so a concept is now added or
changed only in `TOOLS/curriculum_src`), and then revised by the
curriculum-v2 workflow: missing topics added, prerequisite links corrected, wrong error patterns and
objectives fixed, overloaded concepts split, projects repaired and extended. One thing is guaranteed:
every concept id and project id ever published (the older app's 421 concept ids and 38 project ids
among them) still exists and still means the same topic ~~, so imports from either desktop app keep
working~~ (a test asserts that every id listed in `TESTS/fixtures/legacy_ids.json` is present, in the
same subject, and that the list holds every id the curriculum has, so a new id is added to the list in
the change that adds it and no line of the list is ever removed or edited). **The content is being revised while
part 2 is built: `TOOLS/curriculum_src` holds a frozen snapshot until the revised files replace it, so
code and tests must not hard-code counts, ids of new concepts, or anything else about the content
beyond what this section states. Read counts from `index.json`.**

`tools/build_curriculum.py --src TOOLS/curriculum_src --out SKILL/data/curriculum`:
- reads the source files as they are; canonical order = `DOMAIN_ORDER`, then module order, then the
  order of concepts inside the module in the file.
- concept records may carry `"kind"`: omitted for ordinary concepts, `"bridge"` or `"capstone"` otherwise.
  In `index.json` this is key `"k"` (omitted when ordinary).
- `index.json` domains gain `"prerequisites": [domain, ...]` (the subjects each subject builds on, from the
  source file) and `"capstone": "<id>"` (null when the subject has none).
- ~~copies `TOOLS/additions/etta_v1_map.json` to `SKILL/data/import/etta_v1_map.json` when it exists.~~
- `curriculum_id` = `constants.CURRICULUM_ID` ("etta-unified"), `version` = `CURRICULUM_VERSION` (~~4~~ ~~5~~ 6).
  (after the 1.14 audit) The number goes up by one in every release whose course differs from the one
  last published, and only then: the course was revised twice under the number 4, so no record got its
  `curriculum_upgrade` line. `TESTS/fixtures/curriculum_release.json` keeps one hash of the built course
  (the subject files and `placement.json`; `course_hash` in the build tool) for each version, and a test
  fails when the course changes under a version already listed.
- all part 1 validations apply (id patterns, duplicates, exactly-non-empty objectives and error patterns,
  tier 1..5, dangling prerequisite, cycle, project requiring an unknown concept), plus: at most one
  capstone per subject and nothing depends on a capstone; module ids unique and ordered.
  (final) Also: each subject's `"prerequisites"` must reach (directly or through the subjects it names)
  every EARLIER subject its concepts' prerequisites belong to; a link to a LATER subject (thermodynamics'
  quantum statistics on quantum mechanics) cannot be listed, is allowed, and is named in the build notes.
  (after the 1.14 audit) The build also holds every concept to the authoring conventions, which the
  run-time check does not ask for: exactly three learning objectives; at least three error patterns, each
  lowercase words joined by single underscores; nothing listed twice among a concept's prerequisites,
  objectives or error patterns; no title used twice in one subject. A field name the format does not
  know stops the build, except the source-only name `"notes"`, which is left out of the data and named
  in the build notes. `docs/CURRICULUM-AUTHORING.md` gives the conventions and their reasons.
- the build is deterministic, and a test asserts that the data in `SKILL/data` equals a fresh build from
  the source, so built data is never edited by hand.
- writes `SKILL/data/placement.json` from the table in the tool; **fails the build unless every seed set is
  prerequisite-closed** (every prerequisite of a seeded concept is itself seeded by that step or an earlier
  one) and no seed list names a Capstone module. Add `"seed_modules": ["alg_m12"]` to the `precalc_001`
  side probe so a learner who answers all six starts past algebra; ~~tests assert that 6/6 starts outside
  algebra and 0/6 starts at the first concept~~. (final) On the 550-concept content the tests assert
  instead: no outcome starts at a concept a passed probe's seed set covers, 0/6 starts at the first
  concept, and every rung's seeds are closed. Seeds follow what each probe is real evidence for; a
  concept no probe tests (complex numbers, the distance formula, induction) is never placed, and when the
  start is one the placement result says so (`start_untested: true`, "Placement does not test X, so
  we'll start there"). The revised content may move concepts between modules;
  the integrator re-checks this table against the final content. A seed step may also carry
  `"except": [ids]`: concepts inside its modules that the probe gives no evidence for (for example a
  topic added to an algebra module later); allowed only when no seeded concept depends on them.

`curriculum.py` additions: `kind(cid) -> "concept"|"bridge"|"capstone"`, `capstone(domain) -> id|None`,
`position(cid) -> int` (index in canonical order), `domain_prereqs(domain) -> list[str]`,
`meta()`/`concept()` include `kind`, `outline()` rows include `kind`. Anything that ordered by id must
order by `position`.

## 2. Engine

### 2.1 Mastery ~~(the default profile only; `exact` is untouched)~~
The app's "consistency" term is `1 - 4p(1-p)`, a function of accuracy alone; it made a clean
8/10 score 0.74 and left a passing learner locked out for days. The engine now uses
```
mastery = W_ACCURACY_ETTA2 * accuracy + W_TRANSFER_ETTA2 * transfer_accuracy      (0.75 / 0.25)
```
over the last `WINDOW` answers; `transfer_accuracy` falls back to `accuracy` when the window holds
fewer than `MIN_TRANSFER_ROWS` transfer answers; the result is capped at `MIN_EVIDENCE_CAP` while the
window holds fewer than `MIN_EVIDENCE_ROWS` answers; round to `MASTERY_DECIMALS` places before any
comparison with `GATE` (so 9/10 with one transfer miss is exactly 0.8 and clears).
Reference ladder the tests must assert (first standard quiz, two transfer questions): 10 of 10 gives
1.0; 9 of 10 gives 0.925, or 0.8 if the miss was a transfer question; 8 of 10 gives 0.85, or 0.725 with
one transfer miss; 7 of 10 gives 0.775. A perfect 4-question retry after that (with one fresh transfer
question when a transfer question was missed) lifts 0.725 to about 0.81 and 0.775 to about 0.84.
(version 1.20) Only a quiz that was not passed takes a completed concept away, and the next passed one gives
it back; and the second passed quiz in a row completes a concept that was never complete. After such a pass
mastery is at least `GATE` (`session.one_pass_completes`, used by `quizflow._update_concept` and by
`mastery.outlook`). Before, the learner
heard "a pass, but not complete yet" and the topics that build on the concept were locked: after a perfect
quiz, because the window forgets the oldest answers, and at every sitting after one bad day, when only the
question in a new setting was missed. The window itself is not changed, so a quiz that is not passed
afterward is worked out from all its answers. Measured with 75 simulated learners (weak, middling and
strong; three models of memory that do not read the engine's interval; 3 years each): a passed quiz took a
completed concept away 41 times a year and now never does; after 3 years 216 concepts are complete instead
of 202, with 6% fewer quizzes, and the chance of a right answer on them is 0.878 instead of 0.887. A softer
rule (a pass keeps completion unless its question in a new setting was missed) still took one away 15 times
a year. What it costs: a concept the learner gets right only 65% of the time, reviewed on mixed
sheets, where 2 of 3 is a pass, stands complete on 78% of days instead of 66%; and with more concepts at
exactly `GATE`, one slip of two on a monthly milestone takes one away about 4 times a year instead of 2.
These figures are from before the rule for the second pass was added. That rule came from playing the first
topic with the new-setting question missed each time: twelve passed reviews in twelve days, and still "not
complete yet", with nothing else open. What it did to the pace is in 2.3.
(version 1.22) A test-out asks 10 questions (6 to 10), and one passed with `TESTOUT_SLIPS` (1) wrong at most
completes its concept, whichever question it was (`quizflow._strong_testout`; the owner's decision). It
asked 8, so a pass with one new-setting question missed left the concept at 78%.
Sitting-level consistency is still visible to the tutor: each row keeps `recent`, the last
`RECENT_QUIZZES_KEPT` quizzes as `{"date","kind","percent"}`, newest first.

### 2.2 Scheduling
- `is_due`: attempts > 0 and (due is null or due <= today). `FORCE_REVIEW_DAYS` applies only when
  `due` is null; it no longer cuts a scheduled interval short, so 105- and 180-day intervals play out.
- Expert rule (the older app's, made honest): when a quiz on a concept with attempts >= 1 before this
  quiz is passed and mastery after is >= `EXPERT_MASTERY`, interval = max(interval, `EXPERT_MIN_INTERVAL_DAYS`).
  The review still happens; it is just pushed out. (final) Not when the learner said the quiz felt
  "hard": the ease still drops and the interval grows the ordinary way.
- Same-day guard unchanged. `update_etta2` also returns nothing new; `quizflow` maintains `recent`
  and `completed_on` (first date the concept is completed with attempts > 0).
- ~~Retry limit: at most `RETRIES_PER_DAY` retry quizzes per concept per local day (`E_RETRY_LIMIT`,
  fix: "come back tomorrow for the short review").~~ (final) The row keeps `"retries": {"date","n"}`,
  maintained by the quiz flow (restored on amend), since `recent` keeps only the newest quizzes;
  `retries` counts every same-day repeat. ~~The limit covers any second graded quiz on the same local
  day on a concept that is not complete, whatever its kind.~~
- (owner's decision, after the pace study) No daily limit on quizzes. Telling a learner who wants to
  keep going to stop is bad teaching, so a learner may try again as often as they like.
  `E_RETRY_LIMIT` and `RETRIES_PER_DAY` are gone, and so is every refusal of a quiz for being one too
  many today. The plan still offers `RETRIES_OFFERED_PER_DAY` (1) short retry a day (`retry.available`,
  `next_up`, `resume`), read from `retries`; it is an offer, not a limit. What protects the record
  stays:
  - every quiz needs fresh questions (`E_STALE_QUIZ`). The guard now also refuses questions from any
    quiz on the concept recorded on the learner's local today, not only from the last quiz and the last
    test-out, since a learner may take several in a day (`store.quiz_ids_on` lists the quizzes
    recorded that day, including one opened on an earlier day and recorded after midnight). On a later day
    the concept's last six quizzes (`QUIZ_IDS_KEPT`, the row's `quiz_ids`) and its last test-out count
    (once only the last quiz did); after 1.14 `quiz new` warns, naming the files, when one of those
    records is not in the folder, since the questions were then not compared with it;
  - the same-day guard: a second quiz on one day never pushes the review out, a second pass that day
    does not add to the pass streak, and a concept completed on a same-day retry still comes back the
    next day;
  - the one-a-day limit on test-outs (`E_TESTOUT_LIMIT`), which protects the credit for whole stretches
    of the curriculum from guessing.

  Advice in place of a lock: when a concept's two newest quizzes were both missed on the learner's
  local today, its brief (for a lesson, an explanation, a quiz, a review or a retry) carries
  `plan.missed_twice_today` and a note. The note says that a third miss in a row usually means the
  explanation is not landing, tells the tutor to suggest re-teaching from a different angle (the next
  rung of the explanation ladder), a break, or switching to another topic for a while, and leaves the
  choice to the learner: another quiz now is allowed, with fresh questions. A milestone does not count
  as a miss, and a mixed-sheet share counts by its own `passed` mark. The advice also comes at once,
  in the result of the quiz that is the second miss: it carries `missed_twice_today: true`, and its
  `say` suggests a different angle, a break or something else for a while, and leaves the choice to
  the learner (`session.missed_twice_today` decides both). No result's `say` implies the learner has
  to stop for the day: the review that comes back later is mentioned as well as the retry or another
  quiz now, never instead of it.
- (final) Same-day streak: a second pass on the same day does not add to the pass streak
  (`streak = max(1, old)`), so cramming cannot earn an "easy" later.
- (final) Early review: a review taken before its due date grows from the part of the interval that
  has actually passed (`due - interval` to today, at least `INTERVAL_MIN`), not from the whole stored
  interval, and never gets the expert push (that applies only on or after the due date). A second quiz
  on the same day keeps the stored interval; the same-day guard rules there. A pass before the due
  date never brings the next review sooner than it already was: the interval is at least the days left
  to the old date. Not when the learner said the quiz felt hard or finished the lesson again on a day
  after the last quiz (both say the concept had faded), nor on a placed concept's first quiz (its date
  is an estimate, not a wait a quiz earned). "After the last quiz" means before the quiz being graded:
  a lesson finished again after the day of that quiz does not count when the quiz is graded again
  (`quiz amend`). (final, the 1.14 audit) A quiz before the due date that is not a pass never moves
  the review later: a near miss gives half the days held, or the days left to the old date when that
  is fewer (20 days before the end of a 180-day interval, half the 160 days held would have been 80).
  The halving itself stays, the owner's decision: on its due date a near miss on a concept held 180
  days comes back after 90.
- (final) Mixed-share pass: a concept's share of a mixed sheet passes with at most `MIXED_SHARE_SLIPS`
  (1) wrong when it has at least `MIXED_SHARE_MIN_QUESTIONS` (3) questions; a shorter share must be all
  right (`sm2.share_passed`). A share that slipped is scheduled "good", never "easy". Its `recent`
  entry records `"passed"`, so the next plan does not price it as a refresh, and `say` names the slip.
- ~~(final) Milestone slip: anything wrong on a milestone sets the interval to `INTERVAL_MIN` as well as
  bringing the concept back tomorrow, so the review that follows grows from the day it really waited.
  A reset was chosen over halving: it is the cautious choice, at the cost that a long-held concept
  rebuilds its interval from 1 day.~~
- (final, the owner's decision) Milestone slip, proportionate: anything wrong on a concept's milestone
  share lowers the ease by `MILESTONE_EASE_DOWN` as before and multiplies the interval by
  `MILESTONE_SLIP_INTERVAL_FACTOR` (0.5, so halved), never below `INTERVAL_MIN`. The review comes that
  many days after the milestone, or on the date it was already due if that is sooner (a milestone never
  pushes a review out), and never before tomorrow. Why: one wrong answer in two questions is weak
  evidence, and the reset cost learners who take the milestone a share of their concepts. Measured with
  the shipped simulation and a learner who takes the milestone whenever the plan counts it (one probe
  learner, the rest of the engine unchanged), the 80%-right learner completes in 300 days, under the
  reset and under halving, on the usual seed: 63 and 64 at 15 minutes every day, 39 and 45 at 15 four
  days a week, 107 and 106 at 30 every day, 52 and 55 at 30 four days a week. Averaged over five seeds:
  59.0 and 64.8, 36.6 and 43.0, 101.8 and 103.2, 48.8 and 52.6 (a learner who never takes the
  milestone: 68.0, 49.2, 115.8 and 58.6). Under the reset that learner had a review wait four sittings
  in 3 of the 20 runs, breaking the three-sitting promise; under halving no run did. The always-right
  learner never slips, so its days to finish are the same under both rules: 1099 at 15 every day, 2644
  at 15 four days a week, 635 at 30 every day, 1396 at 30 four days a week (without the milestone:
  1074, 2707, 660 and 1426). Taking the milestone still gives that learner a three-sitting wait at 15
  minutes four days a week, under either rule; the shipped simulation, whose learner does not take the
  milestone, keeps every promise. The milestone stays optional and never displaces new material.
- (after the outside audit) A milestone that leaves a concept under the gate: the milestone's answers
  count toward mastery (3.4), so on a concept that was only just complete they can leave mastery under
  `GATE`. The concept is then no longer complete and whatever rests on it and is not yet begun locks
  again. Under the halving rule alone it stayed away for half its interval (15 days for a concept on a
  30-day interval) with those topics locked all that time. So the rule every other quiz follows applies
  here too, above the two milestone rules: while mastery is under the gate the concept comes back the
  next day, with its interval at `INTERVAL_MIN` (the last step of `sm2.update_milestone`). ~~It holds
  whatever the two answers were: rarely, two right answers push two older right answers in a new setting
  out of the window and lower mastery.~~ (version 1.20: two right answers are a pass, and keep it; 2.1) A
  concept that stays complete after a slip keeps the halved interval, as before. `say` says the concept is no longer
  complete, with its mastery ("Needs another look: X (1 of 2; no longer complete: mastery 75%, under
  the 80% it needs; back tomorrow)"), and names
  the topics that wait again. Not measured with the probe learner above: the rule touches only a
  concept the milestone takes under the gate.

### 2.3 Session building
Minutes: review `REVIEW_MINUTES`; review with `refresh` true (last quiz on it was not a pass)
`REFRESH_MINUTES`; `relearn` (mastery < `BAND_LOW`: re-teach from the recorded mistakes, then quiz)
`RELEARN_MINUTES`; new concept `NEW_MINUTES`; `continue` with the lesson already done `QUIZ_MINUTES`.

Due items sort by (aged first, blocking first, effective mastery ascending, canonical position),
where aged = overdue by `AGED_REVIEW_DAYS` or more. (final, after the pace study) Overdue reviews are
served in order of how long they have waited. Urgent items (aged, or already due at the last sitting)
come first, ordered among themselves by days waited, longest first: days since the review date, or,
for a quizzed concept with no review date, days since its last good quiz. Ties fall back to the rest
of the key (holding back unstarted work, then the most faded, then course position). Reviews that are
not urgent keep the old order. Why: ordered by mastery alone, a completed concept could wait behind
concepts under the gate that come back every day (one simulated run had a 9-sitting wait).

```
goal = minutes or settings.daily_goal_minutes ; half = goal // 2
catch_up = n_due > 0 and (days_away >= CATCHUP_AWAY_DAYS or total due minutes > goal + half)   # (final) see below
catch_up:   take due items in order while the running total <= goal (always at least one); no new items
otherwise:  take due items while the total <= half (always at least one when anything is due),
            then keep taking AGED items while the total <= goal;
            new_slots = min(settings.new_concepts_per_session, (goal - review total) // NEW_MINUTES);
            if new_slots == 0 and review total <= half and a new candidate exists: new_slots = 1
```
The engine owner may tune this rule, but these properties are tests, for goals 15/30/45/60, studying
daily and four days a week, for an always-right learner and for an 80%-right learner, simulated over
at least 300 days on the real curriculum: (a) no due review waits more than two sittings (three for
the 80% learner) after first becoming due; (b) a sitting with anything due always serves at least one
review; (c) the always-right learner finishes the whole curriculum; (d) estimated minutes never exceed
goal + NEW_MINUTES; (e) nothing the learner has started ever shows as locked.
(final, after the pace study) The simulation records a mixed-sheet share the way the quiz flow does,
with its `passed` mark (`sm2.share_passed`), so a share passed with one slip is not mistaken for a
miss. Re-measured on the final engine with the test's own `simulate` (one run per configuration), the
always-right learner finishes all 550 concepts in 365 days at 60 minutes every day, 660 at 30 every
day, 1074 at 15 every day, 1426 at 30 minutes four days a week and 2707 at 15 four days a week, the
same as before the weekly rule, the new review order and the milestone pricing. The 80%-right learner,
who never forgets between sittings, completes in 300 days: 71 concepts at 15 minutes every day, 48 at
15 four days a week, 115 at 30 every day, 67 at 30 four days a week, 149 at 45 every day, 75 at 45
four days a week, 173 at 60 every day and 85 at 60 four days a week (with the consolidation throttle's
corrected count, below, the four-days-a-week figures of the same runs are 44, 64, 87 and 98). onboarding.md quotes the
always-right figures and three of the 80%-right ones. Its range for real learners ("roughly 5 to 80
concepts in the first 300 days at 30 minutes") comes from the pace study's learners who improve
gradually or struggle and who forget between sittings; re-run on the final engine they completed 4 to
79 concepts across runs (5.3 to 76 on average per configuration), so the range stands.
(final, the 1.14 audit) The pace study's code was never in the repository, so that range could not be
derived again. `tests/test_engine_simulation.py` now has two forgetting learners of its own, under a
stated assumption about forgetting (class `ForgettingLearners`), and holds each end of the range to
their runs; the range itself is unchanged. The same audit added a learner who starts with a subject
placed (class `PlacedLearner`), the only kind of learner the rules about checks apply to. That learner
showed that property (d) does not always hold: at a 15-minute goal a plan that holds a check can be up
to `REVIEW_MINUTES` longer than goal + `NEW_MINUTES`. Which rule gives way is not decided, and nothing
was changed. `docs/design/PLAN.md` has the plan's rules as one table (it is `session.PLAN_RULES`), that
contradiction (section 3) and what each simulated learner pins (section 4).
(version 1.20) `session.SIMULATED_PACE` was read again on the finished engine, since a passed quiz no longer
takes a completed concept away, and the second one in a row completes it (2.1): the 80%-right learner now
completes 100, 58, 154, 87, 214, 126, 254 and 145 concepts in the order above. The table holds means over five
seeds, rounded to 5. The range for learners who forget is no longer told: `pace()` says that people forget and
complete fewer. (version 1.22) The simulated figures have a field of their own, `pace["how_long"]`, for a
learner who asks; `say` holds only what the route is. (version 1.23) Only the reply of `progress` carries it
(`how_long()`): `init` and `set` gave it too, and a learner who only named a goal was told it.

New candidates: "continue" items first, then order by (path rank, domain rank, canonical position).
Path rank is 0 for every concept when `settings.route == "full"` (the default: the whole curriculum in
order, as both apps did), and when `route == "direct"` it is 0 for concepts in `closure(target)` and 1
for the rest (shortest route to the target first, everything else afterward). (version 1.22) On the direct
route the target subject's own open concepts come before the others, so a learner meets the subject they
came for as soon as something in it is open; before, course order put a later subject's topics after
every earlier subject's. An objective may therefore lean on nothing but its prerequisites, and ten links
that course order had covered for were added (course version 7).

(version 1.23, the owner's decision) Course order is the default, and a learner may leave it for good, not for one
topic only. With `route == "jump"` the target subject's concepts are all open, in its own order, ahead of what
they rest on: the plan goes on from the one whose lesson was begun last, and the ones passed over come after
the last; what the subject rests on comes afterward. `next <concept> --skip-prerequisites` opens one locked
concept in the same way for a coming sitting (`"skip_prerequisites": true` on the request). Both are
`_View.wanted_now`, and `locked_by` reads it, so the plan, the brief, `lesson start` and `quiz new` agree. Such a
concept needs no check first, its item's `why` names what is not held, `lesson start` still replies with
`skipped_prerequisites`, and nothing skipped is marked as known. Reviews, catch-up and consolidation are as on
the other routes; when they leave the plan with nothing new, `next_new` names the lesson that comes next, which
the learner may start all the same. In course order, `go_on` (in the plan and in a quiz's result) names the next
topic of a later subject the learner last had a lesson in, so that work ahead is not lost sight of when no route was
set for it. `path()` says which concepts count toward the target on each route: on the
jump route, the subject's own.

`build()` result additions: `"goal_minutes"`, `"over_goal_by"` (0 when it fits), items carry
`"kind": "review"|"relearn"|"continue"|"new"` and reviews `"refresh": bool`;
`"mixed_option": {"concepts":[ids],"est_minutes":n}` when `MIXED_MIN_DUE` or more plain reviews were
selected (see 3.4); `"milestone": {"due": true, "last": date|null}` when a monthly milestone review is due.
(final, after the pace study) The milestone is priced: `"milestone"` also carries `"est_minutes"`
(`MILESTONE_MINUTES_PER_CONCEPT` per concept it would cover) and `"counted"`. It is counted in
`estimated_minutes` when the total stays within goal + `NEW_MINUTES`; nothing in the queue gives way
for it. When it does not fit, `counted` is false: the tutor offers it as an extra, with its minutes
said, or for a later sitting, and it stays due. The simulation's learner still does not take it. A
probe learner who takes it whenever it is counted breaks the promise that no review waits more than
two sittings (property (a) above) for the always-right learner at 15 minutes four days a week (a wait
of 3), and the 80% learner completes fewer concepts in 300 days in
7 of 8 daily and four-days-a-week configurations (7 to 22% fewer, one seed each). Part of that loss
comes from the slip rule: a slip on a two-question share brought a completed concept back the next day
with its interval reset to 1; with a slip changing the ease only, that learner completed more concepts
in every configuration, though still fewer than without milestones in 6 of 8. Taking the
milestone in place of a new concept slows the always-right learner at 15 and 30 minutes by up to a
tenth. (final, the owner's decision) The slip now halves the interval instead of resetting it (2.2,
with the measured effect), and the milestone stays optional and never displaces new material.
Modes: `first_run`, `normal`, `catch_up`, `all_caught_up`, `maintenance` (everything completed, reviews
due - sized by the rules above), `finished` (everything completed, nothing due).
`build(..., domain=D)` / `next_up(..., domain=D)`: restrict NEW candidates to subject D (reviews unchanged).

`struggling()`: flag when the window holds `STRUGGLE_MIN_ANSWERS` or more answers, mastery <
`STRUGGLE_MAX_MASTERY` and streak == 0 ~~(exact profile: `STRUGGLE_MIN_ANSWERS_EXACT`)~~.
(final, the 1.14 audit; the owner's decision: advice only) A second reason, a plateau, for the learner who
stays between the bands on one concept: `PLATEAU_MIN_QUIZZES` quizzes or more on a concept under the gate
and never completed (`completed_on` unset), with `PLATEAU_MIN_ANSWERS` answers or more in the window. Since 1.20
a concept completed once counts too, however few quizzes it has had, when its last ones (`recent`, milestones left out) hold misses on
`PLATEAU_MISSED_DAYS` different days: days, because a review and its retry both missed are one bad day.
The same `struggle` object then carries `"reason": "plateau"` and `"quizzes"`; `references/teaching.md`
says what the tutor does. The plan does not change: the gate, the review and the weekly new-concept rule
are as they were, and whether a plateaued concept's review should ever give way is left until real
learners have been observed.
`resume(state, cur, today, profile) -> dict|None`: the thing to pick up, in this order: a pending quiz;
the most recent lesson started or done with no recorded quiz; the most recently quizzed concept that is
not completed (reason says whether a retry is still available today, and when its due review is not in
today's plan). `{"id","title","reason"}`.

Curriculum upgrades: a concept ~~with attempts > 0~~ the learner has started (attempts > 0, or a lesson
begun: any recorded activity, final) is never shown as locked ~~in either profile~~, whatever
prerequisites a newer curriculum adds, and a begun lesson stays a "continue" candidate; unknown ids in
state are kept and ignored.

(final) Continue items: the throttles (half the goal for reviews, consolidation, catch-up) limit NEW
concepts only. The first lesson begun and not yet quizzed always keeps its slot, in every mode, its
minutes set aside before the reviews and priced like a review that has waited, so the plan may run to
goal + `NEW_MINUTES` (property (d) still holds). `next_up` is never null while the learner has something
to do: after today's plan it names an open retry, else the not-yet-held concept that comes back soonest
(`"kind": "relearn"|"review"`, `"on": date`).

(final) Consolidation throttle: `consolidate` is true, and no new concept is offered (a begun lesson
still keeps its slot), when the expected review load of weak concepts exceeds `half`: the sum over
quizzed concepts of their review minutes times min(1, (7 / `settings.days_per_week`) / interval), the
share of the learner's sittings the concept is due at. ~~The sum of review minutes / interval, times
7 / `settings.days_per_week`.~~ (final, the owner's decision in the 1.14 audit) That earlier count
weighed a concept that comes back daily as if it were reviewed on every calendar day between two
sittings, when it is reviewed once a sitting: at 30 minutes four days a week one failed quiz (a
10-minute refresh, counted as 17.5) stopped all new material. Studying every day, the two counts are
the same. Measured with the test's `simulate` over 300 days, six seeds each, the 80%-right learner at
four days a week completes on average 45 concepts at 15 minutes (43 before), 66 at 30 (58), 83 at 45
(75) and 95 at 60 (84); twice a week 17 (21), 29 (31), 40 (36) and 48 (37); once a week 7 (6), 11 (10),
14 (13) and 18 (17); the always-right learner and every-day learners are unchanged, and all five
properties hold in every run. `session.SIMULATED_PACE` was refreshed from the runs the tests use. A concept
counts as weak unless its mastery is >= `EXPERT_MASTERY` or its last quiz passed (`last_quiz_passed`,
a mixed share by its own `passed`) with mastery >= `THROTTLE_HELD_MASTERY` (0.75). A concept passed
comfortably is consolidated; the throttle exists for genuinely weak ones. Counting every concept below
`EXPERT_MASTERY` (as shipped) throttled a learner who answers 90% right, settling near 0.875, on half or
more of their sittings though they passed their reviews, and left 10 to 47% of the goal unused. A
300-day simulation study on the real curriculum chose this rule over counting only mastery < `BAND_LOW`
and over no throttle: those two broke the two-sitting promise (property (a)) at 15 and 30 minutes,
with waits of 4 to 9 sittings, while this rule keeps all five properties in every configuration and gives daily and stronger learners 1.1 to
1.4 times the concepts.

(final, the owner's decision after the pace study) Something new every week: while the consolidation
throttle holds new material back (never in catch-up) and no lesson is begun, the plan keeps one new
concept (`"weekly_new": id`, in the slot a begun lesson would have; its `why` says why it was added)
when (1) no lesson was started or finished in the last `WEEKLY_NEW_AFTER_DAYS` days; (2) the recent
quizzes mostly pass: at least `WEEKLY_NEW_PASS_SHARE` of at least `WEEKLY_NEW_MIN_QUIZZES` quizzes,
reading each concept's `recent` (the newest `RECENT_QUIZZES_KEPT`) for those of the last
`WEEKLY_NEW_AFTER_DAYS` days, of kinds standard, review, mixed, retry and check (a mixed share by its
`passed`); (3) every urgent review fits beside it, with its check when it needs one, within goal +
`NEW_MINUTES`, and a check is still allowed today when it needs one. The new concept still needs
mastery `GATE` like any other. Why: learners who improve gradually saw a new concept in only 11 to 17%
of sittings, because a concept just met comes back daily until it reaches the gate; the rule gives
learners on 15 minutes a day about 13 to 18% more concepts in 300 days and shortens the longest wait for
something new by a few days, with no change to what counts as held. What it costs: some due reviews
that have not yet waited move to the next sitting, and the pass test reads all the learner's work: the
weak concepts that hold new material back were passing only about half the time when it fired.
So the `why` of the new item ends "added although weaker topics are still settling: nothing new for
7 days, and most recent quizzes across all topics are passing", and the instructions have the tutor
tell the learner just that: a week has passed with nothing new and most of their recent quizzes pass,
so one new topic comes in; the topics still settling stay in their reviews; and the new one must be
mastered like any other. Milestones, placement and test-outs do not count toward the pass test. In
the shipped simulation the rule fires for the 80%-right learner on 13 of 300 sittings at 15 minutes
every day, 17 of 172 at 30 minutes four days a week and 9 of 300 at 30 minutes every day.
(final, the owner's decision) The rule is steady through the day: it decides from the record as it
stood at the start of the learner's local day, so a plan that starts with nothing new does not gain a
new concept after the first review is recorded (the final check saw exactly that), and one that offers
a new concept does not take it back. Condition (2) reads only quizzes dated before today, in the
`WEEKLY_NEW_AFTER_DAYS` days before today. Because `recent` keeps only the newest quizzes, a quiz today
could push an older one out; so the first time that happens on a day, `session.push_recent` keeps the
list as it stood (`"recent_at_day_start": {"date", "recent"}` on the row, restored on amend), and
`session.recent_before` reads it for the rest of that day. Condition (1) already held all day: a lesson
started or finished today counts, since the day's new material has then come in, and a lesson begun
keeps its slot anyway.

(final) Catch-up: `catch_up = n_due > 0 and ((days_away >= CATCHUP_AWAY_DAYS and due minutes > half)
or due minutes > goal + half)`. Time away alone is no backlog: a learner keeping a weekly rhythm with a
review or two due gets an ordinary sitting. The simulation also covers two days a week and one, where
for the always-right learner at goal 30 or more no sitting is catch-up and each offers a new concept.
(final, version 1.20) `CATCHUP_AWAY_DAYS` is 10. At 7 whoever studies once a week was away at every sitting,
so any week with more than half a goal of reviews was catch-up: 39 to 57% of the sittings of learners who
forget, simulated over two years with a day early or late now and then; at 10 it is 7 to 15%, they know as
many topics or 2 to 4 more, and no review waits longer than two sittings.

(final, version 1.20) A time named for today (`session --minutes`) is all the time there is, where the daily
goal is a usual size that a plan may pass: no plan for a named time runs more than `NAMED_TIME_SLACK` over
it. New material that does not fit leaves its quiz for the next sitting, or waits, and when the plan holds
nothing new the reviews go on while they fit. The quiz of a finished lesson comes before the reviews when it
fits alone and not beside them: with a review due every day it waited day after day. The reviews that still fit beside it come too. Before, `--minutes 10` could give 36 minutes. An item is never
cut: when the first one alone is longer (`too_short`), the plan holds it.

(final) Allowance for the next due review: when nothing new is on offer (no begun lesson and no new
candidate) and the chosen reviews take at most `half`, the next due review is taken as well if the total
stays within goal + `REVIEW_MINUTES`, so a short sitting with nothing new is not cut to one review.

(final) Checks in the plan (see 3.6): checks already recorded on the learner's local today count
against `CHECKS_PER_SESSION`, so it is a daily limit. A new concept is never offered without its
check: when the check and the concept do not both fit, the check comes alone (`"alone": true`, its
reason naming the concept that follows at the next sitting), counted with the reviews, and the concept
waits; when today's check is used, the concept waits for the next day. A lesson begun before its check
(a `continue` item) gets the check immediately before it. (after the outside audit) When today's check
is already used on another concept, the begun lesson still keeps its slot, as it does in every mode,
and its `why` says so: "lesson already started; P is placed and not yet checked, and today's check is
used: give a quick spoken check first". The check by quiz comes before it at the next day's sitting.

## 3. Quiz flow, grading

### 3.1 After every recorded quiz the learner knows where they stand
`record` result additions:
```
"gate": {"cleared": bool, "newly": bool, "mastery": x, "why": "one short sentence when not cleared"},
"retry": {"available": bool, "needs_transfer": bool, "n": 4}     # available when the concept is not completed and today's retry is unused
"credited": {"n": 147, "by_domain": {...}}                       # test-out only: what was placed as unverified
"taken_back": {"n": 60, "kept": 0}                               # amend only: a passed test-out corrected into a fail (3.5)
"projects_unlocked": [{"id","title"}], "badges": [...], "removed": ["pending/quiz.json"]
```
`say` must be true to the gate: a pass that does not complete the concept offers the short retry now or
the review tomorrow; it never says "nothing to do".
Each stored mistake gains `"transfer": bool`. `to_judge` items carry `"misconception"` when the answer
matched a `common_wrong` entry.

### 3.2 Numeric tolerance
`fill_in_blank` questions may carry `"tolerance": t` (relative, 0 < t <= `TOLERANCE_MAX`).
`mathq.compare(answer, accepted, tolerance=None)`: when both sides evaluate, "correct" if
`abs(a-b) <= tolerance*abs(b)` (`mathq.within_tolerance`: no absolute floor, which would accept 0
for a small constant), or by the part 1 exact rule when tolerance is None. (As first written the
allowance was `max(tolerance*abs(b), tolerance)`; that floor accepted 0 for G = 6.67e-11 and was
removed. A key of exactly 0 therefore has no allowance: a tiny nonzero answer to it is neither
accepted nor marked wrong but comes back "uncertain", for the tutor to judge.)
quizschema warns when a subject in phase 3 or 4 has a numeric blank with no tolerance, and, in any
subject, when a prompt names a rounding and its key, rounded that way, would not be accepted.

### 3.3 Figures in questions
A question may carry `"chart": {etta-chart spec}`. quizschema validates it with `chart.parse_spec`
(the part 1 ban on fenced `etta-chart` blocks inside prompt text stays). `quiz new` renders each to
`charts/<quiz_id>-<qid>.svg` and adds `"figure": {"path","table"}` to that question's public view and
to the report. This is what makes graph-reading questions possible.

### 3.4 Mixed sheets: interleaved review and the monthly milestone
New kinds in `QUIZ_KINDS`: `mixed` and `milestone`. Every question carries `concept_id`.
- `quizflow.plan(home, state, cur, kind, now) -> dict`: the engine chooses the concepts.
  mixed: today's selected plain reviews, at most `MIXED_MAX_CONCEPTS`, needs at least `MIXED_MIN_DUE`
  (`E_NOT_ENOUGH_DUE` otherwise); `MIXED_QUESTIONS_PER_CONCEPT` questions each.
  (after the outside audit) `plan` reads the plan for the daily goal, but the tutor may have offered the
  sheet from `session --minutes N` or `session --domain D`, whose time for reviews differs. So when the
  daily plan selects fewer than `MIXED_MIN_DUE`, the sheet is made of the plain reviews due today in
  plan order (`session.plain_due`), at most `MIXED_MAX_CONCEPTS`. The plain reviews of any plan for
  today are a leading part of that list, so a sheet that `session` offered is never refused;
  `E_NOT_ENOUGH_DUE` now means that fewer than `MIXED_MIN_DUE` plain reviews are due today at all, and
  its message gives that number.
  milestone: needs `MILESTONE_MIN_COMPLETED` completed-and-attempted concepts and no milestone in the
  last `MILESTONE_EVERY_DAYS` days (`E_MILESTONE_NOT_DUE`); picks at most `MILESTONE_MAX_CONCEPTS`:
  the oldest-reviewed concept of every subject touched, then the oldest-reviewed overall;
  `MILESTONE_QUESTIONS_PER_CONCEPT` each. Returns per concept `{"id","title","objectives","error_patterns",
  "mistakes" (newest one not settled)}` plus the question counts. The plan is stored in the pending file so `new`
  can check the sheet against it.
- `new` (no CONCEPT argument): every question's `concept_id` must be in the plan, each planned concept
  must have 2 to 4 questions (milestone: 1 to 3).
- `record`, per concept in the sheet: push its answers to its window, recompute mastery, save mistakes.
  mixed: schedule with `update_etta2` on that concept's own n_correct/n_total; review XP rules apply.
  milestone: all right raises the ease by `MILESTONE_EASE_UP` (capped) and leaves the due date alone
  ((version 1.20) a review already due moves to tomorrow, or the plan would ask about the concept again the
  same day); anything wrong lowers the ease by `MILESTONE_EASE_DOWN` (floored) and (final) halves the interval
  (2.2); `attempts` unchanged; one award of
  `MILESTONE_XP`; `state["milestones"] = {"last": date, "count": n}`.
  (final) A mixed share passes with one slip on 3 or more questions, and a milestone slip halves the
  interval, never below `INTERVAL_MIN` (both in 2.2). A milestone needs `MILESTONE_MIN_COMPLETED` concepts
  completed by a quiz: placed concepts do not count.
  (after the outside audit) A milestone that leaves a concept's mastery under the gate brings it back
  the next day, and `say` says that it is no longer complete (2.2).
  The stored quiz record keeps every touched concept's before/after row so `amend` works.
- ~~Under the `exact` profile both kinds are refused (`E_NOT_IN_PROFILE`).~~
- (final) The stored plan never vanishes silently: `quiz status` reports it (`pending: true`,
  `phase: "planned"`, `quiz_id: null`, `plan: {kind, date, concepts}`, `stale: true` once its day has
  passed). Any other `quiz new` replaces it and says so (`plan_replaced` and a warning); a second
  `quiz plan` that chooses differently also reports `plan_replaced`. Replacing rather than refusing:
  the plan is the engine's choice for today and `quiz plan` can always make it again, while a refusal
  would block a quiz the day's plan may itself ask for.

### 3.5 Placement and test-out
- Placement may be taken later: `quiz new --kind placement` is allowed when placement was skipped or
  never taken (additive: it only seeds concepts with attempts == 0 that are not already seeded);
  `E_ALREADY_PLACED` only after a real placement was recorded.
- (version 1.20) One missed rung does not end the ladder when the last rung and one more harder answer (a rung or a
  side probe) are right: the whole ladder counts (`rung`), and the topic answered wrong is left out, so it is
  the first lesson. Before, one slip on the first question threw all the right answers above it away and started
  the learner at the first topic. The side probes need not both be right: someone who knows algebra and has
  forgotten trigonometry slips as often as anyone. A probe answered wrong is never seeded, whatever covers it.
- (version 1.20) Setup counts as finished once a lesson or a quiz is on record, with or without a placement or a
  skip (`session.onboarded`): the plan, `first_run` and the dashboard follow that. Before, a learner taught
  the first topic without either command got an empty plan for good, its reviews included.
- Subject test-out: a test-out quiz on a subject's capstone, when passed, places the whole subject and
  everything beneath it (its ancestors) as unverified - the way in for a learner who starts above algebra.
  (version 1.20) It also places the earlier of algebra, trigonometry and precalculus whole
  (`placement.SCHOOL_SUBJECTS`): what calculus happens not to use of them (the law of sines, vectors) held up
  every later subject and sent a learner who had passed calculus back to algebra. One whose own capstone
  test-out was taken and not passed is not placed whole. The same is not done for
  calculus and up, where a pass is no evidence for what its subject does not use. And it places no topic whose
  own question was answered wrong, in this test-out or an earlier one that passed (`placement.missed_in`, from
  the mistakes kept on the rows): the topic stays unplaced, the plan teaches it, and `say` names it. From then on
  no reply offers that subject's test-out for it (`session.subject_testout`): it has been taken.
  The test-out brief for a capstone lists the subject's module titles and asks for questions that sample
  across them (use the kind's maximum length).
- (version 1.20) A lesson request leaves the list when its concept is placed (`placement.mark`): the learner has
  shown since that they know it.
- `brief`: `profile.placement = {"rung","correct","total"}` when a placement was recorded; retry plan is
  `{"targeted":3,"transfer":1}` when the last quiz had a transfer miss, else `{"targeted":4}`; lesson plan
  for a `relearn` item sets `"relearn": true`; capstone lesson plan sets `"capstone": true` with the
  module titles; `learner.recent` = the row's `recent`,
  each entry of a quiz on this concept alone with its `score` ("8 of 10"), when its record is found (version
  1.20).
- (final) Test-out daily limit: at most `TESTOUTS_PER_DAY` (1) test-outs per concept per local day
  (`E_TESTOUT_LIMIT`, fix: learn it with a lesson, or test out tomorrow with fresh questions).
  (final, the 1.14 audit; the owner's decisions) Two additions. A growing wait: after a test-out on a
  concept that is not passed, the next one opens `TESTOUT_WAIT_DAYS` later, 1 day after the first, 3
  after the second, 7 from the third on, because a daily retake of a subject's test-out passes by
  chance within a week or two. No field is added: while a concept has never been quizzed its `quiz_ids`
  are exactly the test-outs that did not become a quiz and `testouts.date` is the day of the last one
  (`session.testout_reopens`, asked by the `E_LOCKED` fix and, with the day's limit, by
  `session.testout_waits`: the one function `quiz new` refuses on, the plan for a requested test-out
  follows, and the reply to a test-out that was not passed names, so the day it promises is the day
  `quiz new` takes one). And an evidence floor: a test-out left with fewer counted answers than the fewest
  a test-out may ask (6), because questions were set aside (as repeats or, since 1.15, for a wrong
  key), is not a pass however many were right, at first grading, after an amendment and in a
  replay alike; that sitting is kept in
  `last_testout` and, from 1.16, in the row's `short_testouts` (the newest six such test-outs), never in
  `quiz_ids` or the day's count, so it neither counts against the day nor toward the wait, and a fresh
  test-out can follow at once; the fresh-questions check reads `short_testouts` as it reads `quiz_ids`
  and `last_testout` (`quizflow._row_quiz_ids`), so its questions stay out once a later test-out is the
  row's last (before, `last_testout` alone named it, and the next test-out took its place). A row of
  1.15 has no such list and is read as it was. A failed test-out that counted and that a correction then leaves that short is
  taken out of both counts again (`quizflow._restore_testout_sat` puts the day's count and `quiz_ids`
  back as the record's `before` holds them, and the sitting is then noted as one too short to count, in
  `last_testout` and `short_testouts`), so the row is the one the same answers would have left
  had the question been set aside when the quiz was first recorded.
- (final) Failed test-out trace: a failed test-out changes no mastery, schedule or `recent` (the history
  keeps its `testout_failed` event), but the row keeps `"testouts": {"date","n"}`, `last_testout` (the
  quiz id, whose questions then count as stale) and, except on a capstone, its diagnosed mistakes merged
  into `mistakes`.
- (final) Other-subject refusal: a test-out on a concept that is not a capstone credits its unstarted
  prerequisites in its own subject only, and is refused (`E_TESTOUT_TOO_FAR`) while the concept rests on
  prerequisites in another subject that the learner does not hold; the fix names the earliest such
  subject's capstone test-out. `E_LOCKED` fixes and the brief offer a test-out only when one would be
  accepted (`session.testout_offer`).
- (final) Capstone credit never reaches a later subject: a capstone test-out credits nothing of a later
  subject in `DOMAIN_ORDER`, nor any concept of its own subject whose prerequisites reach one the learner
  does not hold (version 1.20: before, one held already counted as missing too), nor what
  only those build on (`placement.subject_credit_ids`, `subject_left_out`). For thermodynamics the
  quantum-statistics concepts and the capstone itself wait for quantum mechanics: the test-out brief
  lists them under `plan.leave_out` ("Ask nothing about ..."), a pass records `left_for_later` on the
  quiz, the capstone row is not credited or scheduled, and `say` tells the learner what waits and why.
- (after the outside audit) One rule for the test-out trace. Every test-out that does not become a quiz on its concept
  (a failed one, and a pass on a capstone left for later) keeps `"testouts"`, `last_testout` and
  `quiz_ids` on the row (`quizflow._note_testout_sat`), so the daily limit and the fresh-questions check
  see it. `quiz record` refuses a quiz named by the row's `last_quiz` or its `last_testout`
  (`E_ALREADY_RECORDED`), the same two fields `quiz discard` reads for a leftover copy. `quiz amend`
  takes a test-out that left the row unquizzed only while it is the row's `last_testout` (or the row
  has none, from before the trace was kept): an older one is `E_AMEND_TOO_LATE`.
- (after the outside audit) Unstarted means the same everywhere: no attempts, not placed and no lesson begun
  (`placement.untouched`), for a single concept's test-out and its brief as for a subject credit. A
  prerequisite whose lesson has begun stays in progress.
- (after the outside audit) A pass taken back. When `quiz amend` (basis `repeat`, or since 1.15 basis `invalid`) brings a passed test-out under the
  passing score, `quizflow._take_back_placements` undoes what the pass did beyond its own row: every row
  with `seeded_by` equal to the quiz id and no attempts goes back to not placed (one quizzed since keeps
  its own result); the quiz record drops `seeded`, `credited`, `subject_credit`, `left_for_later` and
  `quality`; an onboarding record this test-out finished stays complete with `"seeded": 0`; and the
  concept's row gives up `last_quiz` and keeps the sitting as a failed test-out. The reply carries
  `"taken_back": {"n", "kept"}` and `say` names the count. XP and badges stay, as after any amendment.
  A later correction that makes it a pass again places and counts afresh.

### 3.6 Checking placed concepts (added after review of an outside design note)
Placement and subject test-outs credit many concepts from a few answers. Part 1 marks them
"placed (unverified)" (attempts 0, seeded) and never tests them again: they are never due, so the
record keeps an assumption forever, and a learner who guessed well meets a concept resting on
something they never learned. The lesson brief already names unverified prerequisites and the
struggle detour points at them, but only after the learner has failed. Fix: check just in time.
- New quiz kind `check` (`QUIZ_KINDS["check"]`, six questions, at most `CHECK_TRANSFER_MAX` transfer
  questions). Allowed only on a concept with attempts == 0 that is seeded (placed or credited);
  `E_NOT_PLACED` otherwise, fix "use --kind standard". ~~Refused under the exact profile.~~
- Recorded like a first standard quiz on that concept (window, mastery, `update_etta2`, mistakes,
  `recent`, `completed_on`, review XP). Six answers meet `MIN_EVIDENCE_ROWS`, so 6/6 and 5/6 hold the
  concept and 4/6 or worse does not: then whatever builds on it and has not been started is locked
  again until it is learned, and `say` explains that plainly ("you'll want X first; here's why").
  Something the learner has already started is never locked (2.3).
- Session: when a NEW item C in the sitting has a direct prerequisite P with attempts == 0
  and seeded, insert `{"kind": "check", "id": P, "for": C}` immediately before C, estimated at
  `REVIEW_MINUTES`, counted in the review half; at most `CHECKS_PER_SESSION` per sitting (the one
  for the first such C). No checks for concepts nothing in today's plan builds on.
  (final) One check per new concept and at most one a day: checks already recorded today count
  against `CHECKS_PER_SESSION`; a new concept one of whose direct prerequisites was checked today needs
  no second check, and one resting on a different unchecked placement waits for the next day. A check
  that does not fit with its concept comes alone (2.3). A learner may skip a check: the lesson goes ahead
  and the concept stays unchecked. While that lesson has no quiz, the next plan puts the check immediately
  before the `continue` item; afterward it comes only when another new concept rests on the same one. A failed check (4/6 or worse) brings the concept back as a `relearn` item marked
  `after_check` (`session.failed_check`), priced at `RELEARN_MINUTES`: a first lesson from the check's
  mistakes. (final, the 1.14 audit) Two cases this rule did not cover. A check passed on its counted
  answers but left with fewer than `MIN_EVIDENCE_ROWS` of them, because a question was set
  aside (a repeat or, since 1.15, a wrong key), is an answer short, not failed
  (`session.check_short`): `failed_check` is false, the short
  retry is offered and its `say` says so; what builds on the concept still waits until the gate is
  met. And whether a retry is offered is one rule, `session.retry_available`, which the quiz reply,
  `next_up` and `resume` all ask: never after a check that did not hold up, whether or not the
  concept's lesson had been given, so `status` and the dashboard no longer offer a retry the quiz
  reply has ruled out.
  (after the outside audit) The day of a concept's check is kept on its row as `checked_on` (a date;
  one of the quiz flow's `TRACKING_FIELDS`, so an amendment puts it back). The plan and the brief read
  it through `session.checked_on(row, day)`, which falls back to `recent` for a row written before the
  field existed. Before, the daily limit was read from `recent` alone, which keeps
  `RECENT_QUIZZES_KEPT` quizzes, so three more quizzes on the checked concept the same day brought a
  second check. When the begun lesson goes without its check because today's is used, the plan says so
  (2.3).
- Brief for a `check`: purpose "check", the concept's objectives and error patterns, the concept it
  unlocks, and the instruction to ask without teaching first (it is a measurement).
- Dashboard and `status`: "placed, not yet checked" count next to completed; per-subject counts.
- Owners: quiz flow (kind, record, say), engine (session item; the integrator adds it if the engine
  stage had finished before this section was written), flows (brief), dashboard.

### 3.7 Quiz files, repeated questions and long answers (added after the outside audit)
- A quiz's own mistakes are taken off a row by name (since 1.15; before that by count). Every mistake
  a quiz puts on a row names the quiz and the question (`source`, and `also` for the other answers
  an entry counts). When an amendment puts a row back as it stood before the quiz
  (`quizflow._restore`, `_restore_mistakes_of`), the answers that name the quiz are taken off the
  row's mistakes, under whatever label they stand now (`_without_the_quiz`). So a pattern a project
  review or a later quiz saw again since is counted once, not twice, and a sighting that a relabel of
  an earlier quiz moved away since does not come back. The quiz record's `before` and `after` copies
  say what the quiz's mistakes displaced (an earlier example under the same label, and entries pushed
  off the full list), which is put back; a correction keeps the two a pair by writing the row's
  mistakes without the quiz to `before`. A relabel moves the one answer on the row, found by its
  name, and writes neither copy. When the relabeled question was the example kept for its old label
  and that label still counts other answers, the label takes another of the quiz's mistakes on the
  concept that still carry it as its example, or keeps its pattern, date and count with no example
  (`_move_mistake`). `docs/design/QUIZ-CORRECTIONS.md`, section 9.
- The files of a recorded quiz: the report (`.md`) is written first and the record (`.json`) last
  (`_save_files`). The record is what says a question was amended or relabeled, so whichever write
  fails, the record on file is still the earlier one and the repeated command writes both again.
- An amendment or relabel is saved (history, then state) before its files are written. If that write
  fails, the same command sent again finishes the file step instead of grading again: `amend` looks in
  the whole of this folder's own history for a `quiz_amend` or `quiz_relabel` event of the quiz that
  the record file does not show (`quizlog.owed`: for a record with a log, an event whose `log_n` is
  past the end of the log; for a record without one, an event that names a question the record does
  not show). The amendment is then worked out again from
  the state as it stood just before that event (`store.state_before`, rebuilt from the history) at the
  event's own time, the record and report are written, nothing is committed, and the reply is the one
  the change earned plus `"saved_earlier": <the event's time>`. A relabel is finished the same way
  without touching the row. Any other change to that quiz, or the same questions with another result,
  is refused first (`E_BAD_AMEND`, naming the change to send again). When the history in the folder
  does not reach back far enough to rebuild that state (a working copy that holds part of it), the
  files are written from a copy of the present state and nothing is saved a second time
  (`docs/design/QUIZ-CORRECTIONS.md`, section 8, says what that one record then lacks).
- `doctor` lists every recorded quiz whose record file is behind the history in that way under
  `home.quiz_files_behind` (`count`, `quizzes`: quiz id, questions, change, saved_at; `note`) and is then
  not healthy. A quiz whose record file is not in the folder is skipped: a working copy holds only the
  quiz records it needs.
- `quiz new` refuses (`E_BAD_QUIZ`) a quiz in which two questions are word for word the same
  (`quizschema.question_fingerprints` with `keep_case`: what the learner sees, that is prompt, options and figure, and not the accepted answers, so the same question with a differently spelled key is still a repeat; spacing
  and the order of the options aside, letter case counted, since `f(3)` and `F(3)` are two questions),
  naming both. Only the exact fingerprint is used; two questions of one quiz may share their numbers. Inside a replay
  (`store.replaying()`) the repeat is a warning, so a quiz an earlier engine accepted and recorded is
  still carried.
- A test-out on a subject's capstone draws a warning, never a refusal, when questions name no
  `concept_id`, or when the named concepts sit in fewer than `CAPSTONE_TESTOUT_MODULE_SHARE` (half) of
  the modules the questions could reach (the modules the brief lists, or one a question when there are
  fewer questions than modules).
- An answer longer than `ANSWER_MAX_CHARS` is refused by `quiz save` and `quiz submit`
  (`E_BAD_ANSWERS`: the question, its length and the limit), never cut; nothing is written. The limit
  itself is unchanged.

## 4. Gamification, projects
- `xp.by_day`: `{date: amount}` for the last `XP_DAYS_KEPT` days, maintained by `gamify.award`.
  `summary()` adds `"xp_today"`, `"xp_7day_average"`, `"minutes_today"`, `"break_suggested"` (minutes today
  >= `BREAK_AFTER_MINUTES`).
- Review XP: `REVIEW_XP` plus `REVIEW_BONUS_7_XP` when the interval just survived was >= 7 days, or
  `REVIEW_BONUS_30_XP` when >= 30 days; only on a passed review; still once per concept per day.
- Badges: `gamify.BADGES` = the older app's fifteen (same ids, names and requirement text; XP thresholds
  multiplied by `LEVEL_STEP // 100` so they mean the same progress), a subject badge for every subject,
  `first_project`, `perfect_quiz`, `capstone_1`, `milestone_1`. `gamify.check_badges(state, cur, today,
  profile, event=None) -> list[dict]` stores first-earned dates in `state["badges"]` and returns the newly
  earned ones; it is called by quiz record, lesson done, project record and import.
  `gamify.badges(state) -> list[dict]` lists all with earned date or requirement.
- Projects: the result accepts optional `"next_steps"` (at most 3 strings) and `"corrections"`
  (`[{"where","wrong","right"}]`), both written to the feedback file; each project keeps
  `"submissions": [{"date","score","status","headline"}]` (newest first, `SUBMISSIONS_KEPT`), the
  headline being the first strength. Later corrections: `strengths`, `improvements`, `corrections` and
  `files` take at most `LIST_MAX_ITEMS` (12) entries each and a longer list is refused with
  `E_BAD_RESULT`, never cut; a text that is too long (the summary over `SUMMARY_MAX_CHARS`, 2,000, or
  any other entry over `LINE_MAX_CHARS`, 400) is saved cut, and the reply's `warnings` names each one so
  that the tutor gives the rest in the chat; a key the engine does not know is refused too, since what it
  says would be lost, except in a replay; every review's files get a name no earlier review of the project has
  (`feedback-<date>.md`, then `feedback-<date>-<n>.md`); and where a brief speaks of supplied or given
  data or formulas, the tutor generates, checks and saves them in the project folder (`GIVEN.md` and
  `given-<name>.csv`; `references/extras.md`), once: the `project brief` reply names the files of
  that kind already in the folder under `"given"`, and the tutor then uses them as they are. `projects.unlocked_by(state_before, state_after, ...)` or an
  equivalent lets quiz record report `projects_unlocked`.

## 5. Dashboard
`dashboard.html` and `PROGRESS.md` gain: a "pick up where you left off" line (`session.resume`);
mastery % beside every started concept (also in `outline`); markers for bridge and capstone concepts;
"builds on: ..." per subject; a twelve-node subject map as inline SVG (an arrow for each direct step of
`domain_prereqs`: a prerequisite that another listed one already builds on gets no arrow of its own, and the
table and the description still list them all; completed/total per node, status by shape/word as well as color); progress over time
(weekly series of concepts completed and average mastery of started concepts per subject, rebuilt from
the history files by the script - Claude never reads them); badges (earned with date, locked with
requirement); XP today against the 7-day average (study minutes are estimated from the gaps between script calls:
always shown as "about N min", never as a measured time); the project journal (every submission with date, score,
pass or revise, headline). Still one self-contained file, no script, no network, light and dark.

## 6. Store, transfer, command line
- Finding the learner's record: `open` with no `--root`/`--home` looks in `$ETTA_HOME`, then the current
  directory (itself, `Etta/`, one level of subfolders), then `~/Etta`. With nothing found it returns
  `{"found":0,"suggest_home": "<~/Etta expanded>", "looked_in":[...]}`. (SKILL.md decides whether the
  suggestion is safe: in Cowork and chat the sandbox home is not durable, so a connected folder is used.)
- `store.load` survives a curriculum change: when the state's curriculum id/version differs from
  `constants`, it sets transient `_curriculum_changed`; the next committing command (or `open`) records a
  `curriculum_upgrade` event and updates the stored id/version. No row is dropped.
- History tail scan must not miss events written to an older day's file: scan the newest three day
  files and any file newer than the snapshot.
- Every command that deletes a file reports it in `"removed"` (bridged sandboxes copy `dirty` back and
  delete `removed`).
- (final) The quiz file holds the answer key, and some hosts show the learner what a tool wrote. Once
  `quiz new` has sealed a quiz it deletes the file it was given and replies `"input_removed": true`
  (false for standard input; a file it cannot delete gives a warning instead). A file inside the
  learner's folder or the skill's folder is refused with `E_BAD_FILE` before anything is sealed, so the
  engine never deletes anything there; a refused quiz leaves its file. `quiz plan` takes no file.
  Since 1.20 the tutor starts the file with 12 empty lines and writes a corrected quiz whole to a new file:
  Claude Code prints the first ten lines of a new file, and every change to an old one with the lines around it.
  After 1.14 a quiz whose questions draw a warning is refused too (`E_QUIZ_WARNINGS`, nothing sealed, the
  file kept) unless `quiz new` is given `--accept-warnings`, so that a warning is read while the file can
  still be corrected; a replay seals what was sealed.
- ~~`import-astrolabe PATH`: also accepts the older app's JSON export; attempts = max(1, ceil(count/10))
  and streak capped at `EASY_STREAK - 1` (the app counted answers, the plugin counts quizzes); carries
  XP (times `LEVEL_STEP // 100`, which preserves the level) and the day streak; says what it carried.~~
- ~~`import-etta PATH` (new): the newer app's SQLite database or export file, mapped through
  `data/import/etta_v1_map.json`. Map rows are `same`, `covered` or `added`. A `same` or `added` row
  carries the newer concept's standing to its plugin concept(s); a `covered` row carries it only when it
  names exactly one plugin concept, because "these concepts teach that topic" is not "knowing that topic
  shows mastery of all of them" (a preview concept would otherwise credit four real ones). Standing is
  only ever written to a plugin concept with no attempts yet; several sources for one concept: the lowest
  mastery wins. Rows not carried are listed in the dry run as "partly matched - test out instead". XP,
  streak and pace settings are carried; the dry run reports mapped, unmapped, partly matched and skipped
  counts. Map keys are newer-app ids (some look like plugin ids but name different concepts). Read the newer app's
  `schema.sql` and export command for the real shapes.~~
- Export bundles carry what a learner needs to continue on another device, not only the state: quiz
  records (so review and amend still work), lesson notes, project feedback and the history the dashboard
  reads. One file, bounded size, old bundles still import, import stays a dry run unless `--apply`.
- Command line: `session --domain D`; `quiz plan --kind mixed|milestone`; `quiz new --kind mixed|milestone`;
  `set route full|direct` (from 1.23 also `jump`); `badges`; ~~`import-etta`~~; `status` adds `resume`, `milestone`,
  ~~`badges_new`~~ (removed: every result that earns a badge names it once, so the status does not
  repeat it; the status now carries `notes`, `preferences`, `next_review_due`, `done_today`, `first_quiz`
  and `requests` instead);
  `outline` shows mastery %, kind and "builds on"; `doctor` reports the curriculum id/version and counts.

## 7. Charts
Nested brackets up to a real depth of 32; numeric `categories` become strings instead of vanishing;
labels and titles get a light LaTeX clean-up (strip `$`, `\(`, `\)`; `^2`/`^3` to superscripts; common
Greek names to letters) with a warning; a title with no usable characters is saved as
`chart-<8 hex of the spec hash>.svg`.

## 8. Instructions (SKILL.md, references, commands, agents, README)
Reconcile every command, flag, payload field and number with the finished code (`engine.md` numbers are
checked against `constants.py` by a test). Then add, briefly and in the right place:
1. Finding the record: default order, "have you used Etta before?" before any init, never the sandbox home.
2. Route choice at onboarding (whole curriculum in order, or the direct route to a target first; from 1.23 the
   jump route for a learner who wants the subject now).
3. Starting above algebra: subject test-outs through capstones; a locked concept may be previewed on
   request, unrecorded, and the learner is told so.
4. After a quiz: act on `gate`/`retry`; a pass that does not complete offers the retry now.
5. A second worked example at quiz difficulty after a wrong "your turn" and always at tier 3;
   step-by-step reveal on request or at low band.
6. `relearn` and `refresh` items: re-teach from the recorded mistakes before testing.
7. "More practice" / "drill me": ungraded practice with hints and immediate feedback, nothing recorded,
   and say so.
8. Mixed review sheets (offered when three or more reviews are due) and the monthly milestone review.
9. Capstones: a synthesis lesson and a quiz that samples the whole subject; then offer the subject's projects.
10. Quiz edge cases: "none of these" recorded as written and credited with `key_error` if re-derivation
    agrees; a photo is an answer, transcribed faithfully; numeric answers, units, significant figures and
    `tolerance`; figures in questions; offer to go through questions answered correctly; name the report file.
11. "Teach me X again" (completed concept): teach from the recorded mistakes, no second lesson XP, then a
    review quiz. "Next in subject X": `session --domain`.
12. A learner who says a lesson was wrong: re-derive, correct it in chat and in the saved notes, note it.
13. First lessons after placement are pitched one band up when the rung below was passed.
14. Stopping: suggest a break when `break_suggested` is true; an occasional short "did you know" tied to
    the learner's interests.
15. Projects: feedback names the earlier concepts used, lists corrections and next steps.
16. ~~Importing from either desktop app (quit the app first; the database may have `-wal`/`-shm` files).~~
17. Chart labels are plain text.
18. Checking placed concepts (3.6): offer the six-question check before a lesson that builds on a placed
    concept, as a quick measurement, not a lesson; act on the result; the learner may skip it (the
    concept stays placed and the next sitting offers it again).
19. Study minutes are estimates: say "about".
20. (final) The weekly new-topic rule: what it is (engine.md, "the daily plan") and what the tutor says
    when a new topic comes in this way (SKILL.md, the `weekly_new` field).
21. (final) No daily limit on quizzes: nothing in the instructions refuses or discourages another
    quiz for being one too many. After a second miss on a concept the same day, the tutor suggests
    re-teaching from another angle, a break or another topic, and the learner chooses (SKILL.md,
    teaching.md, quizzes.md, engine.md). A test checks that the old refusal is gone.
22. (final) The plan's minutes: overdue reviews are served longest-waiting first, and the monthly
    milestone carries its own minutes, counted in the plan's estimate only when it fits; otherwise the
    tutor offers it as an extra with its minutes said, or for another sitting.
23. (final) Onboarding's timescales (onboarding.md, step 3) are the re-measured ones in 2.3, with the
    advice "If you can, study more days rather than longer. If four days a week is what fits, make it
    at least 30 minutes."
