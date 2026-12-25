# Quiz corrections: where they are stored, what went wrong, and the fix

> **Read this first.** This document records decisions in the order they were made, so a
> rule stated here may have been changed by a later one. For what the engine does now, read
> `references/engine.md` (mastery, the review schedule, unlocking, the daily plan, XP), the
> description at the top of each module, and `docs/ARCHITECTURE.md`. Where this document and
> the tests differ, the tests are right.

Written December 22, 2026, against commit 93e6966. It describes `ettalib/quizflow.py`, `ettalib/replay.py` and the parts of `ettalib/store.py` they use. Code is named by module and function, never by line; a method of the class `_Replay` in `replay.py` is written `_Replay.name`. Every statement about what is stored or read comes from reading that code or from running it; section 3 shows real stored data.

## 1. The problem

A recorded quiz can be changed later in two ways, both through the command `quiz amend` (`quizflow.amend`). A **correction** changes what an answer counts for: it raises a result that the key or the first judging got wrong (bases `key_error`, `equivalent_answer`, `regrade`), or it changes what an answer counts for without touching its verdict (`repeat` leaves a right answer out of the count, and so does `invalid`, added with version 1.15: section 10; `not_transfer` counts a question as an ordinary one, not one in a new setting, whatever its answer was, so it can move mastery either way). A **relabel** (basis `relabel`, `quizflow._relabel`) changes only the error pattern noted on a wrong answer.

After such a change, what happened to the quiz is held in several places at once: the quiz record file, the history events, the concept's row in `state.json`, the learner's report, and, for a learner with two devices, the plan that `replay.py` makes to play the quiz and its corrections again on the other device. Each place is written and read by different code.

None of these places stores what the tutor actually sent: not the judgments of the first grading, not the correction, not the relabel. Each stores an outcome, either the latest view or a running list. So every piece of code that needs the sequence of commands has to work it out backward from the outcomes. Replay does this to grade the quiz again on the second device. A repeated `quiz amend` does it to find out whether an earlier one was saved. An amendment does it to find which of the concept's kept mistakes came from this quiz.

An outside audit put it this way: "The code is locally readable at each step. A reader has to infer the shared contract, and the writer and reader infer different things." Ten faults, under twelve finding ids, came from this (section 4). Seven were patched where they showed. The arrangement itself is unchanged, and three faults are still open (section 5). This document writes the arrangement down in one place and proposes one change that ends the guessing (section 6).

## 2. Where a correction lives

"Latest view" means the place is overwritten and shows only how things stand now. "Running list" means entries are added and never say which command added them. "One change" means the place describes a single command.

| Place | What it holds | Kind | Written by | Read by |
|---|---|---|---|---|
| Quiz record, `results` | For each question: verdict, score, pattern, note, feedback, `overridden`, and the marks `set_aside` and `not_transfer` | Latest view | `quizflow._results` at `record`; overwritten in place by `_amend_results`, `_lower_result` and `_relabel` | All of quizflow through `_pairs`; `brief`; `replay._rebuilt_judgments`, `replay._amend_changes`, `replay._outcome_of` |
| Quiz record, `score`, `passed`, `review` | The count, the pass, the learner's review | Latest view | `_set_score` and `_review`, at every grading | `quizflow.review`, `brief`, `status.done_today`, `amend` (was it a pass before this change) |
| Quiz record, `amended` | Per corrected question: `basis`, `at`, and `was` with the earlier verdict and score only | Running list | `_amend_results` | `_amend_results` (a question is corrected once), `_report`, `_owed_among`, `_catch_up_relabels`, `_grade_and_save` (copies it into the event); `replay._rebuilt_judgments`, `_first_marks`, `_amend_changes`, `_Replay._amend_left` |
| Quiz record, `relabeled` | Per relabeled question: `at`, `reason`, `was` with the earlier pattern and note, and the mark `in_record` | Running list | `_relabel`; `_catch_up_relabels` adds the mark | `_relabel` (a mistake is relabeled once), `_report`, `_owed_among`, `_catch_up_relabels`. Replay does not read it |
| Quiz record, `before`, `after`, `quality` (on a mixed or milestone sheet, one set per concept under `per_concept`; `quizflow._part`) | Whole copies of the concept's row as it stood before the quiz and as the latest grading left it | `before` is fixed; `after` is a latest view | `record` writes `before`; `_grade_and_save` writes `after`; `_move_in_record` edits `after.mistakes` at a relabel | `_restore`, `_restore_mistakes`, `_take_back_placements`; `status.done_today` |
| Quiz record, `tagged` | On a capstone's test-out: the kept mistakes, before and after, of each other concept a question names | Latest view | `_keep_tagged_mistakes`, `_move_in_record` | `_take_back_tagged_mistakes` |
| Quiz record, `seeded`, `credited`, `subject_credit`, `left_for_later` | What a passed test-out placed | Running totals, removed whole when the pass is taken back | `_grade_and_save`, `_credit`; removed by `_take_back_placements` | `amend` and the reply text. The taking back itself reads each row's `seeded_by`, not these fields |
| History event `quiz_record` or `testout_failed` | `payload`: the score and each question's verdict, pattern and marks. `patch`: what changed in `state.json` | One change | `_grade_and_save` through `store.commit` | `patch`: `store.rebuild`, `store.state_before`, `dashboard.progress_series`. `payload`: `_Replay._step_for`, `_Known.match`, `_Replay._recorded_patterns` |
| History event `quiz_amend` | `payload`: the score and every question as they now stand, plus `amended`, which names every question corrected so far on this quiz. `patch` as above | One change by type; its payload is a latest view and a running list | `_grade_and_save` | `_Replay._quiz_step` and `_Replay._amend_left`; `quizflow._owed_among`, `_same_amendment`, `_owed_first` |
| History event `quiz_relabel` | `payload.relabeled`: for this command only, each question's old label, new label and reason (not the note) | One change | `_relabel` | `quizflow._owed_among`; `_Replay._step_for`, only to skip it or name it |
| Concept row in `state.json` | Mastery, window, schedule, `mistakes`, `recent`, `last_quiz`, `last_testout`, `short_testouts`, `quiz_ids`, `seeded`, `seeded_by` | Latest view. A kept mistake does not say which quiz it came from | `_update_concept`, `_restore`, `_relabel` (through `_move_mistake`), `_note_failed_testout`, `_keep_tagged_mistakes`, `_seed`, `_take_back_placements` | The plan, the brief, the dashboard; `amend` (may this quiz still be corrected) and `record` (was it recorded already) |
| Report, `<quiz id>.md` beside the record | The learner's readable copy, with an "Amended" or "Relabeled" line under a changed question | Latest view, rewritten whole | `_save_files` through `_report` | The learner. No code reads it |
| `replay.json` in the set-aside folder | One step per set-aside event; a `quiz_amend` step copies the event's list of question names | A plan | `_Replay.plan` | `_Replay._do_quiz_amend` |

