# Etta 1.14.0: audit findings, consolidated, validated and triaged

December 22, 2026. Covers five outside audits of the plugin at commit `429cd58` (public repository) and `d797363` (development repository; identical plugin source).

## The short version

The five audits made 572 separate findings. They describe 267 distinct issues, of which 3 are status records and not issues. Each of the other 264 was checked against the code and then re-examined by a second, independent reviewer whose job was to overturn the first.

| | High | Medium | Low | Total |
|---|---|---|---|---|
| **Easy fixes** | 6 | 60 | 133 | 199 |
| **Hard fixes** | 2 | 18 | 18 | 38 |

A further 19 issues are unimportant (no effect on usability, quality or maintainability) and 8 are directions outside the base application.

Four things stand out.

1. **Most of what matters is cheap.** Six of the eight high-importance issues, and 60 of the 78 medium ones, are easy fixes. Nothing here calls for a rewrite.
2. **Nothing was rated critical.** No issue silently destroys a learner's recorded progress in the ordinary one-device flow. The cases that lose work need a shared record, a second chat or an interruption at a particular moment.
3. **The audits overstated more often than they invented.** Only one finding was refuted outright. But 38 were narrower than claimed, 43 describe deliberate design, and several that auditors ranked at the top fell to low because no realistic sequence of events produces them (a perfect quiz stored as 0 of 8, the same-second replay collisions, the races between two simultaneous commands).
4. **27 issues still wait on a decision from you**, not on code. They are listed near the end, after the four you have already decided.

## The eight high-importance issues

| Issue | What is wrong | Effort |
|---|---|---|
| C366 | When a folder is unlinked, Etta says the shared record holds everything and the folder may be deleted, without reading the shared record | Easy |
| C356 | A shared save split over several calls can be recorded as complete when one call was never written | Easy |
| C001 | An older chat that never touched an open quiz puts its stale answers back over newer ones, or reopens a discarded quiz | Easy |
| C097 | The quiz guide's only worked example of grading a written answer credits a wrong answer, against the guide's own rule | Easy |
| C335 | Functions with a jump (floor, a step) are drawn as one continuous curve, in lessons and quiz figures | Easy |
| C130 | Nothing runs the 3,100 tests automatically | Easy |
| C301 | A quiz result is stored in several overlapping forms with no single source of truth, so corrections work by subtracting copies | Hard |
| C388 | No repeatable test shows whether the tutor instructions produce good teaching | Hard |

## Patterns across the list

- **The engine says "healthy", "saved" or "complete" without looking.** C366, C356, C057, C063, C016, C406, C367 and C404 are all this. Almost all are easy, and together they are the best return in the list.
- **What goes into the record is less controlled than the record itself.** The engine accepts a misspelled field (C031), a question typed back as its own answer (C324), twin options (C326), a two-blank fill-in (C333), an empty or misleading figure (C123, C334, C335) and a quiz that ignores its plan (C398). Each has a contained fix.
- **Whether credit can ever be taken back is a policy question.** C037, C039, C026 and C038 all come from one deliberate rule: corrections only go up. That is yours to decide, and it is the largest open grading question.
- **The races are real and unimportant.** C024, C025, C014 and C125 need two engine commands in the same instant, which one tutor running one command at a time never produces. The structural cure (C067) is hard and can wait.
- **The cheapest structural work is process.** Automatic tests (C130), one release command (C132), a page on how to develop and release (C309) and a known fast test set (C384) are all easy.
- **The expensive structural work is cheapest now.** A declared shape for the record (C346), one source of truth for a quiz result (C301), a durable identity for events (C007) and the size of the shared-record code (C148) all get harder once real records exist.

## How to read the entries

- **Importance** is the real effect on usability, quality (correct grades, mastery, teaching content, an intact record) or maintainability, weighed by how plausibly a learner or maintainer meets it. High: a wrong result or false statement reaches a learner in ordinary use, or a structural problem has demonstrably produced faults and will keep doing so. Medium: real, but needs an uncommon trigger and the effect is bounded, or it is steady friction. Low: cosmetic, rare or cheap to live with.
- **Easy** means a contained change with no stored-format change, no decision needed and a small test. **Hard** means anything else. Where a small fix removes most of the harm and a larger restructuring is optional, the entry is rated for the small fix and says so.
- Each entry ends with how it was verified, who meets it, and how many of the five audits raised it.
- Issue ids (C001 and so on) are keys into the detail file.

## What to keep in mind

- **Fixes belong in the development repository**, where the tests and the packaging tool are. A change made in the public repository is untested and leaves the packaged downloads out of step.
- **Nothing was changed in either repository.** Every reproduction ran against throwaway records in a scratch folder. Fix sketches that say "prototyped" were tried on scratch copies and run against the nearby test files, not the full suite.
- **170 issues were reproduced by running the engine**, 51 measured, and 43 judged from reading code or documents. Shared-record cases ran against the project's simulated store, not Claude's real one.
- **Three importance ratings are mine**, raised after comparing batches: C001, C097 and C130. Each says so in its entry. All other ratings are as the two review passes left them.
- **One finding is already out of date.** C023 says the shared record has no recorded proof on real hosts. You have since run Etta on a phone and in Cowork, so it is left at medium with a note; what remains is to record what was seen.
- **The second review pass ran on two models.** Eight batches on the session's model, thirty on Opus after the account's weekly limit was reached. It changed 150 of 264 records, mostly evidence and fix details. Four verdicts, five importance ratings and 25 effort ratings moved; 20 of those went from hard to easy, where the reviewer showed that a small contained fix removes the harm.


---

## Bucket 1: Easy fixes

Contained changes: one or two files (or a data or documentation edit), the right behavior is not in doubt, nothing stored changes shape, and a small test proves it.


### Easy fixes, high importance (6)

**C335. Functions with a jump are drawn as continuous curves**

- *What is true:* A function that jumps is drawn with a line joining the two sides of the jump: floor(x) appears as a connected staircase, and |x|/x as one unbroken line unless a sample point happens to land exactly on the jump. The engine accepts these in lessons and quiz figures with no warning.
- *Why it matters:* For the lessons on step functions, limits and continuity the graph of a jump is the central picture, floor(x) is the standard example and the only way to plot one, and the learner is shown a connected curve with no warning to the tutor. The reach is a handful of concepts rather than the whole course, which is the only reason to hold it at the bottom of high.
- *Fix:* chart.py: in _curve_path call _find_break with a small limit (about 2% of the window height, roughly 7 pixels) instead of the whole window. In _find_break record the step after each halving (keeping the half with the larger step, as now) and report a break only when, after BREAK_BISECTIONS halvings, the step is still above the limit and has not shrunk: step now >= 0.9 times the step two halvings earlier. Do not require the step to halve: a root curve at its starting point (x^(1/3), x^0.2) shrinks by only 20 to 30% per halving and would lose its first stretch. This keeps the pole behavior, draws each side up to the jump, and leaves x^3 in a short window and tanh(1000x) unbroken; the cost is at most 8 extra evaluations per steep interval. Tests to add in FunctionPlotTests: floor(x) on [0, 4] gives 5 sub-paths with no tall stroke; abs(x)/x on [-3, 4] gives 2; x^(1/3), x^0.2, x^3, tan(x), 1/x and a steep tanh keep their present shape. Extend the last line of charts.md to say a jump is drawn as a break. Hollow and filled end dots at a jump would be a new feature and are not part of this fix.
- *Effort:* The change is inside _find_break and its one call in _curve_path (about 15 lines; I made it on a scratch copy and the 111 existing chart tests still pass), with new tests; no data format is touched. The care needed is in the threshold, so that root curves and steep continuous curves are not broken.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C366. On unlinking, Etta says the shared record holds everything and the folder may be deleted, without reading the shared record**

- *What is true:* When a folder is unlinked in favor of the shared record, Etta says the shared record holds everything and the folder may be deleted, judging only from this device's own bookkeeping. That is false whenever the shared copy is incomplete or gone, even when this device has already been told that a part is damaged, and also, with no fault anywhere, whenever the folder holds files the shared record never carries, such as a project file over 512 KB.
- *Why it matters:* This is the one place Etta invites the learner to delete a full copy, and the statement can be false in a faultless flow (oversized files) as well as after a faulty save; acting on it loses work for good. It stays below critical because moving to shared-only is an uncommon step and the learner must also choose to delete.
- *Fix:* In etta/skills/etta-tutor/scripts/ettalib/synccmds.py: (1) _record_lacks / _unlink_words: take scan's left_out + name_left (the same list `sync status` reports as kept_here). When it is not empty never give _SAY_KEEP_SHARED; say which files exist only in this folder and that deleting the folder deletes them. (2) Give 'holds everything ... or delete' only when a completed `sync verify` result in .etta-sync/verify.json vouches for the head this folder is based on: phase done, result.head.version == base['version'], no failed or unchecked parts, no failed kept cores, no missing or different slots (read it in _unlink_now before remove_sync_state). Otherwise say the folder is no longer linked and should be kept until the record has been opened and checked elsewhere, and add a `next` hint naming `sync verify`. This fails safe if the tutor skips the check. (3) references/sync.md row 'Both to shared only' (line 115): `sync next --closing` to ready, `sync verify` to ready, then `sync unlink --keep shared`; update the sentence quoted in docs/design/SYNC.md 1.3 move 6. Note that the check is only as good as `sync verify`, which can itself report success with parts unchecked; fix that alongside. Three details: also withhold the sentence when scan's not_held is not empty; a check that ended in a repair stores the pre-repair result (failed parts, older head version), so the gate correctly refuses it and sync.md must say to run the check again after a repair; and if the gate is thought too much, the smallest safe change is to drop 'or delete' and advise keeping the folder as a backup in every case, with the files that exist only there named.
- *Effort:* The safe version is a change to what one function says, in synccmds.py, plus one row of references/sync.md and a few tests; nothing stored and nothing in the protocol changes.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C097. quizzes.md's partial-credit rule contradicts its own taxi example**

- *What is true:* The quiz guide's only worked example of a written question and of its grading breaks the guide's own rule: its four equal points let an answer with the wrong fee score 0.75, which the engine counts as fully right and does not keep as a mistake. The rule itself is correct; the example is what is wrong.
- *Why it matters:* It is a misleading example that sits beside a correct rule, and when it is copied one wrong written answer counts as right and is not kept as a mistake, which can tip a completion. But the effect is limited to one question, the result does show the partial credit, and in the only available sample the tutor followed the rule rather than the example. Raised from medium. This is the only worked example of grading a written answer, and a model imitates examples more reliably than it follows the rule beside them.
- *Fix:* In references/quizzes.md: (1) line 54, reweight the example rubric so one wrong asked-for value stays under 0.7, for example '1 point: sets up two equations in two unknowns. 2 points: finds the rate (2 per km). 2 points: finds the fee (5). 1 point: reasoning is shown and coherent.' (a wrong fee is at most 4 of 6 = 0.67). (2) line 145, make the judgment example a wrong answer handled correctly: score 0.67 with an error_pattern and a note (for example 'arithmetic_slip_in_back_substitution', 'found rate 2, then wrote 11 - 6 = 6 for the fee'), since line 139 says every answer that ends up wrong gets both. (3) Optionally add to line 153 that a free response under 0.7 carries error_pattern and note. (4) A small test in tests/test_instructions.py: parse the fenced judgments example and assert that a free-response score whose feedback describes an error is below constants.FREE_RESPONSE_PASS and carries an error_pattern. I would not build the auditor's general 'every example obeys every rule' checker: there are only two fenced examples of this kind and the rule is about prose rubrics the engine cannot weigh. (5) Make the example answer to q3 on line 112 end in the wrong fee (6), so that the answer and its judgment describe the same case.
- *Effort:* Two lines of one reference file change (the example rubric and the example judgment); no engine code, stored format or policy changes. No test pins either line, and the packaged files in downloads/ are rebuilt by tools/package.py as for any instruction edit.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 2 of 5 audits (2 findings)

**C356. A shared save split over several calls can be recorded as complete when one call was never written, Etta then says the folder can be deleted, and the sync tests (which imitate a tutor who never errs) approve such a state**

- *What is true:* When a save is too big for one call, Etta believes each earlier call landed as soon as the tutor reports the number 1, which is what any new document returns, so one skipped write or one report command run twice lets the save be recorded as complete with pieces missing from the shared record. Etta then shows nothing unsaved and, on unlinking, says the shared record holds everything and the folder may be deleted. On a computer the folder still has the work and 'sync verify' there repairs it; in a chat with no computer folder, the missing pieces are gone for good once the chat's workspace is wiped.
- *Why it matters:* The largest multi-call saves are first uploads of an established folder or an import, the longest run of write-and-report steps a tutor makes, and running a report twice is an ordinary model slip. The result is a false 'saved', a phone that loads without parts or cannot open the record, an invitation to delete the only complete copy, and permanent loss for a chat-only learner. It stops short of critical because most saves are a single call and are not affected, and an upload or import normally leaves the source folder or export file behind.
- *Fix:* Contained fix (rated here). (1) Bind each report to its call: for a save of more than one call, syncsave._write_step prints 'sync next --wrote <version> --call <last 8 characters of the call's retry key>'; etta.py, sync.next_step/_event pass it on; syncsave.confirm treats a mark of a call already done as a repeat and prints the in-flight call again (same retry key, so harmless if it was made), and any other wrong mark as a mismatch (read the head). A multi-call report without --call should be refused with a usage error, not accepted as in my prototype. Add 'call' to the reviewed argument list in tests/test_hardening.py and to tests/sync_driver.py. (2) Catch a skipped write: when a multi-call save is recorded, the ready step carries next: 'sync verify' (ready already supports `next`), which lists the record and repairs missing pieces from the folder while it is still there; clear the flag once verify has been started, or the repair's own ready step asks again (seen in the prototype); add a sentence to references/sync.md on `next` saying to run it before the chat ends. Tests: skipped and repeated reports on first and later saves, then a fresh chat must load exactly the same files. Larger follow-ups: a local 'not yet checked' mark that keeps `unsaved` true and stops unlink using _SAY_KEEP_SHARED until verify passes; reading the earlier calls back before the commit call; a seeded careless tutor in the driver.
- *Effort:* Two contained guards of about 20 lines in syncsave.py, sync.py and etta.py close both ways in; I built them in a scratch copy and the eight sync test files run against both still pass. Nothing in the stored record changes and single-call saves are untouched.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (2 findings)

**C001. A stale chat or folder that never touched the quiz reverts saved or submitted answers, or reopens a discarded quiz, on sync**

- *What is true:* When an older chat or folder that still holds a copy of an open quiz makes any saved change (even just a setting) after a newer chat has revised, re-submitted or discarded that quiz, sync puts the older copy's answers back over the newer ones, or reopens the discarded quiz, and tells the learner only that the quiz is 'open again, with your answers in'. It happens because sync re-applies the older copy's snapshot of the open quiz whether or not that copy did anything to the quiz.
- *Why it matters:* The loss is silent, the message is false and a wrong grade follows (5/5 became 4/5 in my run), but it needs three things together: two copies of the record, a quiz left open and changed or discarded on the newer one, and the older chat recording something before it reloads (the tutor is told to load first every sitting). The damage is limited to one open quiz. It is the top of the medium group, and should be done first among the sync items. Raised from medium. Resuming an older chat is a normal thing to do once a record is shared between devices, the grade changes silently, and the message given is false.
- *Fix:* Contained fix, replay.py: pass the set-aside events to _pending_steps. If none of them is a quiz_new, quiz_submit or quiz_save for the open quiz's id, settle the step as nothing to carry and say nothing. If the quiz began before the common point, keep the question ids named by this sitting's quiz_save events, and in _do_quiz_start save only those answers when the newer record still holds that same quiz id; when it does not, put all the saved answers back as now. If the set-aside history has unreadable lines, keep today's behavior so a quiz is not dropped by mistake. Add the five reproduction cases as tests. Separate follow-up (conflict rule): when both sides submitted after the common point, keep the later submission by original time, as settings already do, and name the other in the reply. No intent log or stored answer values are needed.
- *Effort:* The harm described is removed by about ten lines in one file (replay.py): skip the open quiz when this sitting's events never started, saved to or submitted it, and otherwise write back only the answers this sitting saved. Trialled with 345 existing tests passing.
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (13 findings)

**C130. No CI: tests, linters and package rebuild checks do not run automatically**

- *What is true:* Nothing runs the plugin's 3,100 tests automatically in either repository, the packaging tool does not ask about them, and the step that copies a build into the public repository is done by hand with no comparison. That last gap once let seven published revisions carry six or seven source files with older wording than the packaged plugin; it was found and repaired.
- *Why it matters:* The missing gate has produced one real fault (older wording and date order in six source files across seven public revisions, nothing that affected grading or the record) and the engine is changed by agents that run only nearby test files; but there are no learners yet, the fault was found and repaired, and today's release is byte-correct. Raised from medium. Every other safeguard depends on someone remembering to run an eight-minute command, and the code is changed by agents that run only nearby tests.
- *Fix:* In the development repository: (1) add a 'plugin-test' target to the root Makefile (or claude-plugin/tools/check.py) that runs 'cd claude-plugin/tests && python3 -B -m unittest discover -s . -p "test_*.py"', and correct the stale path in SPEC.md:48, SPEC-2.md:36 and SYNC.md:563 to point at it; state it in ARCHITECTURE.md section 6. (2) Add .github/workflows/plugin.yml that runs that target on every push for Python 3.8 and a current Python (set ETTA_SKILL_VALIDATOR=none so the packaging tests and package.py do not depend on a private path). (3) Put the publish step in code (see the release command described under the umbrella issue): refuse a dirty tree, run the suite, build, copy by content, compare bytes, refuse a reused version with different contents. Do NOT adopt the fourth audit's audit_etta.py with complexity and parameter ceilings as a gate, and do not add a type checker to 37,000 untyped lines: that is a large cost for no demonstrated bug. A plain unused-name checker (pyflakes) run as a development tool is a reasonable optional extra; a size-limit test with a shrinking exceptions list is a nit.
- *Effort:* A development-only change: one command that runs the whole suite (a Makefile target or tools/check.py), one workflow file that runs it on push for the oldest supported and a current Python, and a release command that includes it. No engine code, stored format or owner decision is involved.
- *Same change also covers:* C132, C133, C134, C304, C309, C321
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 4 of 5 audits (9 findings)


### Easy fixes, medium importance (60)

**C080. A near-miss on a review (60% to under 80%) only halves the interval: taken early it can push the next review later, and on a long-held topic the learner may not see it again for seven weeks**

- *What is true:* A review scored 3 of 5 is not a pass, yet by a documented rule it only halves the wait: on a topic held 180 days the learner next sees it 90 days later, with the topic still shown as complete and no retry offered, while 2 of 5 brings it back the next day. Separately, and not stated in any design document, a 3 of 5 taken shortly before the review date can move the next review later than it already was (from 20 days away to 80).
- *Why it matters:* 3 of 5 is the only near-miss score on a five-question review, so this is an everyday outcome, and on a long-held topic the repair goes unchecked for weeks or months. No credit or record is lost, the learner is told the date, the mistakes are gone over in the sitting and the next review is priced as a refresh, and the long waits only arise once a topic has been held for months.
- *Your decision, December 22:* Keep the halving. Fix only the case where a non-pass taken early moves the next review later than it already was. Rated easy: a cap in one function and one test. By this choice a 3 of 5 on a topic held 180 days still returns after 90 days.
- *Fix:* Two parts in sm2.update_etta2. (1) Needs no decision: when the review is early and not a pass, cap the interval at the days left to the old date (interval = min(interval, days_left)), as quizflow._milestone_schedule already does, so a miss never moves a review later; add a case to tests/test_review_schedule.py. (2) Owner decision, options: A keep the halving and ship only (1);
- *Effort:* The code is about ten lines in sm2.update_etta2 and needs no new stored field, but halving was chosen on purpose, so how soon a missed review returns is the owner's call; the rule is stated in engine.md and the full simulation and quoted pace figures have to be re-run after a change.
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 2 of 5 audits (2 findings)

**C091. One shaky or unfinished topic can block new topics because the gating rule assumes daily review (a deliberate rule, per the design documents)**

- *What is true:* The rule that holds back new topics while weak ones settle is deliberate and written in the design document, but its arithmetic counts a weak topic as if it were reviewed on every calendar day between sittings, when it can only be reviewed once per sitting. At the default settings (30 minutes, 4 days a week) one failed quiz is therefore enough to stop new topics until that topic is passed, and in simulation an 80% learner completes roughly 9 to 15% fewer topics in 300 days; a 60-minute once-a-week learner can be given a 6-minute plan.
- *Why it matters:* A learner on the default settings meets it after a failed quiz, as do most short-goal or few-day schedules (45 or 60 minutes on 4 days needs more than one weak topic). The effect is bounded: a pass on the weak topic's review usually releases new topics in the same sitting, the measured cost is roughly a tenth to a sixth of pace at 4 days a week with nothing consistent elsewhere, and no record is harmed.
- *Your decision, December 22:* Correct the arithmetic so a weak topic is counted per real study day. Rated easy now that the choice is made: about six lines in one function, plus refreshed test fixtures, the pace table and two documents.
- *Fix:* In ettalib/session.py make _shaky_loads return, per weak concept, review minutes x min(1, (7 / days_per_week) / interval) and have shaky_load return the plain sum (drop the separate x 7/days_per_week); keep the threshold at half the daily goal. That keeps the intended meaning (minutes an average sitting can expect) and leaves daily learners exactly as they are.
- *Effort:* The code change is about six lines in one function, and the simulation suite passes with it unchanged, but the formula is written into SPEC-2 as final after an owner-reviewed pace study, so changing pace needs the owner's decision;
- *Same change also covers:* C355
- confirmed · reproduced by running it · ordinary use · raised by 2 of 5 audits (3 findings)

**C093. A test-out request stays in the five-slot queue after the topic is completed another way, and clearing the queue also removes the valid requests**

- *What is true:* A request to test out of a topic stays on the five-item list once the learner takes that topic's quiz instead, and a lesson request likewise stays after the topic is passed by test-out; the status reply keeps calling such a request open although the plan ignores it, and the only way to remove it without starting that lesson is to clear the whole list. Asking to be taught a finished topic again is also accepted as open but never appears in the plan. Separately, on the day a placed prerequisite is checked, the status reply says a requested lesson is still waiting for a check while the plan in the same reply offers the lesson.
- *Why it matters:* It needs a learner to change their mind after asking (an ordinary thing to do), and from then on every status reply tells the tutor about an open request that cannot be served, with a slot lost for good; the harm is bounded: no credit or grade is affected, the quiz command refuses clearly, and the list can be cleared and re-entered.
- *Fix:* (a) Remove a request at the moment it is met: when a quiz is recorded, drop any test-out request for each topic it recorded, and drop a lesson request only when this was the topic's first recorded quiz (so a later request to be taught again survives a review). Do it with lessons.drop_request before quizflow.record's own commit, which also removes the second save in etta.cmd_quiz_record (etta.py:1064).
- *Effort:* Two or three files (etta.py, session.py and, for the removal at quiz time, quizflow.py). Nothing stored changes shape and a few small command tests prove it, but the removal rule has to leave re-teach requests and repeated test-out requests alone.
- *Same change also covers:* C336
- confirmed · reproduced by running it · ordinary use · raised by 2 of 5 audits (3 findings)

**C027. Saved quiz report applies the ordinary 80% pass rule to mixed reviews and milestones**

- *What is true:* The saved report of a mixed review or a milestone prints 'Pass' or 'Not a pass yet' by the whole-sheet 80% rule, although a mixed review is judged topic by topic and a milestone has no passing score. A learner told in chat that everything held up can read 'Not a pass yet' in the report, and one told that two topics need another look can read 'Pass'. The record reply and 'quiz review' carry the same misleading flag.
- *Why it matters:* It appears in ordinary use (two right of three per topic is a common mixed-review result, and most milestones under 80% trigger it) and puts a false, discouraging label in the learner's own file; mastery, schedule and the chat message are unaffected, so it is not a wrong grade.
- *Fix:* In quizflow._report, add the Pass/Not-a-pass suffix only when quiz['kind'] is not in SHEET_KINDS (and not placement). For a mixed sheet add one line per topic from _touched(quiz): '<title>: 2 of 3 - held up' or 'needs another look' using _passed_on; for a milestone list '<title>: 1 of 2' with no pass word. Optionally stop sending the top-level 'passed' for sheet kinds in _reply (line 1894) and review (2438), or document in references/quizzes.md that it means nothing for sheets;
- *Effort:* One function (quizflow._report) plus a few test lines; the per-topic outcome it should print already exists (_touched, _pairs, _passed_on). No stored field changes, and no second copy of the report exists in replay.py or replayaside.py.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C045. A withdrawn mistake diagnosis returns to the learner profile after two separate corrections on another quiz**

- *What is true:* When a quiz is corrected in two separate commands, the second correction puts the topic's list of mistakes back to how it stood before the quiz and drops whatever else changed on that list in between: a mistake relabeled on an earlier quiz gets its old label back, and a mistake noted by a project review disappears. Correcting both questions in one command, or correcting only once, is right.
- *Why it matters:* No crash, race or tutor mistake is needed, nothing warns of it and it does not heal itself; but it needs two separate corrections of one quiz with another change to that topic's mistakes in between, which is uncommon, and the effect is limited to which past mistakes the next lesson and quiz are told to aim at. Scores, mastery and scheduling are untouched. It sits at the lower edge of medium.
- *Fix:* In quizflow.amend, after the row is put back (the loop at etta/skills/etta-tutor/scripts/ettalib/quizflow.py:2645-2649): for each concept set _part(quiz, cid)['before']['mistakes'] to the row's mistakes as they now stand; on the 'untouched' path (a failed test-out) take the whole row as the new 'before', which also fixes the stale mastery numbers of the test-out double-correction issue.
- *Effort:* A few lines in quizflow.py (amend, or _restore and _restore_mistakes): after the quiz has been taken off the row, store the row's mistakes as the record's 'before' mistakes. Replay and the 'owed' path go through the same function, so there is no second copy to change;
- *Same change also covers:* C049, C301
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C066. The backup reminder reappears in a fresh chat on the same day as a complete export**

- *What is true:* The engine knows about a past whole-record export only from the zip files in the same folder, and those are never part of the shared record. A learner who studies in chats therefore gets the 'download your whole record' offer in every new chat, not once a month, even right after downloading one, and an export made on one device is unknown on the others.
- *Why it matters:* Every sitting in a new chat is the normal pattern for a learner with a shared-only record, so the monthly offer the design promises becomes a prompt at every sitting; it loses nothing, but it is steady friction and teaches the learner to ignore the one reminder that protects against a deleted page.
- *Fix:* Contained fix (rated here): in synccmds.status add whole_export_offer_due. If this folder holds a complete export, use its offer_due as today. Otherwise work it out from the record: take the last study day before today (streak.last_active, or previous_active once last_active is today, as session._last_sitting does) and answer true when a WHOLE_EXPORT_OFFER_DAYS boundary counted from created_at lies between that day and today; false on the first study day.
- *Effort:* Making the offer once a month, as designed, needs only a computed yes/no in the status reply and one changed sentence in the instructions; no stored date is required. Remembering across devices that a copy was really downloaded is a separate, harder change to the stored record or the shared-record protocol.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C086. Starting a dependent lesson before its prerequisite check bypasses the lock**

- *What is true:* The engine deliberately never locks a lesson the learner has started, even when a check of its prerequisite then fails, and it tells the learner the prerequisite lesson comes first next time. The weak point is the skill's step order: it has the tutor run `lesson start` before the prerequisite check, so a lesson with nothing taught yet counts as started and escapes the lock a failed check would otherwise apply.
- *Why it matters:* Met only off the plan's own order (the learner asks for a specific lesson, or the plan's check item is skipped) and only when the check then fails; the effect is bounded and announced (the reply says the prerequisite comes first next time), but the same day's only recommendation is the dependent lesson and it can be completed on a prerequisite the learner just failed.
- *Fix:* SKILL.md:108: reorder to 'ETTA brief <id> --for lesson. If the plan has check_first, do what its note says first; if that check fails, follow its result instead. Then ETTA lesson start <id>'. That is the whole fix. Optional: say 'before lesson start' in the note built at etta/skills/etta-tutor/scripts/ettalib/brief.py:895-897, updating the exact text in tests/test_flows_core_brief.py:577. Keep session.status as it is: a lesson really begun on an earlier day should stay resumable, and _say_check already covers it.
- *Effort:* One sentence in SKILL.md step 1: take the check before `lesson start`; the engine already refuses the start (E_LOCKED) when that check fails. No engine or stored-format change. Rewording the brief's note as well is optional and means updating one exact-text test.
- deliberate design · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C095. Trial mode can lose every change since the last quiz export**

