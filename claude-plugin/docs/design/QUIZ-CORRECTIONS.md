# Quiz corrections: where they are stored, what went wrong, and the fix

Written December 22, 2026, against commit 93e6966. It describes `ettalib/quizflow.py`, `ettalib/replay.py` and the parts of `ettalib/store.py` they use. Code is named by module and function, never by line; a method of the class `_Replay` in `replay.py` is written `_Replay.name`. Every statement about what is stored or read comes from reading that code or from running it; section 3 shows real stored data.

## 1. The problem

A recorded quiz can be changed later in two ways, both through the command `quiz amend` (`quizflow.amend`). A **correction** changes what an answer counts for: it raises a result that the key or the first judging got wrong (bases `key_error`, `equivalent_answer`, `regrade`), or it lowers what a right answer counts for (`repeat` leaves the question out of the count; `not_transfer` counts it as an ordinary question, not one in a new setting). A **relabel** (basis `relabel`, `quizflow._relabel`) changes only the error pattern noted on a wrong answer.

After such a change, what happened to the quiz is held in several places at once: the quiz record file, the history events, the concept's row in `state.json`, the learner's report, and, for a learner with two devices, the plan that `replay.py` makes to play the quiz and its corrections again on the other device. Each place is written and read by different code.

None of these places stores what the tutor actually sent: not the judgments of the first grading, not the correction, not the relabel. Each stores an outcome, either the latest view or a running list. So every piece of code that needs the sequence of commands has to work it out backward from the outcomes. Replay does this to grade the quiz again on the second device. A repeated `quiz amend` does it to find out whether an earlier one was saved. An amendment does it to find which of the concept's kept mistakes came from this quiz.

An outside audit put it this way: "The code is locally readable at each step. A reader has to infer the shared contract, and the writer and reader infer different things." Ten faults, under twelve finding ids, came from this (section 4). Seven were patched where they showed. The arrangement itself is unchanged, and three faults are still open (section 5). This document writes the arrangement down in one place and proposes one change that ends the guessing (section 6).

## 2. Where a correction lives

"Latest view" means the place is overwritten and shows only how things stand now. "Running list" means entries are added and never say which command added them. "One change" means the place describes a single command.

| Place | What it holds | Kind | Written by | Read by |
|---|---|---|---|---|
| Quiz record, `results` | For each question: verdict, score, pattern, note, feedback, `overridden`, and the marks `set_aside` and `not_transfer` | Latest view | `quizflow._results` at `record`; overwritten in place by `_amend_results`, `_lower_result` and `_relabel` | All of quizflow through `_pairs`; `brief`; `replay._rebuilt_judgments`, `replay._amend_changes`, `replay._outcome_of` |
| Quiz record, `score`, `passed`, `review` | The count, the pass, the learner's review | Latest view | `_set_score` and `_review`, at every grading | `quizflow.review`, `brief`, `etta.done_today`, `amend` (was it a pass before this change) |
| Quiz record, `amended` | Per corrected question: `basis`, `at`, and `was` with the earlier verdict and score only | Running list | `_amend_results` | `_amend_results` (a question is corrected once), `_report`, `_owed_among`, `_catch_up_relabels`, `_grade_and_save` (copies it into the event); `replay._rebuilt_judgments`, `_first_marks`, `_amend_changes`, `_Replay._amend_left` |
| Quiz record, `relabeled` | Per relabeled question: `at`, `reason`, `was` with the earlier pattern and note, and the mark `in_record` | Running list | `_relabel`; `_catch_up_relabels` adds the mark | `_relabel` (a mistake is relabeled once), `_report`, `_owed_among`, `_catch_up_relabels`. Replay does not read it |
| Quiz record, `before`, `after`, `quality` (on a mixed or milestone sheet, one set per concept under `per_concept`; `quizflow._part`) | Whole copies of the concept's row as it stood before the quiz and as the latest grading left it | `before` is fixed; `after` is a latest view | `record` writes `before`; `_grade_and_save` writes `after`; `_move_in_record` edits `after.mistakes` at a relabel | `_restore`, `_restore_mistakes`, `_take_back_placements`; `etta.done_today` |
| Quiz record, `tagged` | On a capstone's test-out: the kept mistakes, before and after, of each other concept a question names | Latest view | `_keep_tagged_mistakes`, `_move_in_record` | `_take_back_tagged_mistakes` |
| Quiz record, `seeded`, `credited`, `subject_credit`, `left_for_later` | What a passed test-out placed | Running totals, removed whole when the pass is taken back | `_grade_and_save`, `_credit`; removed by `_take_back_placements` | `amend` and the reply text. The taking back itself reads each row's `seeded_by`, not these fields |
| History event `quiz_record` or `testout_failed` | `payload`: the score and each question's verdict, pattern and marks. `patch`: what changed in `state.json` | One change | `_grade_and_save` through `store.commit` | `patch`: `store.rebuild`, `store.state_before`, `dashboard.progress_series`. `payload`: `_Replay._step_for`, `_Known.match`, `_Replay._recorded_patterns` |
| History event `quiz_amend` | `payload`: the score and every question as they now stand, plus `amended`, which names every question corrected so far on this quiz. `patch` as above | One change by type; its payload is a latest view and a running list | `_grade_and_save` | `_Replay._quiz_step` and `_Replay._amend_left`; `quizflow._owed_among`, `_same_amendment`, `_owed_first` |
| History event `quiz_relabel` | `payload.relabeled`: for this command only, each question's old label, new label and reason (not the note) | One change | `_relabel` | `quizflow._owed_among`; `_Replay._step_for`, only to skip it or name it |
| Concept row in `state.json` | Mastery, window, schedule, `mistakes`, `recent`, `last_quiz`, `last_testout`, `quiz_ids`, `seeded`, `seeded_by` | Latest view. A kept mistake does not say which quiz it came from | `_update_concept`, `_restore`, `_relabel` (through `_move_mistake`), `_note_failed_testout`, `_keep_tagged_mistakes`, `_seed`, `_take_back_placements` | The plan, the brief, the dashboard; `amend` (may this quiz still be corrected) and `record` (was it recorded already) |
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
5. When two kept mistakes are one entry and how sightings are counted: `store._mistake_key` and `store._seen`, copied as `quizflow._mistake_key` and `quizflow._times_seen`.
6. The four row fields a placement sets: written by `quizflow._seed` and `placement._mark`, listed again by hand in `quizflow._take_back_placements`.
7. What a quiz changes on a row: `quizflow._update_concept` writes it, and `SCHEDULE_FIELDS` and `TRACKING_FIELDS` list what `_restore` puts back. A new row field must be added to both (`checked_on` was, in the fix round).
8. Where a sheet keeps one concept's part of the record: `quizflow._part`, and by hand in `etta.done_today`.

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