The order of writing also differs. At `quiz record` the files are written first and the history after. At an amendment or a relabel the history is committed first and the record file is written last (`_grade_and_save`, `_save_files`), so the file can fall behind the history when a write fails.

## 3. One worked example

Made by running the engine at 93e6966 in a scratch folder: a ten-question standard quiz on `alg_001`, recorded at 15:45 with q3, q7 and q10 wrong (7 of 10, not a pass); q10 corrected at 15:50 (the key was wrong: 8 of 10, a pass); q7 relabeled at 15:55. The second device had done nothing since the two parted, so the replay should reproduce the first device exactly.

**Recorded.** The tutor sent `{"q7": {"error_pattern": "sign_slip", "note": "dropped the minus sign"}, "q10": {"error_pattern": "misapplies_in_context", "note": "used the wrong unit"}, "q8": {"score": 0.9, "feedback": "Clear reasoning."}}`. That file is stored nowhere. What is stored is its outcome, in the record and in event 6:

```
record  results: {"id": "q7",  "verdict": "incorrect", "score": 0.0, "pattern": "sign_slip", "note": "dropped the minus sign", "overridden": false, ...}
                 {"id": "q10", "verdict": "incorrect", "score": 0.0, "pattern": "misapplies_in_context", "note": "used the wrong unit", ...}
event 6 quiz_record payload: "n_correct": 7, "total": 10, "questions": [..., {"id": "q7", "verdict": "incorrect", "pattern": "sign_slip"},
                 ..., {"id": "q10", "verdict": "incorrect", "pattern": "misapplies_in_context"}]
```

**Corrected.** The tutor sent `{"q10": {"verdict": "correct", "basis": "key_error", "feedback": "The key was wrong."}}`. The result is overwritten and a log entry keeps part of what it was:

```
record  results: {"id": "q10", "verdict": "correct", "score": 1.0, "pattern": null, "note": null, "feedback": "The key was wrong.", "overridden": true, ...}
record  amended: {"q10": {"at": "2026-12-21T15:50:00Z", "basis": "key_error", "was": {"score": 0.0, "verdict": "incorrect"}}}
event 7 quiz_amend payload: "n_correct": 8, "questions": [all ten as they now stand], "amended": {"q10": {"basis": "key_error", "was": {...}}}
```

**Relabeled.** The tutor sent `{"q7": {"basis": "relabel", "error_pattern": "order_of_operations", "note": "subtracted before multiplying", "reason": "the work shows the order, not the sign"}}`:

```
record  results: {"id": "q7", "verdict": "incorrect", "pattern": "order_of_operations", "note": "subtracted before multiplying", ...}
record  relabeled: {"q7": {"at": "2026-12-21T15:55:00Z", "in_record": true, "reason": "the work shows the order, not the sign",
                           "was": {"note": "dropped the minus sign", "pattern": "sign_slip"}}}
record  after.mistakes: the sign_slip entry is replaced by an order_of_operations entry (as on the concept's row)
event 8 quiz_relabel payload: "relabeled": [{"id": "q7", "was": "sign_slip", "now": "order_of_operations", "reason": "..."}]
```

**Replayed on the second device.** `replay.py` goes through events 4 to 8 of the set-aside history and plays the quiz again through `quizflow.new`, `submit`, `record` and `amend`. Each numbered point is something it needs that was not stored, or was stored where it does not look, so it is inferred:

1. *The judgments of the first grading.* `replay._rebuilt_judgments` works them backward from `results`, and checks that they give the stored result again.
2. *What q10 looked like before it was corrected.* `amended.q10.was` holds the verdict and the score only. The first pattern is taken from event 6 of the set-aside history (`_Replay._recorded_patterns`), the first note is taken to be none, and the feedback sent is the amendment's. On the second device the first grading therefore kept q10's mistake without its note.
3. *Whether a `set_aside` or `not_transfer` mark was given at first grading or added by a correction.* Not stored; `replay._first_marks` decides from the correction's basis.
4. *The basis of an override made at first grading.* The result keeps only `overridden: true`; `_rebuilt_judgments` always sends `key_error`.
5. *Which questions this correction changed.* Event 7 names every question corrected so far. `_Replay._quiz_step` copies the whole list into the plan and `_Replay._amend_left` takes away the ones the target record already holds as amended. `quizflow._owed_among` makes the same subtraction for its own purpose.
6. *The correction as sent.* `replay._amend_changes` builds it again from the basis and from the result's present score and feedback.
7. *The relabel.* Replay does not read `relabeled`. Point 1 has already used q7's present label, so `_Replay._step_for` settles event 8 as "nothing to carry".
8. *Which kept mistakes are this quiz's.* Not stored. The replayed amendment, like any amendment, takes them to be the difference between `after.mistakes` and `before.mistakes` (`quizflow._without_the_quiz`). This is why a relabel must also edit `after.mistakes` and set `in_record`.