- *What is true:* In trial mode (no folder and no account storage) the tutor is told to make the downloadable export only after each recorded quiz. Anything saved afterward or without a quiz (a grade corrected on the learner's challenge, a finished lesson and its notebook page, the wrap-up notes, the agreed next topic, a settings change, a half-answered quiz) is not in the file the learner keeps and is gone when the chat ends. The learner is warned up front that only the export file lasts, but is never offered a file that holds those later changes.
- *Why it matters:* Inside trial mode this happens in normal sittings (the wrap-up notes always come after the last export; a lesson-only sitting produces no export at all), but trial mode is itself a fallback, quiz results are kept, the learner was warned, and what is lost is the tail of one sitting.
- *Fix:* references/storage.md, 'No folder (trial)': replace 'after each recorded quiz run ETTA export' with: run `ETTA export` and offer the zip after each recorded quiz, after a lesson that ends without its quiz, after `quiz save`, after a `quiz amend`, and always as the very last engine call of the sitting (after the wrap-up's `note`, `next` and `dashboard`) whenever anything was saved since the last export; tell the learner the newest file replaces the earlier one of the same day.
- *Effort:* An instruction edit in two files: storage.md's trial paragraph and one clause in SKILL.md's last wrap-up bullet. The one constraint is that SKILL.md is 37,703 bytes and tests/test_instructions.py:408-414 caps it at 38,000, so the SKILL.md part must be a short pointer.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (3 findings)

**C096. No instruction covers an answer key the learner has already seen**

- *What is true:* The instructions admit that some apps show the quiz file, answers included, while it is being written, but they never say what the tutor should do when the learner has seen it. Before the answers are submitted the engine already allows the quiz to be discarded and rewritten, and nothing tells the tutor to do so; once the answers are submitted the engine insists on recording the quiz, and a fully seen quiz cannot be set aside.
- *Why it matters:* On a host that shows file writes this can come up in any quiz, and an honest learner who says 'I saw the answers' gets an improvised response; the result can be an inflated mastery and early unlocks. It depends on the host and on the learner looking, and later reviews re-measure.
- *Fix:* references/quizzes.md, end of "The quiz file" (and one line in "Collecting answers"): if the learner says, or it is plain, that they saw the file or any answer before `quiz submit`, do not submit that sheet: `quiz discard` (it works even after `quiz save`), say in one neutral sentence that a fresh quiz is coming, and write new problems, not reworded copies.
- *Effort:* The main branch is a few sentences in quizzes.md using a command that already exists (`quiz discard` before `quiz submit`), and the after-submission branch can be written as record, tell, note and re-measure. Only a truthful way to void a seen quiz would need an engine change, and it is left out of this rating.
- *Same change also covers:* C392
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C099. Display and accessibility needs are not captured up front, and nothing requires an answer-equivalent non-visual form for a figure question**

- *What is true:* A quiz question may carry a graph, and a learner whose app cannot show it (or who cannot see it) gets only a table of at most seven sample values; the tutor is never told to find out whether the learner can see pictures, nor to make sure the question can be answered from the table, and a run confirmed a sealed question about an asymptote that the table could not settle. Offering one-question-at-a-time and plain-text math earlier is a suggestion, not a fault: both exist and plain math is already checked in the first lesson.
- *Why it matters:* A wrong answer can be recorded for a question the learner could not see, on hosts that do not show images (a terminal, some chats) or for a learner who cannot see them. It needs the tutor to choose a figure question, which is optional, and a disputed answer can be amended.
- *Fix:* references/quizzes.md 'Figures': (1) write a figure question only when it can be answered from the returned `figure.table` alone, or when the learner has said they can see figures; after `quiz new`, read each figure's table against its question and, if the table cannot settle it, `quiz discard` and replace the question with a non-figure one on the same objective; (2) always give the table with the question, whether or not the picture shows;
- *Effort:* Instruction edits in quizzes.md ('Figures') and onboarding.md (step 7), using the existing preference note to carry 'cannot see pictures'. No engine or format change is required; an optional warning in `quiz new` is a few lines.
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (3 findings)

**C112. Chain rule, implicit differentiation and inverse functions use trig derivatives without requiring them first**

- *What is true:* The chain rule, implicit differentiation and derivatives of inverse functions all require differentiating trigonometric functions in their objectives, but the trig-derivatives concept is not a prerequisite of any of them. In the usual order it is taught just before the chain rule, and at the default 30-minute goal a failed trig-derivatives quiz holds all new topics back, so the gap shows for a learner with a longer daily goal who has failed it, for one who asks for the chain rule by name, or after a test-out.
- *Why it matters:* It breaks the course's central promise (a concept opens only when what it rests on is held) for three core calculus concepts whose lessons and quizzes use the ungated material; but the teaching order and, at the default goal, the hold-back rule hide it for most learners, so it needs an uncommon trigger and the effect is bounded.
- *Fix:* In tools/curriculum_src/single_variable_calculus.json add "calc1_010" to calc1_011's "prerequisites" (calc1_012 and calc1_013 then have it as an ancestor: calc1_013 <- calc1_012 <- calc1_011). Run tools/build_curriculum.py (it re-checks cycles and that every placement seed set is closed; no placement probe is in calculus) and tools/package.py. Update README.md: link count becomes 1,214 (it currently says 1,209 for 1,213) and the chain-rule 'Rests on' row at line 479 gains 'Derivatives of Trigonometric Functions'.
- *Effort:* One prerequisite added in one source file; implicit differentiation and inverse functions inherit it through the chain rule. I applied it to a scratch copy: the build accepts it (no cycle, placement sets still closed, since placement seeds only algebra) and the curriculum, placement, brief, session, simulation and end-to-end …
- *Same change also covers:* C117, C138
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (3 findings)

**C117. First-audit curriculum slips and README corrections were not applied in 1.14.0**

- *What is true:* The curriculum data did not change between 1.13.0 and 1.14.0, so the first audit's curriculum slips and the README's wrong link count are all still there. They are small data and wording corrections that have simply not been made yet, and nothing automated would notice the README's numbers drifting.
- *Why it matters:* Taken together the pass removes four false warnings the tutor is told to give and a gating gap on three core calculus concepts; each item is small, but they reach learners in ordinary lessons and have now survived one release after being reported.
- *Fix:* One correction pass in the development repository: (1) tools/curriculum_src/single_variable_calculus.json: add calc1_010 to calc1_011's prerequisites, replace calc1_012's 'substitutes_point_before_solving_for_dy_dx'; (2) quantum_mechanics.json: reword qm_013 objective 2 and qm_040 objective 2 (no new prerequisites: they would be cycles); (3) algebra.json, linear_algebra.json, trigonometry.json: replace the three other wrong 'mistakes'; optionally the ~15 unspecific labels;
- *Effort:* One sitting of data and README edits: about ten strings and one prerequisite in tools/curriculum_src, a rebuild, a repackage and three README lines. No engine code, stored format or sync change; only the word replacing 'months' is a wording choice.
- *Same change also covers:* C112, C113, C114, C116, C137, C138
- confirmed · measured · ordinary use · raised by 1 of 5 audits (2 findings) · umbrella over C112, C113, C114, C137, C138

**C121. The text table for a quiz chart rounds distinct values to the same number and can omit the row a question depends on**

- *What is true:* The text table that stands in for a quiz figure rounds every number to about four significant figures and lists at most seven rows of a data chart. Values that differ only in later digits (1.0001 and 1.0003, or 12345.5 and 12345.9) read the same, and with eight or more points some rows, possibly the one the question is about, are left out with only a '7 of 8 rows shown' note.
- *Why it matters:* It only bites where the learner sees the table and not the picture, and only for a data chart with more than seven points or values that agree to four digits; then one question cannot be answered from what the learner was given, with no warning to the tutor. Bounded to that question and visible to the learner, who can say so.
- *Fix:* In chart.py: (1) data charts hold the tutor's own numbers, so print them in full: in _data_table format cells with a shortest round-trip form capped at about 10 significant digits (e.g. '%.10g', trimmed) instead of _cell's four; keep _cell for sampled function values but, when two rows of one column would read the same while the values differ, add decimals until they differ (the same idea _fmt already uses for ticks via `step`).
- *Effort:* Two small functions in chart.py (_cell and the row limit used by figure) plus two pinned test expectations; no stored format is involved because the table is produced at draw time and only kept inside the pending quiz as text.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C172. A score-only regrade keeps the old tutor feedback, so the amendment output and the review say both 'Correct' and 'Incorrect'; the documented example does not ask for replacement feedback**

- *What is true:* When a correction turns a wrong answer into a right one and the tutor does not send new feedback, the feedback written for the wrong verdict stays, so the correction's reply, the review and the learner's saved report say 'Correct' next to an explanation of why it was wrong. The instructions for corrections never say that feedback can be sent, so a tutor following them produces this whenever the first grading gave feedback, and it cannot be repaired afterward.
- *Why it matters:* A tutor that follows the documented example exactly leaves a contradictory explanation in the learner's saved report on every correction of an answer that had feedback, with no way to fix it later. The score, pass and mastery are right and the report's 'Amended' line gives a hint, so the harm is confusing text, not a wrong result.
- *Fix:* quizflow._amend_results: when a raising correction changes the verdict and carries no feedback, clear result['feedback'] (the first feedback stays in the record's log entry 1 and in the history), so no view prints words written for the other verdict; _review already falls back correctly. The stricter option is to refuse such a change (E_BAD_AMEND asking for 'feedback') when the result holds feedback; clearing is the lower-friction default and I would take it.
- *Effort:* A few lines in quizflow._amend_results, one paragraph and example in references/quizzes.md, and the hint text in _bad_amend; replay sends changes through the same function and the retry comparison ignores feedback. No stored format changes.
- *Same change also covers:* C043
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C324. An unworked expression, even the question typed back, is auto-credited as a correct fill-in answer, and the tutor cannot mark it wrong**

- *What is true:* A fill-in answer is credited whenever its value equals the key, so typing the question's own expression back ('3*4+2^3' for 'Compute 3*4+2^3', or '3/8' for 'Write 3/8 as a decimal'), or an unfinished step such as '12+8', is marked right automatically with no warning. Once the answers are submitted the tutor has no honest way to mark it wrong; its only chance is to ask for a worked answer before submitting, and nothing tells it to. A whole test-out can be passed this way; an honest learner will rarely do that, but unearned credit stays when it happens.
- *Why it matters:* Reproduced in the normal flow and the credit cannot be taken back, but it needs the learner to hand in unworked expressions, which mostly cheats only themselves; in honest use it is an occasional unearned mark on a compute, convert or evaluate question rather than a routine wrong grade.
- *Fix:* Contained fix. (1) grading._grade_fill_in_blank: when compare says 'correct', return 'uncertain' if the answer holds an operation, a fraction bar, a power or a root, is not written the same as one of the accepted answers, and (spaces and '$' removed, multiplication, division and minus signs unified on both sides) occurs in the prompt. It then reaches to_judge with the prompt and the tutor decides.
- *Effort:* Rates the contained fix: an answer that only repeats an expression from the prompt goes to the tutor instead of being credited. A prototype of about ten lines in grading.py passed all ten existing test files run, and one sentence in quizzes.md covers unfinished steps.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C325. 'quiz new' returns its warnings only after the quiz is sealed and the source file deleted, and there is no check-only command**

- *What is true:* quiz new seals the quiz, records it in the history and deletes the quiz file before the tutor sees any warning, and there is no way to check a quiz without sealing it. Acting on a warning therefore means discarding the quiz and writing the whole file again, which the instructions accept as the intended flow.
- *Why it matters:* Every warning the tutor should act on costs a discard, a full rewrite of the quiz file and a second seal, plus two extra history events, so the cheap path for a model is to present the quiz it was just warned about. It is friction and a nudge toward flawed quizzes, not lost work, and it makes every other authoring warning less effective.
- *Fix:* Recommended: hold back on authoring warnings. Give quizflow.new a parameter accept_warnings=True; when it is False and the warnings from quizschema.validate, _capstone_testout_warnings (and, if added, the missing-record warning) are not empty, raise EttaError('E_QUIZ_WARNINGS') listing them right after _refuse_stale (quizflow.py:466) and before _new_quiz_id, _draw_figures or any write, with the fix 'correct the file and call quiz new again, or add --accept-warnings if none applies'.
- *Effort:* The validation and the repeat check already run before anything is written, so stopping there is a few lines in quizflow.new and one flag in etta.py, plus a few sentences in quizzes.md and SKILL.md. Replay calls quizflow.new directly and keeps today's behavior through the default.
- deliberate design · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C337. The dashboard's subject map draws 58 arrows where 12 carry all the information, so it cannot be read**

- *What is true:* The subject map on the progress page draws all 58 listed subject prerequisites although 12 arrows say the same thing; 46 of them run down three shared lines, so the picture is a tangle around a single column of boxes and the arrows cannot be read. The boxes, their status words and the table under the map are fine.
- *Why it matters:* Every learner sees this on every dashboard, and it is the largest picture on the page; nothing is wrong or lost (the boxes, order and table are correct), but the page looks broken where it should look best.
- *Fix:* In dashboard.py _map_layout (after line 1059), compute `direct = {t: [s for s in prereqs[t] if s is not reachable from t's other prerequisites]}` with a small cycle-safe walk, keep using the full `prereqs` for the layers and the `pull` ordering, and return `direct` as the fifth value so _map_edges draws only those. Leave domain['builds_on'], the 'Show as a table' column, the screen-reader sentences (_map_sentence), PROGRESS.md and `outline` on the full list.
- *Effort:* One function in one file: drop an arrow when the target already reaches the source through another listed subject. Layers and box positions do not change (the longest chain is the same), so nothing else moves; three tests that count arrows need new expected numbers.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C341. The vertical axis name is printed over the axis numbers when the numbers are long**

- *What is true:* In a chart with a named vertical axis, tick labels longer than about five characters (1.5e+11, -4.0e-19, -0.002, 1500000) are printed over the axis name, because the left margin is fixed at 56 pixels; no warning is given. Lesson charts and quiz figures are both affected, and these are the usual labels in physics and astrophysics.
- *Why it matters:* An ordinary physics chart drawn exactly as charts.md asks (units on the axes) comes out with part of the axis unreadable, including in quiz figures; the damage is bounded because the curve, the other labels and the value table in the chat remain.
- *Fix:* chart.py: add a helper that takes the y window and the ylabel, computes the y tick labels (_ticks + _fmt, which depend only on the window) and returns left = max(MARGIN_LEFT, 8 + widest label by _text_width(label, 11) + (24 if ylabel else 4)). Give _Scale a `left` attribute next to `width`; in _function_body, _line_or_scatter_body and _bar_body compute left first and pass width = W - left - MARGIN_RIGHT minus the legend (_plot_width takes left).
- *Effort:* One file: the left edge becomes a property of the scale (as the plot width already is for the legend) and seven uses of MARGIN_LEFT read it. If the margin grows only when labels need it, charts with short labels stay byte-identical, so existing geometry tests and pinned charts do not move.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C342. The learner's interests can be dropped without a warning at setup and cannot be changed afterward**

- *What is true:* At setup the engine keeps only the first eight interests and treats an interests entry that is text rather than a list as no interests at all, in both cases without saying so (the reply does show the list it stored). After setup there is no command to change the interests. A change can be carried as a saved preference, which the tutor sees every sitting, but no instruction says to do that, and an ordinary teaching note drops out of the tutor's brief after five newer ones.
- *Why it matters:* The silent cut needs nine or more interests or a mistyped profile file, which is uncommon, but being unable to update interests is met by any learner over a months-long course, and interests feed the analogies in every lesson. The effect is weaker personalization, not a wrong record.
- *Fix:* Contained fix (rated here). (1) scripts/etta.py cmd_init, before anything is created: accept a single text as a one-item list; refuse with E_BAD_SETTING any other non-list and a list longer than INTERESTS_KEPT ("11 interests; at most 8 are kept: choose the 8 that matter most"); name unknown profile keys in `warnings`. (2) references/onboarding.md:49: say at most eight interests. (3) references/teaching.md, the `profile` field: when interests change, save them with `note --preference` ("Now interested in chess;
- *Effort:* The contained fix is a check in cmd_init plus a sentence or two of instructions, with no change to stored formats or shared-record replay and no test that pins the current cut.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C352. A recorded mistake pattern is never marked as overcome, so the brief keeps calling it recurring and asks the tutor to re-test it long after the learner stopped making it**

- *What is true:* Once a mistake pattern is recorded on a topic it stays in every later brief for that topic, and in the recurring-pattern list for the topics built on it, until five newer mistakes push it out. A pattern seen twice, even in one quiz, is labeled recurring and the tutor is told to re-test it, however many clean quizzes have followed. The learner's dashboard also keeps listing it under 'Patterns to watch', without a date.
- *Why it matters:* Every learner who ever errs on a topic meets it, for months, with no special trigger: review questions and the tutor's remarks keep going to errors the learner has left behind, which dulls the personal teaching the brief exists for. The effect is bounded (the questions are still valid review, the dates are shown, nothing in the record is wrong), so it is not higher.
- *Fix:* In ettalib/brief.py add one helper, e.g. _settled(row, mistake): true when the concept has had at least N later quizzes (N = 2 is a sensible default; put it in constants.py beside RECURRING_MISTAKE_MIN) dated after mistake['date'] that were passed, read from row['recent'] (the newest RECENT_QUIZZES_KEPT quizzes); because merge_mistakes moves a pattern's date forward each time it is seen again, 'later quizzes without it' is exactly 'not seen since'.
- *Effort:* The stored fields are enough: merge_mistakes keeps the date a pattern was last seen, and the row keeps its three newest quizzes with date and passed mark (checked on the reproduced record: three later passes, so it would count as settled).
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C380. Answers saved partway through a quiz are discarded when the quiz expires 48 hours after it was written, with no warning and no trace of the answers in the record**

- *What is true:* Dropping an unfinished quiz 48 hours after it was written is a deliberate, documented rule, and saving answers does not extend it. What is missing is any notice: when the learner returns, the opening status does not mention the expired quiz or its saved answers, the next quiz replaces it without a warning, and the tutor has no instruction to tell the learner their saved answers are gone.
- *Why it matters:* A learner who stops mid-quiz and returns two or more days later (normal on the default four days a week) loses up to a quiz's worth of typed answers with no explanation; the loss is bounded (ungraded answers, no credit, no penalty, and the tutor was told to say the quiz waits 48 hours), so it is friction and a trust problem, not lost credit.
- *Fix:* Keep the expiry; make it audible. (1) quizflow.status: in the expired branch also return the quiz's title/concept, the day it was started and, when saved_answers exist, "saved": n (only when there are any, so the plain reply stays as tests pin it). (2) etta.py status_payload (line 256): pass the expired quiz through as "expired_quiz" instead of dropping it.
- *Effort:* Making the expiry visible is a reply-only change in two files (quizflow.status/new/plan and the status payload in etta.py) plus a sentence in quizzes.md; no stored format changes.
- deliberate design · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C382. After a failed check of a placed concept, 'status' and the dashboard still offer a retry that 'quiz record' has just ruled out**

- *What is true:* After a learner fails the quick check of a topic that placement had credited, the quiz reply correctly says there is no retry and the topic returns as a lesson, but the status reply and the dashboard on the same day still say a short retry is available, and the next day the status line calls it a review while the plan calls it a lesson to teach. If the learner takes that retry and does well, the topic loses its 'teach it first' treatment and comes back as an ordinary review. If the topic's lesson had already been given, even the quiz reply contradicts itself, naming a retry as the next step.
- *Why it matters:* Failing a check after placement is an ordinary event. The dashboard saved at the end of that sitting carries the false offer, and the tutor is told to voice it if the learner returns the same day; acting on it can replace a needed first lesson with a quiz and a plain review. The effect is limited to one topic, nothing recorded is wrong, and the next day's plan is right unless the retry was taken.
- *Fix:* In ettalib/session.py give _View one method, retry_offered(cid): quizzed, not completed, retries_today(cid) < RETRIES_OFFERED_PER_DAY, not failed_check(row), AND the newest entry in row['recent'] is not a check (a check that leaves the topic incomplete did not hold up). The last test is needed because failed_check is false once the topic's lesson is done, and the instruction is 'never after a check'.
- *Effort:* One rule moved into one function in session.py and called from three places in two files, plus a reworded resume reason; no stored field or event changes, and the existing resume and retry tests show what to assert.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C400. Nothing tells the tutor what to do when a learner brings homework or an exam problem**

- *What is true:* The instructions say nothing about a learner who brings a homework or set problem. The closest rule tells the tutor to answer an outside question briefly and steer back to the plan, which for a problem inside the curriculum means handing over an answer rather than coaching, with no word that it is not recorded and no link to the course topic behind it.
- *Why it matters:* Bringing a set problem is one of the most common things a learner asks a tutor, and the only rule that applies steers the tutor toward a terse answer and back to the plan; the effect is a weaker tutoring moment, not a wrong record, and the model's own judgment will often do better than the rule.
- *Fix:* references/teaching.md: add a short section 'A problem the learner brings' beside 'Practice and drills' (and add it to the contents line): ask what they have tried; coach one step at a time with questions and let them do the next step; give a full solution only after their attempt or when they ask to check finished work; say once that this is not recorded; name the course topic it belongs to (`search <words>`) and afterward offer that topic's lesson, review or test-out; save a `note` if it shows a gap;
- *Effort:* A few sentences in teaching.md and one short table row in SKILL.md. SKILL.md is 37,703 bytes against a tested cap of 38,000 (tests/test_instructions.py:414), so the row must be a pointer of under about 250 bytes or something else must be trimmed.
- confirmed · read in the documents · ordinary use · raised by 1 of 5 audits (1 finding)

**C026. An answer that matches the tutor-written key is auto-credited with no check that the key is right**

- *What is true:* By deliberate policy the tutor re-checks only answers the key marks wrong, so when the tutor's key is wrong and the learner makes the same mistake, the answer is credited, the learner is told it was right, and no step exists that would notice. No wrong key has been observed in a sitting (0 in 100 sampled questions), so this is a residual risk, largest on test-outs that place many topics at once.
- *Why it matters:* It needs a wrong key plus a matching wrong answer, and each occurrence is one question; but over a course of thousands of model-written questions it will occur, it is silent, it tells the learner something false, and it only ever inflates the record (a capstone test-out can place a whole subject on ten questions).
- *Fix:* In references/quizzes.md, after 'Check every option, not only the key', add for test-outs (capstones above all): after 'quiz new' and before presenting, solve every returned question again without looking at the key, or give the questions without the key to the answer-checker agent when there is one; if an answer differs, 'quiz discard', correct and reseal.
- *Effort:* The detection half is a paragraph in references/quizzes.md: solve a test-out again before the learner sees it, and use the existing discard and reseal when the key is wrong. No engine or stored-format change. Removing credit after grading is the harder half and belongs to the separate corrections issue.
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 4 of 5 audits (4 findings)

**C031. Unknown or misspelled fields in the files the tutor writes (quiz questions and judgments) are silently dropped, and a diagnosis can be lost**

- *What is true:* The engine reads only the field names it knows in a quiz file and in a judgments file and silently ignores every other name, so a misspelled or misnamed field ("pattern" for "error_pattern", "tolerence", a misspelled "misconception", "is_transfer": "true") is lost with no error or warning. The most consequential loss is the tutor's diagnosis of a wrong answer: the mistake is kept, but with no error pattern and no note for later lessons.
- *Why it matters:* No grade changes, but the diagnosis that later briefs and lessons are aimed at can vanish without a word, and the slip is an easy one for a model because the same thing is called error_pattern in a judgment and pattern everywhere it is shown back. It is bounded and recoverable (the mistake itself is kept, a relabel can add the pattern later, a lost tolerance still goes through to_verify), which keeps it below high.
- *Fix:* quizschema.py: add QUESTION_KEYS (type, prompt, concept_id, options, blanks, tolerance, common_wrong, rubric, explanation, difficulty, is_transfer, isTransfer, chart, plus id and figure, which canonical questions carry) and OPTION_KEYS (id, text, isCorrect, is_correct, misconception), and common_wrong entry keys (answer, misconception).
- *Effort:* An unknown-key check in two places (quizschema._repair_question/_repair_options and the judgments read in quizflow.record), following the pattern chart.py already has.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 2 of 5 audits (4 findings)

**C036. The saved report prints the question author's explanation unconditionally, so a stale explanation appears beside a corrected or overridden verdict**

- *What is true:* The written quiz report always prints the explanation that was written with the original answer key. When the tutor finds its own key was wrong and credits the learner (at grading or by a later correction), the report shows the answer as correct and then an explanation that states the wrong answer; after a correction made at first grading nothing in the report says the key was wrong. What the tutor is given for the chat review does not contain the stale text.
- *Why it matters:* A false mathematical statement is saved in a page the tutor points the learner to, but it needs a wrong key written by the tutor plus a learner who opens the report, and the page contradicts itself visibly (Correct, your answer -4, explanation says -2) rather than misleading silently.
- *Fix:* quizflow._report_question: when the question was credited with basis key_error (quiz['amended'][qid]['basis'], else the basis of the first-grading judgment in log entry 1, read through a small function in quizlog), do not print the 'Explanation' line; print a note in its place, then the tutor's feedback if any. Keep the explanation for equivalent_answer and for records without a log where no amendment says why.
- *Effort:* One function (_report_question in quizflow.py) plus a small reader in quizlog.py over data already stored (quiz['amended'] and log entry 1). Prototyped in about ten lines. One stored test fixture holds the old report text and must be updated.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 2 of 5 audits (3 findings)

**C123. A graph with nothing plotted on it, or with labels cut until they cannot be told apart, is accepted into a quiz without a warning**

- *What is true:* A quiz figure or lesson chart is accepted with no warning when nothing visible is drawn (a curve outside the chosen window or undefined on the whole range, or a line chart with one point) and when bar names are cut so short that several bars read the same or carry no name at all. The tutor never looks at the picture, so the learner is the first to see it.
- *Why it matters:* It needs the tutor to write a poor spec (a wrong range, long bar names), which a language model will do now and then, and the engine is the only reviewer of the picture; the effect is one confusing or unanswerable figure, softened by the value table that carries the full names.
- *Fix:* chart.py: add drawn_problems(spec) -> (problems, warnings), computed from the same values the bodies use: (a) function plot: a function with no finite sample inside the y window -> problem 'function N has no point inside the window x in [..], y in [..]'; (b) line chart: a series with a single point -> problem (suggest scatter); (c) bar chart: after _fit, any group label dropped, or two different names that became the same text -> problem saying how many characters fit and to shorten the names or use fewer bars;
- *Effort:* One new check in chart.py, called from the two places that already call repeated_tick_labels (chart.make and quizschema._repair_chart), plus tests and a sentence in charts.md; no stored data changes. It sits at the upper end of easy because four conditions have to be worded and tested.
- *Same change also covers:* C334
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 2 of 5 audits (2 findings)

**C042. A wrong answer mislabeled as a transfer question cannot be reclassified and depresses mastery**

- *What is true:* If the tutor wrongly flags an ordinary question as a transfer question and the learner misses it, the miss lowers mastery more than it should (in my run 73% and not complete, against 80% and complete), and the engine refuses to correct the flag, saying a wrong answer 'counts for nothing', which is not true. The flag can only be corrected on answers the learner got right.
- *Why it matters:* It needs the tutor to mislabel a question and then notice, but when that happens the learner is under-credited for the tutor's slip, completion can be withheld, the stated reason for the gap is wrong, and the engine's refusal tells the tutor something false.
- *Fix:* grading.lowering_marks: remove the _refuse_unless_right call for "not_transfer" (keep it for "set_aside"), so the mark is taken on right, wrong and blank answers to a transfer question. quizflow._lower_result: apply the 'not answered right' refusal to basis 'repeat' only. Reword the messages and docstrings that say a wrong answer counts for nothing (grading.py:11-14, 271-276, 302-308;
- *Effort:* Two validation branches (grading.lowering_marks and quizflow._lower_result) stop requiring a right answer for not_transfer; storage, report line, regrading and replay already handle the mark. Two existing assertions change, plus wording in comments and instructions.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (2 findings)

**C059. ZIP import deletes an unrelated learner file under archive/**

- *What is true:* Applying a zip import deletes every file under archive/ and pending/ in the target folder (whatever the capitals, at any depth), not only Etta's own two files there, and the dry run gives no warning. A brand-new Etta subfolder has nothing there to lose; a home created directly in a folder that already has an 'Archive' folder loses its contents for good.
- *Why it matters:* The files deleted are the learner's own, the deletion is permanent and the preview does not mention it. But the record must have been made directly in a folder that already has an archive or pending folder, while the engine and the instructions both point to a new Etta subfolder, so few learners could meet it.
- *Fix:* In transfer.py make _is_record_file strict: true only for etta.json, state.json, state.json.bak, pending/quiz.json, archive/history.jsonl (compared in lower case, as partkeys does) and history day files (part key 'log-...'). It is used by _own_record_files (what is removed), _replaced_by_design (what may be overwritten), _replace_record (write order) and _within_import_limits (counting order), so one change covers all four: any other file under archive/ or pending/ is then an ordinary learner's file, kept, and …
- *Effort:* One rule in transfer.py: what an import removes and replaces becomes the exact files the engine writes. No format or protocol change (partkeys and the shared record are untouched), and a three-line test proves it.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C087. A placement check left with 5/5 valid answers is reported as 'never learned', locks four topics, and offers no way to supply the missing answer**

- *What is true:* When one right answer on a six-question placement check is set aside as a repeat, the learner is told '5 of 5 right' and, in the same breath, that the check shows the topic needs work; four topics lock and a re-teaching lesson is queued. The six-answer minimum is sound, but the engine treats 'one answer short' as 'failed', and although a short retry would settle it and is accepted, the engine marks it unavailable and steers to a lesson instead.
- *Why it matters:* It needs a repeated question on a check that someone notices (the tutor is told to set it aside), which the engine does not prevent right after placement; when it happens the learner is told something false about a perfect score, four topics lock and a lesson is spent re-teaching known material, all recoverable within a day.
- *Fix:* Add one notion, 'a check short of evidence': the check's counted answers passed (recent[0].passed) and the window holds fewer than MIN_EVIDENCE_ROWS. (1) session.failed_check returns False for it, so the plan shows a plain review instead of a relearn 'never learned' and the brief drops after_check. (2) quizflow._retry_available offers the retry for it (a retry of 4 completes at 4 of 4).
- *Effort:* Two predicates and one sentence in two files (session.failed_check, quizflow._retry_available, quizflow._say_check); brief and the plan follow through failed_check, replay re-runs the same functions, nothing stored changes. Tried in-process and the plan, brief and next_up all came out coherent.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (6 findings)

**C114. Four concepts list correct mathematics as a common mistake (alg_049, linalg_022, trig_024, calc1_012)**

- *What is true:* Four of the 2,221 named mistakes describe correct mathematics: using Q inverse for Q transpose with an orthogonal matrix, substituting the point before solving for dy/dx, taking the square root of each factor in Heron's formula, and a quadratic-formula label that describes the correct formula. The tutor is told to warn learners off the listed mistakes, so each can turn into a false warning in a lesson.
- *Why it matters:* These are instructions the tutor is told to act on in ordinary lessons, and following them means telling a learner that a valid method is a mistake; it is limited to four concepts and a capable tutor will often notice, which keeps it below high.
- *Fix:* In tools/curriculum_src (linear_algebra.json, single_variable_calculus.json, trigonometry.json, algebra.json) replace each with a real, different slip, keeping four or five per concept: linalg_022 -> 'reverses_factor_order_writing_q_transpose_d_q'; calc1_012 -> 'substitutes_point_before_differentiating'; trig_024 -> 'forgets_the_square_root_in_herons_formula'; alg_049 -> 'drops_plus_or_minus_and_reports_only_one_root'. Rebuild with tools/build_curriculum.py, repackage.
- *Effort:* Four label strings replaced in three source files, rebuild and repackage. Labels are free text (the engine never checks a diagnosis against the list, quizflow.py:394 and brief.py:287 only pass them through) and no test names them.
- *Same change also covers:* C116, C117
- confirmed · measured · needs a slip by the tutor (the model) · raised by 1 of 5 audits (4 findings)

**C326. A multiple-choice question with two identical or numerically equal options is accepted, and the learner who picks the twin is marked wrong**

- *What is true:* A multiple-choice question with two options of identical text is accepted with only a warning, and one whose wrong option equals the right one in value (0.5 beside 1/2) is accepted with no warning; a learner who picks the twin is marked wrong by the key unless the tutor notices and overrides it when judging.
- *Why it matters:* It takes a badly built question, which a model will sometimes write, and the wrong mark is caught only if the tutor re-derives the answer at judging; the learner has in any case been shown an unfair question. The effect is one question and can be corrected by an override or an amendment.
- *Fix:* quizschema.py: thread the fresh flag (today's repeats_refused) through _repair_question into _repair_options. When two options have the same text (grading.option_text), add a problem naming both letters when fresh ('options a and b have the same text: a learner who picks the second is marked wrong') and keep the warning under replay.
- *Effort:* One function (quizschema._repair_options) plus passing the existing fresh flag to it, and three test assertions that pin the warning. The replay re-validation is the only coupling, and the repeats_refused flag shows how to handle it.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C328. With no tolerance, a correctly rounded answer to an exact math key is marked wrong by the key, and outside the physics subjects the author gets no warning**

- *What is true:* With no tolerance on a question the key marks a rounded decimal wrong against an exact key (0.333 for 1/3, 1.414 for sqrt(2)), and only the physics subjects warn the author about a missing tolerance. This is the documented design: the mark is provisional, the tutor is shown the answer beside the key and told to override an equivalent one, so the learner is marked wrong only if the tutor also misses it. Even a question that asks for '3 decimal places' with an exact key gets no warning.
- *Why it matters:* Rounded decimals against fraction, root and pi keys are everyday answers in the math subjects, so the tutor's check is exercised often and each miss marks a right answer wrong; the damage is one answer at a time and can be amended.
- *Fix:* quizschema._repair_question, fill-in branch (quizschema.py:303-323): when there is no tolerance and _PRECISION finds a rounding in the prompt, round the first numeric blank to that many places or figures and warn if mathq.compare(rounded text, blanks) is not 'correct' ('the prompt asks for 3 decimal places, but 1.414 would be marked wrong: add it to blanks'). That check is exact and adds no noise.
- *Effort:* A new authoring warning in quizschema.py beside the existing precision warning, computed from the prompt and the blanks, plus tests; no grading rule or stored data changes.
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C333. A fill-in written with two blanks is accepted, and filling in either one earns full credit**

- *What is true:* The 'blanks' list means the accepted ways of writing one answer. If the tutor instead lists the answers to two gaps, or both roots of an equation, the engine accepts the quiz without a warning and gives full credit, automatically, to a learner who supplies only one of them; the full answer goes to the tutor to judge.
- *Why it matters:* It needs the tutor to misuse the field and the learner to give half an answer, but then the credit is given without the tutor ever seeing it and cannot be taken back at grading; the both-roots case hides exactly the mistake (a forgotten root) such a question is meant to catch. A check when the quiz is made is cheap.
- *Fix:* In quizschema._repair_blanks (keep it there: number reading depends on call depth) compare the numeric values it already computes; when two differ by more than the tolerance, or about 2% when there is none, add a warning naming both and saying either alone earns full credit, so two values need a free_response or two questions. A warning suits the plain case, since 'give one solution' with ['2', '-2'] is legitimate.
- *Effort:* One added check in quizschema._repair_blanks plus a line in the reference and a small test. Two existing tests list different numbers in one question and need new sample data. A refusal, if wanted, must be relaxed during replay.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C334. Rapidly oscillating functions are plotted as a different, wrong curve, with no warning**

- *What is true:* Every curve is drawn from 241 evenly spaced points. With more than about 30 to 40 waves across one figure the heights are visibly wrong, and beyond about 60 the picture is a clean wave of the wrong frequency (a 440 Hz sine over one second is drawn as 40 smooth cycles), accepted with no warning in lessons and quizzes.
- *Why it matters:* It takes a badly chosen range (dozens of cycles in one 564-pixel plot), most likely when the tutor plots a physical frequency against seconds; the result is a convincing false picture that nobody checks. Bounded to one figure, and rarer than the other chart faults, so it sits at the low end of medium.
- *Fix:* chart.py: for each function, in every interval between two neighboring samples evaluate it at three points that are not on a regular grid (for example 0.31, 0.5 and 0.73 of the way across) and measure how far each lies from the straight line the picture draws, as a share of the window height. Count only intervals whose ends and in-between points are all finite and inside the window, so that poles and off-window stretches do not count.
- *Effort:* One detector of about 25 lines in chart.py and a sentence in charts.md; the drawing code and its tests are untouched. The detector must not use interval midpoints (see the fix sketch); with off-grid points it separated good from bad plots cleanly in 25 trial functions.
- *Same change also covers:* C123
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C367. Damage that one device finds in the shared record is not passed on to the device that could repair it**

- *What is true:* When a phone or chat finds a damaged part of the shared record it says so honestly and carries on, but neither its message nor its status says that a computer whose folder still holds that part can repair it. The computer is never told: it starts its next sittings with no warning, and the repair happens only if someone runs the check command there by hand.
- *Why it matters:* It needs prior damage to the shared record (today mainly a faulty multi-call save), and what is missing is bounded and still safe on the computer; but the shared copy then stays incomplete indefinitely with every device reporting all is well, which turns into real loss if the computer's folder is later unlinked or removed.
- *Fix:* (1) etta/skills/etta-tutor/scripts/ettalib/syncload.py _say (1262-1285): when a part failed, after 'Everything else is loaded.' add one sentence, for example 'If you also keep Etta in a folder on a computer, open Etta there and ask it to check your shared record: it can repair this from its own copy.' It must ask for the check, because opening Etta there does not repair anything by itself. Give it only in a chat working copy or a first load.
- *Effort:* Naming the remedy is a sentence in the engine's load message, its status warning and its check message, plus one row of sync.md. A periodic check on the computer is a separate, optional step (it reads the whole shared record each time), and telling the computer automatically would change the shared-record protocol;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C398. 'quiz new' does not compare a quiz with the plan the engine itself issued (difficulty, number of transfer questions, position of the right answers, coverage of the objectives), so a quiz that breaks most of the plan is sealed with one warning**

- *What is true:* The engine checks a quiz's form (length, at least one transfer question, one right option, no word-for-word repeats, American English, and the planned concepts on sheets) but never compares a single-concept quiz with the plan it issued: the number of transfer questions, the declared difficulty, where the right options sit and which objectives are covered are all taken on trust. A careless quiz that ignores most of the plan is sealed with at most an unrelated warning, and its labels go into the learner's record.
- *Why it matters:* A model that half-follows the plan (one transfer question instead of two, right answers all in one position) is an ordinary slip and it weakens what mastery measures, but nothing is lost and the effect is bounded; the mechanical checks would only catch carelessness, since whether a question is fair or really a transfer question stays beyond the engine either way.
- *Fix:* Do the cheap, honest part as warnings in quizschema._check_whole_quiz (pure, no record needed): (a) fewer transfer questions than the kind's usual mix (move QUIZ_MIX's transfer counts from brief.py to constants so both modules read them); (b) with four or more multiple-choice questions, every right option in the same position (or one position holding most of them). Warnings only, so replay of old quizzes is unaffected;
- *Effort:* The part worth doing is two warnings in one pure function (quizschema._check_whole_quiz) with no stored-format, replay or policy change; the bulk of the work is mechanical, adjusting the fixtures of about twenty tests that compare the warnings list exactly.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C004. Recovery-file import skips a quiz discard and leaves the replacement quiz readable at 10/10 but uncredited**

- *What is true:* If an unsaved sitting dropped a half-finished quiz and then completed a new one, adding that sitting back later fails: the dropped quiz is still open on the record, so the new quiz is refused, and its files are copied in anyway, which then makes every retry fail as 'repeated questions' until something else is recorded on a later day. The learner is told the quiz was not added, so nothing is hidden, but the credit for that quiz is lost unless the old quiz is discarded before the work is brought back.
- *Why it matters:* One finished quiz's grade and XP are not carried and retries are blocked, but the learner is told so, and it needs an unsaved sitting (a refused save or another device saving first) that also discarded a quiz the record still holds open.
- *Fix:* Contained fix, replay.py _quiz_step: when a set-aside quiz_discard names the quiz this record holds open, its answers are not submitted, and the newer record has no event for that quiz after the common point, plan a quiz_discard step that runs quizflow.discard under the replay's stamp (and does nothing if the quiz is already gone). Otherwise leave it and name the later quiz as now.
- *Effort:* About twenty lines in replay.py: one new step that drops the old quiz when the other side has not touched it. It needs no interrupted-call table entry, because running it again finds the quiz gone. Trialled with 345 existing tests passing.
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (3 findings)

**C300. The command-line file etta.py holds learner rules that belong in the engine's modules (the status reply, the request list, settings, the rebuild comparison), so any other caller gets only part of a rule**

- *What is true:* The command-line file builds the status reply, keeps the list of what the learner asked to do next, checks and stores settings and compares a rebuild, although its own description says it holds no rules. Because engine modules cannot call it, the replay of another device's work has its own copy of the settings rule and skips the step that takes a finished test-out off the request list, and one 'quiz record' command makes two saves.
- *Why it matters:* The placement has already produced three concrete faults (a second unguarded save in 'quiz record', a stale request after a replay, two hand-kept settings lists), but each is bounded: the day's plan filters the stale request and the settings lists agree today.
- *Fix:* Contained fix (do this; it is what the rating describes). (1) quizflow.record: when the kind is testout, call lessons.drop_request(state, quiz['concept'], 'testout') just before _grade_and_save, and delete the second commit from etta.cmd_quiz_record. One command is then one event, the replay of a test-out gets the rule for free, and the 'request_met' event is no longer written (replay.py:295 keeps ignoring old ones).
- *Effort:* Rated for the contained fix, which removes every demonstrated fault: about six lines in quizflow.py and etta.py put the request removal inside the quiz's one commit (tried on a scratch copy: three test files pass unchanged), one sentence in etta.py's description is corrected, and the settings rule moves to one small shared …
- *Same change also covers:* C336, C362
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (2 findings)

**C057. Export and the health check accept a truncated or unreadable quiz file (and a missing referenced figure); export then overwrites the good same-day backup, and with a linked record the next save replaces the good shared copy**

- *What is true:* When a recorded quiz's file is present but unreadable, the health check says the folder is healthy, the export says 'Your whole Etta record is saved' and replaces that day's earlier good export, and on a linked folder the next ordinary save puts the broken file into the shared record so every other device receives it. A quiz file that is missing altogether is noticed by the export (not by the health check); mastery, the schedule and the readable quiz report are not affected.
- *Why it matters:* It needs a quiz file that is already damaged (an interrupted rewrite on a folder that cannot rename, a cloud-drive conflict), and what is lost is the question-level record of that quiz, not mastery or the schedule. But the two tools whose job is to catch this both give a false all-clear, and the export and the shared record then replace the last good copies.
- *Fix:* 1) Add store.quiz_record_problem(home, quiz_id) -> None | 'missing' | 'unreadable' (file absent; or present but not a JSON object whose quiz_id equals the id). 2) transfer._choose: for every id in _quizzes_referred_to(state) | recorded_quizzes, count 'unreadable' as lacking too (keep carrying the damaged bytes), so complete is false, the warning fires and export_bundle writes the -incomplete name beside the good zip; word the say/warning as 'lacks or cannot read N quiz record(s)'.
- *Effort:* Export and doctor: one small check (parse the file, confirm it is an object whose quiz_id matches its name) called from transfer._choose and etta.cmd_doctor, with two or three tests; no stored format changes if a damaged record is counted under the existing 'quiz_records' lacking entry.
- *Same change also covers:* C061, C063
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 3 of 5 audits (7 findings)

**C003. Retrying sync after a folder could not be deleted removes the set-aside copy of a finished sitting**

- *What is true:* When another device saved first and this device's folder has just been replaced by the newer record, a failure to delete the temporary download folder makes the engine say 'run sync next again', and that second run can delete the only copy of this device's unsaved sitting without saying anything. It happens only when the failure leaves one particular file (checked.json) in that folder; if that file was already deleted, the retry adds the work back correctly.
- *Why it matters:* A whole unsaved sitting is lost silently and the engine's own retry instruction causes it, but it needs another device to have saved first and a deletion failure (or a stop) at one particular step; the fix is small, so it should not wait.
- *Fix:* sync.py _replace: read syncload.checked(home) before apply; when apply answers not applied and base.json's head gen and plan equal the checked load's head, the folder already took this load: clear incoming/ (syncload.cancel), insert the replay stage and keep the set-aside copy. Delete the set-aside copy only in the other case.
- *Effort:* One function, sync._replace, has to tell 'this load was already applied' from 'the folder moved elsewhere' by comparing base.json with the checked head; about ten lines plus one test built from the mock I used. No format change; five sync test files pass with the trial.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C012. After some crashes during sync the engine reports 'ready' while set-aside work is still waiting to be merged**

- *What is true:* If a sync is killed after this copy took the newer record but before its own set-aside work was added back, and the tutor's next step is an ordinary recorded command rather than a sync command, the engine saves and reports ready while that work is still waiting. On a computer it is added back at the next session's start or close. In a chat that simply ends without a closing sync, the waiting work (a recorded quiz, for example) disappears with the chat's workspace, and nobody was told.
- *Why it matters:* A recorded quiz can be lost for good after the engine said it was ready, and chats are usually left rather than closed. It still needs two devices, an interruption during the merge itself (a few tenths of a second in tests), and a tutor that goes on without running the sync command the instructions name.
- *Fix:* In sync.reply_field (sync.py:1180-1223), before machine.begin(JOB_SAVE): when any folder in syncstate.aside_dirs(home) can be read whole (_aside_whole), return {'then': 'sync next'}, a reply shape the tutor already follows; plain `sync next` then resumes the interrupted job, replays and saves. Skipping unreadable copies keeps a damaged one from holding up every save, so this does not depend on the damaged-file fix.
- *Effort:* A few lines in sync.py (the reply field of a recorded command, and the brief shown by open) with a flow test; no format or protocol change. Trialled: the existing sync tests pass unchanged.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C015. 'open' performs a curriculum upgrade (writes history and state) while a sync apply is unfinished**

- *What is true:* When a sync load or join was cut short and the curriculum has since changed version, `open` records the curriculum upgrade into the half-moved folder. After an interrupted load this can leave a duplicate history entry that the health check flags from then on and that spreads to the shared record. After an interrupted join, `sync next` refuses to finish and other commands refuse until it has: a folder being linked for the first time can only be freed with `sync unlink`, which nothing suggests, and an already linked folder cannot be freed by any command.
- *Why it matters:* It needs two uncommon things together (a sync cut off while files were being moved, and a curriculum version change before the next `open`), but it can block the learner's folder with no guidance on the way out, or leave a permanent flaw in the history that reaches every device.
- *Fix:* etta.py with_upgrade: when .etta-sync/apply.json exists, do not call store.record_curriculum_upgrade; leave the change pending (the state keeps _curriculum_changed, and the next commit or `open` after `sync next` records it) and keep the reply's sync field pointing at `sync next`. As a backstop for any other indirect writer, store._save_held refuses with E_SYNC_LOAD_UNFINISHED when the marker exists, before its first write (record_curriculum_upgrade and commit both pass through it).
- *Effort:* Two small edits, one in etta.py and one in store._save_held, with one test per case; a prototype fixed both reproductions and passed 15 of the store, command-line and sync test files.
- *Same change also covers:* C014
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (2 findings)

**C058. Retrying an interrupted ZIP import erases study done since, when a working copy or older engine bypassed the import marker**

- *What is true:* After a zip import is cut short, a session that works through a sandbox copy of the folder (or an older engine) can still study in it, because the copy list does not include the 'import unfinished' mark. Running the import again, which the engine's own error message recommends, then silently erases everything studied since and reports a healthy record.
- *Why it matters:* The loss is silent, complete for the sittings in between, and prompted by the engine's own advice. It needs an unfinished import followed by a bridged-copy or older-engine session on the same folder, which is an uncommon combination, so it is at the low end of medium.
- *Fix:* Contained fix (rated here): 1) references/storage.md, "Bridged" step 1: add .etta-importing to the files copied when it is present; the engine then refuses to study in the working copy, exactly as it does in the folder. 2) transfer.import_zip: name .etta-importing in the reply's `removed` after store.end_import, so that an import finished in a working copy also clears the mark in the learner's own folder (today it does not, and the folder would stay refused).
- *Effort:* The contained fix is one name in the copy list in references/storage.md and one path added to the import reply, with a small test. The guard inside the retry touches the recovery logic for interrupted imports at every cut point, so it is a separate and harder piece.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (3 findings)

**C063. Export and recovery promise completeness without comparing history, snapshot and readable files**

- *What is true:* The export, the health check and the rebuild each decide whether the record is whole in their own way: the export only checks that quiz files exist and counts history from the second event, and the health check compares nothing. One shared check used by the export and the health check closes the gaps. A full restore-and-compare on every export is not needed; the tests already do that for healthy folders.
- *Why it matters:* The same question answered three ways has already produced two false 'complete' answers and a health check that passes on both, and each further check added to one place will drift from the others. The triggers are damaged or partial folders, not ordinary use.
- *Fix:* Add one function (in store.py, or beside transfer._own_history) that returns {history_missing, history_unreadable_lines, quiz_records_missing, quiz_records_unreadable}. history_missing counts the sequence numbers absent from 0 to the state's seq, so the change to transfer._own_history is to start at 0 instead of 1. Do NOT reuse store._missing_events for this: it ignores everything before the last whole-state event, so an export lacking early history would be called complete.
- *Effort:* One function that reports what a folder lacks, called from the export and the health check: two or three files, a handful of new tests, and two existing tests whose expected count goes up by one. No format change. A real restore on each export would be the expensive part and is not worth building.
- *Same change also covers:* C057, C061
- real, but narrower than claimed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (2 findings) · umbrella over C057, C061

**C070. After an interrupted recording, open still offers the recorded quiz as pending and the suggested 'quiz discard' deletes its chart**

- *What is true:* If a quiz's result is saved but its in-progress copy is not removed (the save or the process is cut short just after the result is written; no write error is needed; a folder that refuses to delete files has the same effect), the next sitting is told the quiz is still waiting to be judged, the tutor judges it again for nothing, is refused, and is told to run quiz discard, which then deletes the chart images of the quiz that was recorded. The grade, XP and mastery are intact; the saved quiz report is left with a broken picture and nothing redraws it.
- *Why it matters:* It needs an interruption in a narrow window (after the history line, before the pending file is deleted), but then the engine's own recovery instructions first send the tutor down a wasted judging round and then delete a file the learner's record points to, with doctor still reporting healthy. The loss is bounded to chart images of one quiz; no grade or progress is affected.
- *Fix:* quizflow.py: (1) in discard, compute leftover = _in_record(home, state, pending) once and pass keep_figures=leftover to _log_dropped, which then skips the figure-deleting loop and only clears pending/quiz.json (the figures belong to the recorded quiz). (2) in status, when answers are in and _in_record(...) is true, add already_recorded: true and replace next_step with 'This quiz is already in the record; run quiz discard to clear the leftover copy;
- *Effort:* Two small changes in quizflow.py (discard/_log_dropped and status) plus a test with a chart; no stored format changes. The behavior lock keeps no stored baseline (it compares a recording made before with one made after), so the new status wording only shows as an expected difference in that comparison.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (2 findings)

**C404. After an error that comes later than the save, the reply does not say the learner's work was saved, and the tutor is told to carry on without recording**

- *What is true:* If anything fails after a command has already saved the learner's work, the error message does not say the work was saved, and the tutor's instructions for an internal error say to carry on without recording, so the tutor would tell the learner a recorded quiz was not recorded. The record itself is correct; only the message and the instruction are wrong.
- *Why it matters:* It needs an engine fault or a refused file deletion right after a save, which is uncommon, and no work is lost; but when it happens the tutor is led to state something false about the record, and status keeps offering the already-recorded quiz for recording.
- *Fix:* 1) store.commit: once the whole commit has succeeded, set a working key such as state['_saved_seq'] = seq (keys starting with '_' are never written). 2) etta.run: bind call = None before the try; in both except branches, when call's state has that key, add 'saved': true and 'saved_seq' to the error. Replace the fix text only for E_INTERNAL ('The change itself was saved; read it back with status, or quiz review <id>, and tell the learner what was recorded').
- *Effort:* A small marker in store.commit, the two except branches of etta.run, one guard in quizflow.record and one row of SKILL.md. Only error replies gain fields; nothing stored changes. The one trap is that a correction must still be repeated after a failed file write, so its advice must stay as it is.
- *Same change also covers:* C336
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C016. Shared record verifies as complete, and open/doctor report healthy, while a history event is missing**

- *What is true:* No progress is lost: the saved state stays correct. What is true is that the health check never looks for missing or unreadable history entries (it even counts an unreadable line as an entry), so it says 'healthy' where `rebuild` and `export` report a gap, and nothing repairs a hole in the middle of the history. With a shared record, entries recorded while that week's history could not be loaded are never uploaded, while sync status says nothing is unsaved.
- *Why it matters:* The trigger is uncommon (a damaged or missing history file or store document) and the learner's progress is untouched, but the history is the last fallback for the state and the one command meant to report on the record calls it healthy, so the tutor passes on a false reassurance and the weakened fallback is never noticed or repaired.
- *Fix:* etta.py cmd_doctor: report missing_events, the numbers absent between two events that are both present after the last whole-state event (the interior part of store._missing_events), and set healthy false when there are any. Do not count a history that merely starts late or ends before the snapshot, and skip the check when base.json marks a history week as not held, as transfer.py:389 already does for the export.
- *Effort:* The rated fix is the health check: it reuses the gap count that rebuild already computes, in etta.py, plus a paragraph in references/storage.md. The care needed is not to alarm on a harmless torn line or on a working copy that rightly holds part of the history.
- *Same change also covers:* C063
- real, but narrower than claimed · reproduced by running it · needs a damaged or odd file · raised by 2 of 5 audits (3 findings)

**C346. The learner's state and concept row have no declared or enforced shape: any value that serializes as JSON is saved, checksummed and reported healthy, the two default-row tables differ, and the only full listing is an outdated one in SPEC.md**

- *What is true:* Nothing declares or checks the shape of the learner's state: any value that can be written as JSON is saved and called healthy, and an export file with one wrong-typed setting imports cleanly and then breaks open, status and session until the setting is set again. The engine itself was not shown to write such a value; today it takes a crafted or damaged file, a future bug, or a newer engine on another device. The concept row is defined in two differing tables and a dozen fields are in neither.
- *Why it matters:* A missing safeguard, not a present fault: a learner meets it only through a bad file or a later bug, and the record stays recoverable. The cost that is paid now is in changes: each new row field has to be added by hand to several lists, and a missed one fails silently.
- *Fix:* Step 1 (easy, do first): a new ettalib/shape.py with one table of the known top-level sections, settings and row fields (name, type, range, default) and problems(state) -> list of plain sentences; unknown fields pass, so a newer engine's or an older curriculum's data is never refused. Call it in transfer._zip_state and the legacy JSON import (E_BAD_IMPORT naming the field, in the dry run), and in etta._report_state so doctor reports 'state_problems' and healthy false.
- *Effort:* Rated for the contained first step: one new table of fields and types, called from the import and from doctor; no stored byte changes and existing tests pass. Checking at every save and load, and replacing the hand-kept lists, crosses several modules and needs the owner's choice of refuse, repair or report;
- *Same change also covers:* C151
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (5 findings)

**C406. Doctor says healthy when the quiz in progress is damaged, and doctor and status can crash on an unreadable entry in the history folder**

- *What is true:* The health check says the folder is healthy even when the quiz in progress is damaged and lost, and one unreadable entry in the history folder (or an absurdly nested state file) makes every command that opens the record, the health check included, fail with an internal error whose only advice is to run the health check.
- *Why it matters:* The triggers are damaged or odd files, which are uncommon, but the effect of the history case is a learner who cannot open their record at all with a circular instruction, and the health check is the command the instructions rely on when something has gone wrong.
- *Fix:* store._read_tail (store.py:890-892): treat a None modification time as a reason to read the file (`mtime is None or mtime > snapshot_mtime`). store._read_json and transfer-side readers of learner files: catch RecursionError with ValueError, as etta.read_json already does (etta.py:189). etta.cmd_doctor: run each check (probe, _report_state, _history_events, repeated_seqs, records_behind) in its own try/except Exception and put a failed check in the report as a finding with healthy false;
- *Effort:* Three contained edits in store.py and etta.py with obvious correct behavior, no format change, and each provable with a few lines of test.
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (1 finding)

**C132. Release verification is reproducible in practice but not self-contained or automated**

- *What is true:* A release is made by hand across two repositories: build in one, copy into the other, with no command that checks the copy, the tests or the version number. Today's files are correct and can be rebuilt byte for byte, but the hand step once left older wording in the source folder for seven revisions, and the README still quotes an old count of prerequisite links.
- *Why it matters:* The structural gap has demonstrably produced a published mismatch and a stale README count, and can again because each release is carried out by an agent starting fresh; the effect so far was bounded and repaired, and nobody outside has been affected. Signatures and provenance records add nothing for a project with no users or license yet.
- *Fix:* The core is steps 2, 4, 5 and 6; the rest can follow. Add claude-plugin/tools/release.py (standard library only) taking the path of the public checkout: (1) refuse when 'git status --porcelain' of the development repository is not empty; (2) run the whole suite and stop on any failure; (3) call package.build() into dist/;
- *Effort:* One new development tool of roughly 150 to 200 lines beside tools/package.py plus a small test using temporary git folders; no engine code, no stored format, no decision required. It would be hard only if the owner chose to merge the two repositories instead.
- *Same change also covers:* C130, C133, C134, C135, C309
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (2 findings) · umbrella over C130, C133, C134, C135

**C303. The answer checker has no nesting limit of its own, and the project made a rule that no function call may be added between a command and the parser**

- *What is true:* How many nested brackets the answer checker will read depends on how deep the program's call stack happens to be (197 when called directly, fewer with more calls above it), because it relies on Python running out of stack. To keep that number fixed the project wrote a rule, repeated in four modules and the architecture guide, that no function call may be added between a command and the checker. No learner is affected; the cost is a rule that forbids ordinary restructuring of the grading path.
- *Why it matters:* No learner can meet it, but the rule sits in the architecture guide and constrains every change on the path from quiz new, submit and record to the checker, including the split of the two largest quiz modules, to protect a number nobody needs.
- *Fix:* mathq.py: add a constant (DEPTH_MAX = 32, as plotexpr) and self.depth = 0 to _Parser; in factor() increment on entry, return None when it exceeds the limit, decrement on exit (expr/term/power/atom all recurse through factor, so brackets, sign chains and power chains are all bounded and the parser never uses more than about 5 x 32 frames). Keep the RecursionError catch as a backstop or drop it.
- *Effort:* A depth counter of a few lines in one class in mathq.py, one test, and deleting the rule from five places; no reply, file or stored value changes for any answer a person would type.
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (4 findings)

**C309. The development repository has no single page on how to develop, test and release the plugin**

- *What is true:* The development repository has no page that says how to work on the plugin: how to run the tests, raise the version, build the packages and publish them to the public repository. Pieces are scattered across the architecture guide, a comment in constants.py and the packaging tool's description, and the publishing step is written nowhere.
- *Why it matters:* Every release repeats steps held in memory, and the unwritten publishing step has already let the public pages fall out of step (a stale count, two differing descriptions, no version tag). It affects no learner directly, and the build itself is guarded by package.py, so it is not high on its own; the checker's 'high' leaned on the separate fact that nothing runs the tests automatically.
- *Fix:* Add claude-plugin/README.md (kept outside etta/, so package.py still ships only the plugin) with: what each folder is; how to run one test file and the whole suite with a relative path ('cd tests && python3 -B -m unittest discover'), how long it takes and which files are quick; the rules for a change to the engine (docs/ARCHITECTURE.md section 5, behavior_lock for no-change edits) and to a concept (edit tools/curriculum_src, run tools/build_curriculum.py);
- *Effort:* One new documentation page of about a hundred lines and a one-line pointer from the top-level README; every fact it needs already exists in ARCHITECTURE.md, constants.py and package.py. No code changes.
- *Same change also covers:* C130, C133, C134, C323, C384
- confirmed · read in the documents · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C310. The test that no concept id ever disappears covers only 421 of the 550 concepts**

- *What is true:* The test that guards against a concept id disappearing or changing subject checks only the 421 concepts and 38 projects inherited from the old desktop app; the 129 concepts added since (and, for this test, the 5 newer projects) can be renamed or removed and the build and both curriculum test files still pass. A learner's progress on a renamed concept would then sit in the record unused, with only doctor mentioning it.
- *Why it matters:* Nothing is wrong today, but the course content is still being revised (splits, renumbering and prerequisite edits are expected), and one careless rename by a person or an agent would silently strand every learner's mastery, mistakes and review date for that concept with no test failing. It needs a developer slip and there are no learners yet, so not higher.
- *Fix:* 1) Regenerate tests/fixtures/legacy_ids.json from the published build (the public repository's data/curriculum/index.json is the right baseline: it is what has actually shipped) so it holds all 550 concept ids and 43 project ids with their subjects. 2) In tests/test_curriculum_build.py, test_every_id_ever_shipped_is_still_there_in_the_same_subject, add the reverse check: set(self.cur.ids()) - set(legacy['concepts']) and set(projects) - set(legacy['projects']) must be empty, with a message saying 'a new id: add it …
- *Effort:* A data edit (add 129 + 5 ids with their subjects to the fixture) plus one added assertion in one test; no engine code, no stored format, nothing else reads the fixture except two tests that only look ids up in it.
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C312. The four design documents are layered history written as current rules, with stale rules beside live ones, and the architecture guide sends a new reader to the superseded specification first**

- *What is true:* The four design documents record decisions in the order they were made, so a reader has to work out by hand which statement is current, and the first document the architecture guide sends a newcomer to is the superseded one. Current accounts do exist in the tutor's reference files (engine.md for mastery, scheduling and rewards; quizzes.md, storage.md and sync.md for the rest) and in the module descriptions, but the guide does not point a developer to those reference files as such.
- *Why it matters:* Each new reviewer or coding agent that follows the guide's reading order spends its first effort on about 6,500 words that are partly struck through or overruled, and stale rules stated in the present tense can be taken for intended behavior when judging design against defect. No bug has been traced to it and both specifications warn the reader at the top, so it is not higher.
- *Fix:* 1. docs/ARCHITECTURE.md section 6: make step 1 'references/engine.md (how mastery, the schedule, unlocking, the plan and rewards work now), then SKILL.md "Running the engine"', with quizzes.md, storage.md and sync.md named as the current account of their areas, and point step 5 to engine.md beside SPEC-2.md section 2; move SPEC.md to the end as 'background: the owner's requirements and priorities; its rules are history'. 2.
- *Effort:* The part worth doing is documentation only: reorder one list in ARCHITECTURE.md, add a short notice at the top of each design document, and optionally move the three supporting folders, which needs one path change in tests/test_instructions.py.
- *Same change also covers:* C141, C311, C313, C346
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C316. No guide says how to write, change or review a concept, and nothing records which concepts were reviewed**

- *What is true:* Changing the course is mechanically simple, but no document tells an author what the three difficulty levels mean, how to word an objective or a mistake, what must be a prerequisite, how ids are chosen and kept, or when the curriculum version goes up; and nothing records which concepts a knowledgeable person has checked. The conventions exist only as habits visible in the data.
- *Why it matters:* The course is the largest body of teaching content and every change to it is made without written rules; two outside reviews each found content errors, and at least the ambiguous mistake name and the missing prerequisites are the kind a stated rule helps prevent. A guide would not by itself have caught the subject-matter errors, which is why this is not higher.
- *Fix:* Write docs/CURRICULUM-AUTHORING.md (about two pages) and point to it from docs/ARCHITECTURE.md and the docstring of tools/build_curriculum.py: what tiers 1, 2 and 3 mean and that tier 3 triggers a second worked example; three objectives, each one observable skill; error patterns that name one specific wrong action and cannot be read as the right method; prerequisites must cover everything the objectives use;
- *Effort:* The authoring guide is one new document in the development repository, written from conventions the data already follows. The review list is a separate, optional step: recording reviews is cheap, but it only has value once someone qualified actually reviews concepts.
- *Same change also covers:* C310, C314, C315, C317, C322, C379
- confirmed · read in the documents · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C323. The public repository's CLAUDE.md, README, index and marketplace file are kept only there, outside every test and the packaging step**

- *What is true:* The public repository's CLAUDE.md (which starts the tutor and says where a record may go), its README, index and marketplace file are written by hand in the public repository only; no test reads them and the build does not produce them. They have already drifted in small ways: one count is off by four and three descriptions of where the record is kept disagree.
- *Why it matters:* CLAUDE.md is an instruction the tutor acts on in every session opened in the repository, yet it is the one instruction file outside the tests that pin every other one, and the README's version and counts must be hand-edited at each release. The drift so far is cosmetic, so it is not higher, but each release can add more without anything noticing.
- *Fix:* 1. Keep the sources in the development repository, e.g. claude-plugin/public/{CLAUDE.md, README.md, index.md, marketplace.json}. 2. Tests: add that folder to tests/test_american_english.py:365-366; extend ReadmeCounts in tests/test_review_fixes.py:363-381 to read public/README.md and to check objectives, named mistakes, sections and prerequisite links against the built curriculum, and the stated version against constants.SKILL_VERSION;
- *Effort:* Move four small files into the development repository, extend two existing tests to read them, and add a short copy step; no engine code, stored format or behavior changes. It is at the upper end of easy because a publish step has to be written where none exists.
- *Same change also covers:* C134, C138, C141, C309
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C375. Nothing ever raises the data format number in an existing record and there is no upgrade step, so the guard against older engines is only half built**

- *What is true:* An older engine correctly refuses a record marked with a newer data format, but no engine ever writes a newer number into an existing record, so raising the format constant alone would protect nobody. Nothing is wrong today: the additions made so far were ones older engines can ignore. The first change they cannot ignore must bring both the conversion and the new number.
- *Why it matters:* No effect until the format changes, and the refusing half is already in every shipped engine. But several fixes now on the table change the stored format, no test would notice a forgotten stamp, and the result would be an older device saving over a newer shared record.
- *Fix:* In store.load, after _refuse_newer_schema and before the state is handed out, run an ordered table UPGRADES = {} (from-version -> function(state)) up to constants.SCHEMA_VERSION and set state['schema_version'] after each step; a missing step is an error, so nobody can raise the constant without deciding what conversion is needed. The next commit's patch then records the number by itself. Do NOT simply set the number in commit: that labels unconverted data as converted.
- *Effort:* A short loop in the load, a marker update and one test with the constant patched; at format 1 the list of steps is empty and no stored byte changes. Writing a real conversion step (state, backups, history patches) is work for the day the format changes, and is not small then.
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C384. Nothing marks which development tests are quick, so there is no known fast set to run before a change**

- *What is true:* The development tests take six to eight minutes run one file after another, and nothing says which files are fast. The only written command for the whole suite sits in the older design documents with a folder path that no longer exists. The slow time is spread over a dozen files, most of which start the engine as a separate program for every command, so the useful remedy is a command that runs the files side by side (an outside reviewer measured about two minutes for 55 of the files, four at a time), with an optional short list for a quick check.
- *Why it matters:* Every change to the engine meets it: with no automatic run and no working command written down for the whole suite, people and agents run a guessed subset, so a regression in an unguessed file goes unseen; the many fixes that follow this audit will each pay this cost.
- *Fix:* Add tests/run.py (standard library): discover test_*.py, run each as 'python3 -B -m unittest <file>' in its own process with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count()), print per-file time and result, exit non-zero on any failure, and treat a skipped count above the known platform skips as worth printing.
- *Effort:* One new standard-library script and two sentences in ARCHITECTURE.md; the tests are already independent of one another, so nothing in them has to change.
- *Same change also covers:* C130, C309
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C401. An unexpected error reports only the innermost frame, often inside Python's own library, and the traceback is kept nowhere**

- *What is true:* When the engine hits an unexpected error, its reply names only the last line of the traceback, which is often inside Python's own library and names no Etta file, and the full traceback is kept nowhere. Separately, the final step that prints the reply is not protected, so the promise of always printing one valid JSON object is not enforced there, though no case was found that breaks it.
- *Why it matters:* Internal errors are an expected event with a model writing the input files (odd inputs are known to cause some), there is no telemetry, and this one line is all a maintainer gets from a learner's machine; when it names a library frame the fault cannot be located without reproducing it.
- *Fix:* etta.py internal_error(exc, fix, command=None): from traceback.extract_tb take the frames whose filename lies under the scripts folder (os.path.dirname(__file__)); set 'where' to the innermost of those ('quizflow.py:1234 in _save_record'), add 'raised_in' with the innermost frame of all when it differs (the library frame), add 'trace': the engine frames as short 'file:line in name' strings, innermost last, capped at about 12, and 'command' (args.command plus the sub-action).
- *Effort:* Two small functions in etta.py change and the reply only gains fields; the existing test asserts the code and that 'where' contains '.py:', which still holds. No stored format is involved if the traceback goes in the reply and not in a file.
- *Same change also covers:* C404, C405
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)


### Easy fixes, low importance (133)

Cosmetic, rare, self-healing or cheap to live with. Worth folding into the next change that passes by; items marked *nit* are not worth a change of their own.

**C038. A stated guess counts fully as knowledge and the credit cannot be removed**

- *What is true:* A right answer the learner says was a guess keeps full credit, and the engine has no place to record that it was a guess; this follows from how the tutor is told to handle guesses (go over the question, and after a test-out or check save a note). On an ordinary quiz no note is asked for, so the next review does not know to probe that question.
- *Fix:* references/quizzes.md 'Reviewing results' item 7: on any quiz, when going over a stated guess shows the learner cannot do it, save a dated `note` naming the concept and the question; when they can explain it, nothing more is needed.
- deliberate design · reproduced by running it · ordinary use · raised by 2 of 5 audits (3 findings)

**C056. The answer parser does not read notation learners normally type (a leading plus sign, '2pi', e-notation, the Unicode minus), so such answers are not graded by the engine**

- *What is true:* The checker does not read a leading plus sign, a number written next to pi, sqrt or a bracket, e-notation, or the Unicode minus, times and pi characters, so such answers go to the tutor to judge instead of being compared mechanically; no answer is marked wrong because of it. A number the tutor writes into the answers file without quotes can also be stored as '1e-05', and a key written as '2pi' is accepted with no warning although nothing can then match it mechanically.
- *Fix:* Step 1 (small, safe, prototyped). (a) mathq.numeric_value: before reading, map U+2212 to '-', the multiplication sign and middle dots to '*', the division sign to '/', Greek pi to 'pi'. (b) In the strict reading only, accept one leading '+';
- *Same change also covers:* C327
- confirmed · reproduced by running it · ordinary use · raised by 2 of 5 audits (2 findings)

**C122. The dashboard's Subjects table makes the page scroll sideways on phones**

- *What is true:* Both auditors were right about different tables. Once a learner has more than a week of history, the 'By subject' progress table, which is always shown, makes the dashboard about 411 pixels wide, so it scrolls sideways on phones up to 390 pixels wide with nothing opened; separately, opening 'Show as a table' under Subjects makes the page 443 pixels wide.
- *Fix:* dashboard.py: add `.tablewrap{overflow-x:auto}` to CSS and emit `<div class="tablewrap"><table>...</table></div>` at the five places a table is written (_html_subjects 1039/1047, _html_progress 1251/1257 and 1261/1272, the forecast 1409/1415, the project journal 1541/1548), ideally through one …
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 2 of 5 audits (4 findings)

**C138. README states 1,209 prerequisite links; the data has 1,213**

- *What is true:* The README says the course has 1,209 prerequisite links; the shipped data has 1,213. The number went stale when four prerequisites were added and the README, which no test reads, was not updated.
- *Fix:* Change README.md:26 to 1,213 now. To stop it recurring, do not build a generator: once the public README, CLAUDE.md and index.md are kept in the development repository, extend the existing ReadmeCounts test (tests/test_review_fixes.py) to read the root README as well and to check sections, learning …
- *Same change also covers:* C117, C323
- confirmed · measured · ordinary use · raised by 2 of 5 audits (3 findings)

**C041. Placement quizzes can never be amended, and the dispute instructions do not say so**

- *What is true:* A placement check cannot be corrected after it is recorded, on purpose. Missing credit is made up by a test-out; credit given too generously can be undone by teaching and quizzing the concept, and is sometimes caught by the short check before a lesson that builds directly on it, though not every placed concept gets one. The tutor's instructions on disputes do not mention any of this, so the tutor finds out from the engine's refusal, which covers only the missing-credit case.
- *Fix:* references/quizzes.md 'Amending': add that a placement check is never amended or relabeled; if it did not credit something the learner knows, offer a test-out of that concept;
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C046. Relabeling a mistake keeps the withdrawn question as the saved example for the old error pattern**

- *What is true:* When two wrong answers on one quiz share a mistake label and the one kept as the example is relabeled, the old label keeps that withdrawn question, answer and note as its example. The label and its count are right; only the illustration shown to the next tutor belongs to a different mistake.
- *Fix:* In _move_relabeled, when the kept entry of the old label has more than one sighting and its example is the relabeled question (same q, a and date as _mistakes gives for the old result), pass _move_mistake a replacement example: another wrong answer of this quiz and concept that still carries the …
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C076. Reteaching a lesson replaces the same notes page; earlier notes are not retained**

- *What is true:* Each concept has one notebook page, and finishing the lesson again with new notes replaces it; this is the documented way to correct a page and a test holds it in place. The earlier text is not kept anywhere by the engine, so a re-teach leaves only the newest page.
- *Fix:* Keep one page per concept. Optionally add one sentence to the "Teach me X again" bullet in references/teaching.md:86: when saving a page for a concept taught before, first read the existing page (lessons/<subject>/<concept id>-<title>.md) and carry forward what still holds, in particular the …
- deliberate design · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding) · nit

**C082. Correcting a lesson's notes by re-running 'lesson done' also records fresh learning activity**

- *What is true:* The documented way to correct a saved lesson page is to run 'lesson done' again, and on any later day that also records a finished lesson: the lesson date and the page's date move, the day counts toward the streak, and the engine believes the lesson was taken again. That belief has a scheduling effect: the next review passed before its date came back in 34 days where it would have stayed 168 days away.
- *Fix:* Add `lesson notes <concept> --notes-file <file>` (lessons.rewrite_notes, wired in scripts/etta.py beside cmd_lesson_done): refuse when the concept has no finished lesson; write the page through _write_notes with the ORIGINAL lesson_done date in the header and a 'Corrected <today>' line;
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (2 findings)

**C094. Capstone guidance says the whole subject must be held; the engine checks only direct prerequisites**

- *What is true:* A capstone opens when its own listed prerequisites, the subject's final concepts, are held. In normal progress that means the whole subject has been worked through, but an earlier topic that later falls overdue or slips below the bar does not close the capstone again, although two reference sentences say the whole subject must be held.
- *Fix:* Keep the engine rule (one unlocking rule for every concept). Reword etta/skills/etta-tutor/references/engine.md:55 to 'A capstone's prerequisites are the subject's final concepts, so it opens once those are held, which in practice means the subject has been worked through;
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding) · nit

**C111. Thermodynamics capstone test-out leaves out six concepts, but the docs say a capstone covers the 'whole subject'**

- *What is true:* Every tutor instruction that describes a capstone test-out already states the thermodynamics exception, and the engine tells the tutor and the learner at the moment it matters; only the public README says a learner can test out of 'a whole subject' without it. The exception is also permanent, not 'until quantum mechanics is available': a thermodynamics capstone test-out never credits the five quantum-statistics topics or the capstone, even for a learner who already holds quantum mechanics.
- *Fix:* README.md after line 73 add: 'One exception: thermodynamics' quantum-statistics section and its capstone rest on quantum mechanics, so a thermodynamics test-out covers the rest of the subject and those topics are taken after quantum mechanics.' Leave references/onboarding.md alone: line 75 already …
- *Same change also covers:* C110
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C113. Two quantum topics use material before it is taught (qm_013, qm_040)**

- *What is true:* Two quantum objectives reach ahead: one asks for commutators of the angular momentum operator four concepts before that operator is introduced (and duplicates that later concept's first objective), and one states the density of states 'for spin-1/2 particles' four concepts before spin is taught. Both are wording slips in the objectives, not ordering errors that a new prerequisite could fix.
- *Fix:* In tools/curriculum_src/quantum_mechanics.json: qm_013 objective 2 -> 'Compute commutators of position, momentum and the Hamiltonian, such as [x, p] = i hbar and [H, p] for a given potential' (angular momentum commutators stay in qm_016, which already derives them).
- *Same change also covers:* C117
- confirmed · measured · ordinary use · raised by 1 of 5 audits (2 findings)

**C116. Five of 2,221 error patterns say only that the learner 'makes errors' instead of naming an observable mistake**

- *What is true:* Five named mistakes say only that the learner 'makes an error' in some step, and about ten more say only that a step was done 'incorrectly'; together about 15 of 2,221. They give the tutor nothing to build a wrong option or a diagnosis from, and the instructions already tell it to fall back on its own label in that case.
- *Fix:* Do it in the same pass as the four wrong 'mistakes'. In tools/curriculum_src replace each with the observable slip, e.g. precalc_021 -> 'completes_the_square_without_factoring_out_the_leading_coefficient'; calc1_033 -> 'labels_the_wrong_side_as_hypotenuse_in_back_substitution_triangle';
- *Same change also covers:* C114, C117
- confirmed · measured · ordinary use · raised by 1 of 5 audits (6 findings) · nit

**C137. README promises 'months' but simulations show finishing the course takes years**

- *What is true:* The README and CLAUDE.md describe the whole course as taking 'months', while the engine itself tells a new learner at the default pace that a learner who never errs needs about four years. The learner hears the honest figure at setup, so only the first impression is off.
- *Fix:* README.md:3: replace 'over months of short sittings' with wording that matches the engine, for example 'in short sittings over months and years: the whole course is a multi-year project at half an hour a few days a week, and a single subject such as calculus takes far less'.
- *Same change also covers:* C117, C323
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C329. The American English check refuses a whole quiz over a word list that both refuses correct text and lets British spellings through**

- *What is true:* The engine refuses a quiz the tutor wrote if it finds British spelling, using a fixed word list. The list wrongly refuses two correct phrases ('analogue' as a noun, and the name 'Ministry of Defence') and misses many British spellings ('sulphate', 'oxidises', 'parametrise'); a refusal costs the tutor one small edit and one more command before the learner sees anything.
- *Fix:* Do the removals first; they are safe on their own. In ettalib/american.py move ('analogue', 'analog') to HOUSE_STYLE; make 'defence' lower-case only and add 'Defence' to SENTENCE_START; delete the three repeated stems; give 'vapouris-' its own rule so the advice is 'vaporize'.
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C332. The saved quiz report's partial-credit sentence is ungrammatical, and a test pins the exact wording**

- *What is true:* Every quiz report that lists partial credit ends that line with an ungrammatical sentence ('partial credit shows what earned credit but do not change the count or the pass'). One test and one stored test folder repeat the sentence exactly, so correcting it means changing those too.
- *Fix:* In quizflow._partial_credit_line write, for example: 'A written answer counts as right from 0.7. Partial credit shows how much of its credit an answer earned;
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C355. The reason given to the learner for holding back new topics names a condition (mastery 75% or more) that is not the one that releases them**

- *What is true:* The sentence the learner hears says new topics return once the weak topic passes a quiz with mastery of 75% or more, but the rule releases them when weak topics need less review time. At the default settings, and on most schedules of 3 or more days a week at 30 minutes or more, an ordinary pass of a single weak topic is enough, so the sentence states a stricter condition than the one applied; on short or once-a-week schedules it is accurate.
- *Fix:* In session._held_back make the sentence state a sufficient condition without claiming it is the only one, for example: 'No new topic today: X still needs to settle. New topics come back as its reviews get shorter: passing its next quiz may be enough, and a pass with mastery 75% or more always is;
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C358. With a shared record the learner waits for the save before seeing a quiz result, and the design document states both orders**

- *What is true:* With a linked shared record the tutor is told, on purpose, to finish the save before showing a quiz result, because on some hosts text written before a tool call never reaches the learner. The design document still says in two places that the save happens after the learner has seen the result and counts it as one call when it is at least two; how long the learner actually waits has not been measured.
- *Fix:* Edit docs/design/SYNC.md line 12 to 'about 600 tokens, one write and its report, made in the same turn before the learner is given the result (6.3)' and line 367 to say the save adds a write and a report before the result, time not yet measured. Keep the save-first order.
- deliberate design · read in the documents · ordinary use · raised by 1 of 5 audits (1 finding)

**C364. On Claude Code every save step lists the same documents twice, so about 40 percent of the step is never used**

- *What is true:* In Claude Code every save step prints the list of documents twice, once in a general form and once as the exact tool arguments, and only the second is used. About 40 percent of each save step, a few hundred tokens per recorded change, is wasted there; chats already get only one form.
- *Fix:* In syncsteps.for_surface, for the Claude Code surface leave out of a write step the fields that code_args repeats ('documents', 'retry_key'), and out of a read step 'collection', 'where', 'limit', 'path', 'cursor' and 'save_to_file';
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C369. Mastery is turned into a percentage by two separate functions that can show the learner numbers one point apart (58% in the quiz result, 57% on the dashboard)**

- *What is true:* The progress pages turn mastery into a percentage with their own function, which lacks the floating-point correction the quiz result uses, so a mastery of 0.575 is 58% in the quiz result and in the 'pick up where you left off' line but 57% in the concept list of the same page. That score is not rare: a first ten-question quiz with six right, one of the two new-setting questions among them, produces it. The difference is never more than one point and never touches the gate.
- *Fix:* dashboard.py mastery_percent: keep the type and finiteness guard, then `held = mastery_calc.round_mastery(max(0.0, min(1.0, float(value))))` and `return mastery_calc.percent_shown(held, mastery_calc.at_gate(held))`.
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C389. The teaching guide describes a good lesson but never shows one, and says almost nothing specific to physics or proof**

- *What is true:* The teaching guide describes a good lesson in words and gives no worked sample of one, and its advice specific to physics lessons is a single sentence although 242 of the 550 topics are physics; habits such as checking dimensions, testing limiting cases, drawing the forces first and how to teach a proof are not mentioned in the guide (the mechanics course does teach dimension and limiting-case checks as two topics of their own). This is a gap in the guidance, not an observed fault: no lesson is known to have been poor because of it.
- *Fix:* Do the cheap part now: in references/teaching.md replace line 53 with a short 'Physics lessons and proofs' paragraph (about 600 to 900 bytes): name the system and the model and what is neglected; describe or draw the forces or the set-up before any equation; work in symbols and put numbers in last;
- confirmed · measured · ordinary use · raised by 1 of 5 audits (1 finding)

**C392. Learners are told to approve a quiz-file permission request without looking at it, and that the answer key is 'locked away'**

- *What is true:* At setup the tutor tells each learner that the quiz file is 'locked away' and that they should approve it without opening it. The file is only lightly packed so that nobody reads the answers by accident, which is what the design intends, so 'locked away' promises more than is true, and asking someone to approve a request unread is poor advice in an app that runs commands on their computer.
- *Fix:* references/onboarding.md:58, replace the quoted words with something like: 'Before each quiz I write the questions and their answers to a small file, which Etta reads and then deletes.
- *Same change also covers:* C096
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C394. The slash commands carry advice the skill lacks, and one rule conflicts, so the same request is treated differently by route**

- *What is true:* The /etta:progress command carries two pieces of advice the skill lacks: how to read the mistake patterns, and not to quote a count such as '0 of 550' in the first weeks. It also asks for badges earned since last time, while the skill says never to name a badge again in a later sitting and makes no exception for a learner who asks. A learner who asks 'how am I doing?' in plain words, or who installed only the skill, gets the thinner version.
- *Fix:* Put the two missing rules in references/engine.md beside the existing paragraph on counts of completed concepts (line 63), which SKILL.md:160 already points to, so SKILL.md (297 bytes under its tested cap) need not change: `patterns_to_watch` lists the commonest labels with the newest `note` of …
- *Same change also covers:* C391
- confirmed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C397. The quiz plan asks for a below, at-level and above mix that its two-value difficulty range cannot express**

- *What is true:* The quiz plan asks for a mix of at-level, a-little-below and a-little-above questions and also gives a difficulty range that is only two numbers wide for beginners and mid-level learners, and the instructions never say how the two fit together or what each number means. Scattered notes do say that 'below' questions stay on the same topic and that the range covers the whole quiz, so the plan is workable. The engine never uses the number, so the only effect is some variation in how hard quizzes are pitched.
- *Fix:* Documentation fix in references/quizzes.md: (1) define the scale once in terms of a question on this concept (1 recall a definition, 2 one familiar step, 3 several steps, 4 unfamiliar combination, 5 proof or derivation);
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding)

**C399. SKILL.md and quizzes.md disagree about what comes first in the results message after a quiz**

- *What is true:* One sentence in SKILL.md says to give what the quiz unlocked 'first', while the step just above it, the detailed guide and the engine's own wording all lead with the score and put what opened after the wrong answers and before any badge. It reads as a contradiction, though it was probably meant as 'before badges'.
- *Fix:* In SKILL.md:132 replace 'Always say what opened (`unlocked`, `projects_unlocked`) first:' with 'Always say what opened (`unlocked`, `projects_unlocked`), before any badge:' and keep the rest of the bullet.
- *Same change also covers:* C391
- confirmed · read in the documents · ordinary use · raised by 1 of 5 audits (1 finding)

**C035. The engine cannot verify agent-authored assessment quality (topic fit, key correctness, exposure, figure equivalence)**

- *What is true:* The engine checks the form of a quiz and does the arithmetic of grading; whether a question is fair, on topic and correctly keyed depends entirely on Claude, by design. That is an inherent limit of a tutor that writes its own assessments, with no failure observed in version 1.14; the parts that can be checked mechanically or by a second look are tracked as their own issues.
- *Fix:* Add to README.md (near 'Honest quizzes' and the section on what is known to work) a plain statement: questions and answer keys are written by Claude at the time of the quiz and are not independently checked; the engine checks their form and grades against the key. Do not build a general verifier.
- deliberate design · traced in the code · needs a slip by the tutor (the model) · raised by 2 of 5 audits (2 findings) · nit

**C051. The checker accepts 'm s' (meter-second) for 'ms' (millisecond)**

- *What is true:* When an accepted answer is text rather than a number, the checker ignores spaces between letters, so '10 m s' is credited for a key of '10 ms' and the tutor cannot take the credit back. The same rule is what lets 'Nm' match 'N m'; it only goes wrong for the few unit pairs that differ by a space alone, and only when the tutor put the unit in the blank instead of the prompt.
- *Fix:* Optional. In mathq add a pattern for white space between two ASCII letters; _text_form keeps one space there, and normalize removes it again. _text_match then needs no change: its first tier (texts as written) no longer matches '10 m s' with '10 ms', and its second tier (normalize) returns …
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 2 of 5 audits (2 findings) · nit

**C030. Duplicate JSON keys in a tutor-supplied file silently keep only the last value**

- *What is true:* If a file the tutor writes contains the same JSON key twice, the engine silently uses the last value and never sees the first, so a judgment or a learner's answer can be replaced without any message. The engine already refuses the same duplication when it is spelled two ways ('q8' and '8').
- *Fix:* In etta.py add _no_repeated_keys(pairs): build the dict, and on a key seen twice raise EttaError('E_BAD_FILE', '<path> gives the key "q8" more than once.', 'Give each key one entry and run the command again. Nothing was changed.').
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C032. 'Fresh every time' is enforced only against a bounded recent window, and the tutor is given no older-question history**

- *What is true:* The engine refuses a question repeated from the concept's six most recent quizzes, its last test-out and any quiz taken today; a question from an older quiz is accepted. This limit is deliberate and is stated in the tutor's instructions, and the tutor is shown only recent mistakes and recent transfer prompts, not every earlier question.
- *Fix:* Leave the design. Optionally raise QUIZ_IDS_KEPT in quizflow.py:237 from 6 to about 12 and change 'last six' in references/quizzes.md:77 to match; the cost is at most six more small files read per quiz new, and the bridged working-copy instruction in references/storage.md:57 must then name the same …
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (2 findings) · nit

**C033. The documented partial working copy defeats repeat-question detection without saying so**

- *What is true:* When the tutor works through a partial copy of the folder made as the instructions describe, the repeat check covers only the newest quiz and today's quizzes instead of the last six, and nothing in the reply says the check was incomplete. The storage instructions and the quiz instructions state different windows.
- *Fix:* quizflow.py: have _earlier_quizzes report the row-named ids (known True) whose record is not in the folder, and have _refuse_stale return them; quizflow.new adds one warning: 'the fresh-questions check could not read N earlier quiz record(s): quizzes/2026-03/<id>.json ...;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C043. Replacement feedback cannot be added after a score-only regrade (E_ALREADY_AMENDED)**

- *What is true:* After a written answer is regraded by score alone, the tutor's old 'incorrect' feedback stays in the report and the review beside the new 'Correct', and it cannot be replaced afterward because each question can be corrected only once. The documented way to regrade is by score alone, so this is what following the instructions produces.
- *Fix:* Do not add a way to amend twice. In quizflow._amend_results, where a verdict becomes correct and pattern and note are cleared (2898-2899), also set result['feedback'] to None before the change's own feedback, if any, is applied; the first wording remains in log entry 1.
- *Same change also covers:* C172
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C049. Correcting a test-out twice can leave old mastery numbers on a topic that is no longer learned**

- *What is true:* If a failed test-out is corrected to a pass and then corrected again to a fail, its topic gets back the numbers it had when the test-out was first recorded, even if another test-out placed or unplaced that topic in between. The topic can then show 85% mastery and a review date while it is not placed and not started, or be placed with 0% mastery and no review date.
- *Fix:* In quizflow.amend, after _restore_mistakes on the 'untouched' path (etta/skills/etta-tutor/scripts/ettalib/quizflow.py:2645-2647), set _part(quiz, cid)['before'] = store.row(state, cid): the quiz left nothing on that row but its mistakes, so the row as it stands is the right starting point for this …
- *Same change also covers:* C045, C301
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C054. With a tolerance set, '0.1+0.2-0.3' is marked wrong for an expected answer of 0**

- *What is true:* When a question has a tolerance and its key is exactly 0, an answer typed as decimal arithmetic that leaves floating-point residue (0.1+0.2-0.3) is marked wrong by the key, whereas without a tolerance the same answer is sent to the tutor to judge. The tutor still sees it in the list of answers to re-derive and can override it; and the engine's own warning tells the tutor to add a tolerance to a physics key of 0, where a relative tolerance does nothing.
- *Fix:* In mathq._number_match (488-502), inside the `if relative:` branch after the two 'correct' tests, add: if accepted_value == 0 and _close(value, accepted_value): return 'uncertain' (the same zero-key rule the no-tolerance branch has, so both residue and a wrong tiny number go to the tutor;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C079. Removing or excluding a correct transfer answer raises mastery past the gate through the transfer fallback**

- *What is true:* When a quiz stands at 8 of 10 with one of its two new-setting questions right, marking that right answer as 'not really a new setting' raises mastery from 73% to 80% and completes the topic (20 XP, two topics opened); leaving it out as a repeat does the same on a twelve-question quiz (75% to 82%). The engine is following its documented rule that a single new-setting answer is not scored separately, but the tutor's instructions say these two corrections can only lower the record, and the result message does not explain the rise.
- *Fix:* 1. etta/skills/etta-tutor/references/quizzes.md:155 and :220: replace 'can only lower the record' with what is true: the two marks lower what that answer counts for (left out, or counted as an ordinary question) and mastery is then worked out again;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (4 findings)

**C081. Retaking a lesson removes the early-review floor: by design it cuts a 180-day gap to about 6 days on an early review, and in 1.14 a correction to an old quiz cut a 177-day gap to 5 days**

- *What is true:* Taking a lesson again and then passing a review before its date deliberately brings the next review soon (8 days on a 180-day gap), as the engine's own description says. The fault is separate: when a quiz is corrected after the lesson was taken again, the engine reads that later lesson as if it had come before the quiz, so a correction in the learner's favor (4 of 5 raised to 5 of 5) moved the next review from 177 days away to 8.
- *Fix:* sm2.py: give _retaught the day of the quiz being graded and require last_attempt < lesson_done <= that day; update_etta2 passes `today` (on an amendment that is the original quiz date, since quizflow re-grades with quiz['date']).
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (2 findings)

**C088. Repeat detection does not see placement questions on the immediately recommended check**

- *What is true:* A check on a topic that placement itself asked about can reuse the placement question and the engine accepts it, because the repeat detection only looks at quizzes filed under that topic and placement is filed under none. After a low placement the very first check is on the topic placement just probed.
- *Fix:* quizflow._refuse_stale: when the record holds a real placement (state.onboarding.placement, not skipped) add the placement quiz of that date (store.quiz_ids_on(home, placement date), id ending '-placement') to the ids, marked not-known.
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (2 findings)

**C104. Shared-record invitation rule in SKILL.md is unscoped and conflicts with folderless onboarding**

- *What is true:* One sentence in SKILL.md says to raise the shared record only when the learner asks about another device, without saying it applies only to a learner who already has a folder. The line just above it and three reference files correctly tell the tutor to use the shared record for a learner with no folder, so the risk is a misreading, not a wrong design.
- *Fix:* In SKILL.md line 63 change 'Raise it only if the learner asks about a phone or another device.' to 'With a folder that is not linked, raise it only if the learner asks about a phone, another device or keeping the record in their Claude account;
- confirmed · read in the documents · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C106. The American English check does not quote the word it objects to when it refuses text**

- *What is true:* When the engine refuses a quiz for British wording it names the question and the American form to use, and leaves out the British word on purpose, so that the engine's own messages stay American and the word is not repeated back to the tutor. For spellings that is enough; for a few phrase rules (for example 'try' or 'an American exam') the tutor has to work out which words were meant, and the message does not say whether they are in the prompt, an option or the explanation.
- *Fix:* Keep the design (no British word in the reply). In quizschema._check_wording check each text separately and name the place: 'q3: the explanation is not in American English; use: ...' (prompt, option c, explanation, rubric).
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding) · nit

**C168. .gitignore does not cover archive/history.jsonl, .etta-importing or .etta-lock**

- *What is true:* If a learner's record were kept inside this public repository against its own instructions, the imported-history file under archive/ and two short-lived marker files would not be hidden from git, while every other record file is. The archive file exists only for a learner who imported an older export.
- *Fix:* In /home/user/etta/.gitignore add `archive/`, `.etta-lock` and `.etta-importing` beside the existing record paths (store.py's own list of engine-owned names, _ENGINE_OWNED at store.py:194, is the reference).
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (3 findings)

**C330. A multiple-choice answer that names no option is graded incorrect, not uncertain, so the quiz can be recorded without the tutor deciding it**

- *What is true:* A multiple-choice answer that is not a bare letter or an option's exact text (for example 'I think b' or 'b?') is marked wrong by default and shown to the tutor for checking, and the quiz can be saved without the tutor deciding it; a fill-in the checker cannot read must be decided first. This was a documented choice, and the tutor is told to credit such answers, but nothing makes it do so.
- *Fix:* Recommended, small: in quizflow._judging_lists (quizflow.py:1184-1189), when a multiple-choice answer named no option (expose the test from grading._chosen_option as a public helper), add to its to_verify item the options (id and text), the right option's id, and a short note such as 'names no …
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C331. The loose repeat check refuses a new fill-in question when its numbers and answer happen to match an earlier one**

- *What is true:* When a new fill-in question on a concept has the same numbers in its prompt and the same answer as a question from that concept's recent quizzes, the engine refuses the quiz and calls it a reworded copy, even if it is a different problem. The rule is documented, but the message says a new setting is enough to fix it, and it is not: the numbers must change.
- *Fix:* Keep the refusal; a warning would arrive after the quiz is sealed and cost a discard. In quizflow._refuse_stale say what was matched, not what the author did: 'q1 has the same numbers (or options) and the same answer as a question from the <quiz>: change the numbers.' Give the loose match its own …
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C340. Plot expressions with implied multiplication are refused with misleading messages, and the Markdown progress page escapes only part of the syntax**

- *What is true:* Two small things are true. The plot command rejects x(x+1), pi(x) and x**2, as documented, but the message blames an 'unknown function: x' or an unexpected '*' instead of saying to write the product with * or the power with ^. And a mistake note that contains two asterisks, such as 2*x*y, is copied into PROGRESS.md unescaped, so a Markdown viewer drops the asterisks and italicizes part of the formula; the HTML page is unaffected.
- *Fix:* plotexpr.py: in parse_postfix, when a name is followed by '(' and the name is 'x' or in CONSTS, raise 'x is the variable, not a function: write x*(...)' (same for pi and e);
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C359. When the shared record's state file, kept copies and history are all unusable, a new phone is told the record cannot be recovered, although the computer that saved it may hold everything**

- *What is true:* When the shared record's copy of the learner's plan and progress is unusable, no kept copy is sound, and the history is unusable or its oldest part is missing, a new phone or chat half-creates its working copy and then fails with a generic 'missing or damaged' error. Its advice (copy the history folder in, or restore from a backup or export) never mentions that a computer whose folder is linked still holds everything and can repair the shared copy by running the check of the shared record there. Just opening Etta on that computer does not repair it, and an ordinary save repairs it only in part. When the history can still rebuild the plan, the load copes and says so honestly.
- *Fix:* In etta/skills/etta-tutor/scripts/ettalib/syncload.py, where _finish gets CORE_REBUILT from _fall_back (or at the end of _fall_back): for a whole load, try store.load(record_dir(home)) on the staged copy, which already holds the marker and the history that passed;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C371. Out-of-range input is refused by some commands and silently adjusted by others; 'lesson done --rungs 25' stores 9 without saying so**

- *What is true:* A lesson finished with an impossible number of re-explanations is stored as 9 (or 0 for a negative number) without telling the tutor, and the forecast quietly holds its range to 1 to 90 days, while other commands refuse an out-of-range value and name the allowed range. The effect is tiny: the number only feeds a hint in a later explain brief.
- *Fix:* In etta.py, in the handler for `lesson done` (the call at etta.py:935), refuse a --rungs value outside 0 to lessons.EXPLAIN_RUNGS_MAX with usage_error('--rungs must be between 0 and 9'), as cmd_session does for --minutes at etta.py:753;
- *Same change also covers:* C338
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding) · nit

**C372. Error fix lines follow two conventions: the sync half usually says what was left unchanged and sets the command in backquotes, the rest of the engine usually does neither**

- *What is true:* Error fix lines written for the shared record usually say that nothing was changed and put the command in backquotes; fix lines in the rest of the engine usually do neither, two lack a closing period (not the four or more reported: the two locked-concept lines are complete when printed), and one refusal is worded two ways. The tutor can still follow every fix; what is often missing in the quiz commands is the plain statement that nothing was saved.
- *Fix:* Do the part that helps the tutor, not a rewrite of all 218 lines. (1) Add the missing period at quizflow.py:593 and quizschema.py:131 only; leave quizflow.py:630 and lessons.py:235 alone, since session.testout_offer already ends them.
- *Same change also covers:* C160
- real, but narrower than claimed · measured · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C393. 'quiz record' accepts wrong answers with no diagnosis and gives no warning**

- *What is true:* 'quiz record' accepts a wrong objective answer with no error pattern or note and says nothing about it, so a tutor that skips the diagnosis leaves mistakes in later briefs with only the question, the learner's answer and the right answer. The step before does remind the tutor, labeled wrong options are diagnosed automatically, and a diagnosis can still be added later with a relabel correction.
- *Fix:* In quizflow._reply add "undiagnosed": [question ids], present only when non-empty, for results with verdict incorrect, a non-blank learner_answer, and neither a pattern nor a note (a note such as 'cause unclear' is a valid diagnosis under references/quizzes.md:139 and must not be flagged).
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C395. The sync 'say' step and the 'Loading your record' line tell the tutor to speak mid-chain, against the rule to put learner text in the final message**

- *What is true:* The 'Loading your record...' line is a harmless, intended progress note. The real gap is one sentence: the definition of the sync 'say' step tells the tutor to speak and then continue, without repeating that the words must also be in the final message. Words that come up while loading (such as the other-device question) or in the save that closes a sitting (such as 'your shared record is full') therefore depend on the tutor remembering the general rule.
- *Fix:* Reword references/sync.md:58 to: '**`say`**: words for the learner. Run `then` and carry on to `ready`; give `text` (as it is, or reworded without changing its facts) in the message that ends the turn, with anything else you have to tell them. With `file`, offer that file for download.
- real, but narrower than claimed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C396. The helper agents' independence is requested in words rather than built in**

- *What is true:* The answer checker's own instructions allow for being handed the tutor's key and ask it not to look until it has solved the problem, which a model cannot do; the tutor is separately told not to pass the key, so independence rests on that one instruction. Neither helper limits its tools, so each gets whatever the host gives by default.
- *Fix:* In etta/agents/answer-checker.md: delete the second sentence of line 8, delete step 4, delete the `key_is` line from the reply block, and add 'If the request includes an answer key or says which answer is expected, ignore it and say in `reason` that one was supplied.' In references/quizzes.md:132 …
- confirmed · read in the documents · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C405. Three kinds of odd input in tutor-written files crash as E_INTERNAL instead of being refused, and the advice for E_INTERNAL then tells the tutor to stop recording**

- *What is true:* Three odd values in files the tutor writes (a list as "set_aside", NaN in a judgment, a number hundreds of digits long as a tolerance) crash as an internal error instead of being refused with a message naming the field. Nothing is lost and a corrected file works, but the internal-error advice tells the tutor to stop recording rather than to fix the file and run the command again.
- *Fix:* (1) etta.py read_json: call json.loads with parse_constant that raises ValueError (NaN, Infinity), parse_float that raises on a non-finite result (1e999) and parse_int that raises when float(value) overflows; the existing except turns these into E_BAD_FILE naming the file.
- *Same change also covers:* C040, C127
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding)

**C010. One conflicting question makes sync drop an unrelated valid mistake relabel, and the message does not say so**

- *What is true:* When one device corrects a question to right and another device, before seeing that, relabels the mistake on that question together with other mistakes of the same quiz, the merge drops all of the relabels. The message names only the question that is now right and says nothing about the others, which could still be relabeled by sending them again on their own.
- *Fix:* Move the per-question tests of quizflow._relabel (right answer, blank answer, same label; quizflow.py:2947-2955) into a small function that returns why one question cannot be relabeled, and have _relabel raise from it as now.
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (3 findings)

**C014. A concurrent sync join can silently overwrite a command that committed successfully**

- *What is true:* If an ordinary command saves during the few milliseconds between a sync join's last safety check and its file move, the join writes over that save without a word and no backup holds it; the same gap exists in the load that starts every sitting. A command that started before a 'keep the shared record' join and saves after it can also put the discarded state back. Both need two engine commands running at once on one folder.
- *Fix:* Contained fix (rated here): in store._save_held, before the first write, refuse with E_SYNC_LOAD_UNFINISHED when .etta-sync/apply.json exists; the same line is the backstop for the `open` problem.
- *Same change also covers:* C015, C067
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding)

**C017. Sync verification can say every part passed when some parts were never checked**

- *What is true:* On a device whose Python cannot read xz, or for a part written in a newer record format, `sync verify` cannot check those parts, lists them as unchecked in its report, and still tells the learner that every part of the shared record passed its check.
- *Fix:* synccmds._verify_words: say 'Every part ... passed its check' only when parts['unchecked'] is empty and kept_cores has no 'unchecked'; otherwise say how many parts passed and name each part that could not be checked here with its reason (the reasons are already in the report), e.g.
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding)

**C018. Corruption in the main part of the shared record can cost a healthy device its unfinished quiz**

- *What is true:* If the document holding the plan and progress is damaged in the shared record, the next new chat that loads the record repairs it from an older copy or the history, without the quiz that was in progress and without saying so; when the device that still held that quiz intact next syncs, its unfinished quiz is removed with no message and no copy kept.
- *Fix:* syncload._moves (used by apply): when this is not a replace, and the folder's pending/quiz.json names a quiz for which the loaded history holds no quiz_record, testout_failed, quiz_discard or quiz_expired (count a quiz_discard with no quiz id as an end) and no newer quiz_new, add that file to the …
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding)

**C021. Renaming a learner does not update the shared-record chooser entry**

- *What is true:* The name shown when a new chat asks 'which learner are you?' is fixed at the record's first save and never updated, so a learner who gave their name later, or changed it, appears under the old name or as 'a learner with no name'. It matters only when one Claude account's page keeps two or more learners.
- *Fix:* Contained fix (rated here): (1) in sync._which_learner_step (sync.py:504-514) name each learner with item['started'], for example 'May (started 2027-01-04)' or 'a learner with no name (started 2027-01-04)', ideally written in words;
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding)

**C029. The records-behind check does not detect a quiz file that contradicts the initial recording**

- *What is true:* The health check only detects a quiz file that is missing a later correction; it does not notice a quiz file whose score or verdicts disagree with what was first recorded. The architecture guide lists this as an accepted limit, and the only known way to produce such a file is two record commands at the same instant (or editing the file by hand).
- *Fix:* Not worth doing on its own; close the race instead. If wanted: in quizflow (beside records_behind) add records_contradicting(home) that, for each quiz id, takes the newest non-compact quiz_record/testout_failed/quiz_amend payload from store.iter_events, loads the record with store.load_quiz_record, …
- *Same change also covers:* C024, C057
- deliberate design · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding) · nit

**C060. An import refused with E_BUSY has already deleted the pending quiz (and, for ZIP, replaced the snapshot)**

- *What is true:* If another Etta command is saving at the moment an import is applied, the import is refused with 'nothing was saved' although it has already removed the folder's quiz in progress and, for a zip, replaced the record files and left the folder marked as an unfinished import. Running the import again finishes it, and the quiz was one the learner had already been told would be discarded.
- *Fix:* transfer.import_bundle: call store.refuse_if_stale(home, state) right after the `blocked` check and before _write_records, so E_BUSY arrives before any file is touched. transfer.import_zip: do the same before _replace_record (for a folder that holds the mark there is no state;
- *Same change also covers:* C067
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (2 findings)

**C100. Interim guidance until the defects are fixed: one active chat at a time, no claims of reliable concurrent editing or automatic recovery, and the precautions in the auditor's risk table**

- *What is true:* These are the auditor's suggested precautions while the two-device and recovery defects stand, not faults. About half are already in the tutor's instructions; the one missing piece worth a sentence is telling the learner to study in one chat or device at a time.
- *Fix:* If the two-chat defects are confirmed and not fixed in the same release, add one line to README.md 'Where things stand' and to etta/README.md's shared-record bullet: use Etta in one chat or on one device at a time, and finish a sitting before starting on another.
- true but harmless · read in the documents · needs two chats or devices · raised by 1 of 5 audits (7 findings) · nit

**C125. A refused concurrent 'project record' overwrites the committed winner's feedback and evaluation files**

- *What is true:* When two different reviews of the same project are recorded at the same moment, the refused one can replace the saved one's feedback and evaluation files while reporting that nothing was saved; started together, this happened in roughly 1 of 25 tries here. It cannot happen with one command at a time.
- *Fix:* projects._free_stem / projects.record: reserve the stem by creating feedback-<stem>.md with exclusive create (open(path, 'xb'), moving to the next number on FileExistsError), then fill both files as now;
- *Same change also covers:* C126
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding)

**C139. Compatibility guidance conflates release, schema, curriculum and export versions**

- *What is true:* The two READMEs say an older Etta cannot open a newer record. In fact the engine refuses only when a format number is higher than it knows, and no release so far has raised one, so an out-of-date copy opens and saves to a newer record without any warning. 'Update everywhere' is still the right advice, but the reason given promises a safeguard that has never yet triggered.
- *Fix:* Do not add a compatibility matrix; it would have to be maintained by hand and learners do not need it. Reword README.md:533 and etta/README.md:30 to what is true and still cautious, for example: 'If you use Etta in more than one place, update it everywhere.
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding)

**C034. A placement quiz graded four or more days after submission is missing from the day summary**

- *What is true:* A placement check whose answers were handed in and then graded four or more days later is left out of that day's 'done today' summary; its score, review and placement are all recorded correctly. The cause is that the placement event is the one recording event that does not name its quiz.
- *Fix:* store._recorded_in_history (store.py:1787-1802): when an event of type 'placement' is dated the wanted day, add the ids of the record files named q-<date>-<time>-placement*.json under quizzes/ to the result;
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 2 of 5 audits (2 findings)

**C103. Host-refusal guidance wrongly says submitted answers expire after 48 hours**

- *What is true:* SKILL.md tells the tutor to say that answers already submitted stay open for 48 hours; in fact a submitted quiz never expires and waits to be recorded. Only a quiz that has not been submitted expires, 48 hours after it was written.
- *Fix:* In SKILL.md line 215 replace 'answers already submitted to the engine stay open for 48 hours' with 'a quiz whose answers were already submitted does not expire; it waits to be recorded'. In line 122 change 'the quiz waits 48 hours' to 'the quiz waits until 48 hours after it was written'.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 2 of 5 audits (2 findings)

**C009. A quiz submitted after a sync stopped mid-way is silently dropped by the next sync**

- *What is true:* If a sync is killed in the few milliseconds after this device's work was copied aside and before the folder starts taking the newer record, anything done afterward that is not yet a recorded change (a quiz started or submitted, a lesson started) is silently dropped when the tutor continues with a plain `sync next`. Notes and recorded quizzes made in that gap survive, and so does everything when the tutor continues with `sync next --check` or `--start` instead.
- *Fix:* In sync.py, _set_aside (1034-1044) and _replace (1047-1062): when a call resumes at phase 'aside' or 'replace' and syncload.checked(home) is still there (the replace has not begun: apply.json would otherwise have been finished by finish_apply at the top of next_step), remove the copy and run …
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C044. A correction is accepted on a quiz whose first grade was never recorded**

- *What is true:* If saving a quiz's first grading fails after its record file is written, the engine will still accept a correction or a relabel of that quiz. For a failed test-out the correction can turn it into a pass that is in the learner's record with no recording event in the history; for any quiz a relabel leaves the quiz file marked as behind until the relabel is sent again.
- *Fix:* In quizflow.amend, right after store.load_quiz_record: pending = _pending(home); if pending and pending['quiz_id'] == quiz_id and not _in_record(home, state, pending): refuse (E_BAD_AMEND or a new E_NOT_RECORDED) with 'this quiz's first grading was not saved;
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C048. Recovery message rounds an interrupted 0.875 regrade to 0.88, which the exact-retry check rejects**

- *What is true:* After a correction is saved but its quiz file cannot be written, the message that tells the tutor which correction to send again shows the score rounded to two decimals, so for a score such as 0.875 the tutor is told 0.88, and sending 0.88 is refused. Sending the original number works.
- *Fix:* quizflow._score_sent: return ', score %s' % json.dumps(float(score)) (0.875 -> 0.875, 0.75 -> 0.75) instead of _decimal(score). Leave _decimal for _partial_credit_line.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C061. Export with the initial event (sequence 0) missing still claims completeness and overwrites the good same-day ZIP**

- *What is true:* The export's completeness check never looks for the very first history entry (the one written when the record was created), so an export made from a folder that lacks only that entry is announced as the whole record and replaces a good export made earlier the same day. The restored record opens and works normally; what is lost is the ability to rebuild it from history alone if the snapshot and its backups are later damaged.
- *Fix:* transfer.py: make the completeness count include the first entry, and heal gap zips on import. Minimal form: in _own_history use `if 0 <= event['seq'] <= last` and `return last + 1 - len(held)`; correct the docstrings at 433-440;
- *Same change also covers:* C063
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C062. A half-finished import followed by importing a different learner can mix two learners' records**

- *What is true:* If an import of one learner's export is cut short and a different learner's export is then imported into the same folder, the second import succeeds and the first learner's lesson notes, quiz records and reports stay there, can be reviewed there and travel in the second learner's exports. The second learner's stored progress, grades and schedule are not changed, though a leftover quiz dated the same day also appears in that day's summary.
- *Fix:* transfer._replace_record: add 'created_at': checked['learner']['created_at'] to the note passed to store.begin_import. transfer._why_zip_blocked: when store.unfinished_import(home) names a created_at that differs from this export's, return a refusal (dry run: can_apply false;
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C065. After an interrupted import, 'open' can report no record and suggest starting a new one, which 'init' then refuses**

- *What is true:* If an import is stopped in the short interval after the folder's own record has been removed and before the imported state is written, a search for the learner's folder reports that there is no record, yet creating one in that folder is refused with a message that does not mention the unfinished import. Opening the folder by its exact path gives the correct instruction to run the import again, and doing so works.
- *Fix:* store.discover and store.find_homes: look for real records first, exactly as now; only when none is found, return a candidate folder that holds IMPORT_MARK_FILE, so `open` loads it and answers E_IMPORT_UNFINISHED with its existing instruction.
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C071. Lesson notebook page is overwritten before the history append; a failure leaves the new page with the old state**

- *What is true:* When finishing a lesson is refused or fails at the save, the new notebook page has already replaced the old one while the record is unchanged; repeating the command completes it with no extra XP. This order was chosen on purpose and the only untidy part is that the 'nothing was saved' message is not quite true for the page.
- *Fix:* Not worth a change on its own. If the wider 'refused commands leave side effects' work is done, add store.refuse_if_stale(home, state) in lessons.done just before _write_notes (lessons.py:123), as quizflow.new/save/submit and projects.record do, so the common refusal (E_BUSY) leaves the old page in …
- *Same change also covers:* C067
- deliberate design · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding) · nit

**C077. Crash-point behavior at each write boundary is neither specified nor exhaustively tested**

- *What is true:* What happens when a write fails is specified for the record itself and for quizzes, corrections, imports and sync loads, and each has tests. What is missing is a systematic test that stops every command at every write, and any failure tests at all for lesson notes and project reviews.
- *Fix:* Add tests/test_stop_points.py: a helper that patches store._write_file_at, store._append_line and store._delete to raise OSError on call k, for k = 1..n, and for each of lesson done, note, set, quiz new/save/submit/record/amend, project record, export and import asserts: status opens, doctor is …
- real, but narrower than claimed · measured · needs an interruption at a particular moment · raised by 1 of 5 audits (2 findings)

**C126. Retrying a project review after a write error logs a second attempt or leaves a stray feedback page**

- *What is true:* If saving a project review fails partway, repeating the command (which the error's own advice leads to) records the same review a second time as a new attempt when the first one had in fact been saved, or leaves an orphan feedback page when it had not. XP is not given twice; the journal, the attempt count and the folder are what end up wrong.
- *Fix:* In projects.record, after _checked_result and only when store.replaying() is None: read the evaluation file of the newest journal entry with read_evaluation;
- *Same change also covers:* C125
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (2 findings)

**C336. A recorded test-out can be reported as a failed command, because 'quiz record' makes a second save to take the request off the list**

- *What is true:* Recording a test-out the learner had asked for makes two saves: the result, then a separate one that takes the request off the list. If only the second fails, the command reports a failed save and a repeat says there is no quiz, although the result, XP and report are all safely recorded; the request stays listed as open.
- *Fix:* In quizflow._grade_and_save (quizflow.py:1441-1500), just before store.commit and only for a first recording of kind 'testout', call lessons.drop_request(state, <the test-out's concept id>, 'testout') (pass or fail, as now), so the change rides in the quiz_record or testout_failed event.
- *Same change also covers:* C300
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C402. When the daily backup and state.json.bak cannot be written, the save succeeds and neither the reply nor doctor says there are no safety copies**

- *What is true:* When the daily backup cannot be written, the save still succeeds (as intended), but nothing tells the tutor or the learner, state.json.bak is skipped as well because both copies share one error handler, and the health check reports the folder healthy without mentioning backups.
- *Fix:* store._keep_safety_copies: give the daily backup and state.json.bak their own try blocks (so one failing does not skip the other) and return the names that failed; store._save_held appends one line to state['_warnings'] when any failed ('the safety copies could not be written: ...;
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C408. The record's loader treats a file it cannot read at the moment as missing or damaged, and continues from an older copy without saying a read failed**

- *What is true:* The loader cannot tell a file that is temporarily unreadable from one that is missing or damaged. With only state.json unreadable the record still comes out right. If the newest history file is unreadable as well, the engine shows an older record with no warning beyond 'recovered', and the first save of a new day then overwrites the record with that older state; the health check flags it, but no command restores the lost sitting.
- *Fix:* Do not refuse on load: falling back is right when only state.json is unreadable, and that must not lock the learner out. In store._save_held, before _refuse_if_logged: when the state was recovered (state['_recovered_from'] is set) and the newest day file exists but cannot be opened, raise …
- confirmed · reproduced by running it · needs an interruption at a particular moment · raised by 1 of 5 audits (1 finding)

**C040. A nonfinite number (1e999 or NaN) in a correction commits to history, fails the file write, and blocks all later corrections on that quiz**

- *What is true:* If a correction or relabel file contains a number that is not finite (1e999 or NaN) in any field, the change is saved to the learner's record but the quiz's own file and report can never be written, every later change to that quiz is refused, and the health check stays red with advice that cannot work. The learner's credit from the correction is kept.
- *Fix:* (1) quizflow._grade_and_save (amend path) and quizflow._relabel: before store.commit, serialize the quiz record and the event payload strictly (store.quiz_record_bytes(quiz);
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 2 of 5 audits (5 findings)

**C013. An interrupted sync combined with a damaged sync file leaves no recovery path**

- *What is true:* Most damaged sync files are recovered from, even in the middle of an interrupted sync. Two cases are not: when the folder's link file is damaged, the two commands the error message recommends are themselves refused, and if a sync was also interrupted every study command in that folder is blocked too; and when a set-aside copy is damaged, every form of `sync next` fails with a message that does not mention the one command that works (`sync unlink`, then linking again). The shared record itself is not harmed and can still be opened in a fresh copy.
- *Fix:* (1) synccmds.unlink (synccmds.py:812): catch E_BAD_FILE from syncstate.read_link and take the existing path for a folder that is not linked (_clear_without_a_link, which keeps set-aside work, removes .etta-sync/ and says when a load was half moved in); keep E_SYNC_NEWER_FORMAT as a refusal.
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (1 finding)

**C127. A huge JSON integer project score crashes validation instead of returning E_BAD_RESULT**

- *What is true:* A project score written as an integer of more than about 300 digits makes the command fail with an internal error instead of the normal 'score is outside 0 to 100' refusal. Nothing is saved or damaged.
- *Fix:* projects._checked_score: (1) apply math.isfinite only to floats, so a huge integer reaches the 'outside 0 to 100' branch; (2) set score = 0 in that branch, as the first branch does, because the closing int(math.floor(score + 0.5)) overflows too;
- *Same change also covers:* C040
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (1 finding) · nit

**C167. Three decompress calls have no output size cap**

- *What is true:* The three decompression calls have no output limit, so a deliberately crafted quiz-in-progress file or shared-record part could make one engine command use a very large amount of memory. The data they read is written only by the learner's own engine and account, and ordinary corruption is caught by the formats' own checksums, so this needs someone to import a hostile export file.
- *Fix:* store.unseal: use d = zlib.decompressobj(); out = d.decompress(data, LIMIT + 1), and raise the existing E_PENDING_CORRUPT when len(out) > LIMIT or when d.eof is false.
- real, but narrower than claimed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (2 findings) · nit

**C169. An import can write hidden settings files such as .claude/settings.json, and the import preview shows only a file count**

- *What is true:* An export file may contain any file, including hidden configuration such as .claude/settings.json or a CLAUDE.md, and import writes them into the new folder; the preview shows only how many such 'other' files there are, not their names. Carrying every file is the intended design for a learner's own backups, so this matters only when someone imports a file made by somebody else.
- *Fix:* Easy part (recommended): in transfer._zip_dry_report add the paths of the files counted as `other_files` (a capped list, hidden names first, with an 'and N more' count), plus a `say` when any path has a part beginning with '.' or is named CLAUDE.md, AGENTS.md or similar;
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (2 findings)

**C407. One old export zip with a corrupted contents list makes `sync status` fail completely with E_INTERNAL**

- *What is true:* If an old export zip in the learner's exports folder has corrupted bytes inside its compressed list of contents, `sync status` fails outright with an internal error that does not name the file, on linked and unlinked folders alike, until the file is removed. A zip that is merely cut short is handled correctly, and saving does not go through this code.
- *Fix:* Rename transfer._ZIP_READ_ERRORS to a public transfer.ZIP_READ_ERRORS and use `except (KeyError,) + transfer.ZIP_READ_ERRORS` in synccmds._export_manifest (etta/skills/etta-tutor/scripts/ettalib/synccmds.py:448) and `except transfer.ZIP_READ_ERRORS` in synccmds._file_kind (1197);
- confirmed · reproduced by running it · needs a damaged or odd file · raised by 1 of 5 audits (1 finding)

**C161. Dead-code and duplicate-helper hygiene: seventeen to nineteen unreferenced functions (most kept alive only by tests), seventeen unused constants, about twenty groups of helpers copied across modules, one unused import**

- *What is true:* About seventeen functions and a dozen constants are used by nothing in the engine (most are kept alive only by tests), three module descriptions and the architecture guide present some of them as the rule in force, and about twenty small helpers are copied between modules. Every copy agrees today, so nothing a learner sees is wrong; the cost is that a maintainer can change code that never runs or change one copy of a rule and miss the other.
- *Fix:* First pass (rated easy). (1) Rules with two owners: make store.mistake_key public and have quizflow.py:3132 use it (and store._seen for quizflow._times_seen at 3075); move MISTAKE_Q/ANSWER/NOTE_MAX_CHARS to constants.py and import them in projects.py:73-75 and quizflow.py:258-260.
- *Same change also covers:* C363, C365, C374, C382
- confirmed · measured · affects maintainers, not learners · raised by 4 of 5 audits (23 findings)

**C124. dashboard.py:643 swallows every exception around quizflow.status(); it is the one actionable handler among 16 to 18 broad exception handlers**

- *What is true:* Two handlers on the dashboard hide programming errors instead of letting them surface: the check for a quiz in progress and the badge list both turn any fault into 'nothing to show'. The first is also, today, the only thing that keeps the dashboard working when the quiz-in-progress file is valid JSON of the wrong shape, a file on which status and quiz discard fail outright. The count of broad handlers (18, two of which re-raise) is otherwise unremarkable, and the one in the replay code hides nothing that can currently happen.
- *Fix:* Do it in this order. (1) First make a quiz-in-progress file of the wrong shape count as damaged: in store.pending_damaged (store.py:1655) or quizflow._pending, require quiz_id and kind to be strings, sealed a non-empty string and public a list of objects, so that status, quiz status, quiz new and …
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 3 of 5 audits (6 findings)

**C155. Function-level hotspots: 54 functions with seven or more parameters (peak 23), cyclomatic complexity up to 38, and 20 functions of 62 to 168 lines**

- *What is true:* The parameter, branch and length figures are accurate, but they are measurements and not faults: no bug was shown in any listed function. The one concrete weak spot is two internal calls in the save planner that pass fifteen values by position, and the quiz-planning function in brief.py is the densest decision code in the engine.
- *Fix:* In syncpack.plan_save (syncpack.py:1153-1157) pass the arguments of _assign and make_head by name, and add a bare * after the required parameters in the signatures of plan_save, make_head and _assign so optional ones must be named. Leave next_step, build_parser and the rest.
- real, but narrower than claimed · measured · affects maintainers, not learners · raised by 3 of 5 audits (12 findings) · nit

**C151. No static typing: none of the 2,002 functions is annotated, there are no dataclass or TypedDict models, and stored data is read through about 6,300 hand-typed keys**

- *What is true:* No function is annotated and the stored shapes (concept row, quiz record, history event, shared-record head) are described only in prose and read through about 6,300 hand-typed keys; the engine does use named records in nine places. The only shown consequence is a dead read of a key nothing writes; the practical gap is that the quiz record written by one module and read by another has no single definition.
- *Fix:* Do not start an annotation program. Rated fix, test only: add tests/test_quiz_shapes.py, built on tests/test_quizflow_support.QuizCase. Run a standard quiz, a mixed sheet, a test-out, a placement check, a correction and a relabel;
- *Same change also covers:* C362
- real, but narrower than claimed · measured · affects maintainers, not learners · raised by 2 of 5 audits (4 findings)

**C160. Error taxonomy: 63 EttaError codes at 190 raise sites, plus 201 raw ValueError raises**

- *What is true:* The engine has 70 error codes, nearly all written as text where they are used, and about 200 plain ValueErrors that guard internal arguments, mostly in the sync modules. Nothing is wrong today: every code the replay's decision tables name is still raised; the gap is that no test would notice if one were renamed.
- *Fix:* (1) In tests/test_instructions.py add a test that collects the codes the engine actually raises by walking the engine's source for EttaError(...) calls (first argument a text, or a named constant resolved to its value), not by the existing quoted-text search, which would also match the tables being …
- *Same change also covers:* C370, C372
- real, but narrower than claimed · measured · affects maintainers, not learners · raised by 2 of 5 audits (4 findings)

**C133. The packaging tool/recipe is not published; no documented rebuild-and-compare command**

- *What is true:* The packaging tool exists, is deterministic and reproduces the three downloads exactly, but is kept in the development repository on purpose. The public pages do not say how to check the downloads, though anyone can: unzip the plugin and compare it with the source folder using two standard commands.
- *Fix:* Add two sentences to index.md under 'downloads/': unzip etta.plugin into an empty folder and run 'diff -r' against etta/; no output means they match. Do it when index.md is next edited. A SHA256SUMS file in the same repository adds little, because git already identifies the contents.
- *Same change also covers:* C131, C132, C135, C309
- deliberate design · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C134. Releases are not tagged in git**

- *What is true:* No release is tagged. The two releases that carry their own version number (1.13.0 and 1.14.0) can still be found by their commit message; the twelve before them were all published as 1.0.0 and cannot be told apart.
- *Fix:* Tag the two identifiable releases (v1.13.0 at dbb8f2f, v1.14.0 at 429cd58) and push the tags; from now on tag each published commit as part of publishing, and put the same tag on the development-repository commit the packages were built from so a release can be traced to its tested source.
- *Same change also covers:* C132, C136
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C136. Release archives are committed to git, and the plugin archive is committed twice under two names**

- *What is true:* The packaged downloads are kept in the repository on purpose, because the install instructions point there, and the plugin is offered under two file names on purpose; the second name costs no storage and the archives add about half a megabyte per release. The cost that has actually shown up is that the repository holds the release twice, as a folder and as archives, and the two copies have already fallen out of step once.
- *Fix:* Keep downloads/ and both file names. Add a small script to the development repository (for example tools/check_public.py <path to the public checkout>) and run it before every publish: (1) build the packages into a temporary folder and require that the three files in the public downloads/ have the …
- *Same change also covers:* C130, C132, C134, C135
- deliberate design · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings) · nit

**C141. Published code cites design documents that exist only in the development repository**

- *What is true:* Twenty-two comments in nineteen published engine files name design documents that exist only in the development repository, and about a hundred more comments in the shared-record code cite bare section numbers of one of them. The public pages never say so. The comments usually restate the rule, so a reader loses the reasoning, not the rule.
- *Fix:* In /home/user/etta/index.md line 115 (the sentence listing what lives in the development repository) add 'and the design documents that comments in the code cite, by name (docs/design/...) or, in the shared-record modules, by section number of SYNC.md'.
- *Same change also covers:* C131, C312, C323
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C171. Dashboard HTML escaping is manual and opt-in**

- *What is true:* The dashboard escapes text by hand at each of about 70 places, and today every one is escaped: markup planted in the learner, mistake and curriculum fields came out harmless, and reading the remaining places, project text included, found no gap. The remaining risk is only that a future edit forgets the call, and the existing tests would catch that for some fields but not all.
- *Fix:* No engine change. Optionally add to tests/test_surfaces_dashboard.py a test like my probe: walk the fixture state appending a marker such as <zz9 onload=x> to every free-text leaf (learner, notes, preferences, mistakes, projects, badges), wrap the test curriculum so titles and module names carry it …
- true but harmless · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C302. Among the sync modules the upper-level split is by command name, so one action such as joining a folder is spread over several large files and one module builds a save from another's private functions**

- *What is true:* The repair step of 'sync verify' builds a save out of three internal functions of the save module, and writes a file whose format the load module owns from a second hand-written copy of that format. Those two points are real; the wider complaint that joining a folder is spread over several files mostly reflects a sensible split between the step-by-step machine and the join itself.
- *Fix:* (1) In syncsave add a public repair_save(home, link_data, head, version, streams, found, strays, listed, limit, now) that contains what synccmds._repair does from 'advice = syncsave._advice' through 'syncsave._send' (plan_save with reuse=False, skip_unchanged=False, check_before_save, set_not_held, …
- real, but narrower than claimed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C304. The architecture's rules (which module may import which, no cycles, no use of another module's private names, only store.py writes the learner's files) are kept by review, not by a test**

- *What is true:* The engine currently keeps all of these rules: no import cycles, only store.py writes file contents, and only three uses of another module's private names. But nothing fails if a later change breaks one, and the architecture guide says so itself for two rules.
- *Fix:* Add class ArchitectureRules to tests/test_hardening.py beside SourceRules: (1) build the ettalib import graph with ast, counting imports inside functions, and assert it has no cycle;
- *Same change also covers:* C130, C303
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C305. store.py mixes the code that guarantees the record's durability with unrelated learning rules and folder helpers**

- *What is true:* The numbers are right, but most of the file is the durability code itself (loading, history, saving, locking, the file writers); the unrelated learning rules in it are under 200 lines and are documented as living there. The real costs are small: four functions that only rename a private one, one advice text written twice, and a mistake-matching rule that the quiz module had to copy because the original is private.
- *Fix:* Do not split the file. (1) Make the mistake rule public in store (mistake_key, times_seen, with_times_seen) and delete quizflow._mistake_key, _times_seen and _seen_times in favor of them.
- *Same change also covers:* C161
- real, but narrower than claimed · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C307. The engine's learner-facing wording is written inside the modules that hold the rules, with no shared place to read or revise it**

- *What is true:* The sentences the engine hands the tutor are written inside the modules that work out the facts, and small wording helpers (month names, joining a list with 'and', plurals) are copied into six to nine modules. The copies agree today; the cost is that revising tone means opening the scheduling and quiz code, and that a wording helper can drift between modules.
- *Fix:* (1) New ettalib/words.py with MONTHS, join_and(items, last='and'), count(n, one, many), long_date(date) and day_words(date, this_year); replace the ten month tuples (brief, dashboard, quizflow, replay, session, synccmds, syncjoin, syncload, syncpack, transfer), the six joiners and the three plural …
- *Same change also covers:* C161
- real, but narrower than claimed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C311. The design document declared to win (SPEC-2) states a tolerance rule the engine deliberately rejects**

- *What is true:* Section 3.2 of SPEC-2.md still gives the old tolerance formula with an absolute allowance, which the engine deliberately dropped because it would accept 0 for a tiny constant such as G. The engine, the tutor's instructions and a test all hold the correct rule; only the design document is wrong.
- *Fix:* In docs/design/SPEC-2.md section 3.2 replace the formula with 'abs(a-b) <= tolerance*abs(b)' and add the usual dated note: 'after the outside audit: the absolute floor max(.., tolerance) was removed; it accepted 0 for G = 6.67e-11 (mathq.within_tolerance).
- *Same change also covers:* C312, C313
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C313. ARCHITECTURE.md has three factual errors about what is checked and built, and SYNC.md's module-ownership list is out of date**

- *What is true:* The architecture guide is wrong in three places: it says the language test covers the guide itself (it does not), that the placement ladder is built from the curriculum source folder (it is a table inside the build tool), and its table of tests leaves out the two files that hold the quiz-correction and storage review tests. SYNC.md's last two sections are a plan written before the build and name files and module owners that did not end up that way.
- *Fix:* docs/ARCHITECTURE.md: line 45, say placement.json comes from the PLACEMENT table in tools/build_curriculum.py; line 239, keep the sentence and make it true; table at 258-270, add test_review_corrections.py to 'Quizzes and answer checking' and test_review_storage.py to 'The record on disk'.
- *Same change also covers:* C310, C311, C312, C318, C322
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C314. Course content changes ship under the same curriculum version, so the upgrade record never fires**

- *What is true:* The course has been revised twice since it was first published (33 concepts reworded, four with an added prerequisite) and the curriculum version stayed at 4, so the engine never wrote its 'the course changed' line into anyone's history. Nothing breaks, because progress and locking are worked out from the current course each time, but the version number and the upgrade record currently tell nobody anything.
- *Fix:* Keep it out of the engine. Add tests/fixtures/curriculum_release.json holding {version, sha256 of the built data/curriculum files plus placement.json} and a test in tests/test_curriculum_build.py (class ShippedData) that fails when the hash differs while constants.CURRICULUM_VERSION equals the …
- *Same change also covers:* C310, C316, C379
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C315. The curriculum check accepts structurally bad concepts, while the stricter authoring rules sit in a leftover script**

- *What is true:* The build and the engine's own check accept a concept with a duplicated title, a single meaningless objective, repeated entries or a misspelled optional field, even though every one of the 550 shipped concepts follows tighter habits (three objectives, tiers 1 to 3, no repeats). Nothing in today's data is wrong; the gap is that a careless future edit would ship without any warning, and a misspelled 'kind' would silently turn a bridge or capstone into an ordinary concept.
- *Fix:* Add convention_problems(domain_files) to tools/build_curriculum.py, called in build() after curriculum.check: exactly three objectives; at least three error patterns, each matching a name pattern; no repeated prerequisite, objective or pattern within a concept; titles unique within a subject.
- *Same change also covers:* C116, C316, C317, C320
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C317. Error patterns are full sentences forced into code-style names, with no stable id, explanation or example**

- *What is true:* The named mistakes in the course are whole sentences written as underscore-joined names, about 54 characters each and almost all unique, with no separate id, explanation or example. Claude reads them without trouble and the tutor also stores a plain note with each mistake, so the practical cost is small: a handful read ambiguously where mathematical symbols were flattened, and rewording one restarts its repeat count.
- *Fix:* Do not restructure. In tools/curriculum_src, reword the names where a symbol was flattened into ambiguity (start with the 9 that contain capitals, such as the a_T and kT ones) and the five that only say 'makes errors';
- *Same change also covers:* C116, C315, C316
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C318. The behavior comparison tool (behavior lock) is not part of any routine, its README overstates how far it was checked, its planned fault-planting trial was not run, and no test covers it**

- *What is true:* The behavior comparison tool works on the current engine: two full recordings (56 scenarios, about 7,800 commands, roughly a quarter of an hour each) came out identical, and it catches a planted change whenever a scenario exercises the changed rule. What is wrong is around it: its README contradicts itself about how far it had been checked, the planned trial with deliberately altered engines was never run, and nothing runs or tests the tool automatically.
- *Fix:* 1) tools/behavior_lock/README.md: make lines 100-104 and the last section agree. A full repeat has now been done and was identical, so the last section can say that; it must still say that the planted-fault trial was not run.
- *Same change also covers:* C313
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C319. The simulated artifact store is kept as two identical 1,256-line copies, and the behavior lock has second versions of the tests' sync driver and quiz builders, with nothing to keep them the same**

- *What is true:* The simulated store exists as two byte-identical 1,256-line files, one for the tests and one for the behavior comparison tool; the tool's README says the copy is intentional, but nothing checks that they stay the same. The tool's sync driver and quiz builders are separate implementations written for recording, not copies.
- *Fix:* Keep the copy (it lets the tool run without the tests folder, which the README gives as the reason) and add to tests/test_sync_fake_store.py one test: open tests/sync_fake_store.py and os.path.join(_paths.TOOLS_DIR, 'behavior_lock', 'lockkit', 'sim_store.py') in binary mode and assertEqual the …
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C320. A finished migration (tools/additions) was left in the tools folder as if it were live**

- *What is true:* The tools folder still holds the staging files and checker of a merge that was completed long ago: nothing reads them, the checker cannot run without the old desktop app beside the repository, and 22 of its 40 staged concepts no longer match the live course. It is not shipped to learners.
- *Fix:* Delete tools/additions/ (version history keeps it). In docs/design/SPEC-2.md remove it from the layout at line 37 and put line 68's mention in the past tense.
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C321. The packaging tool's default skill checker is a fixed path in one account's private folder, so the packaging tests' result depends on what is installed outside the project**

- *What is true:* The packaging tool's default skill checker is a path inside one account's private Claude folder. Elsewhere the packaging command refuses to run until given an option (its message says which), and the packaging tests either skip the outside check without saying so or, if that outside file cannot run on the Python in use, fail 14 of 26 tests for a reason that has nothing to do with Etta. The built-in check covers the same front-matter rules but misses one the outside checker has: a skill with a second SKILL.md inside it, which upload would reject.
- *Fix:* First add to builtin_validate() in tools/package.py the one rule it lacks: refuse when any SKILL.md other than the one at the skill's root would be packaged (skip __pycache__, node_modules and the root evals/ folder, as the outside checker does), with a test in tests/test_package.py.
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C322. The placement ladder is content written inside the build program, not in the curriculum source folder**

- *What is true:* The table that decides which concepts a placement quiz marks as known is written inside the build program, as the specification says it should be, with strict build checks beside it. The only fault is that the architecture guide says it is built from the course source folder, so an author looking there will not find it.
- *Fix:* Minimum, and what I would do: fix docs/ARCHITECTURE.md:45 ('data/placement.json is built from the PLACEMENT table in tools/build_curriculum.py') and the tool's docstring ('The sources of truth are tools/curriculum_src/<domain>.json and the PLACEMENT table below'), and name the table in the …
- *Same change also covers:* C313, C316
- deliberate design · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C339. Whether a command's change is offered to the shared record is decided by hand in each command handler**

- *What is true:* Each command decides by hand whether its change is offered to the shared record at once, in 20 places plus two prose lists. A new command that forgets this still works; its change is simply saved later, with the next recorded change or at the end of the sitting.
- *Fix:* In etta.py build_parser, give add() a third value per command: 'recorded', 'later' or none, and let run() apply with_sync from that table after the handler returns;
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C343. A 'placed' concept is written by two separate functions although the code and the architecture guide say there is one, and both stamp a last-correct date for a concept never answered**

- *What is true:* The 'placed' mark is written in two places (the placement module and the quiz flow's test-out path), with a hand-written undo in a third, while the module text and the architecture guide say there is one writer and describe a field value the quiz flow no longer leaves in place. Both writers also store a 'last correct' date for a topic never answered; nothing a learner sees depends on it in practice.
- *Fix:* placement.py: make the writer public, mark(state, ids, day, by), and give credit_subject an optional `by` (default BY_TESTOUT, which the direct callers in tests use). quizflow._seed becomes placement.mark(state, seeds, quiz_day, quiz_id);
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C344. The review-schedule rules are split between sm2.py and quizflow.py, although sm2.py and the architecture guide say sm2.py holds them all**

- *What is true:* The review schedule has two rule sets: sm2.py for ordinary quizzes, and a separate milestone rule inside quizflow.py that also repeats the 'under the bar, back tomorrow' step. sm2.py's description and the architecture guide both say sm2.py holds the one update made for every quiz, which is not true for milestones.
- *Fix:* Move quizflow._milestone_schedule to sm2.py as update_milestone(row, all_right, today, mastery_after), taking the under-the-gate step with it through a small shared helper that update_etta2 also uses (sm2.py:140-142);
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C347. In-code descriptions have grown to 41 lines of prose per 100 lines of code, repeat the same rules in several places, record history instead of explaining the code, and are starting to drift from it**

- *What is true:* About 29% of the engine's lines are descriptions (9,478 beside 23,166 lines of code), and they are mostly accurate; three statements describe functions or a constant that only the tests use as if the product used them, and the sync design document still carries its finished work plan and review log. The cost is upkeep and reading time for whoever changes the code, not anything a learner sees.
- *Fix:* Do the targeted part only, not a general pruning. (1) replay.py:106 and :297: delete NAMED_TYPES or make the planner read it, and fix the sentence. (2) syncload.py:80 and syncpack.py:98/105: say that strays_for_save and unpack_into are kept for tests, or remove them with the other dead code.
- *Same change also covers:* C161, C312, C348
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (3 findings)

**C348. Three function or module descriptions promise more than the code gives, including an unqualified 'atomic write' claim in the store**

- *What is true:* Three descriptions say more than the code does: two store functions promise an all-or-nothing write without the exception for folders that refuse a rename (stated only at the top of the file), one session function describes its return value wrongly, and constants.py claims to hold every tunable number when about 140 are defined elsewhere. No behavior is wrong.
- *Fix:* store._write_file: 'Write bytes through a temporary file and a rename, so a crash leaves the old file or the new one; where the folder refuses the rename the file is overwritten in place (see _write_file_at).' store.write_raw: the same qualification in place of 'The write is atomic'.
- *Same change also covers:* C349
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C349. constants.py claims to hold every tunable number, but about 130 more numeric constants, some of them teaching rules, are defined in other modules**

- *What is true:* The file that says it holds every tunable number holds the mastery, scheduling and XP numbers, but about 140 more are defined in other modules; most are display or file-format limits, and roughly ten are teaching rules (warm-start share, hard-ease threshold, test-out lengths, the question mix, the six-quiz freshness window). Nothing is wrong today; someone tuning the teaching from that one file would miss those.
- *Fix:* constants.py: add WARM_START_TESTOUT_SHARE, HARD_EASE, RECENT_TRANSFER_QUIZZES, QUIZ_MIX, QUIZ_IDS_KEPT, CAPSTONE_TESTOUT_MODULE_SHARE, TESTOUT_MINUTES, QUIZ_LOOKBACK_DAYS under their existing section headings;
- *Same change also covers:* C348, C350
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C350. The per-day test-out limit is a constant the planner never effectively uses: the plan offers at most one test-out a day whatever the limit says**

- *What is true:* The plan's rule for offering a requested test-out contains a comparison with the per-day limit that can never decide anything, because the test just before it already stops at one. With the limit at 1 the plan and the quiz command agree; if the limit were ever raised, the quiz command would allow a second test-out that the plan would not offer.
- *Fix:* session._testout_open: keep `taken >= C.TESTOUTS_PER_DAY` and drop `taken > 0`, so the plan follows the same limit quiz new enforces, and reword the description to 'nor once today's test-outs on it are used'.
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C353. The simulation used to tune the planning rules leaves out forgetting, and the '5 to 80' range told to learners cannot be reproduced from the repository**

- *What is true:* The planning rules were tuned with a separate study whose simulated learners did forget, but that study's code is not in the repository; the simulation that is there uses learners who never forget and checks scheduling promises only. As a result the 'roughly 5 to 80 concepts' range told to every learner on the default settings cannot be re-derived, and no test would notice if a change to the planning rules made it wrong.
- *Fix:* Contained fix: in tests/test_engine_simulation.py let answers() take the chance of a right answer from the row (days since last_attempt against interval), define two forgetting learners, a strong and a struggling one, with the model and its constants stated as assumptions, and add a test that at 30 …
- real, but narrower than claimed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C354. The forgetting (mastery decay) calculation only breaks ties when ordering due reviews; it changes nothing else, although the architecture guide lists it as a feature**

- *What is true:* The forgetting formula is used in one place, to order due reviews that have waited equally long; it never affects unlocking, the level a review is pitched at, or any number the learner sees. That was the design, but the architecture guide's wording suggests it does more, and a review many weeks late is still pitched at the old level.
- *Fix:* Recommended: keep the code and say what it does. In the development repository's docs/ARCHITECTURE.md:68 describe decayed as 'the faded mastery used only to order due reviews', and in ettalib/session.py:16 replace 'Mastery only fades once a review is overdue' with the same statement.
- deliberate design · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C362. Changing a setting is implemented twice, in the 'set' command and in sync replay, with the two lists kept in step only by hand; replay also keeps its own copies of learner-facing sentences and relies on a hand-kept list of quiz-record fields**

- *What is true:* The list of settings and the steps for storing one are written once in the command-line file and again in the sync replay, with a third table of wording beside it, and no test checks that they agree. The lists agree today, but the two copies of the rule already differ in one small point: the command refuses a fixed offset while a time zone is set, and the replay applies it.
- *Fix:* Step 1 (now): a test asserting set(replay.SETTING_KEYS) == set(etta.SETTING_KEYS), set(replay.LEARNER_KEYS) == set(etta.LEARNER_SETTINGS) (not etta.LEARNER_KEYS, which also holds 'interests'), and set(replay.SETTING_WORDS) equal to their union.
- *Same change also covers:* C300, C307, C410
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (2 findings)

**C365. Two leftovers in the sync code: a lookup of leftover documents that can only find nothing, and a learner list whose later pages are never requested**

- *What is true:* Two small leftovers are real. When a save is planned again after a refusal, the planner looks for leftover documents in a place nothing but one test ever fills, so it always finds none and leaves them for a later save; and the step that lists the learners in a page would ignore a second page of results. Neither can affect a learner at any realistic size; they only mislead someone reading the code.
- *Fix:* syncsave.plan (etta/skills/etta-tutor/scripts/ettalib/syncsave.py:189-191, 234-235): delete the step.json fallback (`strays = strays or []`) and the docstring clause 'by default step.json's data["strays"]';
- *Same change also covers:* C161
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C370. When unlinking a folder, the engine searches the text of its own English error message for a folder path to decide which set-aside sitting failed**

- *What is true:* In one place, reached only when a folder is being unlinked and its set-aside work cannot be read, the engine searches its own error sentence for a folder path to decide which advice to give. If the sentence were reworded the learner would be told a slightly outdated location; nothing would be lost, and an existing test would catch it.
- *Fix:* In replayaside._bad_aside set the folder on the error before returning it (error.aside = aside_dir; optionally give EttaError an optional 'details' dict in errors.py that to_dict does not print), set the same where replayaside.py:646 fails inside a set-aside copy, and in synccmds._save_error …
- real, but narrower than claimed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C378. The same words mean different things in different files of the record, one idea has several field names, and the format number has four names**

- *What is true:* Several field names in the stored record mean different things in different files ('seeded' is a flag, a list and a count) or name one idea two ways ('error_pattern' in and 'pattern' stored; 'correct' in a record and 'n_correct' in an event), the format number has four names, and a quiz record has none. Nothing misbehaves because of it; it is a reading hazard for anyone changing the code.
- *Fix:* Contained step (do this): (1) replay.py:276 `RECORD_TYPES = store.RECORDING_EVENTS` so the pair is defined once (replay already imports store); (2) add a short 'field names' table to docs/ARCHITECTURE.md listing each stored file, its version field (schema_version in state.json, export_version in an …
- *Same change also covers:* C301, C338, C346
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C383. The ten-day journey is one test of twelve dependent steps, so its first failure hides the later steps**

- *What is true:* The ten-day journey is one long test on purpose: it checks things that only hold over one unbroken story (every command and flag used at least once, XP equal to every grant so far, nothing written outside the learner's folder). When an early step fails the later steps are not reported, which costs a maintainer a rerun of about a minute per fix, and nothing more, because the later areas have their own test files.
- *Fix:* Do not split the story: afterward() and the running totals depend on the whole run. If the rerun cost is ever annoying, add a helper to class Journey in tests/test_e2e_journey.py (for example assertSays) that records a failed sentence check in a list, use it for the roughly 25 assertIn wording …
- deliberate design · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C385. Compatibility with older learner records is tested against one small stored folder and against 'version 3' exports generated at test time by the current engine's own private helpers**

- *What is true:* The tests build their old one-file exports with a kept copy of the old writer that leans on the current engine's own helper functions, so those tests could not notice a change to how such a file is checked; that is true, but no published version of Etta ever wrote that kind of file, and a separate development tool does build them independently. The gap worth closing before real learners arrive is that no folder or export zip written by a published version is stored and opened by the tests, apart from the one folder kept for the quiz-log change.
- *Fix:* 1. Generate once with the published 1.14.0 engine, and commit unchanged under tests/fixtures/: a learner folder after a few days of use (placement, a lesson, quizzes, a correction, a project) and the zip its export command wrote.
- *Same change also covers:* C165
- real, but narrower than claimed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C386. The refusal of 'set_aside' and 'not_transfer' marks on a placement check has no test, and no coverage measurement exists to find other such gaps**

- *What is true:* The engine refuses a placement check whose judgments mark a question as a repeat or as not a real transfer, and no test would notice if that refusal were removed; without it the placement would still count every question but the reply would show two different scores. Every error code is tested somewhere, so this is a missed case among many places that raise the same code, not a sign that refusals in general are untested. The neighboring refusal in the same function, for a quiz whose every question was set aside, is untested as well; it is what stops a division by zero.
- *Fix:* In tests/test_quizflow_record.py, class Placement, add test_a_placement_check_takes_no_marks: start and submit the placement quiz as the neighboring tests do, then assertRaisesCode('E_BAD_JUDGMENT', self.record, {'q2': {'set_aside': 'repeat'}}), assert the message names q2, assert the quiz is …
- real, but narrower than claimed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C387. Leftover guards from the build period skip tests, instead of failing them, when an engine module cannot be imported**

- *What is true:* Two guards left from the time the engine was being built turn tests into skips when gamify.py or store.py cannot be imported, with messages saying the module is not written yet. A broken import is still reported as a failure by the same file and by four others, so nothing is hidden; the guards are dead code with a stale comment.
- *Fix:* tests/test_surfaces_support.py: remove the try/except, HAVE_GAMIFY and needs_gamify (lines 29-35). Remove 'needs_gamify' from the import line and the ten '@needs_gamify' decorators in test_surfaces_projects.py, test_surfaces_dashboard.py, test_audit_projects.py and test_sync_engine.py.
- confirmed · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · nit

**C410. The sentences that tell the learner what was kept after an interrupted replay are a second copy, and the tests that were run never reach them**

- *What is true:* The code that words what was kept when a sync is cut off just after a lesson, note, setting or project review landed is a second copy of the normal sentences and is never run by any of the 3,146 tests; nor is the code that takes back a quiz the replay started and could not finish. I ran the cut-off path by hand and it gives the right account today, apart from one missing variant for a setting changed on both devices.
- *Fix:* replay.py: add _lesson_item(step, started), _note_item(step, text), _setting_item(step, other) and _project_item(step, score), and call them from _do_lesson_start, _do_lesson_done, _do_note, _do_setting, _do_project_record and from _landed_item, so each sentence exists once (keep step['other'] so …
- *Same change also covers:* C362
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C050. Large integers lose precision in float evaluation and wrong answers are auto-credited**

- *What is true:* The checker compares whole numbers exactly only when both the answer and the key are written out in digits; any other form (a trailing .0, a product, a power) is worked out in floating point, so from 2^53 (about 9.0e15) up a wrong whole number, or an expression whose difference is lost in rounding, is credited, and the tutor cannot take that credit back. Between about 4.5e15 and 9e15 a gap of a few units is accepted on purpose. Nothing in the curriculum asks for an exact answer of that size.
- *Fix:* Optional, low priority. In mathq.compare, right after _number_match returns 'correct' with no tolerance, call a new sibling helper _different_whole_numbers(answer, item): it evaluates both texts with fractions.Fraction (+ - * /, parentheses, whole-number powers, with bounds on text length, exponent …
- confirmed · reproduced by running it · no realistic trigger found · raised by 3 of 5 audits (3 findings) · nit

**C146. Untested platforms and interpreters: Windows, macOS, cloud-synced folders, older Python**

- *What is true:* No fault has been found on Windows, macOS or older Python, but nothing in the repositories shows the engine has been run there, and no page says which systems have been tried. One test would stop with an error on Windows, and one Windows branch of the lock code has no test, although it behaved correctly when I imitated it.
- *Fix:* Contained fix: (1) add one line to "Where things stand" in the public README.md and "What is known to work" in CLAUDE.md naming the systems and Python versions the tests have actually been run on, and saying the rest are not yet tried;
- *Same change also covers:* C003, C023, C130
- real, but narrower than claimed · traced in the code · no realistic trigger found · raised by 3 of 5 audits (3 findings)

**C064. Export builds the whole ZIP in memory and may fail on records smaller than the documented import ceiling**

- *What is true:* The export is built and checked in memory before it is written, by design, and needs about as much memory as the finished zip (measured 1.05 times). Real records are tens of kilobytes to tens of megabytes, so this only matters for a folder holding hundreds of megabytes of project files on a small machine.
- *Fix:* Leave the in-memory build. In transfer.export_zip wrap _zip_bytes/_check_before_writing in `except MemoryError` and raise an EttaError (for example E_BAD_EXPORT) saying the folder is too large to export here, nothing was written and any earlier export is as it was.
- deliberate design · measured · no realistic trigger found · raised by 2 of 5 audits (5 findings) · nit

**C002. Sync grades one chat's answers by position against another chat's differently ordered copy of the same questions**

- *What is true:* If two copies of the record each hold a quiz with exactly the same question texts in a different order (or with different answer keys), sync treats them as one quiz and marks one copy's answers against the other copy's order, so a perfect quiz can be stored as a failure. It is real, but it needs two chats to have written word-for-word identical question sets independently, which does not happen in normal use.
- *Fix:* replay.py _quiz_open: reuse the folder's quiz in progress only when, besides hash and kind, store.unseal(mine['sealed']) equals the source's questions in order with 'id' and 'figure' left out (prompts, options, keys, transfer marks).
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (4 findings)

**C005. Replay treats a different pending quiz with the same public-question hash and answers as the set-aside quiz and drops its steps**

- *What is true:* The check that decides 'the record already holds this open quiz, answers and all' does not compare the quiz's id, kind or topic. To go wrong it needs a different open quiz with identical question texts and identical answers, and even then the learner's answers are not lost, so this is a tidy-up, not a data-loss defect.
- *Fix:* replay.py: pass info['now'] (the id this quiz has on the newer record, set in _step_for) to _home_holds_pending and also require mine['quiz_id'] == that id and the same kind. Do not compare with the set-aside id, which differs after an earlier replay.
- *Same change also covers:* C007
- real, but narrower than claimed · traced in the code · no realistic trigger found · raised by 1 of 5 audits (1 finding) · nit

**C006. Replay dedup by second-resolution timestamp treats distinct lessons or quizzes as already present and drops them**

- *What is true:* Sync decides that a piece of set-aside work is already in the record by its type and the second it was done (plus kind and topic for a quiz that was re-added earlier), which is the documented design. Two different actions would have to share the same second across devices to be confused, which I could not produce in any real flow; the one real gap nearby is that an interruption at one exact moment drops the partly saved answers of a reopened quiz.
- *Fix:* replay.py _landed: when choosing `found`, also require the event's payload to agree with the step: 'concept' for lessons, 'key' and 'value' for a setting, 'text' for a note, 'project' for a project review, and for quiz steps the id the plan holds (info['now']) or kind and concept.
- *Same change also covers:* C007
- real, but narrower than claimed · traced in the code · no realistic trigger found · raised by 1 of 5 audits (2 findings)

**C008. A correction made for one chat's answer is applied to a different answer when two chats record the same quiz in the same second**

- *What is true:* If two chats finish the very same open quiz with different answers and both the submit and the record commands happen to fall on the same clock second in each chat, the second chat's attempt is taken for the first's, and a correction the second chat made is applied to the first chat's answer. With any other timing the second attempt is reported as not added and its correction is dropped, so nothing wrong is recorded.
- *Fix:* In replay._Replay._step_for (replay.py:535-554), after known.match returns an event for a quiz_record or testout_failed, load the set-aside copy of the quiz record (store.load_quiz_record(self.files_dir, quiz_id)) and the folder's record of the matched id, and keep the match only when their 'hash' …
- *Same change also covers:* C006, C007
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (3 findings) · nit

**C055. Ambiguous '(2,100.5)' is auto-credited for key 2100.5**

- *What is true:* An answer typed as '(2,100.5)' is credited automatically for a key of 2100.5, while '(2,100)' for 2100 is passed to the tutor; the guard for 'a point or a number in parentheses' only looks for whole numbers. It is an inconsistency in the checker, but a wrong credit needs a learner to answer a single-number question with a coordinate pair that happens to spell the key.
- *Fix:* mathq.py line 79: _PAIR_OR_NUMBER = re.compile(r"\(\s*-?\d{1,3},[1-9]\d{2}(?:\.\d*)?\s*\)"). '(2,100.5)' is then unreadable as a number and compared as text, so against the key 2100.5 it is 'uncertain' (the tutor decides) and against the key '(2, 100.5)' it still matches as text.
- *Same change also covers:* C327
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (1 finding) · nit

**C069. With two history gaps, open ignores a valid whole-state event and the next save permanently drops a recoverable lesson**

- *What is true:* When the record is recovered from an older copy and the history has two separate holes with a whole-state entry between them, the engine throws that entry away and falls back to the older copy, although the entry alone holds everything up to that point; the next save makes the smaller record the current one. The tutor is warned about the hole before that save, and the lost entry stays readable in the history file, but nothing in the engine brings it back afterward.
- *Fix:* store.py _replayable: when a whole-state event exists after the first hole, always start from the last one and add the events that follow it up to the next hole: `start = events[fulls[-1]]; later = events[fulls[-1]+1:]; hole = _first_gap(later, start['seq']);
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (1 finding)

**C142. storage.md's inventory of the learner folder omits archive/history.jsonl**

- *What is true:* The table in storage.md that lists what an Etta folder holds leaves out archive/history.jsonl. The engine writes that file only when it imports an export made by a version older than the zip export, and reads it for reports; a record created by the current version never has it.
- *Fix:* Add a row to the table in etta/skills/etta-tutor/references/storage.md after backups/: '`archive/` | History brought in by importing an export made by an earlier version of Etta (a summary; present only after such an import) | engine only'.
- *Same change also covers:* C168
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (1 finding)

**C361. The kind of a store refusal is guessed from the wording of an error line that the tutor retypes**

- *What is true:* When the store refuses a write, the engine works out why from the wording of the first error line, using about 40 codes and 40 word patterns that are mostly guesses; only two real messages are on record. A wrong guess does not itself lose work, but it can give the learner a wrong reason, put a save off, or leave that folder splitting its saves into several calls from then on, which is the kind of save with a known confirmation gap.
- *Fix:* Keep the classifier and its safe default. 1) After the live check, put every real refusal line in a fixture file and assert its kind in tests/test_sync_steps.py.
- *Same change also covers:* C023
- real, but narrower than claimed · measured · no realistic trigger found · raised by 1 of 5 audits (1 finding)

**C374. The record's file and folder names and id patterns are defined in several modules, and the patterns for the same names differ in small ways**

- *What is true:* The pattern for a quiz id is written in four modules and the pattern for a dated part key in three, with small differences (one form accepts a trailing line break and non-ASCII digits, another does not). No file the engine writes is treated differently by the copies; it is a tidiness risk in code that decides what belongs to the record.
- *Fix:* partkeys.py: add public `QUIZ_ID = re.compile(r'q-(\d{4})(\d{2})(\d{2})-\d{6}-[A-Za-z0-9_-]+', re.A)` and `def quiz_id_parts(text)` returning QUIZ_ID.fullmatch(text) for a str and None otherwise, and a public `dated_key_parts(key)` built on the existing _DATED_KEY (partkeys.py:132, used by is_key …
- *Same change also covers:* C161
- confirmed · traced in the code · no realistic trigger found · raised by 1 of 5 audits (1 finding)

**C403. A quiz file has no size limits, so a 1 MB prompt is accepted and echoed back, while answers, charts and imports are capped**

- *What is true:* A quiz file has no size limit, so a 1 MB prompt is accepted and echoed back in full, and a very long accepted answer made of repeated 'x=' takes seconds to read. The quiz file is written by the tutor itself, so this cannot happen in normal use; it is an unevenness in input limits, not a fault a learner would meet.
- *Fix:* In etta.py read_text refuse (E_BAD_FILE) a file over a generous constant such as 512 KB (twelve answers at ANSWER_MAX_CHARS are under 50 KB), so every --file door has one limit.
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (1 finding) · nit


---

## Bucket 2: Hard fixes

Each needs at least one of: your decision on product or grading policy, a change to a stored format or the sync protocol, a change to locking or replay, a refactor across modules, heavy rework of tests, or work outside the code.


### Hard fixes, high importance (2)

**C301. Quiz results and the learner's state have no single stored source of truth: the history records state patches, one result is kept in up to seven overlapping forms, and corrections work by undoing before-and-after copies instead of recalculating**

- *What is true:* A quiz's outcome is stored in several overlapping forms, and a correction works by subtracting before-and-after copies of the concept's row because a kept mistake does not record which quiz it came from. The project knows this, wrote it down, and chose to add the log of commands in 1.14 instead of a single source of truth; the remaining subtraction still produces a wrong record in an ordinary sequence (relabel a mistake on one quiz, then make two separate corrections to a later quiz on the same concept, and the withdrawn diagnosis comes back).
- *Why it matters:* The project's own design note counts ten faults from this arrangement and I reproduced one more on a single device with no failure injected; the wrong diagnosis then feeds the brief for the next lesson. Corrections are uncommon but they are a normal tutor action after a wrong key or label.
- *Fix:* Immediately, as a stopgap for the reproduced fault only (easy, no format change, tried on a scratch copy): in quizflow._restore, after computing the row's mistakes with the quiz taken off, store them as part['before']['mistakes'] so that 'before' and the rewritten 'after' stay a matching pair; correct the sentence at quizflow.py:103 that says 'before' is never written again; add the reproduction as a test. Check the mistakes-only path (_restore_mistakes) and the capstone 'tagged' copies the same way before shipping it. Then the structural fix, an owner decision between three depths. (A) Give every kept mistake its source ({'quiz': id, 'q': question id}) when quizflow._update_concept / store.merge_mistakes adds it, and every placement its quiz (seeded_by and seeded_also already exist); then quizflow._without_the_quiz, _restore_mistakes and _take_back_placements remove exactly the entries tagged with the quiz being corrected, and _move_in_record, the 'in_record' mark and _catch_up_relabels become unnecessary for tagged records. A contained change to quizflow.py and store.py plus a row-format addition (old untagged mistakes keep the present subtraction). (B) Then stop storing what can be derived: drop the 'after' copy (it equals the event's patch) and compute 'amended', 'relabeled', 'review' and the report from 'log' in quizlog, so there is one writer. (C) The full design of QUIZ-CORRECTIONS.md section 6: results, score and the row computed by one function from the log, corrections and device merges as recalculation; needs a record format number and a rule-version field on events. Do not start with (C): it rewrites record, amend, replay and replayaside at once. Do (A) before the first learner, because it changes the row format.
- *Effort:* Any real fix changes what a concept row or quiz record stores (a source quiz and question on each kept mistake and placement, or derived views in place of stored copies), rewrites amend's undoing and the code replay relies on, and reworks the correction tests;
- *Same change also covers:* C045, C049
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (4 findings) · **needs your decision** · **changes a stored format or the sync protocol**

**C388. No repeatable test shows whether the tutor instructions produce good teaching; the instruction tests check that phrases are present**

- *What is true:* The tutor's behavior comes from about 190,000 bytes of instructions, and the only tests on them check that particular sentences are still present and that the commands and codes they name exist. The trial with simulated learners that led to the latest teaching rules left no scenarios, transcripts or scoring guide behind, so nobody can rerun it to see whether a rule works, whether an edit broke another rule, or how a new Claude model behaves. The original design work recommended a small set of such tests, and they were never built.
- *Why it matters:* The instructions are what the learner actually experiences, a model not following them is an ordinary event, and the one trial already showed faults that none of the 3,100 tests can see; the fixes from it, and every instruction change this audit leads to, ship unverified. It is a missing safeguard, not a fault a learner meets directly, which is the argument for rating it one step lower.
- *Fix:* Owner decisions first: which behaviors are must-pass, how many scenarios, and what a run may cost. Then, in the development repository only (tools/teaching_check/, never packaged): (1) 8 to 12 scenario files, each a starting learner folder (made with the engine, reusing tools/behavior_lock/lockkit to build it), a scripted or model-played learner with a short brief, and the turns that matter: asks for a hint during an open quiz; the answer key is wrong; skips the refresher; asks a direct side question; a ten-question sheet; a physics lesson with units; a host refusal of one call; return after a gap. (2) Checks in two tiers. Mechanical checks read the tool-call log and the learner folder and need no judgment: one engine command per call, commands in the documented order, no engine command skipped, quiz file written before the questions are shown, nothing written into the skill folder. Judged checks are a short yes/no list per scenario scored by a second model from the transcript: no hint or worked example while a quiz is open, every direct question answered, the guess question asked at review, American English. (3) A runner that uses the Claude Agent SDK or the claude command line headless with the skill installed, saves transcripts and a score table under docs/design/teaching-runs/<date>/, and is run by hand before a release and whenever SKILL.md, references/ or the model changes; three runs per scenario, reporting the pass rate. Keep the phrase tests as they are (cheap protection against an accidental deletion) but say in their description that they do not show behavior. Start with the mechanical tier only: it needs no scoring model and already covers the rules about command order and one command per call. The situations already listed in docs/design/panel/design_local-first.md line 136 and verdicts.md lines 107 and 239 are a ready starting list.
- *Effort:* It is work outside the engine: a set of scripted learner situations, written pass criteria, a way to run a model as tutor against the real engine and a model or person to score the transcripts, with runs that cost money and are not exactly repeatable, so it cannot be an ordinary unit test.
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (2 findings) · **needs your decision**


### Hard fixes, medium importance (18)

**C102. The tutor instructions are heavy: roughly 24,000 to 27,000 tokens before a first lesson and quiz, and the two longest guides overflow the reading tool's limit**

- *What is true:* An ordinary sitting loads about 96,000 bytes of instructions (roughly 24,000 tokens) before the first quiz, and the test that limits SKILL.md sits just 297 bytes above its present size, so it records growth rather than limiting it. The two longest files, SKILL.md and the quiz guide, are cut to a short preview when the tutor prints them through the shell, though the file-reading tool shows them whole; the cut is announced and recoverable.
- *Why it matters:* Every sitting pays the cost, every instruction change meets the full size limit and the phrase tests, and repeated rules have already drifted once. A tutor that prints the quiz guide through the shell and does not read on would miss the authoring and judging rules, but the cut is announced and no such error has been observed, so it is not higher.
- *Fix:* Small step now, easy and separate from the restructuring: add a sentence to SKILL.md ('Read these files with the file-reading tool; if a file comes back cut, read the rest before going on'), about 100 bytes, which still fits under the limit after the two other SKILL.md corrections in this batch.
- *Effort:* A real reduction needs the owner to choose a budget, moves text between files that many phrase tests pin (test_instructions.py and 10 other test files read the instruction files), and cannot be shown safe without re-running tutor sittings, for which no repeatable test exists.
- *Same change also covers:* C391
- real, but narrower than claimed · measured · ordinary use · raised by 3 of 5 audits (8 findings) · **needs your decision**

**C092. Struggling or non-improving learners stall on the same few topics and the engine never suggests another path**

- *What is true:* A simulated learner whose accuracy never improves does stall as reported (about 65 concepts a year at a steady 80%, almost none at 60%), because a topic completes only at 80% mastery. The engine does have responses for a learner who is failing badly (a prerequisite detour, re-teaching, a break after two misses, one new topic a week), but none of them is triggered for a learner who hovers between 30% and 80% on the same topic for weeks.
- *Why it matters:* A learner who plateaus on a topic would get review-only sittings on the same few topics with no signal to the tutor to change approach, which is a plausible way to lose a real learner; but the size of the effect rests on a model in which teaching never helps, no real learner has been observed, and the tutor's own judgment and the learner's requests can still intervene.
- *Fix:* Options, smallest first. (1) Advice only: extend session.struggling (session.py:404) with a second reason, a plateau: the topic has had N or more quizzes (the stored attempts count; the number of separate days is NOT stored, since only the last 3 quizzes are kept per topic) and is still not complete, with at least 10 answers in the window;
- *Effort:* The code for a plateau signal is small, but what should happen (when to flag, whether to let a new topic through, whether the gate bends) is a teaching-policy decision for the owner, and any rule that changes what the plan offers has to be re-run through the pace simulation and its promises.
- real, but narrower than claimed · measured · ordinary use · raised by 1 of 5 audits (2 findings) · **needs your decision**

**C390. The tutor has no supported way to draw the labeled figures, force diagrams, fields and circuits the course depends on**

- *What is true:* The chart command draws function plots and line, scatter or bar data only: no arrows, no labels on the figure, no angles, and no way to make the two axes equal in scale. The tutor's instructions say nothing about topics whose central picture is a force diagram, a field of arrows, a circuit, a ray diagram or a labeled triangle, and neither allow nor forbid the tutor to write a drawing of its own. About a dozen concepts have an objective that explicitly asks for such a drawing, and about 45 of the 550 name such a figure in their title or objectives; the auditor's 97 is too broad, because most 'sketch' objectives are graphs the command already draws. What the tutor does in those topics has not been observed.
- *Why it matters:* In roughly 45 of 550 concepts (triangles, circuits, fields, force and ray diagrams) the picture is much of the idea and the tutor has no direction, so the teaching there depends on improvisation; the harm is bounded, since a careful description in words is still possible and no sitting has shown a failure.
- *Fix:* Step that needs no decision (documentation, small): in references/teaching.md 'Visuals' and references/charts.md, say what the chart command can already draw beyond function plots, each with a one-line example: an outline or path as a line series that returns to its first point, a parametric or polar curve and level curves as point series, a phase-space trajectory, an H-R or P-V diagram as scatter or line data;
- *Effort:* The words to add are few, but what they should say is a teaching-policy choice the owner has not made: the auditor proposes allowing the tutor to write its own SVG drawing with a check, the first reviewer proposes forbidding that and using a list in words plus the learner's own drawing, and the fuller answer is a new figure …
- real, but narrower than claimed · reproduced by running it · ordinary use · raised by 1 of 5 audits (1 finding) · **needs your decision**

**C037. False credit from a wrong answer key cannot be removed: no downward correction and no invalid-item remedy**

- *What is true:* When a learner's wrong answer happens to match a wrong answer key, the engine credits it and, by a deliberate rule, will not let the tutor take that credit back at grading or later. The tutor has no honest way to remove the question from the count either; the one tool that works marks it as 'repeated an earlier question', which is untrue.
- *Why it matters:* It needs a wrong key, a learner whose wrong answer matches it, and a tutor who notices, and the effect is one falsely right answer among the last 20 (bounded, re-measured by later reviews and checks); but on a borderline test-out that one answer can decide a pass that places many concepts, and a tutor who does notice is left with no truthful remedy.
- *Your decision, December 22:* Allow a neutral removal: the tutor may mark a question "the answer key was wrong", and it then counts neither for nor against the learner. No true downgrade.
- *Fix:* Decision for the owner, three options. (a) Keep the rule and only document it: tell the tutor in references/quizzes.md what to do when it sees credit a wrong key gave (explain the right answer, save a note so the next review probes it, never use 'repeat' for it). Docs only. (b) Recommended: a second set-aside reason, e.g. "set_aside": "key_error" in a judgment and basis "invalid" in `quiz amend`, reported as 'left out: the answer key was wrong'.
- *Effort:* It reverses a documented grading rule, so the owner must choose the policy first. The neutral remedy is then modest in code but crosses three modules, because the rule for which basis adds which mark is written in grading.py (SET_ASIDE), quizflow.py (AMEND_BASES, LOWERING_BASES, _lower_result) and again in quizlog.py …
- *Same change also covers:* C039, C324, C333
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 3 of 5 audits (5 findings) · **changes a stored format or the sync protocol**

**C067. The commit lock is narrower than a command's effects, so refused or interrupted commands leave side effects**

- *What is true:* The folder lock covers only the final save, so a command that writes its own file first (the quiz in progress, a quiz record, lesson notes, project review files) and is then refused leaves that file behind while saying nothing was saved. The narrow lock was a deliberate choice, but the promise that a refused command leaves nothing is not kept. Usually repeating the step repairs it; the harmful cases need two grading commands for the same quiz or project, or a command during a sync join, to overlap.
- *Why it matters:* It needs two engine commands sent at once (a rule the skill states, and about 3 in 100 simultaneous pairs in my trial) or a write failure mid-command, and the common result is a stray file that the repeated step overwrites. The same write order is also why corrections carry a second 'file is behind' mode, which has produced several follow-on defects.
- *Fix:* Do not build the auditors' staged-publication journal. Option A (recommended): one lock per writing command. In etta.py run(), wrap args.handler(call) for commands registered as writers in a new store.writer(home) context that takes .etta-lock before the state is loaded; make store._save_lock a no-op when this process already holds it and refresh the lock's time at each commit (long replays); have the sync join/apply path take the same lock.
- *Effort:* It changes locking for every command: the lock must be re-entrant, be shared by the sync apply, survive commands longer than the 60 seconds after which a lock counts as abandoned, and keep the fallback for folders that refuse the lock file.
- *Same change also covers:* C014, C024, C025, C060, C071, C125, C126
- real, but narrower than claimed · reproduced by running it · needs a slip by the tutor (the model) · raised by 3 of 5 audits (10 findings) · **needs your decision** · umbrella over C014, C024, C025, C060, C071, C125, C126

**C039. The correction model is effectively upward-only, so false assessment credit cannot be removed**

- *What is true:* By a deliberate rule, the tutor can raise a recorded result but can lower one only by setting a right answer aside as a repeat or by removing its transfer label. So credit that a wrong key, an over-generous score or a slip by the tutor gave cannot be taken back honestly. The engine already knows how to regrade a quiz and undo a pass; what is missing is permission, not machinery.
- *Why it matters:* Each instance needs a slip by the tutor or the key and the effect is bounded to a few answers that later reviews re-measure, but the record's stated aim is honesty, the tutor is the party most likely to slip, and today a tutor that notices its own generous mistake can only leave it or mislabel it as a repeat.
- *Your decision, December 22:* Allow a neutral removal (see C037). Still open: whether a written-answer score may be regraded downward when the first score was the tutor's slip.
- *Fix:* Not the audit's 'make corrections semantically complete with full recomputation': the recomputation is there. Decide one policy and make four small moves. (1) Policy, owner's call: allow a question to be set aside for a second reason, 'the question or its key was invalid', at `quiz record` and in `quiz amend`, counting neither way (grading.SET_ASIDE; quizflow.AMEND_BASES, LOWERING_BASES and _lower_result; quizlog._first_marks and _decides made to read the reason from SET_ASIDE; a report line).
- *Effort:* The owner must first decide whether, and how neutrally, credit may be removed; the change then adds a correction value to records, events and the log, touches the rule that is written twice (quizflow and quizlog) and is replayed on other devices, and needs new cases in the amendment and replay tests.
- *Same change also covers:* C037, C038, C041, C042
- deliberate design · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (3 findings) · **changes a stored format or the sync protocol** · umbrella over C037, C038, C041, C042

**C023. Sync and host behavior have not been validated against the real Claude artifact store or real hosts**

- *What is true:* The shared record has been tried against the real store once, by the project's own account, but the repository holds no dated record of what was tested or seen, and the design's own list of open questions about the store (above all whether a phone chat can write several documents together, all or nothing, with expected versions) is still unanswered on paper. The automated tests run against a stand-in written from the same assumptions.
- *Why it matters:* The shared record is optional and the engine treats unknown replies cautiously, so a wrong assumption is more likely to stop a save than to lose a record; but the phone chat is the surface the feature was built for and the least proven, and three other findings (the unchecked expected-version rule, the guessed refusal wordings, the load-time estimates) cannot be settled without this evidence.
- *Update:* Owner update, December 22: Etta has since been run on a phone and in Cowork, so the repository statements this finding rests on are out of date. What remains is to write down what was run and seen, and to confirm the one specific behavior the design depends on (a phone chat writing several documents together, all or nothing, with expected versions).
- *Fix:* 1) Run the phone probe of SYNC.md section 10 on a disposable record: the two-document write with one stale version (must write neither), a write of an existing document with no version (must be refused), a retry under the same key, time per call, whether lzma is present, the chat tool's argument names. 2) Run the nine steps of section 11.2 once more in Claude Code and keep the transcript. 3) Commit one dated page (docs/design/SYNC-LIVE.md): each row of section 10, the surface, the date, the answer;
- *Effort:* No code is hard here, but the work is outside the code: the owner must run the checks on a real phone and in real chats with a disposable record, then write the results down. The design estimates the phone probe at about 20 minutes.
- *Same change also covers:* C357, C361, C368
- confirmed · read in the documents · needs two chats or devices · raised by 5 of 5 audits (12 findings)

**C377. Work replayed from another device is recorded under the time of the replay, not when it was done, so streak credit for that day is not recreated and reviews are scheduled from today**

- *What is true:* Work that could not be saved and is added back on a later day is recorded under the day it was added. This is a documented choice and the learner is told that day does not count, but the effect is larger than it sounds: a learner who studied every day can see a long streak restart, and the next review is counted from the later day. Work added back on the same day keeps its date, and no grade or XP is lost.
- *Why it matters:* It needs unsaved work added back on a later day, but that is the documented way to work where the sync tools are missing. The effect is bounded, yet a learner who studied daily loses the whole running streak, not one day, and reviews fall later by the delay.
- *Fix:* Owner's choice. (1) Leave the design and make the message honest about the streak restarting. (2) Repair the streak only: after a replay, work out the day streak again from the distinct study days, using replayed_from for replayed events; rebuild must follow the same rule, so this is not a one-line change. (3) Schedule only: let the quiz's original date count as the attempt date when that topic has no later attempt on the newer record. Options 2 and 3 need SYNC.md 7.1 and DaysLaterTest updated.
- *Effort:* Keeping the original time as the event's own time means inserting events into past days of a history the other device has already extended, and recomputing schedules from a time-ordered merge: a change to the history format, to replay and to the order-dependent scheduling, with DaysLaterTest and the rebuild checks reworked.
- deliberate design · traced in the code · needs two chats or devices · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol**

**C148. The sync subsystem is the largest part of the engine and its main risk concentration; the code base is large and growing for a product with no users**

- *What is true:* About 15,000 of the engine's 37,000 lines keep the shared record, and that size follows from a recorded owner decision to support three interchangeable ways of keeping a record. Folder-only learners are fully insulated from this code; the cost is to maintainers, and roughly a third of it (about 4,700 lines) exists only to merge work done on two devices.
- *Why it matters:* It is the largest standing maintenance cost and holds most of the data-loss findings, but those need two devices or an interruption, folder-only use cannot be touched by it, and most of the code is also the only persistence path for chat learners, so it is a priorities question and not a fault.
- *Fix:* No structural change is recommended before real use. Decision for the owner, in order of cost: (1) Keep the design, stop adding sync features, and remove only what is superseded and unused: syncload.strays_for_save, syncsteps.plan_calls/write_steps and their helpers, syncpack.unpack_into/unpack_record, and the dead lookup at syncsave.py:234-235 (these deletions need their tests moved or rewritten; see the dead-code record).
- *Effort:* Any real reduction means revisiting the owner's three-arrangements decision and removing or simplifying conflict handling (join, set-aside, replay) with about 16,700 lines of sync tests behind it. The cheap parts (freeze, prune dead sync code, pass the replay marker explicitly) are separate small changes.
- *Same change also covers:* C154, C158, C161, C302, C365
- deliberate design · measured · affects maintainers, not learners · raised by 5 of 5 audits (11 findings) · **needs your decision**

**C149. quizflow.py is a 3,258-line module spanning six to nine responsibilities, dashboard.py holds four jobs in 2,030 lines, and 14 of 37 files exceed 1,400 lines**

- *What is true:* quizflow.py holds the whole life of a quiz, its corrections and all of the reply wording in one 3,258-line, 174 KB file, and dashboard.py mixes statistics, layout, styling and two renderers in 2,030 lines. The functions inside are short and the sections are clearly marked, so this is a cost in reading and loading the file for every quiz change, not a present fault.
- *Why it matters:* Every change to quizzes, the area with the most findings in this audit, means loading about 45,000 tokens of one file, which matters for a project maintained by a model; but no wrong grade or reply is attributed to the size itself, and the file is orderly.
- *Fix:* A split along the headings needs one step before any section moves, because the sections call each other both ways. (0) First move the small shared helpers down into a module the others can import without a cycle (for example ettalib/quizparts.py): the per-question and score helpers the reply and amend code use (_part, _pairs, _score, _passed_on, _as_transfer, _concept_ref, _ref, _shown, _percent, _xp_total, _names, _subject_name, _decimal, _clip, _without_empty), plus _owed_first and _restore_mistakes_of, which …
- *Effort:* A cross-module refactor of the most delicate module. The sections are marked but not independent: measured, the reply and amend sections call 11 and 16 functions elsewhere in the file and are called back from the grading code, so shared helpers must move first or the split creates an import cycle and cross-module private calls.
- *Same change also covers:* C028, C307, C369
- confirmed · measured · affects maintainers, not learners · raised by 4 of 5 audits (7 findings)

**C007. Replay identifies quiz attempts and events by heuristics instead of a durable identity**

- *What is true:* Events in the history have no identity that survives being copied to another device, so sync recognizes 'the same work' by its type and the second it happened, with extra checks per kind of event; this was a deliberate design and it works except for same-second coincidences nobody has produced in real use. The practical cost is that every new kind of event needs its own hand-written matching rule in several places; the serious sync defects found by the audits come from other causes.
- *Why it matters:* No learner-visible failure is reachable today, but the hand-written matching rules are a standing cost and risk for every change to events or quizzes, and a durable id is far cheaper to introduce now, before any real records exist, than after.
- *Fix:* Decision for the owner: (A) keep the design and only tighten the checks (the small fixes under the children), or (B) give events a durable origin now. For B: store.commit writes an origin id on every new event, made from the device id in link.json (or a per-folder value kept in state for an unlinked folder), the folder's seq and the event time, so it is stable and deterministic for tests;
- *Effort:* It adds a field to every history event, changes store.commit and replay_origin, replaces the matching in replay.py and quizlog.py, and reworks tests that compare history lines between two runs (ResumeTest.assertSameAsWhole) and that pin the current rules (AlreadyThereTest).
- *Same change also covers:* C005, C006, C008
- real, but narrower than claimed · traced in the code · affects maintainers, not learners · raised by 3 of 5 audits (3 findings) · **needs your decision** · **changes a stored format or the sync protocol** · umbrella over C005, C006, C008

**C028. No single evaluated quiz result: chat feedback, saved report and next-lesson brief each re-derive the outcome, and more generally the same decision is made more than once in different modules**

- *What is true:* Several teaching rules (was the last quiz a pass, is a prerequisite shaky, how many retries or test-outs today, did a quiz pass) are written out two or three times in different modules and kept equal by comments; the copies agree today, and the architecture guide lists this as a known limit. The cost is future changes: a rule edited in one place will make the plan, the brief and the report disagree silently, as the saved report already does for mixed reviews.
- *Why it matters:* No learner-visible fault comes from the declared copies today, but these rules decide what is taught next, no test ties the copies together, and the same pattern has already produced live inconsistencies (report label, request list versus plan).
- *Fix:* Do the cheap half, not the grand one. (1) In session.py add module-level functions over a stored row: last_quiz_passed(row), counted_today(row, kind, today) (one function for retries and test-outs), and a public held/shaky test; make the _View methods one-line calls to them; have brief._last_quiz_passed, brief._shaky_prerequisites, quizflow._count_on and etta._request_standing call them and delete the copies and the 'stated a second time' paragraph.
- *Effort:* A refactor across session.py, brief.py, quizflow.py and etta.py: the first copies are methods of the private _View over rows filled from session's own defaults table, while brief reads rows through store.row with a different defaults table, so each rule must be re-expressed over a plain row before the copies can be deleted.
- *Same change also covers:* C027, C036, C093, C300, C346
- real, but narrower than claimed · traced in the code · affects maintainers, not learners · raised by 2 of 5 audits (6 findings)

**C327. The answer parser deletes commas, dollar signs and spaces before reading and calculates in floats, so each notation and precision case is patched around it**

- *What is true:* The answer checker is an old parser kept 'as the earlier app behaved' (it throws away commas, dollar signs and spaces before reading) with eight later corrections layered around it as separate patterns and special cases, and the same clean-up code written three times. The earlier app it stays compatible with was a prototype with no users, and the old comparison function now serves only the self-check. It grades ordinary answers correctly today; the cost is that every new notation or precision case needs another patch outside the parser.
- *Why it matters:* This is the most correctness-critical module, and its layered design is why each notation or precision report becomes a new guard; several small misreadings found by the audits live here. Learners see correct grading for ordinary answers today.
- *Fix:* In stages, not one rewrite. Stage 1 (half a day, safe): drop the rule that evaluate and equivalent stay the app's behavior from the module description; make selfcheck use compare('1/2', ['0.5']) == 'correct'; put the 'x=' / '$' cleaning in one helper used by evaluate, _mixed_number and _whole_number; mark equivalent and normalize as test-only or delete them with the tests that exist only to pin the port (for example tests/test_review_grading.py:361-364).
- *Effort:* A real fix rewrites the core of mathq.py (tokenizer, number reading, comparison) against about 170 direct test references, some of which pin the old quirks on purpose, and any changed verdict also changes what the sync replay can reproduce for recorded quizzes.
- *Same change also covers:* C050, C052, C053, C054, C055, C056, C303
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C345. The daily plan is about a dozen interacting exceptions with four different time ceilings, so its outcome can be predicted only by running the code**

- *What is true:* The daily plan is a pipeline of about ten small steps with four time ceilings, described by 85 lines of prose above a 15-line function. Each rule is unit-tested and the plan tells the tutor why each item is there, but a maintainer cannot easily tell which exceptions are still needed: some were justified by past studies, one made little difference when switched off here, and two are never exercised by the simulation because its learner never has placed topics.
- *Why it matters:* Any change to a planning rule has to be reasoned through several interacting ceilings and re-simulated, which slows and endangers work in this area. It has not produced wrong plans that the audits could find, and the test net is dense, so the cost is confined to future changes.
- *Fix:* Do not rewrite the policy on faith; take it in three steps. 1 (easy, no behavior change): replace _plan's description with a short ordered table of claims on the sitting's minutes (step, what it claims, its ceiling, the function), move each rule's prose to the function that carries it out (most already say it), and name the fourth ceiling on _PlanFacts (stretch = goal + REVIEW_MINUTES, used by _stand_in and _one_more_review) beside half, goal and limit.
- *Effort:* The proposed half-page rule set means deciding which exceptions to drop (planning policy, the owner's call), re-deriving the pace figures quoted to learners, and reworking a large part of 179 session tests and the daily-plan section of engine.md. Only the documentation step is cheap.
- real, but narrower than claimed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · **needs your decision**

**C360. The progress of a shared-record save or load is spread over about 13 state files and several nested sets of states, with no single description of the inner states of a save**

- *What is true:* The progress of a save or load is kept in about a dozen small files and several layers of states passed around as plain dictionaries. Each module does describe its own states in prose, but there is no one table of 'in this state, on this reply, do that' which a test checks, and one real fault sits in exactly such an unstated case.
- *Why it matters:* It slows and endangers every change to the largest and riskiest part of the engine, and at least one data-safety fault came from a combination of states nobody wrote down. Learners are affected only through such faults.
- *Fix:* Do the narrow version, not the rewrite. 1) Add one table-driven test to tests/test_sync_save.py that lists every combination of (call state, commit or earlier call, first save or not, reply: wrote expected / wrote other / refused by kind / lost / check) with the action it must give; a combination with no row fails. 2) Copy that table into the opening of syncsave.py.
- *Effort:* The auditor's full remedy (a data-driven state table, typed records, merged modules) is a rewrite of transaction and recovery code across five modules with heavy test rework. A narrower version is possible but still touches the save's decision logic and its tests.
- real, but narrower than claimed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding)

**C373. The development tests are filed by the audit or review round that produced them instead of by subject, and test helpers are copied between files and have drifted**

- *What is true:* The counts are right: seventeen test files are named after the audit or review that produced them, tests for one area (quizzes, the shared record) are spread over ten or more files, and the basic helpers (a simulated device, a folder snapshot, the test clock, a learner folder) are written out again in many files and have drifted, so the same 'nothing was written' check is stricter in some files than others. The architecture guide does carry a table saying which files cover which area, which softens the 'cannot tell which files to run' complaint but has itself fallen behind.
- *Why it matters:* It makes every engine change slower and a little less safe: a changed rule has pinned tests in several history-named files, shared setup must be edited in many places, and file-level borrowing means renaming one test class breaks another file. It has not produced a wrong result for a learner, so not higher.
- *Fix:* Do it in three steps of falling value, each leaving the suite green and the count of tests unchanged (record the per-file and total test counts before and after). 1) Helpers first, the part with real payoff: add tests/support.py (or extend the existing *_support modules into one) holding one snapshot(folder, times=True, folders=True, skip=()) whose defaults are the strictest form, one clock helper replacing the nine _restore_now copies, one HomeCase, and one Device that is the union of the three …
- *Effort:* The complete fix moves about 600 tests between files and replaces three drifted Device classes and thirteen snapshot helpers with one each, which is substantial rework of existing tests and has to be done without losing or weakening any.
- *Same change also covers:* C313
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (4 findings)

**C381. A concept's row keeps a separate small memory for each daily rule instead of one bounded list of recent quizzes, and every correction must put them all back together**

- *What is true:* Because a concept's row remembers only its three newest quizzes, each daily rule (retries, test-outs, the check, the weekly new topic, fresh questions) was given its own small field, and every correction has to put each of them back by a hand-kept list. The design notes record two rules that broke for this reason and were patched with a new field; nothing is known to be wrong now.
- *Why it matters:* The structure has already produced two faults that needed new fields, and every new daily rule or change to corrections must touch the same hand-kept lists in the hardest part of the engine. There is no present learner-facing error, so it is not high.
- *Fix:* Do not do this on its own. Options: (a) leave the fields and add a guard: a test that walks quizflow._update_concept's writes and fails when a row key it sets is in neither SCHEDULE_FIELDS, TRACKING_FIELDS nor an explicit 'not restored' list (cheap, catches the next omission); (b) the structural fix: keep on the row one bounded list, e.g. every quiz and sat test-out of the current local day plus the newest six before it, each {quiz_id, date, kind, percent, passed, sat_only};
- *Effort:* A single longer list of recent quizzes changes the stored row, the before/after copies inside every quiz record, what a correction restores, what replay and import expect, and readers that assume three entries (session.failed_check, the weekly-pass rule, brief.py:344);
- *Same change also covers:* C301, C346
- confirmed · traced in the code · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol**

**C391. The same tutor rules are written out in several instruction files, so each change must be made in several places and copies drift**

- *What is true:* Several tutor rules are written out in three to eight instruction files each, mostly in different words, and the copies have already disagreed in at least three places; every rule change has to be found and made in each copy, and tests have been added one by one to hold copies together. Some repetition in SKILL.md is deliberate, so that key rules are always in view.
- *Why it matters:* It slows and endangers most changes to the tutor's instructions and has produced real contradictions that reached the shipped files, but each contradiction found so far has a small effect on a learner (a sentence order, an overstated time limit) and the extra reading cost per sitting is only about a thousand words.
- *Fix:* Decision first: which rules SKILL.md restates on purpose (the short list already pinned in RulesAddedAfterTheTeachingTest) and that everything else has one home. Then, in order of value: (1) fix the three known disagreements now, each a one-line edit (SKILL.md:215, SKILL.md:132, commands/progress.md). (2) Thermodynamics: keep the reason and what to tell the learner at SKILL.md:96 and the rule at engine.md:57/:73;
- *Effort:* A proper consolidation touches SKILL.md, five references and a command, must respect the deliberate restatements and the 38,000-byte cap on SKILL.md (now 37,703), needs about ten text-pinning tests reworked, and cannot be proven by unit tests: the tutor's behavior after the rewrite needs fresh simulated-learner sittings, which …
- *Same change also covers:* C102, C103, C394, C399
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · **needs your decision**


### Hard fixes, low importance (18)

Cosmetic, rare, self-healing or cheap to live with. Worth folding into the next change that passes by; items marked *nit* are not worth a change of their own.

**C090. A subject test-out can be passed by retrying daily, and one astrophysics pass marks 410 of 550 concepts as known**

- *What is true:* A subject test-out may be retaken once every day without limit, so a learner who knows about 60% of a subject has roughly a 17% chance per try and a 72% chance within a week of passing; one astrophysics pass marks 410 of the 550 concepts as placed. The once-a-day limit was chosen on purpose as the guard against guessing; it does not address repeated daily attempts.
- *Fix:* Options for the owner: (a) leave as is and say in engine.md that a retake is allowed daily; (b) a growing wait after failed test-outs on the same concept, for example 1 day after the first fail, 3 after the second, 7 from the third;
- *Same change also covers:* C350
- deliberate design · reproduced by running it · ordinary use · raised by 1 of 5 audits (3 findings) · **needs your decision**

**C110. Thermodynamics depends on later Quantum Mechanics concepts, contradicting the linear subject order**

- *What is true:* Five thermodynamics topics on quantum statistics, and so the thermodynamics capstone, rest on quantum mechanics, which comes later; the engine keeps them locked, moves the learner on into quantum mechanics and brings them back, and tells the tutor to explain why. This was chosen deliberately, is handled by a general rule rather than by code written for thermodynamics, and works; only the README's course diagram leaves it out.
- *Fix:* Recommended: keep the design. Add one sentence to README.md near line 73 (the same sentence as for the capstone wording) saying that thermodynamics' quantum-statistics section and capstone wait for quantum mechanics.
- *Same change also covers:* C111
- deliberate design · reproduced by running it · ordinary use · raised by 1 of 5 audits (3 findings) · **needs your decision** · nit

**C115. Some topics are too broad for one lesson (astro_061 tensors, qm_024 perturbation theory)**

- *What is true:* The tensor concept is genuinely dense, mainly because its third objective packs the geodesic derivation and the meaning of two curvature tensors together; perturbation theory is an ordinary-sized topic and does not stand out. Nothing limits a lesson to 540 words, but the plan does price every new concept at 20 minutes regardless of size.
- *Fix:* Options for astro_061 (tools/curriculum_src/astrophysics.json): (a) cheapest, recommended: narrow objective 3 to deriving the geodesic equation and move 'interpret the Riemann and Ricci tensors as tidal divergence' into astro_032 (its only dependent), which needs it for the field equations;
- real, but narrower than claimed · measured · ordinary use · raised by 1 of 5 audits (3 findings) · **needs your decision**

**C357. Every recorded change re-sends the learner's whole state file, and every new phone chat downloads the whole record**

- *What is true:* Every recorded change re-sends the part of the shared record that holds the whole state file, and a new phone chat downloads the entire record; both grow with months of study. This was a recorded decision to postpone a lighter load, the cost today is small, and the times after a year are the design's estimates, not phone measurements.
- *Fix:* Nothing now. In the live check, time a fresh load on a phone for the simulated heavy year and write the number down. Build the lean load already designed in SYNC.md 3.2 (the layout was made compatible with it) only when that time passes the design's own threshold of about a minute.
- *Same change also covers:* C023
- deliberate design · measured · ordinary use · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol**

**C025. 'quiz save' and 'quiz submit' refused with E_BUSY have already rewritten pending/quiz.json**

- *What is true:* When two engine commands run at the same moment, a 'quiz save' or 'quiz submit' that is refused with 'nothing was saved' may already have rewritten the quiz in progress, and can thereby drop an answer the other command reported as saved. It needs two overlapping commands; run one at a time it cannot happen.
- *Fix:* Same change as for the record race: store.commit(..., publish=callable) runs the callable under the lock after _refuse_if_logged and before the history line.
- *Same change also covers:* C024, C067, C125
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 2 of 5 audits (3 findings)

**C089. Test-out coverage is not rechecked after exclusions; one remaining answer can place 410 topics**

- *What is true:* A test-out is judged on whatever answers remain after repeats are set aside, however few: one remaining right answer passes and places everything the test-out vouches for, even though the same handful of answers is ruled too little to complete the tested topic itself. Setting answers aside can never rescue a failing score, so the gap is thin evidence, not a wrong pass.
- *Fix:* Owner's options: (a) leave it: the tested topic already stays incomplete and the placements are marked unverified; (b) fewer than six counted answers is not a pass, but do not count that sitting against the once-a-day limit, so a fresh test-out can follow at once;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (1 finding) · **needs your decision**

**C338. The engine's replies follow no common contract: the same fact has different names, forms and units from one command to the next, and only some commands return 'removed' although SKILL.md promises it**

- *What is true:* The engine's replies use different names, shapes and units for the same fact from one command to the next (a fraction 0.93 in one reply and 93 in another, 'module' as an id here and a title there, three names for the learner's answer), and only some commands report 'removed' although the instructions promise it. Every example holds; none has been shown to mislead the tutor or lose anything.
- *Fix:* Three steps, the first two without a decision. (1) In etta.finish, for any reply that has 'dirty', add 'removed': [] when the key is missing, and make lessons.start/done, add_note, placement.skip, projects.record, chart and export pass saved['removed'] through;
- confirmed · reproduced by running it · needs a slip by the tutor (the model) · raised by 1 of 5 audits (4 findings) · **needs your decision**

**C011. Recovery import silently drops a queued lesson request**

- *What is true:* When a sitting is merged onto a newer record, anything the learner asked to do next in that sitting is left out and nothing is said about it. This was chosen deliberately (the list is short and can be asked for again), but it means the next plan follows course order with no hint that a request was dropped.
- *Fix:* Options. (1) Leave as is. (2) Name it: in replay._Replay._step_for, settle a 'request' event as an item in the reply ('You had asked to do <title> next; ask again if you still want it') unless the same sitting later met or cleared it or the newer record already holds it;
- deliberate design · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding) · **needs your decision**

**C020. The other-session warning is advisory and does not fire when two sessions open before either writes**

- *What is true:* The 'still in a session on your other device?' question is only a courtesy shown when another device saved in the last 30 minutes without closing; two chats that both open before either saves get no question. This was chosen on purpose: what actually protects the record is that the second save is refused and that chat's work is added on top of the first, which worked correctly in my run.
- *Fix:* Recommend not building a presence write now. Fix the replay defects instead, and keep the question as it is. Options if the owner wants more: (1) nothing in code;
- deliberate design · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (2 findings) · **needs your decision** · **changes a stored format or the sync protocol**

**C024. A 'quiz record' call refused with E_BUSY has already overwritten the winning grade's quiz file and report**

- *What is true:* If two 'quiz record' commands for the same submitted quiz run at the same moment with different judgments, the one that is refused ('nothing was saved') can already have replaced the quiz's saved file and report with its own result, so those files disagree with the learner's record and nothing reports it. A single tutor running one command at a time never meets this.
- *Fix:* Give store.commit an optional publish callback (store.py commit -> _save_held): run it with the lock held, straight after _refuse_if_logged and before _append_line, and add the paths it returns to 'dirty'.
- *Same change also covers:* C025, C029, C067, C125
- confirmed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (2 findings)

**C368. The engine never confirms that a chat's tool can make a write depend on expected versions; the safeguard is one sentence to the tutor**

- *What is true:* The engine never checks that a chat's tool makes writes depend on expected versions; it relies on one sentence telling the tutor not to save from such a chat. If a tool really ignored them, one device could silently replace another's newer save and the engine would record it as a normal save. The store's documented behavior in Claude Code refuses such writes by itself, so the danger exists only if the phone chat's tool behaves differently, which nobody has recorded.
- *Fix:* First answer the question with the phone probe (a two-document write with one stale version must write neither; a write over an existing document with no version must be refused) and record it.
- *Same change also covers:* C023
- real, but narrower than claimed · reproduced by running it · needs two chats or devices · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol**

**C128. No license has been chosen for the public repository, and the downloadable packages contain no license or notice file**

- *What is true:* No license has been chosen, and the repository says so openly. Neither downloadable package carries any terms, and the README invites people to install Etta while also saying it grants no right to copy it.
- *Fix:* Owner chooses the terms (an open-source license such as MIT or Apache-2.0, a source-available license, or 'all rights reserved, personal use permitted'). Then: (1) add LICENSE at the public repository root and replace README.md:535-537 and CLAUDE.md:54;
- confirmed · measured · affects maintainers, not learners · raised by 3 of 5 audits (4 findings) · **needs your decision**

**C131. The development test suite is not in the published repository, so test claims cannot be independently verified**

- *What is true:* Keeping the tests, the packaging tool and the curriculum sources out of the public repository is a stated choice, and the 3,100-test figure is accurate. The main cost is that an outside reader cannot check the claim or test a change, and the public pages do not say where the development repository is.
- *Fix:* Owner decision, three options: (a) leave as is and add one sentence to README.md, CLAUDE.md and index.md naming the development repository and whether it is open;
- *Same change also covers:* C132, C133, C309, C321
- deliberate design · read in the documents · affects maintainers, not learners · raised by 2 of 5 audits (3 findings) · **needs your decision**

**C165. Code that exists only for earlier record and export formats that no real learner has: about 184 lines of quizlog.py and about 245 lines of JSON-import code in transfer.py**

- *What is true:* About 250 lines of the import code read two older single-file export formats that no published version of Etta ever wrote (the first public revision already exported a zip), and roughly 180 lines of the corrections log serve quiz records made before 1.14, which were possible for about twelve hours of public availability. Both were kept on purpose and are documented; they are fenced off and tested, but two other reported faults sit in exactly this code and every change to corrections, replay and import has to be proven against both formats.
- *Fix:* Decision first: (a) keep as is, or (b) declare 1.14 the first supported format before the first real learner. The evidence favors (b) for the JSON import at least, because no published engine wrote those files.
- *Same change also covers:* C047, C060, C385
- deliberate design · measured · affects maintainers, not learners · raised by 2 of 5 audits (4 findings) · **needs your decision** · **changes a stored format or the sync protocol**

**C308. The development tests use about 90 private engine names in about 230 places and pin exact sentences, so moving code between modules or rewording a reply means rewriting tests**

- *What is true:* About 240 places in 30 test files reach into private helpers of the engine, mostly formatting helpers in the dashboard, chart and export code and the file-writing step of the record store, and some tests fix whole sentences. Splitting or renaming those modules means editing those tests, but the edits are mechanical and the failures are loud.
- *Fix:* Do not do this as a task of its own. When a module is split (store.py, dashboard.py), update the tests that name its private helpers in the same change, and at that point: keep store._write_file and store._append_line as the one named place tests may make a write fail, and say so in store.py's …
- *Same change also covers:* C149, C161, C305
- confirmed · measured · affects maintainers, not learners · raised by 1 of 5 audits (3 findings) · nit

**C363. The sync code carries read support for a "loose" part that nothing writes, kept for a lighter phone load that was deliberately not built**

- *What is true:* The loader can read a special 'loose' part that no version of Etta writes yet. This was done on purpose so that copies installed today could read records written by a later, lighter phone load without being updated first; it adds about 50 lines to four modules.
- *Fix:* Leave it. If the owner decides the lighter load will not be built, or will be built differently, remove partkeys.LOOSE, syncload._fold_loose with LOOSE_DIR and loose_keys, the deleted-path lists in syncpack (pack_files, _checked_deleted, unpack order) and the two branches in syncstate, make a head …
- deliberate design · measured · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol** · nit

**C376. The record does not say which engine version produced anything in it: skill_version is set once at creation, and events and quiz records carry no version or format number**

- *What is true:* The record names only the engine version that created it, on purpose; events and quiz records carry no version, so nothing says which engine graded a given quiz, and older records are recognized by missing fields. Nothing misbehaves because of this; it is missing information for diagnosing a record after grading or scheduling rules change.
- *Fix:* Smallest useful form: in store._save_held and store._log_curriculum_upgrade add "engine": constants.SKILL_VERSION to the event beside seq/at/date (readers ignore unknown event keys: store._events_in, _apply_event). The recording and correction events then say which engine graded.
- deliberate design · reproduced by running it · affects maintainers, not learners · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol**

**C019. Record identifier is derived from the creation second, so two records can share an ID and accept each other's recovery file**

- *What is true:* A learner's shared-record identity is a hash of the second their record was created, chosen on purpose so that the same learner linked from two devices lands on one record. Two different learners created in the very same second would be treated as one, so a recovery file from one would be accepted by the other; this needs that coincidence plus someone handing over the wrong file.
- *Fix:* Recommend no code change. Add one sentence to docs/design/SYNC.md section 2.1 recording the accepted limit (identity is per creation second). If the owner ever wants hardening without a new id: in replayaside._checked_manifest / synccmds._adopt_sitting, also refuse a sitting file whose common point …
- confirmed · reproduced by running it · no realistic trigger found · raised by 1 of 5 audits (1 finding) · **needs your decision** · **changes a stored format or the sync protocol** · nit


---

## Unimportant: no effect on usability, quality or maintainability (19)

Checked and set aside. Each is refuted, true but harmless, or a deliberate choice with no cost.

- **C047. On a quiz recorded by 1.13, a retry after a failed file write can substitute a different partial score and feedback** — deliberate design. Only on a quiz that was recorded by version 1.13, if a regrade is saved but its file write fails, a retry with a different passing score and different feedback is accepted and written to the quiz file. Nothing that counts changes: the history, the score out of the total, the pass and the mastery are the same, and the design keeps such older records exactly as 1.13 handled them on purpose.
- **C052. The checker marks '1000000000.5' correct for an expected answer of 1000000001** — deliberate design. With no tolerance on the question, a decimal answer within one part in a billion of the key is accepted; for a whole-number key of about 500 million or more that band is wide enough to include a value half a unit off. This is the checker's documented rounding allowance, and it is pinned by a test.
- **C053. The checker marks '3 -1' correct for an expected answer of 2** — true but harmless. '3 -1' is read as the subtraction 3 - 1, which is 2, so it is credited for a key of 2 like any other equal expression. Fill-in answers are compared by value on purpose, and the engine already warns the quiz author that a fill-in cannot test whether an answer is simplified.
- **C072. doctor's write probe overwrites and deletes any existing .etta-probe or .etta-probe.tmp file** — confirmed. The folder check run by doctor, init and a first open does overwrite and delete files named exactly .etta-probe and .etta-probe.tmp in the Etta folder. Those two hidden names sit in the '.etta-' family the engine reserves for its own temporary files everywhere else, so no learner file is realistically affected.
- **C073. Static risk, not reproduced: a lock with a future-dated mtime could be classified as abandoned and removed, and stale-lock removal has no ownership or liveness check** — deliberate design. A lock file dated more than a minute into the future is treated as abandoned and removed, and this was chosen on purpose so that a lock left by a dead command on a folder with a wrong clock can never shut the learner out. A live lock can be removed only if the folder's clock is more than a minute off, or if two commands clear the same abandoned lock at the same instant; either way two saves must also overlap within milliseconds, and a second check inside the save catches most such overlaps while doctor reports the rest.
- **C075. doctor and rebuild confirm internal consistency, not that the right evidence was recorded** — true but harmless. doctor and rebuild check that the record is intact and agrees with its own history; they were never meant to tell whether the right answers went into it, and no such check is possible after the fact. This is context for the two sync defects, not a fault of its own.
- **C078. Possible breakage of engine command continuations when a path contains spaces** — refuted. The engine works with folder paths that contain spaces, and the follow-up commands it hands the tutor have such paths quoted for the shell. The only unquoted path is inside the advice text of one rare refusal (running init on a folder whose marker file is missing).
- **C084. Mastery rests on about ten questions and misclassifies learners** — true but harmless. The figures are right: on a first ten-question quiz a learner at 70% accuracy completes the topic about 29% of the time and one at 90% misses completion about 14% of the time. This is the ordinary sampling noise of any ten-question test with an 80% bar, not a fault in the engine, and later reviews keep correcting the estimate because mastery is always the newest 20 answers.
- **C085. Twelve rounding differences between the engine's mastery and an independent calculation** — true but harmless. In twelve of 10,625 possible answer histories the stored mastery is 0.0001 lower than exact arithmetic would give, because of an exact tie in the fifth decimal place. No completion decision, level, or number shown to the learner changes.
- **C135. No checksum manifest, signature or provenance record for the downloadable artifacts** — true but harmless. There is no checksum list or signature for the downloads, but they are served only from the repository itself and rebuild byte-for-byte from the source, so nothing a learner or maintainer does today is made less safe by its absence.
- **C140. The 'curriculum validate' command is documented nowhere** — true but harmless. One engine command, 'curriculum validate', is not mentioned in the tutor's instructions. It is a maintenance check whose result the documented 'doctor' command already includes, so nothing is missing for the tutor or the learner.
- **C143. Turn the audits' reproduction scripts into regression tests and release gates** — true but harmless. This is a working rule for the repairs, not a fault in Etta: each fix should arrive with a test that failed before it. The development suite already does this for earlier audits (about 600 such tests); the auditors' scripts are useful as specifications but have to be rewritten with the suite's own fixtures.
- **C154. Sync internals live in the flat ettalib namespace with no boundary** — true but harmless. The sync modules sit beside the other modules without a sub-package, but the only place the core reaches into them is the export code asking two read-only questions of a small leaf module. The separation that protects folder-only learners is made at the command line and is tested.
- **C158. Orchestration modules with very high internal fan-out** — true but harmless. Four command-level modules import 12 to 15 other engine modules each. That is what a top layer does, the dependencies all point downward, and there are no cycles.
- **C164. Lazy in-function imports obscure the dependency graph** — deliberate design. Commands import the engine modules they need inside the command function on purpose, so that each call loads only its own part and a fault in the sync code cannot reach a learner who keeps a plain folder. This is documented in the code and the design and is covered by tests.
- **C166. Exclusive printf-style string formatting despite a Python 3.9+ floor** — true but harmless. The engine formats every string with the % operator and uses no f-strings. That is a consistent house style with no effect on behavior; the supported Python floor is 3.8, not 3.9.
- **C306. Every command recompiles the engine from source, which is most of its start-up time, and `status` and `open` load all of quizflow to ask one question (measured; judged not worth fixing on its own)** — true but harmless. Every command compiles the engine from source, which is about half of its quarter-second start, and 'status' and 'open' load the whole quiz module to ask whether a quiz is in progress. Both are true and neither matters next to the seconds a tutor's reply takes; not writing compiled files into the skill folder is a deliberate rule.
- **C351. The brief opens the same test-out record a second time, against its own read-once rule** — confirmed. When a lesson brief is built for a concept that was tested out of but never quizzed, the test-out's record file is opened twice instead of once. The answer is the same and the cost is one small file read.
- **C409. The cleanup traded a few very long functions for many small ones used in a single place, so following one operation means a long chain of helpers** — true but harmless. About half of the engine's private functions are used in exactly one place, and recording one quiz passes through some 60 functions in the quiz module alone. This is an observation about reading cost, not a fault, and it asks for no change beyond not splitting functions further by size.

---

## Outside the base application (8)

New directions, not defects in what exists.

- **C022. Sync is a multi-step storage protocol that the language model must execute turn by turn** — Saving and loading the shared record is a step-by-step procedure that the tutor (the language model) must carry out across turns, because the engine has no network and only the model's tools can reach the store. This was chosen on purpose and the engine re-checks every reported outcome; it is a standing risk and a large share of the code, not a demonstrated fault.
- **C098. No real learner has used Etta; whether it teaches is unmeasured** — It is true, and already stated in the README, that no real person has studied with Etta: all evidence about lessons, quizzes and pace comes from simulated learners. This is a limit on what is known, not a fault in the code.
- **C108. Enhancement: shorter default quiz sheets for low-band learners** — This is a product suggestion, not a fault. Sheets are the same length for every learner, and the aim of the suggestion is already met by the one-question-at-a-time style and the eight-question minimum; shorter sheets would change how quickly a topic can be completed.
- **C109. Enhancement: learner locale and language support** — Etta writes only in American English on purpose, and the engine refuses a quiz the tutor wrote with British wording; learners may answer in British English without penalty. Support for other locales or languages is a possible future product direction, not a fault in the current application.
- **C118. Correctness of curriculum statements and of generated lessons and questions has not been reviewed by a subject expert** — No subject expert has reviewed the curriculum or the lessons and questions the tutor writes; the content has been reviewed by model reviewers once, on an earlier version, and spot checks since then keep finding a few small slips per pass. This is an honest limit on what is known, not a specific fault.
- **C119. The curriculum is a syllabus, not a textbook: Claude supplies all teaching content** — The course data is a syllabus: for each of the 550 concepts it holds a title, three objectives, a few named mistakes, a difficulty label and prerequisites, and Claude writes every lesson and question at teaching time. This is how Etta is meant to work, not a fault in it.
- **C120. Curriculum gaps against a physics degree** — The course does not teach quantum scattering theory, electromagnetic waves in conductors, viscosity, rotating black holes, stellar dynamics or planet formation. Etta does not claim to equal a physics degree, so this is a note on coverage, not an error.
- **C379. A curriculum change keeps old rows but has no way to carry progress to a renamed, split or merged concept** — The engine keeps every row when the course changes but has no way to say that an old concept became a new one; instead the project's rule is that a concept id never changes meaning and new material gets a new id. Under that rule nothing is lost, and no published version has ever removed or renamed a concept; the limit only bites if a concept is one day split, merged or replaced, when the learner would have to earn the new concept again.

---

## Decisions only you can make (27)

These cannot be coded until you choose. Each is listed in full in its bucket above.

| Issue | Importance | The decision |
|---|---|---|
| C301 | high | Quiz results and the learner's state have no single stored source of truth: the history records state patches, one result is kept in up to seven … |
| C388 | high | No repeatable test shows whether the tutor instructions produce good teaching; the instruction tests check that phrases are present |
| C007 | medium | Replay identifies quiz attempts and events by heuristics instead of a durable identity |
| C067 | medium | The commit lock is narrower than a command's effects, so refused or interrupted commands leave side effects |
| C092 | medium | Struggling or non-improving learners stall on the same few topics and the engine never suggests another path |
| C102 | medium | The tutor instructions are heavy: roughly 24,000 to 27,000 tokens before a first lesson and quiz, and the two longest guides overflow the reading … |
| C148 | medium | The sync subsystem is the largest part of the engine and its main risk concentration; the code base is large and growing for a product with no users |
| C345 | medium | The daily plan is about a dozen interacting exceptions with four different time ceilings, so its outcome can be predicted only by running the code |
| C377 | medium | Work replayed from another device is recorded under the time of the replay, not when it was done, so streak credit for that day is not recreated and … |
| C381 | medium | A concept's row keeps a separate small memory for each daily rule instead of one bounded list of recent quizzes, and every correction must put them … |
| C390 | medium | The tutor has no supported way to draw the labeled figures, force diagrams, fields and circuits the course depends on |
| C391 | medium | The same tutor rules are written out in several instruction files, so each change must be made in several places and copies drift |
| C011 | low | Recovery import silently drops a queued lesson request |
| C019 | low | Record identifier is derived from the creation second, so two records can share an ID and accept each other's recovery file |
| C020 | low | The other-session warning is advisory and does not fire when two sessions open before either writes |
| C089 | low | Test-out coverage is not rechecked after exclusions; one remaining answer can place 410 topics |
| C090 | low | A subject test-out can be passed by retrying daily, and one astrophysics pass marks 410 of 550 concepts as known |
| C110 | low | Thermodynamics depends on later Quantum Mechanics concepts, contradicting the linear subject order |
| C115 | low | Some topics are too broad for one lesson (astro_061 tensors, qm_024 perturbation theory) |
| C128 | low | No license has been chosen for the public repository, and the downloadable packages contain no license or notice file |
| C131 | low | The development test suite is not in the published repository, so test claims cannot be independently verified |
| C165 | low | Code that exists only for earlier record and export formats that no real learner has: about 184 lines of quizlog.py and about 245 lines of … |
| C338 | low | The engine's replies follow no common contract: the same fact has different names, forms and units from one command to the next, and only some … |
| C357 | low | Every recorded change re-sends the learner's whole state file, and every new phone chat downloads the whole record |
| C363 | low | The sync code carries read support for a "loose" part that nothing writes, kept for a lighter phone load that was deliberately not built |
| C368 | low | The engine never confirms that a chat's tool can make a write depend on expected versions; the safeguard is one sentence to the tutor |
| C376 | low | The record does not say which engine version produced anything in it: skill_version is set once at creation, and events and quiz records carry no … |

---

## Decisions made (4)

| Issue | Decision |
|---|---|
| C037 | Allow a neutral removal: the tutor may mark a question "the answer key was wrong", and it then counts neither for nor against the learner. No true downgrade. |
| C039 | Allow a neutral removal (see C037). Still open: whether a written-answer score may be regraded downward when the first score was the tutor's slip. |
| C091 | Correct the arithmetic so a weak topic is counted per real study day. Rated easy now that the choice is made: about six lines in one function, plus refreshed test fixtures, the pace table and two documents. |
| C080 | Keep the halving. Fix only the case where a non-pass taken early moves the next review later than it already was. Rated easy: a cap in one function and one test. By this choice a 3 of 5 on a topic held 180 days still returns after 90 days. |

---

## Records that are not issues (3)

- **C144. Status record: all 20 findings from the prior (1.13) audit still reproduce on 1.14.0 (the three 1.14 regressions are noted on C040, C058 and C060)**
- **C145. The auditors' recommended remediation order**
- **C147. Stated limits of the audits themselves (scope, coverage, metrics)**

---

## Where the detail is

`TRIAGE-DETAIL.json`, beside this file, holds every issue with its full evidence (commands run, file and line references), the complete fix sketch, what the development tests cover, the second reviewer's notes, and the ids of the original audit findings behind it.