What the second device ends with, compared with the first: the same score, pass, mastery, schedule and XP, and the same two kept mistakes (in the other order; five fewer minutes of study time are counted, since one event is missing). But its history says q7 was `order_of_operations` from the first grading (`sign_slip` appears nowhere in its history or its quiz record); there is no `quiz_relabel` event; the record has no `relabeled` entry and the report has no "Relabeled" line; and a second relabel of q7, sent as a test, was accepted there, where the first device refuses it.

## 4. Faults this has caused

Q, S and R are the audit's findings; RP1 is the same pair R1 and R3 as confirmed before the fix round; GQ, UT and SR are from the review of the fixes.

| Id | What was seen | How it was patched |
|---|---|---|
| Q1 | A passed test-out on a capstone was corrected to a fail (7 of 9); all 60 placements and the onboarding count stayed | `quizflow._take_back_placements`: rows placed by this quiz and not quizzed since go back to unplaced, and the record drops what the pass credited |
| Q6 | Relabel one mistake, then correct another question: the relabeled mistake was counted twice. The relabel had changed the row but not the record's `after` copy | `_move_in_record` makes a relabel edit the copy too; `_without_the_quiz` counts by pattern |
| S8 | An amendment was committed but its record file could not be written: history at 7 of 8, file at 6 of 8, `doctor` healthy, and the retry logged a second amendment | `_owed_files` and `_owed_among` find a committed change the file does not show; the same command sent again only writes the files (`store.state_before`); `doctor` reports it as `quiz_files_behind` (`quizflow.records_behind`) |
| R1, RP1 | A test-out failed at 7 of 9, with one right answer set aside as a repeat, replayed as 8 of 10, a pass, with 60 placements. A `not_transfer` mark was lost the same way | `replay._first_marks`; the self-check in `_rebuilt_judgments` now compares both marks |
| R3, RP1 | A second correction to a quiz was not replayed: the event lists all corrected questions, replay sent the first again, and the engine refused the whole batch | `_Replay._amend_left` leaves out what the target record already holds as amended |
| SR1 | Caused by the R3 patch: both devices regraded one answer on the same basis to different scores, and this device's regrade was dropped without a word | `_amend_left` also compares the outcome (`replay._outcome_of`) and names the correction as not carried |
| UT1, GQ3 | The Q6 patch held only for relabels made by the new engine; a relabel from the earlier engine, then a correction, still counted twice | The `in_record` mark, and `_catch_up_relabels` before a correction |
| SR3 | A relabel in a replayed sitting keeps the new label and loses the old label, the reason, the event and the once-only guard | Not patched. Documented in `references/sync.md` and `docs/design/SYNC.md` |
| SR4 | A sitting recorded by the earlier engine (pass, then corrected to a fail, placements kept) loses the placements when replayed, and the replay's account does not say so | Not patched |
| GQ4 | Taking back an older test-out pass removes placements that a later pass still on the record would also give | Not patched |

## 5. What is still open

- **A replayed relabel is half carried (SR3).** Shown in section 3.
- **A replay rewrites the first grading.** The replayed `quiz_record` event carries the corrected label, and a corrected question's first note and first feedback are replaced (section 3, points 2 and 7). Scores are not affected; the history on the second device is not what happened.
- **An earlier-engine pass corrected to a fail (SR4).** The replay runs the correction through today's `quizflow.amend`, which takes the placements back. The result is right under today's rule, but it differs from what the device showed, and the text built in `_Replay._do_quiz_amend` does not mention it.
- **Two test-out passes (GQ4).** A row holds one `seeded_by`. `_take_back_placements` clears every row that names the corrected quiz, although a later pass would have placed the same rows had it come first. Reproduced: five placements removed while the later pass still stands.
- **A record relabeled by the earlier engine and never corrected since** keeps its `after` copy under the old label until `_catch_up_relabels` runs at the next correction. This does no harm by itself, since only a correction reads that copy, but it is one more state a reader has to know about.

Rules that are written twice, so a change to one must be mirrored by hand:

1. How a judgment becomes a result: `grading.apply_judgment`, and backward in `replay._rebuilt_judgments` (which already needed a special case for a checker that changed between engines).
2. Which basis adds which mark: `quizflow._lower_result` with `LOWERING_BASES`, and `replay._first_marks`.
3. The shape of a correction: checked in `quizflow._amend_results`, composed in `replay._amend_changes`.
4. "The event names every question corrected so far": undone in `_Replay._amend_left` and again in `quizflow._owed_among`.
5. When two kept mistakes are one entry and how sightings are counted: `store._mistake_key` and `store._seen`, copied as `quizflow._mistake_key` and `quizflow._times_seen`. (Since the audit of 1.15 each is written once, as `store.mistake_key` and `store.mistake_count`, and the quiz flow calls them. A test reads the source and fails when another function of the engine has the body of either: `tests/test_hardening.py`, `test_a_rule_that_two_modules_need_is_written_in_one_of_them`.)
6. The four row fields a placement sets: written by `quizflow._seed` and `placement._mark`, listed again by hand in `quizflow._take_back_placements`. (Since the 1.14 audit there is one writer, `placement.mark`, which the quiz flow calls, and its undo, `placement.unplace`, sits beside it.)
7. What a quiz changes on a row: `quizflow._update_concept` writes it, and `SCHEDULE_FIELDS` and `TRACKING_FIELDS` list what `_restore` puts back. A new row field must be added to both (`checked_on` was, in the fix round). (Since the 1.14 audit a test reads the source and fails for a field that is written and is on neither list: `tests/test_hardening.py`, class `ACorrectionAccountsForWhatAQuizWrites`. The fields a correction handles by a rule of their own, `mistakes` and `last_quiz`, are listed in that file with the rule. The lists themselves were still kept by hand then; they are now read from the one table of a row's fields, `shape.ROW`, by the mark each field carries (`shape.SCHEDULE`, `shape.TRACKING`). The test reads only `_update_concept`, the two functions that note a test-out that was only sat, and what they hand the row to: a row field written elsewhere during a grading needs its own care.)
8. Where a sheet keeps one concept's part of the record: `quizflow._part`, and by hand in `status.done_today`.

## 6. The proposed fix

**Store what the tutor sent, in order, inside the quiz record, and have one module write it and read it.** Replay then sends the same commands again and infers nothing. Everything stored today stays as it is, so earlier engines and every other reader keep working.

**What is stored.** One new key in the quiz record, `log`: a list, oldest first, never edited, only added to. Each entry has:

- `n`: its number, from 1. Entry 1 is always the recording.
- `command`: `"record"`, `"amend"` or `"relabel"`.
- `at`: when the command was saved (the value `recorded_at`, `amended[q].at` or `relabeled[q].at` already holds).
- For `record`: `judgments` (each judgment as sent, keyed by question id), `felt`, and `results` (each question's first result: verdict, score, pattern, note, feedback, `overridden`, `set_aside`, `not_transfer`).
- For `amend` and `relabel`: `changes` (each change as sent, keyed by question id, with its basis, its verdict or score, feedback, or the new pattern, note and reason).

The `quiz_amend` and `quiz_relabel` events gain one payload field, `log_n`: the number of the entry that event committed. Nothing else in any payload changes, and nothing changes in `state.json`, so the schema number stays.

**One owner.** A new module, `ettalib/quizlog.py`, is the only code that writes `log` and `log_n`, and the only code that reads them or works a sequence out from the earlier format. It offers: begin a log at `record`; append an entry at `amend` or `_relabel` and return its number; give the ordered entries of any record; and say whether a record file is behind its history. `quizflow` keeps writing `results`, `amended`, `relabeled` and the copies exactly as now, as views for the report, the once-only rules and earlier engines.

**Records and events from earlier engines.** A record without `log` stays that way for life; it is never rewritten to add one. For it, `quizlog` gives the entries by today's rules, moved there unchanged from `replay.py` (`_rebuilt_judgments`, `_first_marks`, `_amend_changes`, the reading of the event's patterns), with one addition: a relabeled question's first label and note come from `relabeled[q].was`, and its relabel becomes an entry of its own. One correction entry is made for each distinct `at` in `amended`, since one command stamps all its questions with one time. An event without `log_n` is matched to its entry by that time, which the event and the record both carry (in section 3, both say 15:50:00Z). What an earlier engine never stored (an override's basis, a corrected question's first note) stays unknown and is not made up.

**An older engine meeting the new format.** It ignores `log` and `log_n`. Its `quiz amend` loads the record, changes it and saves the whole of it (`store.load_quiz_record`, `store.save_quiz_record`), so `log` survives but misses that change. `quizlog` sees a question in `amended` or `relabeled` that no entry covers and fills that one entry by the earlier-format rules. Its replay rebuilds judgments as it does today, with today's gaps and no new ones.

**How replay changes.** The record step sends entry 1's `judgments` and `felt`, after checking that today's checker gives entry 1's `results`; when it does not, the quiz is named as not carried, as now. A correction step sends its entry's `changes`. It is "already there" when the target record's log holds the same change for the same question, and named when it holds a different one. A relabel becomes a step of its own that calls `quizflow.amend` with the stored change, so the second device gets the first label, then the `quiz_relabel` event, the `relabeled` entry, the report line and the once-only guard. `replay.py` no longer names any field of `results`, `amended` or `relabeled`.

**Steps, with the whole suite passing after each.**

1. Move without changing: create `quizlog.py`; move the reading rules above from `replay.py`, and `_logged_changes`, `_owed_among` and `_same_amendment` from `quizflow.py`; both modules call them there. `tests/test_audit_grading.py` calls `replay._rebuilt_judgments` by name and is pointed at the new home.
2. Write: `record` stores entry 1; `amend` and `_relabel` append an entry and put `log_n` in the event. Nothing reads them yet. Add tests for the stored shape.
3. Read: the entries come from `log` when it is there; "is the file behind" compares `log_n` with the length of `log`; the replay's record and correction steps send the stored inputs. The existing replay tests must give the same outcomes. Add cases for an `equivalent_answer` override, for a corrected question that had a note, and for the mixed cases (delete `log`; delete its last entry and the event's `log_n`).
4. Replay a relabel as its own step. Update the `quiz_relabel` row of `docs/design/SYNC.md`, the sentence in `references/sync.md`, and the test that asserts that sentence (`test_audit_review.WhatAReplayCarriesOfARelabel`). SR3 and the second item of section 5 are then closed.

**The main alternative, not chosen.** The audit's fuller design makes the stored evidence the only truth: `results`, `score`, the report and the row's changes would all be derived from it by one shared calculation, and the `before` and `after` copies would give way to tracking each mistake and each placement by quiz and question. That rewrites `record`, `amend` and the undoing at once, and needs a record version that earlier engines must refuse, because the fields they read would be gone. The log is the first stage of that design, ends the guessing between writer and reader by itself, and leaves the rest possible later.

## 7. What the fix will not do

- It changes no score, mastery, schedule or XP, on any record old or new.
- It does not change how an amendment undoes a quiz on the concept's row. The `before` and `after` copies, `_without_the_quiz`, `_move_in_record`, `tagged`, the `in_record` mark and `_catch_up_relabels` stay, so a relabel must still keep the record's copy in step with the row.
- It does not fix GQ4 or SR4. GQ4 needs a rule for which pass a placement belongs to; SR4 needs one clause in the replay's account. Each is a separate small change.
- It removes duplicated rules 1 to 4 of section 5 for records that have a log, and gathers them in one module for records that do not. Rules 5 to 8 stay as they are.
- It does not bring back what an earlier engine never stored, or a relabel's log already lost in an earlier replay.
- It does not make `rebuild` or `doctor` check a quiz record against the history beyond what `quizflow.records_behind` checks today.
- It adds no command and changes no reply.

## 8. What was built

Added when the fix of section 6 was built. Sections 1 to 7 are left as they were written, so where they describe the code "today" they describe it before this change. Section 11 says what version 1.15 removed of what is described here.

**Built as planned.** `ettalib/quizlog.py` exists and is the only code that writes or reads `log` and the events' new fields. `quizflow.record` stores entry 1; a correction and a relabel each add an entry. `replay.py` sends entry 1's judgments, then each entry's changes, and replays a relabel as a step of its own. The reading rules for a record without a log moved to `quizlog` (`first_judgments`, `entries`, `changes_of`, `owed_among`, `same_amendment`). A record without a log is never given one, and its change events carry no new field. `tests/test_review_corrections.py` holds the checks, among them a folder stored by the engine as it stood before the log (`tests/fixtures/quiz_before_log.json`): a correction, a relabel and a replay of it leave every file as that engine left them, and a record written now is that engine's record with `log` added. (One paragraph of the report has changed since: for a question credited because its key was wrong, the report no longer prints the explanation written with that key. The test exchanges that paragraph and compares everything else.)

**What differs from section 6.**

1. *The two change events carry `changes` as well as `log_n`.* At a correction the history is saved before the record file. When the file write fails, the new log entry is in the file that was not written, so the event is the only place that still holds what the tutor sent. The command sent again needs it to tell the same correction from another one, and a replay needs it to send the change again.
2. *A correction "already there" is decided against the target record's entries, not against its `log` alone.* `quizlog.held_changes` reads `entries`, which also covers a record without a log and a change that an earlier engine made to a record with one. A mistake that already carries the label a relabel would give it counts as already there.
3. *An event without `log_n` is matched to its entry by time only in a replay.* For the question whether a record file is behind its history, such an event is compared as before the log existed, by the questions it names, so that a record without a log behaves exactly as it did.

**Four faults fixed with the same change.** Section 7 said the log would not fix the two test-out passes; the rule for it was built here because the same files were open.

- *A placement stands while at least one passed test-out that granted it still stands.* A row keeps `seeded_by` as before and gains an optional list, `seeded_also`, of further passed test-outs that would have placed it (`quizflow._stand_behind`). When a pass is corrected to a fail, `_take_back_placements` strikes that quiz from both; a row with another test-out left stays placed under it, and a row with none is taken back as before. A placed concept that was quizzed in between keeps its own result and no longer names the failed test-out, so if that quiz is later taken off the row as well, the concept is not left placed on the strength of a pass that no longer stands (`_restore`). Both orders of correcting two overlapping passes now end in the same state. This closes the fourth item of section 5. The fields a placement sets are still listed by hand, now once, in `_unplace`.
- *Two changes in one second.* A correction or a relabel made on two devices in the same second, and two reviews of one project, are two actions: each event has its own origin (`docs/design/SYNC.md`, section 7.1), and the replay takes an event of the record for a set-aside event only when their origins agree. Both are kept. A question both devices changed the same way is found changed when the second change is sent, and is not sent again; one they changed in two ways keeps the first and is named. (Before events had an origin, two changes of one second were told apart by what they changed, `quizlog.same_as_event`, which is gone.)
- *A correction carried in part.* When the other device had already corrected one of its questions in another way, the words for the learner say so and name the question, in `say` as well as in the item's text.
- *An interrupted correction is found by its quiz and its place in the log.* The whole history is read for the quiz, whatever the dates, so a change of time zone cannot hide the saved event. For a record with a log the file is behind when the event's `log_n` is past the end of `log` and the record's own view (`amended` or `relabeled`) does not hold the event's questions either (the second half was added after the review below). The command sent again must decide what the saved one decided: another score, verdict, basis or label is refused with the standing message to send the saved correction first, and is never taken for it. When they match, the files get the saved wording. In a folder whose history does not reach back to the correction, the files are written from the state as it stands and nothing is saved a second time.

**Three defects an independent review found, fixed after it.** Each was made to happen first and is now a test in `tests/test_review_corrections.py`.

- *An interrupted change that an engine without the log finished locked the quiz.* This engine saved a correction (its event names log entry 2) and could not write the record file; the earlier engine, sent the same command, finished it, so the views held the change while the log, saved whole as it was loaded, still had one entry. This engine then counted the file as behind for good: any other change was refused until "the same correction" was sent, and that was refused because the question was already corrected. Now such an event is shown by the file when the log reaches its number, or when the record's view holds every question it changed (`quizlog._owed_by_entry`). A question is corrected once and relabeled once, so a view that holds the question holds that change. `quizlog.owed_among` was split into its two rules to make this readable (`_owed_by_entry`, `_owed_by_questions`).
- *A correction carried in part was said to be "not added" when its sitting was replayed again.* The replayed event holds only the questions that were sent, so planning does not take it for the set-aside event, and the step found every question held and one of them held another way. The replayed event now has the set-aside event's origin, so planning finds it in the record and the step is settled as already there. (Before events had an origin, the step looked for an event of its type and original time on that quiz that committed at least one of its changes the same way: `_Replay._carried_before` and `quizlog.event_holds`, which are gone.) A correction of which nothing was carried is still named each time, and so is a question the other device itself corrected another way beside one it corrected the same way.
- *A replayed correction or relabel whose record file could not be written was counted as done.* `quiz amend` saves the event and then writes the file; the replay took the event in the history for the whole step. The file stayed behind, the learner was told nothing, and the sitting's next change to the same quiz was refused and read to the learner in the engine's words, with a quiz id and a time. Now a change step has landed only when the file shows it (`_Replay._change_landed`): otherwise it is run again, and `quiz amend`, finding its own change waiting, writes the file and saves nothing twice. The same holds when the replay is planned afresh (`_Replay._step_for`). A step that landed whole in an interrupted call is given its item, so the learner hears of it. A change that has to wait for another change's file, one the replay did not make, is named in words for the learner (`replay.CHANGE_WAITS`); the engine's message stays in the item's `detail`.

**What changed for the tutor.** No command was added and nothing the tutor sends changed. Three replies can differ from before, each only in the cases above: `taken_back` gains `backed` (and `say` a sentence) when another passed test-out keeps concepts placed; the refusal of a different command while a correction waits for its files names the saved score; and a replay's `carried`, `not_carried` and `say` speak of a relabel ("the new label for a mistake on ...") and of a correction carried in part. `replay.json` has format 2, so a replay begun by the earlier engine is planned afresh. Since the review, a replay's `say` can also name a change as not added because "an earlier change to that quiz was not fully saved on this record, and has to be finished first" (`references/sync.md` says what to do).

**What is still open.**

- An earlier-engine pass corrected to a fail (the third item of section 5) is unchanged.
- In a folder with part of the history, the record of an interrupted correction that turned a fail into a pass is written without what that correction earned and placed (`xp`, `badges`, `credited`, `seeded`), because only the missing history could say. The state and the history are right; the reply of that one command shows no XP.
- A later pass is noted in `seeded_also` only on a row that still names the test-out that placed it. A placed concept that kept its own result when that test-out was corrected to a fail names none, so a test-out passed after that is not noted on it. If the concept's own quiz was a test-out and is corrected to a fail as well, the concept ends not placed, although the later pass covers it. That errs on the side of teaching the concept; it needs five steps in that order.
- Rules 5 to 8 of section 5, the `before` and `after` copies and `_catch_up_relabels` are as they were. (Version 1.15 changed this: section 9.)
- A replayed change that has to wait for another change's file is named, not retried: once the earlier change is finished, the tutor sends the one that was not added by hand.
- When a replayed change is finished by a second call on a later day, and its sitting was from an earlier day, the sentence about the date the work is recorded under can name the day of the second call, while the event is filed under the day of the first.

## 9. Since version 1.15: every kept mistake names its quiz

Added with version 1.15. That version starts clean: it reads no record an earlier version wrote, so every kept mistake on file was written by the rule below. Sections 1 to 8 are left as they were written.

**What is stored.** A mistake that a quiz puts on a concept's row says where it comes from. `source`, `{"quiz": quiz id, "q": question id}`, is the answer the entry shows as its example. `also` lists the other quiz answers counted in the entry's `count`, newest first. `quizflow._mistakes` writes the name, `store.merge_mistakes` keeps every name when two entries of one pattern become one, and `store.mistake_sources` reads them. A mistake that a project review noted names no quiz, so an entry can count more sightings than it names. A placement already named its quiz (`seeded_by` and `seeded_also`, section 8). The `relabeled` entry of a quiz record no longer has `in_record`.

**How a correction undoes a quiz now.** `quizflow._without_the_quiz` takes off the row every answer that names the quiz being corrected, under whatever label it stands now, and the grading that follows puts back what the corrected quiz gives. Which mistakes are the quiz's is no longer worked out as the difference between the `after` and `before` copies. So the copies no longer have to follow the row: a relabel moves the one answer on the row, found by its name (`_move_mistake`), and writes neither copy. `_move_in_record`, the `in_record` mark and `_catch_up_relabels` are gone, and with them faults Q6 and UT1, GQ3 of section 4 and the fifth item of section 5 as kinds of fault.

**What the two copies are still for.** `before` holds what the quiz's mistakes displaced: the example of an earlier answer under the same label, which the newer answer replaced on the row, and the entries that the quiz's mistakes pushed off the full list. `after` says which entries of `before` were still on the list after the grading. That tells a mistake the quiz pushed off (it comes back) from one that has gone since (it does not), and it tells what was noted since. A sighting that names no quiz answer can only be counted, so for those the same is still done by number. An entry that is put back takes its example and date from `before`, unless the answer shown there has been credited or relabeled since and the row shows another answer that the entry still counts: then it keeps the row's (`_shows`), so that the correction of one quiz does not take away an example that another quiz's correction or relabel gave the row. `tests/test_audit_quiz_b.py`, `ACorrectionOfATestOutThatPutNoMistakeOnTheConcept`.

**Two faults fixed with it.** Each was made to happen first and is now a test.

- *A withdrawn diagnosis came back after two separate corrections* (an eleventh fault of the family in section 4). `before` was written once, at `quiz record`, while every grading wrote `after` again. After a first correction the two no longer matched. A mistake that had been relabeled or taken off since the quiz was recorded stood in the old `before`, and in neither the row nor the new `after`; the second correction took it for a mistake the quiz had pushed off the list and put it back. Now a correction writes the row's mistakes without the quiz, as they then stand, to `before` (`_restore`), so the two copies are always a pair. Naming the answers does not cure this by itself: the tests fail without that line. `tests/test_audit_quiz_b.py`, `MistakesFromBeforeTheQuiz` and `AMistakeThatACorrectionOfAnotherQuizTookOff`.
- *A test-out corrected twice left old numbers on its concept.* A failed test-out leaves nothing on its concept's row but its mistakes, so its first correction takes back only those. By then its `before` copy could be out of date: another test-out had placed the concept since, or a placement had been taken back. A second correction that turned the pass into a fail again put the old numbers back, which gave a concept that was not placed the mastery and review date of a placement, or a placed concept none. Now the correction of a test-out that left the row untouched takes the row as it stands for the record's `before` (`_restore_mistakes`). The fault had a second form, for a quiz that did go onto the row of a placed concept: when the test-out that had placed the concept failed afterward, a correction of the quiz took the placement off the row (`_placement_is_gone`) and left it in `before`, and a second correction that turned a passed test-out into a fail put the placement's numbers back. Now the placement is taken off `before` as well (`_restore`). `tests/test_review_corrections.py`, `PlacementsOfOverlappingTestOuts`. One effect outside the correction: the day's summary (`status.done_today`) reads the mastery at the start of the day from `before`, so for such a test-out it shows the mastery just before its latest correction.

**What is still open.**

- The `before`, `after` and `tagged` copies are still stored, and the results, the score and the row are still not computed from the log (the alternative of section 6).
- Rules 7 and 8 of section 5 are as they were. (Rule 5 was still written twice when this was written; since the audit of 1.15 it is written once, in `store.py`.)
- An entry keeps the text of one answer, its example. When that answer leaves the entry (its quiz is corrected, or it is relabeled) and the entry still counts an answer of another quiz, the earlier answer is shown again only where the row or the correcting quiz's `before` still holds its text; otherwise the entry keeps its pattern, date and count and shows no example.
- A mistake of an earlier quiz that is relabeled while newer mistakes have it pushed off the list moves nothing on the row. If the quiz that pushed it off is corrected afterward, it comes back from that quiz's `before` under its old label.

## 10. Since version 1.15: a question whose answer key was wrong is left out

Added with version 1.15. Sections 1 to 9 are left as they were written, apart from the sentence in section 1 that lists the bases.

**The decision (the owner's).** Credit that a wrong answer key gave can be taken out of the count, and only in a neutral way. The tutor marks the question as one whose answer key (or the question itself) was wrong, and it then counts neither for nor against the learner. There is still no downgrade: a correction never turns an answer the key credited into a wrong one, and the score of a written answer is never lowered.

**Why it was needed.** A learner's wrong answer that matched a wrong key was credited, and no command could take the credit back: every lowering route was refused by rule ("a wrong key can never cost the learner a mark"). The one tool that worked was basis `repeat`, which wrote an untrue reason into the report. On a borderline test-out one such answer decided a pass that placed many concepts.

**What was built.** The mechanism was there: a right answer set aside is left out of the score, the pass, the window, the schedule and the mistakes (`quizflow._pairs`), and a passed test-out that a correction turns into a fail gives back what it placed (`_take_back_placements`). It gained a second reason.

- `grading.SET_ASIDE` holds two reasons: `repeat` and `invalid`. A judgment gives one as `"set_aside": "invalid"`; `quiz amend` takes it as basis `invalid`. A basis that sets a question aside carries the name of its reason, so `quizflow.LOWERING_BASES` is built from `SET_ASIDE`, `_lower_result` stores the basis as the reason, and `quizlog._decides` reads `SET_ASIDE` and name no reason themselves (rule 2 of section 5 is now written once).
- The name is `invalid`, not `key_error`, because basis `key_error` already means the opposite case: the key was wrong and the learner was right, so the answer is raised to correct. One word does not get two meanings. The engine's refusals point from each to the other.
- (Changed in 1.20: it is taken on any answer, a blank included. A learner who missed a question that nobody could answer was marked down for the tutor's fault, and the only way out was to credit a wrong answer.) Like `repeat`, it was taken on a right answer only. A wrong answer under a wrong key is either right in truth (basis `key_error` credits it) or wrong in truth (it stays wrong), and a question with no right answer that the learner answered reasonably is credited with `key_error`, as before. A placement check takes neither reason, at grading or later: its credit is provisional, and teaching and quizzing the concept puts it right.
- The stored result keeps the key's verdict and score (`"correct"`, 1.0) with `"set_aside": "invalid"`. The review says `left out: the answer key was wrong` in `counted`. The report gives the question the verdict word "Not counted" with the same words, and puts a line in place of the explanation, which was written with the wrong key (`quizflow.INVALID_LINE`).
- `feedback` sent with a correction of a basis in `LOWERING_BASES` is now stored on the result (it was dropped before), so the report of a question left out can give the right answer.
- The brief's `learner.last_quiz` reads a concept's share of a mixed or milestone sheet from the quiz record (`brief._last_quiz`). It counted every question of the share, so a question set aside, for either reason, still showed as right there. It now leaves such a question out, as the row's `recent` entry always did.
- A test-out that such a removal brings under the passing score, or leaves with fewer than six counted answers, is not a pass, at grading or by a correction, and a pass already given is taken back with its placements. The sentences that name the questions set aside name the true reason (`quizflow._set_aside_said`).

**In the same step: `not_transfer` on any answer.** The mark was refused on a wrong or blank answer, on the ground that such an answer "already counts for nothing". It does count: a miss in a new setting enters the quarter of mastery that is about new settings. A question wrongly flagged as transfer is now corrected whatever its answer was, at `quiz record` and by `quiz amend`, and mastery can move either way.

**What is still open.**

- A blank or a wrong answer to a question that had no right answer cannot be left out; `key_error` is the only remedy, and it is refused on a blank.
- A written answer scored too high by the tutor's own slip can only be left out whole (basis `invalid`), which is honest only when the question was at fault.

## 11. What version 1.15 removed

Version 1.15 starts clean: it writes data format 2 and reads no folder, export or shared record of an earlier format (`docs/ARCHITECTURE.md`, section 7). Every quiz record it can open was written with a log, and every change event with `log_n` and `changes`. So everything that existed for a record or an event without them was removed, with its tests. Where sections 6 and 8 speak of "earlier engines", "the earlier-format rules" or "a record without a log", they describe code that is gone.

**Removed from `quizlog.py`.** The rules that worked the commands out of a record: `_earlier_format_entries`, `_position_in`, `_amend_changes`, `_relabel_changes`, `_first_result`, `_judgment_repeating`, `_judgment_for`, `_first_marks`, `_labels_as_changes`, `patterns_in`, and the branches of `entries`, `first_judgments`, `event_ref`, `changes_of`, `add`, `event_fields` and `same_command` that used them or stood in for a missing log. Of the two rules for "is the record file behind its history", the one that compared the questions an event names (`_owed_by_questions`) is gone, and so is the second half of the other, which took the record's view as the sign that an engine without the log had finished an interrupted change. One rule is left: an event names its log entry, and the file shows the change when its log reaches that number. What a replay keeps of a change (`event_ref`) is now the event's copy of the changes alone; the command and the time the event was saved at, by which an earlier engine's change was found in the record, are no longer kept.

**Removed from `quizflow.py`.** `_catch_up_relabels` and the `in_record` mark that a relabel's entry in `relabeled` carried so that an earlier engine's entry could be told from it. An entry is now `{"at", "was", "reason"}`.

**Removed from `replay.py`.** `_recorded_patterns`, which gave `quizlog` the patterns a `quiz_record` event had logged, for a record without a log.

**What a record without a log meets now.** No command gives it one, as before. The difference is that nothing is worked out for it. `quizlog.has_log` says whether a record holds a log (a list of entries that starts with the recording); a record that does not was changed by hand or damaged.

- `quiz amend` refuses it with `E_AMEND_TOO_LATE` before anything is saved, for a correction and for a relabel, and tells the tutor to explain the correction instead (`quizflow._no_log`).
- A replay names its quiz as not carried ("its grading could not be repeated exactly"); the quiz record and its report are still kept as files. A correction or relabel whose event does not carry its `changes` is named as not carried too. So is a correction or relabel of a quiz whose copy on the newer record has lost its log, in words of its own ("the saved copy of that quiz on this record was changed or damaged, so it can no longer be corrected or relabeled"): `quiz amend` refuses it with the code it gives a quiz that was quizzed again since, and the replay's words for that code would not be true of it.
- It is not counted as behind its history (`quizlog.owed` gives `None`), and `quiz review` reads it as before.

**What this changes in section 8.** Items 2 and 3 of "What differs from section 6" no longer apply: `held_changes` reads the log's entries alone (a mistake that already carries the label a relabel would give it still counts as already there), and an event without `log_n` is not read. The first of the three defects the review found cannot happen in a folder of format 2, since no engine without the log opens one; its tests now show that a change finished by the same command is not waiting and that the quiz takes its next change. Two open items of section 5 can no longer arise, because no sitting or record of an earlier engine is read: an earlier-engine pass corrected to a fail (SR4, repeated under "What is still open" in section 8), and a record relabeled by the earlier engine and never corrected since. Of the open item of section 8 that ends with `_catch_up_relabels`, that function is gone; rules 5 to 8 of section 5 and the `before` and `after` copies are as they were. `tests/fixtures/quiz_before_log.json` and the tests that compared the engine's files with it are gone; `tests/test_review_corrections.py` holds the tests of a record without its log in their place.

## 12. Since version 1.16: an answer the key credited at first grading is repeated as credited

**The rule a replay goes by.** A recorded quiz is replayed by sending entry 1's judgments to `quiz record` again. Before the quiz is started, `quizlog.first_judgments` checks, question by question, that those judgments give entry 1's results under the checker as it is now: the same verdict, score and pattern, an override where one is still needed, and the two marks (`set_aside`, `not_transfer`). When one question does not, the quiz is named as not carried ("its grading could not be repeated exactly. You can take it again."), and its record and report are kept as files. That is what "repeated exactly" means, and it is unchanged but for the one case below.

**What went wrong.** After 1.15.0 the checker was made stricter in two places: an answer that types the question back inside parentheses (`(3*4+2^3)` for "Compute 3*4+2^3"), and a sum that is not 0 where the key is 0 (`1 + 10^(-20) - 1`), are now left to the tutor. Version 1.15.0 credited both by the key, so the tutor was never asked about them and sent nothing. When such a sitting was set aside and replayed by the present engine, the checker no longer credited the answer and there was no verdict to send, so the whole sitting was named as not carried: a quiz the learner sat and passed was dropped, and the learner was told to take it again, because the checker had changed later (C412, C431).

**The rule now.** One result is repeated as it was graded and not worked out again. It is the case where entry 1 of the log shows all of these (`quizlog._key_credited_alone`):

- no judgment was sent for the question;
- the first result is the key's plain credit: `correct`, score 1.0, no pattern or note, not an override, neither mark;
- the answer is one the key checks (multiple choice or fill-in) and was not left blank;
- the checker as it is now does not credit it: it leaves it to the tutor, or marks it wrong.

With nothing sent, only the checker gives that result, so the checker of the day did. `first_judgments` then names the question under `key_credited`, beside `judgments`, and makes up no judgment for it. `quizflow.record` reads that name in a replay alone and credits the answer as the key did then (`_as_first_credited`, `grading.credited`), so the sitting is carried with the score it had. Entry 1 of the replayed record holds what the first one held (no judgment, the plain credit), so the record replays the same way again.

After 1.16.0 the checker was made stricter in the same two places once more: the question typed back with its parentheses anywhere (`3/(8)` for "Write 3/8 as a decimal") is left to the tutor (C446), and a sum whose exact value is not the key's (`(10^16 + 2.5) - 10^16` for 2) is marked wrong (C445). A sitting 1.16.0 graded that holds either answer is carried by this rule.

**What does not qualify.** Everything else must still give its first result again, as before:

- A question a judgment was sent for, whatever the judgment held (a verdict, an override, feedback alone, a mark).
- A first result that is anything but the plain credit.
- An answer the key marked wrong then with nothing sent, which the checker now leaves to the tutor or credits: no verdict was sent, and none is made up; the learner is not given credit the first grading did not give.
- An answer the tutor credited by a verdict then (the checker of the day left it to the tutor) that the checker now marks wrong: a verdict is no override.
- A blank, and a written answer.

**The other direction already carried.** An answer 1.15.0 left to the tutor, which the tutor credited and the checker now credits by the key (`(-3)` for "Compute 5 + (-3) - 5", `3/4` where the key is `(3/4)`), gives its first result again with the verdict as it was sent, and is carried with nothing named as credited then.

**Only a replay grades a recorded quiz again.** `doctor` decides whether a record file is behind its history from the log's length and the events' `log_n` (`quizlog.owed_among`); `quiz amend` works on the stored results; `rebuild` reads the history's events; `quiz review` reads the record. None of them runs the checker on a recorded answer, so a record graded by an earlier checker is not behind, and is corrected and reviewed like any other.

**What the tutor can and cannot do.** Nothing changed for the tutor. `key_credited` in a judgments file the tutor sends is refused like any other key beside `judgments` (`E_BAD_JUDGMENT`), and as a question the quiz does not have in the bare form.

**What is taken on trust, and what is still open.**

- The rule believes the log. A wrong answer that a faulty checker credited stays credited when its sitting is replayed, as it stays credited on the device that graded it; where the question or its key was at fault, basis `invalid` leaves it out on either device. A log changed by hand to show such a credit is believed too, like everything else in a learner's own folder.
- A sitting is still named as not carried when the checker changed in one of the ways listed under "What does not qualify". The one most likely to be met is an answer the key marked wrong then that a better checker now credits.
