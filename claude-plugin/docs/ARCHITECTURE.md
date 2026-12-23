# The Etta engine: an architecture guide for a first code review

This guide is for a person who is about to review the engine's code for the first time. It says what the engine is, which module owns what, how a command travels from the command line to the files it writes, what is stored where, which rules the code must keep, and in what order to read it. Every module opens with a description of what it owns, what it must never do and the order to read it in; this guide points to those descriptions and does not replace them. The rules as they are now are stated in three kinds of place, each held to the code by tests: the module descriptions; the tutor's reference files in `etta/skills/etta-tutor/references/` (`engine.md` for mastery, the review schedule, unlocking, the daily plan and rewards; `quizzes.md`, `judging.md` and `amending.md` for quizzes; `storage.md` for the folder; `sync.md`, `sync-moves.md` and `sync-problems.md` for the shared record); and three tables in `docs/design/`: `PLAN.md` (the daily plan's rules), `REPLIES.md` (what every command's reply holds) and `NAMES.md` (a glossary of the stored names that mean different things in different files). The other documents in `docs/design/` (`SPEC.md`, `SPEC-2.md`, `SYNC.md`, `QUIZ-CORRECTIONS.md`) give the reasons behind the design, in the order the decisions were made: a rule stated in one of them may have been changed by a later one, and each says so at its top. `docs/design/SYNC-LIVE.md` is the checklist for trying the shared record on a real phone, in Cowork and against the real store; it has not been run. `docs/audit-1.14/LEDGER.md` says what became of each issue the audit of version 1.14 raised.

All paths below are relative to `claude-plugin/`. The engine is `etta/skills/etta-tutor/scripts/etta.py` and the 40 modules in `scripts/ettalib/` beside it.

## 1. What the engine is

Etta is a math and physics tutor that runs inside Claude. The tutor is Claude, following `SKILL.md` and the files in `references/`. The engine is a command-line program that the tutor runs one command at a time: it keeps the learner's record in a folder, plans each day's study, checks quiz answers against the answer key, schedules reviews, awards XP and writes the progress pages. Every command prints exactly one JSON object. The engine does no teaching and writes no lesson or question; it calls no model and uses no network; it is Python 3.8 syntax with the standard library only. The tutor teaches, and the engine holds the facts the tutor must not guess. Three priorities decide every trade-off, in this order (`docs/design/SPEC.md`): first teaching quality, second an honest and durable learner record, third token efficiency (the tutor reads small JSON replies, never the learner's files).

Words the code uses, which a new reader needs:

- **Home**: the learner's Etta folder, known by its marker file `etta.json`.
- **State**: the learner's current record (`state.json`), loaded as one dictionary. A **row** is one concept's entry in `state["concepts"]`.
- **Event** and **seq**: every saved change is one line in the history, numbered by `seq`. A **commit** is one call of `store.commit`.
- **Dirty** and **removed**: each reply lists the files the command wrote and deleted, so a tutor working on a copy of the folder knows what to copy back.
- **Sitting**: one study session on one device. A **linked** folder is one that also keeps the record in a private page in the learner's Claude account (the **shared record**); it is linked when `.etta-sync/link.json` exists.
- **The store**: in the sync modules and in `SYNC.md` this means the database behind that page, not `ettalib/store.py`. "Nothing here calls the store" means the module makes no call outside the machine: it prints a **step**, and the tutor makes the read or the write with a tool.

## 2. A map of the code

Each line says what the module owns, checked against the module itself.

### The command line and shared basics

| Module | What it owns |
|---|---|
| `etta.py` | The command line. It reads the arguments and the files the tutor wrote, loads the state and the curriculum (class `Call`), calls one function in `ettalib` and prints what it returns. It puts together the report of the health checks (`doctor`, `selfcheck`), the `"sync"` field a reply carries on a linked folder, and the replies of a few commands that only read (`concept`, `outline`, `project list`, `badges`, `progress`). It holds no rule about mastery, scheduling, grading or XP, nor about what the record holds, and it saves nothing itself: it never calls `store.commit`. |
| `status.py` | What the record says of the learner, as the tutor reads it: the status reply of `open`, `init` and `status` (`payload`: which parts it holds, under which key and in which order), what was done today (`done_today`), the counts of completed and placed concepts (`standing`), whether a first quiz is still to come (`first_quiz`) and the list of kept mistakes (`mistakes`). It only reads. |
| `settings.py` | The settings and the learner's own fields: what each may hold (`clean`), how one is stored (`apply`, one `setting` event; the `set` command and the replay of another device's sitting both store through it), the two rules that tie the time zone to the fixed offset, the reply of `set` (`change`), and what `init` starts a record with (`for_new_home`). |
| `errors.py` | `EttaError`, the one error type for a failure the tutor can act on: a stable code, a message, a `fix` line and, for the few errors that have them, a `say` with the words for the learner. Every code is listed in `docs/design/REPLIES.md`, section 6. |
| `constants.py` | Every teaching, scheduling and XP number of the engine (the gate, the answer window, intervals, the make-up of each quiz kind, XP amounts, limits), the quiz kinds, the order of the subjects, and the skill, schema and curriculum versions. Display limits and the numbers of a file format stay beside the code that uses them. |
| `clock.py` | Time helpers. `now()` reads the real clock, or `ETTA_NOW` when `--now` set it; `today()` gives the learner's local date from their settings. |
| `american.py` | The one definition of British spelling, British wording and day-first dates. The engine uses it (through `quizschema`) to refuse a quiz written with British wording; the tool and the tests use it to check every file. |

### The record on disk

| Module | What it owns |
|---|---|
| `store.py` | The learner's folder. It finds and creates a home, loads the state and recovers it when a file is damaged (`load`), saves a change as one event (`commit`), holds the lock that allows one command that writes at a time (`writer`), and provides every writer the other modules use: the quiz in progress (`write_pending`, `clear_pending`), quiz records (`save_quiz_record`), learner-facing files (`write_text`, `remove_file`) and whole-file copies (`write_raw`, `remove_raw`). It also owns concept rows (`row`, `set_row`), kept mistakes (`merge_mistakes`, `mistake_sources`), the estimate of study time (`touch_activity`) and the sealing of an answer key (`seal`, `unseal`). |
| `rebuild.py` | The `rebuild` command (`run`): the comparison of the snapshot with the state the history gives (`store.rebuild`), the rule for when the rebuilt state may replace the snapshot, and the mending of a history with a hole in it. |
| `shape.py` | The shape of the record: one table of every section, setting and field the engine stores and what each may hold (`STATE`, `ROW` for a concept's row, `MISTAKE`, `PLACEMENT`, `EVENT` for a history event, and the rest). `problems` gives a sentence for each declared field that holds the wrong kind of value, `undeclared` the fields no table names, and `lacking` the marked fields a value does not have (for the two sync files declared the same way, `syncsave.PLAN` and `sync.JOB`). The row tables of `store`, `session` and `quizflow` are read from `ROW` by its marks (`row_defaults`, `row_fields`). A field the engine starts to store gets one line in the table of the thing it belongs to. |

### The curriculum data

| Module | What it owns |
|---|---|
| `curriculum.py` | Reading the course: `data/curriculum/index.json` (the whole graph of concepts, modules, subjects and prerequisites) and, only when one concept's text is asked for, that subject's file. It answers questions about order, prerequisites, kinds (concept, bridge, capstone), projects and search. `build_index` and `check` are plain functions shared with the build tool. It knows nothing about a learner and writes nothing. |
| data files | `data/curriculum/*.json` are built by `tools/build_curriculum.py` from `tools/curriculum_src/`, and `data/placement.json` from the `PLACEMENT` table inside that tool (`docs/design/SPEC-2.md` puts the table there, beside the checks that hold it to the course). Neither is ever edited by hand. `docs/CURRICULUM-AUTHORING.md` says how a concept is written, changed and reviewed. |

### The session plan and the brief

| Module | What it owns |
|---|---|
| `session.py` | Where each concept stands on a given day (held, due, locked, in progress, completed: class `_View`) and the day's study plan (`build`, `_plan`), which serves reviews before new material inside a time budget. The plan's rules are one table, `PLAN_RULES`, in the order they are applied, each with its function and its time ceiling (`plan_ceilings`); `docs/design/PLAN.md` shows it. Also the pace, the forecast of reviews, the milestone and what to resume. It only reads the state, and the day is always passed in. |
| `requestlist.py` | The short list of what the learner asked to do next (`state["requests"]`): `add` and `clear` for the `next` command, `entries` for the list as the tutor reads it, and what takes a request off it (`drop` when its lesson starts, `drop_met` in the save of the quiz that met it). The plan in `session.py` reads the list and says where each request stands. |
| `brief.py` | The tutoring brief (`build`): one bounded JSON object the tutor reads before teaching or quizzing a concept. It holds the objectives, the mistakes the learner really made, shaky prerequisites, the level to pitch at and a plan for the lesson or quiz. It reads quiz records and changes nothing. |

### Quizzes and answer checking

| Module | What it owns |
|---|---|
| `quizflow.py` | The life of one quiz: `plan`, `new`, `save`, `submit`, `record`, `status`, `discard`, `review` and `amend`. It decides who may sit which quiz, what a result does to a concept's row, what is kept on disk and what the reply says. Its description also documents every field of a quiz record and of the quiz events. |
| `quizlog.py` | The log of a recorded quiz: the commands the tutor sent (the recording, each correction, each relabel), stored in the quiz record under `log`. It is the only code that writes the log (`begin`, `add`), reads it (`entries`, `first_judgments`), and decides whether a record file is behind its history (`owed`). Nothing is worked out for a record without a log (`has_log`): `quiz amend` refuses it and a replay names its quiz as not carried. |
| `quizschema.py` | Checking and repairing a quiz the tutor wrote (`validate`), the canonical form of a question, the only view a learner may see (`redact`), and the fingerprints that refuse a question the learner has already seen answered. |
| `grading.py` | The verdict on one answer. `grade_objective` checks multiple-choice and fill-in answers against the key; `apply_judgment` merges in the tutor's judgment (a score for a free response, a decision on an uncertain answer, an override only in the learner's favor, and two marks that change what an answer counts for: a right answer left out of the count, because the question repeated an earlier one or because its answer key was wrong, and a question counted as an ordinary one, not one in a new setting). A keyed-correct answer is never marked wrong. |
| `mathq.py` | Reading one typed answer as a number or as text and comparing it with the accepted answers (`compare`: correct, incorrect or uncertain). It never raises on any text. |

### Mastery, the review schedule, placement and rewards

| Module | What it owns |
|---|---|
| `mastery.py` | The mastery score of one concept from its window of recent answers (`composite`), the comparison with the gate (`at_gate`), the bands, the faded mastery used only to order due reviews that have waited equally long (`decayed`; it never changes what is unlocked, the level a review is pitched at, or a number the learner sees) and how mastery is shown. |
| `sm2.py` | The review schedule of a row: ease, interval, due date, streak. `apply` is the desktop apps' SM-2 table; `update_etta2` is the update made for each recorded quiz except a concept's share of a milestone sheet, whose rule is `update_milestone` (`quizflow._schedule_update` chooses between the two and has no rule of its own). The first review date of a placed concept is set by `placement.py` (`mark`). Every function is a calculation. |
| `placement.py` | Which concepts a placement quiz or a passed test-out on a subject's capstone marks as already known (`apply_result`, `skip`, `credit_subject`), and the one function that writes that mark on a row (`mark`, with `unplace` beside it to take the mark off; the quiz flow's test-out path calls both). `seeded_by` on a row is `placement`, the quiz id of the test-out that placed it, or `testout` on a row written before the id was kept. It reads `data/placement.json`. |
| `gamify.py` | XP (`award` is the only way in), levels, badges, the day streak and the weekly rhythm. It never takes XP or a badge back and writes no file. |

### Lessons, projects and extras

| Module | What it owns |
|---|---|
| `lessons.py` | The record of lessons (`start`, `done`), the optional notes file of a lesson and its correction (`rewrite_notes`, which replaces the page and records nothing), and the tutor's notes and the learner's preferences (`add_note`). |
| `projects.py` | Projects: which are open (`listing`, `available`), the brief file (`brief`) and the recording of a review (`record`), with its feedback and evaluation files. A project never changes mastery or a review schedule. |
| `chart.py` | Charts: a small JSON chart spec in, a static SVG picture and a table of values out (`parse_spec`, `render_svg`, `value_table`). `make` writes a lesson chart and `figure` a quiz figure, both into `charts/`. |
| `plotexpr.py` | A safe compiler for the expression of a function plot (`compile`): a hand-written parser that never uses `eval`. It is separate from `mathq` on purpose. |
| `dashboard.py` | The progress pages `dashboard.html` and `PROGRESS.md` (`generate`) and the same numbers for chat (`progress_summary`). It changes no state. |

### Export and import

| Module | What it owns |
|---|---|
| `transfer.py` | The export zip (`export_bundle`, `export_zip`), the one check an export and an import share (`check_zip`), and the import into a fresh home (`import_bundle`, `import_zip`). An export is a zip and nothing else is read: `import_bundle` refuses any other file (`E_BAD_IMPORT`) before the folder is looked at. |
| `partkeys.py` | Which files of a home are carried and to which part of the shared record each belongs (`part_key`, `carried_files`). The export and the shared record both choose their files here, so they always agree. It is also the one place that spells the record's folder names, the pattern of a quiz id (`QUIZ_ID`) and the pattern of a dated part key (`DATED_KEY`); `store.py` and the other modules read them from here. It writes nothing. |

### The shared record across devices

| Module | What it owns |
|---|---|
| `sync.py` | The `sync next` state machine (`next_step`, class `_Machine`): a job is a list of stages (settle, replay, load, save, cleanup, ready), and each call prints one step. `JOB` and `STAGE` name every field of the job kept in `step.json`. Also the `"sync"` field of other commands' replies (`reply_field`, `status_brief`). |
| `synccmds.py` | The other sync commands: `status`, `page`, `link`, `unlink`, `sitting_file`, `adopt` and `verify`. |
| `syncstate.py` | The files of `.etta-sync/` (`link.json`, `base.json`, `index.json`, `step.json`, `apply.json`), the places inside it, the scan that tells what this folder changed (`scan`), and the identity checks made before every save and every load. |
| `syncids.py` | Identifiers (record id, slot id, part id, the head's tip and checksum) and the names of the store's paths and of the files in `.etta-sync/`. It writes nothing. |
| `syncsteps.py` | The exact form of every step handed to the tutor (read, write, wait, say, ready), the retry key of each write, the limit each write call keeps to (`call_limit`, `learn_limit`; which documents go in which call is worked out in `syncpack.plan_save`), the reading of files a read saved, and the meaning of a refusal (`classify_refusal`). |
| `syncpack.py` | The pack format: the files of one part as one compressed stream, cut into slot documents; the head document that names the parts; and `plan_save`, which works out one whole save. |
| `syncsave.py` | One save: `plan` writes the documents and `out/plan.json`, then `confirm`, `lost`, `refused` and `settle` decide what happens after each reply. Its description holds the tables of every state of a save by every reply, and `PLAN` names every field of `plan.json`. |
| `syncload.py` | One load: the reads (`start`, `take`), the checks, the decision for each part (`classify`) and `apply`, which moves the files into the folder. It owns `.etta-sync/incoming/`. |
| `syncjoin.py` | Joining a folder that has history to a record that has history: `compare` names one of six cases and `join` applies it, after a checked copy of the folder is kept in `exports/`. |
| `replayaside.py` | Where two histories part (`find_common_point`), setting a sitting aside as a checked copy (`set_aside`), and sitting files (`write_sitting_file`, `read_sitting_file`). |
| `replay.py` | Replaying a set-aside sitting onto the newer record by running the engine's own commands again in their original order (`run`). It never merges two states and never invents an answer, a judgment or a time. |

## 3. How a command flows

Every command takes the same path through `etta.py`:

```
main(argv)
  run(argv)
    build_parser()                       each command names its cmd_ function as `handler`
    Call(args)                           clock.now(), curriculum.default(), find_home(--home)
    store.writer(folder_to_lock(call))   a command that writes (WRITERS) holds the folder's lock from here on
    refuse_while_load_unfinished(call)   refuses most commands while .etta-sync/apply.json exists
    args.handler(call)                   the command; call.state loads the record on first use
    finish(call, out)                    adds XP labels, a restored marker, warnings
  json.dumps(out)                        one line; exit 0, or 2 (EttaError), or 1 (E_INTERNAL)
```

The usual shape of a command that changes something is: read the record with `store.load`, change the state in memory, save it with one `store.commit`. All of it happens with the folder's lock held: `run` takes the lock before the command reads the record and releases it after the command's last write, so two commands that write never overlap.

### Opening a session: `open`

```
cmd_open
  status_payload(call) -> status.payload
    call.state -> store.load(home)
      _restore_missing_marker     writes etta.json again, only when it went missing
      _best_copy                  state.json, else state.json.bak, else backups/, else the history
      _events_after_snapshot      history events newer than that copy are applied (_apply_event)
      _note_recovery              working keys (names that start with "_"), never saved
    quizflow.status               reads pending/quiz.json
    session.resume, session.build, session.milestone, standing -> session.statuses
    gamify.summary, projects.available, first_quiz -> placement.placed
    requestlist.entries           what the learner asked to do next, each with its standing
    done_today                    reads today's quiz records (store.quiz_ids_on, store.load_quiz_record)
  with_upgrade
    store.record_curriculum_upgrade   only when the shipped curriculum differs from the saved one,
                                      and never while .etta-sync/apply.json exists
    sync_brief -> sync.status_brief   only on a linked folder
```

Files written: normally none. A load writes one thing only, a marker that went missing. When the skill ships another curriculum than the state was saved with, `open` records one `curriculum_upgrade` event (a history line, `state.json`, the safety copies and the note in `etta.json`). While a load of the shared record is half moved into the folder it records nothing: the change waits until `sync next` has finished the move. On a linked folder the tutor then runs `sync next --start`, which loads the shared record before the sitting begins.

### Recording a quiz: `quiz record`

By this point `quiz new` has sealed the answer key in `pending/quiz.json` and `quiz submit` has stored the learner's answers there.

```
cmd_quiz_record                         read_json(--file): the tutor's judgments
  quizflow.record
    _submitted, store.unseal            the quiz in progress and its questions
    _checked_now -> grading.grade_objective -> mathq.compare   the answers are checked again
    _results -> grading.judgment_problem, grading.apply_judgment
    _set_score
    _grade_and_save
      _update_concepts -> _update_concept
        mastery.push_window, mastery.composite, sm2.update_etta2, store.merge_mistakes
      _credit -> placement.credit_subject      a passed test-out on a subject's capstone
      _award_xp, gamify.touch_streak, gamify.check_badges
      requestlist.drop_met              what the learner had asked to do next and this quiz met (same save)
      _save_files                       1. the report (.md), then the quiz record (.json)
      store.commit -> _save_held        2. the history line, the safety copies, state.json
    store.clear_pending                 3. the quiz in progress is deleted last (refused: a warning)
  with_sync -> sync.reply_field         only on a linked folder
```

Files written: `quizzes/YYYY-MM/<quiz id>.md` and `.json`, one line in `history/`, `state.json` (with `state.json.bak` and the day's backup), and `pending/quiz.json` is removed. A placement quiz takes another branch (`_record_placement`, then `placement.apply_result`, which commits).

### Saving the shared record: `sync next`

On a linked folder, a command that recorded a change already carries the first write step in its reply (`"sync": {"step": ...}`). The engine never makes the write itself.

```
with_sync -> sync_reply -> sync.reply_field
  _Machine.begin(JOB_SAVE), _plan -> syncsave.plan
    syncstate.check_before_save, syncstate.scan       which parts changed since the base
    syncpack.pack_folder_part, syncpack.plan_save     the documents, the slots, the new head
    _write_documents, _new_record                     .etta-sync/out/*.json, then out/plan.json last
    _send                                             the call is marked "sent" before its step is returned
  _Machine.print_step -> syncstate.write_step         .etta-sync/step.json

      (the tutor writes the documents to the page with a tool, and reports the version)

cmd_sync_next -> sync.next_step(wrote=VERSION)
  _go_on or _begin_for -> _Machine.run -> _stage_save -> _save_event
    syncsave.confirm                    only exactly the expected version confirms the call
      _send                             the next call's write step, when the save has several calls
      _record_landed                    base.json, then index.json, then out/ is cleared
  _stage_cleanup, _stage_ready          a "ready" step ends the loop
```

`sync next --refused` and `--lost` go to `syncsave.refused` and `syncsave.lost`. Whenever the outcome is in doubt, the next step is a read of the head, and `syncsave.settle` decides from what the head says; the commit call of a record's first save is always settled that way. What follows each reply in each state of a save, and each head, is written as tables in the description of `syncsave.py`. `sync next --closing` saves what is left and marks the sitting closed.

## 4. What is stored where

Everything below is inside the learner's home. "Written by" names the function that reaches the disk and who calls it; this was checked by searching every module for direct writes.

| Path | What it holds | Written by |
|---|---|---|
| `etta.json` | The marker: this folder is an Etta home. | `store.init_home` (written last), `store._restore_marker` during a load, `store._update_marker` after a curriculum upgrade and after a save that raised the data format. |
| `state.json` | The current snapshot, with a checksum. Its `folder` names the folder (`f` and the time its record was started there, by `init` or by an import) for the origin of the events saved while the folder is not linked. | `store._save_held`, reached only through `store.commit`, `store.init_home` and `store.record_curriculum_upgrade`. |
| `state.json.bak`, `backups/state-YYYY-MM-DD.json` | The snapshot before the last write, and the snapshot before each day's first write (the newest `constants.BACKUPS_KEPT`). | `store._keep_safety_copies`, best effort: a copy that cannot be written does not stop the save or the other copy, and the reply says so in a warning. `doctor` reports what the folder holds of them (`store.safety_copies`). |
| `history/YYYY-MM/YYYY-MM-DD.jsonl` | One event per line: `seq`, `at`, `date`, `engine` (the version of the engine that wrote the event; nothing compares it), `origin` (the id of the action the event records: where it was written, its `seq` and its time; an event replayed from another sitting keeps the origin of the event it repeats, and the replay matches on it), `type`, `payload`, `patch`. | `store._append_line`, from `_save_held` and `_log_curriculum_upgrade`. |
| `archive/` | Nothing since 1.15. Until then the import of a one-file JSON export put the history it carried in `archive/history.jsonl`, and the history was read from there first. That import and that reading are gone. The folder is still kept for the engine (`store._ENGINE_OWNED`, the part key `archive`, `transfer._RECORD_FILES`), so a file found there is carried and replaced as before and no learner-facing writer can put one there. | Nothing. |
| `pending/quiz.json` | The quiz in progress with its sealed answer key, or a planned sheet not yet written. | `store.write_pending` and `store.clear_pending`, called by `quizflow` (and by `replay` to take back a quiz it started). |
| `quizzes/YYYY-MM/<quiz id>.json` and `.md` | A recorded quiz, and the learner's readable report. | `store.save_quiz_record` and `store.write_text`, called from `quizflow._save_files`. |
| `charts/*.svg` | Lesson charts and quiz figures. | `store.write_text`, from `chart.make` and `chart.figure`. |
| `lessons/<subject>/<id>-<title>.md` | The notes of a lesson. | `store.write_text`, from `lessons._write_notes`. |
| `projects/<id>/` | `BRIEF.md`, and for each review `feedback-<date>.md` and `evaluation-<date>.json`. | `store.write_text`, from `projects.brief` and `projects.record`. The learner's work, and the tutor's `GIVEN.md` and `given-` files, are not the engine's. |
| `dashboard.html`, `PROGRESS.md` | The progress pages. | `store.write_text`, from `dashboard.generate`. |
| `exports/` | Export zips, the copies made before a link, sitting files. Never carried anywhere. | `store.write_raw`, from `transfer._write_export` and `replayaside.write_sitting_file`. `sync unlink` may also move a set-aside sitting there whole (`synccmds._keep_asides`). |
| `exports/etta-error-report.txt` | Where the engine stopped the last time a command met an unexpected error (`E_INTERNAL`): the time, the engine's version, the command's name, and the calls that led to the error. One file, written again by each such error and never larger than `etta.REPORT_MAX_BYTES`. It never holds the error's own words, which can quote a value from a quiz file. | `store.write_text`, from `etta.keep_error_report`, after the command's lock is released. A command that only reads writes it too. A folder that is not an Etta home, or whose record is in an older data format, gets none. |
| `.etta-lock` | Held for the whole of a command that writes, and for the length of a save made outside one. | `store._take_lock`, from `store.writer` and `store._save_lock`. |
| `.etta-importing` | Only while an import is replacing the folder's record: no command loads the folder until the import's own event is saved (`E_IMPORT_UNFINISHED`). | `store.begin_import` and `store.end_import`, from `transfer`. |
| `.etta-sync/` | Only in a linked folder. `link.json`, `base.json`, `index.json`, `step.json`, `apply.json`: `syncstate`. `out/`: `syncsave`. `incoming/`: `syncload` (and `syncjoin.stage_export`). `strays.json`: `syncload` (and `synccmds` during a verify). `verify.json`: `synccmds`. `aside/<time>/`: `replayaside`, with `replay.json` written by `replay`. | All through `store.write_raw`. |

Three kinds of code copy whole files into a home, engine-owned files included, always through `store.write_raw` and `store.remove_raw`: an import (`transfer._replace_record`), a load of the shared record (`syncload.apply`) and a join (`syncjoin`). No tutor command uses them.

## 5. The rules to hold the code to

| Rule | Where it is kept, and how it is checked |
|---|---|
| Every write of a file's contents in a home goes through `store`. | No other module opens a home file for writing. The sync modules create folders and remove or move their own files inside `.etta-sync/` and `exports/`, and `etta.py` removes the scratch quiz file (which holds the answer key) outside the home. `store.write_text` and `store.remove_file` refuse a path that leaves the home and the files the engine owns (`_ENGINE_OWNED`); `tests/test_store.py` and `tests/test_sync_engine.py` check that. `tests/test_hardening.py` (class `ArchitectureRules`) reads the source and checks that only `store.py` opens a file for writing, and that only `store.py` and the modules just named create, move or remove one. |
| One save is one event, written in a fixed order: the history line, the safety copies, `state.json`, a read-back. | `store._save_held`. The history line is the point of no return: if a later write fails, the next `load` replays that line onto the older snapshot. Everything that can refuse the save is checked before the first write. |
| Nothing is saved to the record while a load of the shared record is half moved into the folder (`.etta-sync/apply.json` exists). | `etta.refuse_while_load_unfinished` refuses most commands before they start, and `store.refuse_while_load_unfinished` is asked again before every history line (`_save_held`, `_log_curriculum_upgrade`), which stops a command that may run then, such as `open`. `tests/test_review_syncsave.py`, `tests/test_store.py`. |
| The data format has one number, `constants.SCHEMA_VERSION`, and a record in a format this engine does not read is refused whole: a newer one with `E_NEWER_SCHEMA`, one older than `constants.SCHEMA_OLDEST_READ` with `E_OLDER_SCHEMA`, whose `say` tells the learner. It is never read in part, converted or repaired, and nothing in its folder is changed. | `store.load` for a folder, and `etta.refuse_older_record` before every command but the two health checks, so a command that never loads the state is refused too; `transfer._zip_state` and `_read_bundle` for an export, in the dry run; `syncstate.check_head` for the shared record, from the head's `skill.schema`, before any part is read in, and `syncjoin._compare` for the copy a join staged. `tests/test_store.py` (DataFormat), `tests/test_stored_records.py`, `tests/test_export_zip.py`, `tests/test_sync_state.py`, `tests/test_sync_load.py`, `tests/test_sync_join.py`. |
| Raising `constants.SCHEMA_VERSION` takes a step in `store.UPGRADES` for every format from `SCHEMA_OLDEST_READ` up, and the marker follows the state. | `store._upgrade` runs the steps in memory at the end of `load`, after the base of the next history patch is taken, so the first save writes the conversion to the history, then to `state.json`, then to the marker (`_save_held`). A format with no step stops the load as a bug, with nothing written. The table is empty while the format read and the format written are the same. `tests/test_store.py` (DataFormat). |
| What the record holds is declared once, and a save never puts the wrong kind of value in a declared field. | `ettalib/shape.py` is the one table. `store._refuse_wrong_kinds`, asked by `commit` and `_save` before anything is written or worked out, refuses as a bug (`E_WRITE_FAILED`) a wrong value that the change being saved brought in. One that was already in the record when it was loaded is left as it is, wherever a change has moved or copied it within its concept's row or its section: nothing is repaired at load, `doctor` reports it (`state_problems`, not healthy), and the save goes on. An import refuses, in its dry run, an export whose state holds a wrong value that stops commands (`transfer._refuse_wrong_kinds`): one in a field the table marks `VALUE` or gives a default, or in an entry of such a field, and a wrong kind of value in a field marked `STOPS`, which may hold nothing. A field no table names is never a problem, so a newer engine's field is kept. `store.ROW_DEFAULTS`, `session.ROW_DEFAULTS`, `quizflow.SCHEDULE_FIELDS` and `quizflow.TRACKING_FIELDS` are read from the table. `tests/test_store.py` (DeclaredShape); `tests/test_e2e_journey.py` and `tests/test_e2e_scenarios.py` fail when a journey stores a field, in the state or in an event, that the table does not name. |
| What follows a reply to a write step is decided by one table: every state of a save, by every reply and by every head a read can show. | The description of `syncsave.py` holds the tables, and `tests/test_sync_save.py` (class `EveryStateByEveryReply`) holds the same rows word for word, goes through every combination, and fails on one that no row fits or that `syncsave` answers otherwise. A change to `confirm`, `refused`, `lost`, `check` or `settle` changes a row in both. |
| The two files that keep a save in progress are each made in one place and held to one list of their fields: `out/plan.json` and the job in `step.json`. | `syncsave.PLAN` with `_new_record` and `plan_problem`; `sync.JOB` and `sync.STAGE` with `_new_job`, `_new_stage` and `job_problem`. The lists are declared as `shape.py` declares the record. A file with a field missing, a field no line names or a wrong kind of value is not read in part: such a `plan.json` is a plan that cannot be read, so the head decides, and such a job is not gone on with, so the call begins the job that fits it. The tests hold every `plan.json` and every job they write to the lists (`SaveTest.hold_plans_to_the_table`, `sync_driver.check_kept`). |
| Every event has an origin, and the replay decides by it alone whether the record already holds an event. | `store._new_origin` makes the id from this device's id (a linked folder's `link.json`) or the state's `folder`, the event's `seq` and its time; `store.replay_origin` hands a replayed event the origin of the event it repeats. `replay._Known.match` is the one place that compares events, by type and origin (a note is also dropped for its text and a setting for its value), and `replay._is_this_quiz` the one place that says a quiz of the record is a set-aside quiz. Neither goes by a time or by the questions' fingerprint. `tests/test_store.py` (TheOriginOfEveryEvent), `tests/test_sync_engine.py`, `tests/test_sync_replay.py` (AlreadyThereTest, QuizIdentityTest, OneQuizFinishedOnBothTest, LandedByOriginTest). |
| A new home's marker is written last. | `store.init_home`; the import does the same (`transfer._replace_record`). A folder counts as a home only once its data is in place. |
| The history is add-only. | `store._append_line` is the only code that appends, and no tutor command rewrites a day file. Only the whole-file copies of section 4 replace history files. |
| A snapshot is trusted only when its checksum matches. | `store._read_snapshot`; a damaged `state.json` never replaces a good safety copy (`_keep_safety_copies`). |
| A command that writes in the learner's folder holds the folder's lock for its whole length: taken before it reads the record, released after its last write. A command refused for the lock (`E_BUSY`) has read and written nothing. | `store.writer`, entered by `etta.run` for every command listed in `etta.WRITERS` (`folder_to_lock`), and by the join and the load of the shared record themselves (`@store.as_writer` on `syncjoin.join` and `finish`, `syncload.apply` and `finish_pending`), and by the start of a sitting in a linked folder (`sync._linked_start`), which a chat runs with `--root` and no `--home`. The command's own saves and early checks go through the lock it holds, and each save brings the lock's time up to date. `open` and `init` are the two commands that write without it (the note above `WRITERS` says why), and a `sync` command takes no lock in a folder that is not linked. `tests/test_audit_store.py` lists every command with its kind and looks at the lock while a command runs; `tests/test_audit_review.py` runs a second command as a real process while a first holds the lock, for a lesson, a quiz and a project review; `tests/test_sync_join.py` and `tests/test_sync_load.py` do the same during a join and a load. |
| The quiz commands that write the quiz in progress, and a project review, also ask `store.refuse_if_stale` before they write a file of their own. | `quizflow.new`, `save` and `submit`; `projects.record`. Under the lock of the row above the check cannot fail. It is kept for a caller that holds no lock and for a folder that will not take the lock file: a save that is going to be refused (`E_BUSY`) there still leaves no file behind. `tests/test_audit_review.py`. Two commands write files before their commit without this check, and rest on the lock alone: `lessons.done` and `quiz record`. |
| `quiz record` writes the quiz's files, then commits, then deletes the quiz in progress. `quiz amend` commits, then writes the files. | `quizflow._grade_and_save`. A failed record can be recorded again, and until it is, `quiz amend` refuses the record file it left (`_refuse_unrecorded`); a failed amend, sent again, only writes the files (`quizlog.owed` finds its event in the history). |
| Nothing is graded before `submit`, nothing reaches the record before `record`, and the learner never sees the answer key. | The order of the calls in `quizflow`; `quizschema.redact` is the only view shown. |
| Every field a quiz writes on a concept's row is one a correction puts back, or one a correction handles by a rule of its own. | `quizflow._restore` puts back the fields named in `SCHEDULE_FIELDS` and `TRACKING_FIELDS`. `tests/test_hardening.py` (class `ACorrectionAccountsForWhatAQuizWrites`) reads the source of `quizflow._update_concept` and of every function it hands the row to, and fails for a field that is written and is on neither list, unless that file lists it with the rule that stands in for being put back (`mistakes` and `last_quiz`). It checks in the same way what a test-out that did not become a quiz leaves on the row (`_note_failed_testout`), of which a correction takes back the mistakes alone. The check reads fields written by name; the schedule's fields, put on the row in one piece, it finds by running both schedule rules. It follows the one name the row has in these functions, so it also fails when one of them reaches a row another way: a second `store.row`, or the record handed to a function the test file does not list as changing no row. What a grading writes on a row outside these functions is not read by the check: the XP flags and dates (`gamify`; XP is never taken back), a placement and the test-outs behind it (`placement.mark`, `quizflow._stand_behind`; `_take_back_placements` undoes them), and a capstone question's mistake kept on another concept (`_keep_tagged_mistakes`; `_take_back_tagged_mistakes`). |
| How deeply an answer may nest before it counts as unreadable does not depend on where the answer parser is called from. | `mathq.DEPTH_MAX`, counted by `mathq._Parser.factor`, which every bracket, leading minus and exponent passes through. So a function call may be added between a command and the parser, and the grading path may be split into helpers. `tests/test_grading.py` reads the same expressions through hundreds of extra calls. |
| A reply's keys are printed in the order they were added. | `main` prints with `json.dumps` and no sorting, so the order a function builds its reply in is part of what the tutor reads. `tools/behavior_lock` compares every reply byte for byte. |
| Every command prints one JSON object and nothing else. | `run` turns an `EttaError` into exit 2 and any other error into exit 1 with `E_INTERNAL`. A reply that could not be printed as JSON (it holds NaN, or a value of a kind JSON does not know) is found by `run` before it is returned (`as_text`) and is such an error too. `tests/test_cli.py` checks it on every call it makes; `tests/test_audit_store.py` (AnUnexpectedErrorKeepsItsTraceback). |
| An unexpected error says where the engine stopped, and the learner's folder keeps it. | `etta.internal_error`: `where` is the innermost line of the engine's own code, `raised_in` the line that raised the error when that is another one, `trace` the calls that led there. `etta.keep_error_report` writes the whole traceback to `exports/etta-error-report.txt` (section 4) and the reply names the file under `report`; with no Etta folder, or one that takes no file, the reply is all there is. Nothing is printed to standard error. `tests/test_audit_store.py` (AnUnexpectedErrorKeepsItsTraceback). |
| Every reply keeps the contract of `docs/design/REPLIES.md`: the keys of a reply that did not work and their order, the fields that mean one thing everywhere, one kind of value under one name, `removed` only with `dirty`. A place where a reply breaks it is listed in that document with its issue. | `tests/test_cli.py` (ReplyContract) runs every command once and holds each reply to the tables of that document, which it reads from the file; it fails for a reply that newly breaks a rule and for a listed exception that is gone. |
| An `EttaError` is raised only for what the tutor can act on. A wrong argument handed from one part of the engine to another raises a plain `ValueError`, which `run` reports as `E_INTERNAL`, a bug; what a tutor writes is checked where it enters. | `errors.py` states the rule. `tests/test_instructions.py` (ErrorCodes) reads from the source the codes an `EttaError` is built with, and checks that every code named in the replay's tables (`replay._STOP_CODES`, `replay.QUIZ_REFUSALS`), in a comparison with an error's code, in the instructions and in `docs/design/REPLIES.md` is one of them. |
| Every `EttaError` gives a fix line, and a fix line is whole sentences. | `tests/test_hardening.py` (ErrorLines) reads every place an `EttaError` is built. |
| A number that is not finite never enters through a file the tutor wrote. | `etta.read_json` refuses NaN, Infinity and a number too large to hold (`E_BAD_FILE`, naming the place in the file), since no file of the record can hold one. `tests/test_audit_grading.py` (OddValuesInAFile). |
| A command stopped at any one of its writes leaves a folder that can go on. Six rules: (1) the command answers with one JSON object, `E_WRITE_FAILED`, or its result with a warning when all that failed was a safety copy; (2) `status` opens the folder afterward; (3) the same command, sent again after the refusal, succeeds; (4) `doctor` then says healthy; (5) the record is what a run that was never stopped leaves; (6) and so are the files. | `tests/test_audit_store.py` (class `EveryStopPoint`) refuses each low-level write in turn (`store._write_file_at`, `store._append_line`, `store._delete`: every write of a home goes through one of them) for `lesson done`, `note`, `set`, `project record` and `export`. The quiz commands, the import and the shared record have their own case-by-case tests. The stop points that break rule 5 or 6 are listed in that class with the issue that owns each; there are none today. One allowance to rule 4: a project review whose save reached the history before `state.json` failed is found already recorded when it is sent again (`projects._same_as_newest`), which saves nothing, so `doctor` says healthy after the next change that is saved. Rules 3 and 5 rest on the tutor running `status` before it repeats a step, as every `E_WRITE_FAILED` says: a refusal that comes after the history line has still saved the change. Loss of power in the middle of a write is not tested. |
| An error that comes after a command's save says the work was saved. | `store._save_held` marks the state it saved (the working key `_saved_seq`), and `run` adds `"saved": true` and `"saved_seq"` to the error (`with_saved`); a bug's advice is then to read the result back, not to carry on without recording. `quiz record` turns a copy in progress that cannot be deleted after its save into a warning. `tests/test_audit_store.py`. |
| `doctor` and the export never say healthy or complete without comparing what the folder holds with the record, and they compare by one rule. | `transfer.record_check` (with `store.check_history` and `store.quiz_record_problem`) is called by `transfer._choose` and by `etta.cmd_doctor`. What a folder merely lacks (a working copy) makes an export incomplete and leaves `doctor` healthy; what is there and damaged (a hole in the history, an unreadable quiz record or quiz in progress) is unhealthy. Each of `doctor`'s checks runs on its own, and one that fails is a finding (`checks_failed`). `tests/test_review_storage.py` (DoctorAndTheExportAgree), `tests/test_store.py` (HistoryCheck). |
| A fact about how a quiz went, or about where a concept stands, is stated in one function, and every account of it asks there: the plan, the brief, the quiz reply and its `say`, `quiz review` and the learner's report. | What a pass is: `sm2.is_pass`. Whether a concept's part of a quiz passed: `quizflow._passed_on`, and for the topics of a mixed or milestone sheet `quizflow._shares`. Whether the last quiz on a concept passed, why a concept is not held, how many retries or test-outs a day has had, and which check comes before a lesson: `session.last_quiz_passed`, `why_not_held`, `counted_today` and `check_before`. What a pass on one concept's test-out places: `placement.concept_credit_ids`. `brief.py` states none of these a second time. No test looks for a second statement; a reviewer does. |
| `etta.py` holds no rule about mastery, scheduling, grading or XP, nor about what the record holds, and saves no change itself. | Its description; the rules live in `ettalib` (the status reply in `status.py`, the settings in `settings.py`, the list of requests in `requestlist.py`, the rebuild in `rebuild.py`). `etta.py` calls `store.commit` nowhere: every saved change is made by the function that owns its rule, so a caller other than the command line (the replay) gets the whole rule. |
| A folder that is not linked is never touched by the sync code. | `etta.py` imports the sync modules inside functions, only for a linked folder or a `sync` command. `tests/test_cli_sync.py`. |
| A fault while saving to the shared record never fails the command that did the work. | `sync_reply` and `sync_brief` in `etta.py` return the fault inside the `"sync"` field. |
| XP and badges are never taken back, and no grant is given twice. | `gamify`: every grant that could repeat is guarded by a mark stored in the state before the grant. |
| The skill's own folder is never written to. | `sys.dont_write_bytecode` and `-B`; `tests/test_hardening.py` and `tests/test_e2e_journey.py` run the engine from a read-only copy. |
| The learner's words never travel on the command line. | They arrive in files (`read_json`, `read_words`). `tests/test_hardening.py`. |
| Python 3.8 syntax, the standard library only, nothing that talks to a network. | `tests/test_hardening.py` (class `SourceRules`). |
| No engine module imports another in a circle, and a module uses another module's private names (a leading underscore) only where listed. | `tests/test_hardening.py` (class `ArchitectureRules`) builds the import graph from the source, counting imports inside functions. The list of private names used across modules is in that file; it holds three, all `synccmds` using `syncsave`, and may only get shorter. |
| All text Etta writes is American English. | `ettalib/american.py` defines it; `quizschema._check_wording` refuses a British quiz; `tools/american_english.py` and `tests/test_american_english.py` check every file, this one included. |
| The numbers in `references/engine.md` are the values in `constants.py`, and the instructions name only commands that exist. | `tests/test_hardening.py`, `tests/test_instructions.py`. |
| Each rule of the instructions has one home, and any other file that needs it points there; the few sentences repeated on purpose are listed with their files. What a sitting reads stays inside a budget: `SKILL.md` says when to read each reference, and no reference is long enough for a shell to cut it. | `tests/test_instructions.py` (`OneHomePerRule`, `Pointers`, `WhatASittingReads`). |
| The shipped curriculum data is exactly what the build tool makes. | `tests/test_curriculum_build.py` compares the shipped data with a fresh build. |
| Every concept keeps the authoring conventions, and the curriculum version goes up when the course changes. | `docs/CURRICULUM-AUTHORING.md` states them. `tools/build_curriculum.py` (`convention_problems`) refuses a concept that breaks one a machine can check, and a field name the format does not know. `tests/test_curriculum_build.py` fails when the built course differs from the one recorded for `constants.CURRICULUM_VERSION` in `tests/fixtures/curriculum_release.json`. |

## 6. A reading order for a first review

1. `references/engine.md`: how mastery, the review schedule, unlocking, the daily plan and rewards work now, in the words the tutor is given (its numbers are held to `constants.py` by a test). Then `SKILL.md`, "Running the engine", to see the engine from the tutor's side. `references/quizzes.md`, `storage.md` and `sync.md` are the same kind of account of their areas; read each when its modules come up.
2. `etta.py`: its description, then `Call`, `run`, `finish` and `main`, then `status.py` (`payload`), which builds the reply every sitting begins with. Read the commands later, as each area comes up.
3. `errors.py`, `clock.py` and `constants.py`. They are short, and everything else uses them. Then the tables of `shape.py`, which say what the record holds.
4. `store.py`, in the order its description gives: `commit` and `_save_held`, then `load` and its four steps, then the lock. This is the module the durable record rests on.
5. `curriculum.py`, then `mastery.py` and `sm2.py`. These are small, pure and easy to check against `references/engine.md` (`docs/design/SPEC-2.md` section 2 gives the reasons, with the changes made since marked in it).
6. `session.py` (`_View`, `build`, `_plan`), then `brief.py`.
7. `mathq.py`, `grading.py` and `quizschema.py`, then `quizflow.py` in the order its description gives. Read `docs/design/QUIZ-CORRECTIONS.md` before `amend`.
8. `gamify.py`, `placement.py`, `lessons.py`, `requestlist.py`, `settings.py` and `projects.py`; then `chart.py`, `plotexpr.py` and `dashboard.py`, which stand on their own.
9. `partkeys.py`, then `transfer.py` and `rebuild.py`.
10. The shared record, with `docs/design/SYNC.md` open: `syncids.py`, `syncstate.py`, `syncsteps.py`, `syncpack.py`, `syncsave.py`, `syncload.py`, `sync.py`, `synccmds.py`, `syncjoin.py`, `replayaside.py`, `replay.py`.
11. Background, last: `docs/design/SPEC.md` for the owner's requirements and the three priorities, and the headings of `SPEC-2.md`. Their rules are history: where one differs from the code and its tests, the code is right.

The tests are in `tests/` and use `unittest`; run one file from that folder with `python3 -B -m unittest test_store`. From `claude-plugin/`, `python3 -B tools/check.py` runs every file, each in a process of its own and a few at a time, prints a line for each and exits 1 if any failed; it takes a few minutes. `python3 -B tools/check.py --fast` leaves out the slow files (the `SLOW` list in that tool) and takes about a minute. `.github/workflows/plugin.yml` at the top of the repository runs the whole check on every push and pull request, on Python 3.8 and on a current Python. Which files cover which area:

| Area | Test files |
|---|---|
| The command line, and promises about the code itself | `test_cli.py`, `test_hardening.py`, `test_instructions.py`, `test_american_english.py`, `test_review_fixes.py` |
| The record on disk | `test_store.py`, `test_audit_store.py`, `test_audit_review.py`, `test_review_storage.py` (an import cut short, and the export and `doctor` against the folder), `test_sync_engine.py` (the raw writer and `replay_origin`) |
| The curriculum data | `test_curriculum.py`, `test_curriculum_build.py` |
| The session plan and the brief | `test_engine_session.py`, `test_engine_simulation.py`, `test_flows_core_brief.py`, `test_audit_progress.py` |
| Quizzes and answer checking | `test_quizflow.py`, `test_quizflow_record.py`, `test_quizflow_amend.py`, `test_quizflow_part2.py`, `test_grading.py`, `test_grading_quizschema.py`, `test_audit_grading.py`, `test_audit_quiz.py`, `test_audit_quiz_b.py`, `test_review_grading.py`, `test_review_corrections.py` (corrections, relabels and the log of a quiz record) |
| Mastery, the schedule, placement and rewards | `test_engine_mastery.py`, `test_engine_sm2.py`, `test_review_schedule.py`, `test_flows_core_placement.py`, `test_flows_core_gamify.py` |
| Lessons, projects and extras | `test_flows_core_lessons.py`, `test_surfaces_projects.py`, `test_audit_projects.py`, `test_chart.py`, `test_chart_plotexpr.py`, `test_surfaces_dashboard.py` |
| Export and import | `test_export_zip.py`, `test_surfaces_transfer.py`, `test_audit_transfer.py`, `test_sync_partkeys.py` |
| What the answer parser read before it was rewritten | `test_grading.py` (ParserRewrite), with two files in `fixtures/`: `parser_before.json` holds the results of the parser of 1.14 for several thousand answers and keys, and `parser_differences.json` lists every result that is different now with the reason it is meant. A change to what `mathq` reads fails that test until the difference is added to the second file with its reason. |
| Records a published version wrote | `test_stored_records.py` (a folder and an export written by 1.14.0, kept in `fixtures/`: both are in data format 1, so what is checked is that each is refused with the plain message and that the refusal changes nothing; add a pair whenever a release changes what the engine writes), `test_review_corrections.py` (a folder from before quiz records kept a log, read as one of the present data format) |
| The shared record | `test_sync_state.py`, `test_sync_steps.py`, `test_sync_pack.py`, `test_sync_save.py`, `test_sync_load.py`, `test_sync_join.py`, `test_sync_aside.py`, `test_sync_replay.py`, `test_sync_flow.py`, `test_sync_moves.py`, `test_cli_sync.py`, `test_audit_sync.py`, `test_review_syncsave.py`, `test_review_unlink.py`, `test_sync_fake_store.py` |
| Whole learners, start to finish | `test_e2e_journey.py`, `test_e2e_scenarios.py`, `test_audit_integration.py` |
| The development tools | `test_package.py` (`tools/package.py`), `test_curriculum_build.py` (`tools/build_curriculum.py`), `test_tools.py` (`tools/check.py` and `tools/release.py`), `test_behavior_lock.py` (`tools/behavior_lock`, on two short scenarios), `test_tools_teaching.py` (`tools/teaching_check`: its scenario files and its mechanical checks, without a model) |

Files that hold no tests of their own: `_paths.py` (where the skill is found), the `*_support.py` files (shared fixtures), `sync_fake_store.py` with `sync_driver.py` (a stand-in for the page's database, and a tutor that plays the steps `sync next` prints against it), and `sync_retired.py` (helpers of the sync tests that were functions of the engine until 1.15, where nothing called them: they split made-up documents into calls, unpack a whole packed record at once, and ask which strays the next save would adopt).

For a change that should alter nothing a tutor or a learner can observe, `tools/behavior_lock` plays a fixed set of scenarios through the command line and records every reply and every file after every command; record the engine before and after the change and compare the two recordings (`tools/behavior_lock/README.md`). "Before" is recorded when it is needed, from the engine as it was before the change (for a change since the last release, the engine of the last published version); no recording is kept in the repository, since one is about 75 MB. The tool is not part of the automatic check, which only tries it on its two shortest scenarios (`tests/test_behavior_lock.py`).

The pages the public repository has of its own (its `README.md`, `CLAUDE.md`, `index.md`, `.gitignore` and marketplace file) are kept in `public/` and are edited only there (`CLAUDE.md` as `CLAUDE-page.md` and `.gitignore` as `gitignore`, so that neither takes effect in this repository). `tools/release.py` writes them into the public checkout with the build, filling in the version and the number of tests, and reads them back; `README.md` in this folder says how a release is made. `CLAUDE.md` among them is an instruction the tutor acts on in every session opened in the public repository, so a change to the skill's section names or to where a record may go has to be checked against it.

## 7. Known limits a reviewer will otherwise rediscover

- **A quiz correction is kept as a log of what was sent.** Since version 1.14.0 a quiz record holds a `log` of the commands the tutor sent, and `quizlog.py` is the only code that writes it or reads it. Before that, each reader worked the sequence out backward from outcomes in its own way; the rules that still did so for a record written before the log existed were removed in 1.15, which reads no record of that age. A record whose log is gone (changed by hand, or damaged) is never given one: a correction or a relabel of it is refused (`E_AMEND_TOO_LATE`), and a replay names its quiz as not carried. `docs/design/QUIZ-CORRECTIONS.md` gives the history, what was built (section 8), what 1.15 removed (section 9) and what is still open.
- **The quiz record and the quiz events have no shared schema.** The writer's side is in the description of `quizflow.py` and the reader's side in the description of `replay.py` ("What the replay reads, and what it takes for granted"). A change to what `quizflow` writes has to be checked against that list by hand.
- **Two commands at the same instant.** A command that writes holds the folder's lock for its whole length, so a second one waits two seconds and is then refused with `E_BUSY` before it has read or written anything. Three limits remain. Where a folder will not let the lock file be made, the command goes ahead without one, as every command did before version 1.15: the check in `_save_held` still catches most overlaps, a command refused there may have left a file of its own (a lesson page, a quiz record), and `doctor` reports a seq written twice (`store.repeated_seqs`, shown as `duplicate_seqs`). A command that is killed leaves its lock behind, and for the next minute every command that writes is refused with `E_BUSY` (whose advice is to wait a minute); before 1.15 that took a kill during the few milliseconds of a save. And a command that runs for over a minute without saving (a very large import or load) can have its lock taken for abandoned by a second command; each then saves under the check in `_save_held`, as before. `open` reads the record without the lock and saves at most a curriculum upgrade under the lock of that one save.
- **A file edited by hand.** A `state.json` whose checksum no longer matches is not trusted and the record is recovered from the other copies. Beyond that, the engine checks its files against one another in two places only, and of the content of a file that reads only what kind of value each declared field of the state holds (`shape.py`; a wrong value that is of the right kind is not found): `transfer.record_check` (every change from the record's first to the state's own has a history line, the history has no hole, and every quiz record that the record refers to or the folder holds is there and reads as that quiz's record), which the export uses for `complete` and `doctor` reports from; and `quizflow.records_behind`, through which `doctor` compares a quiz record with the history. A case that needs a hand-edited file that still reads is an accepted limit as well.
- **Copies of a folder made by hand share the first part of their origins.** An event's origin starts with the device's id in a linked folder and with the state's `folder` otherwise. An import gives the new folder its own `folder`, and every linked device has its own id, but a folder copied by hand, and two devices that both ran `sync unlink` on one record, hold the same `folder`. If such copies are later joined to one shared record, two of their events have one origin when they were saved at the same sequence number in the same second, and the replay then takes the second for the first (`docs/design/SYNC.md`, section 7.1).
- **Reading the history outside `store`.** Two modules read history lines as bytes without going through `store`: `syncsave.tip_of` and `replayaside` (the lines must be hashed and copied exactly as they are). They never write them. (`doctor`'s count of the history comes from `store.check_history`.)
- **Records of data format 1 are not read.** Every version before 1.15 wrote data format 1. From 1.15 the engine writes format 2 and reads nothing older: a folder, an export or a shared record of format 1 is refused with `E_OLDER_SCHEMA` and left as it is, and the learner starts a new record (the owner's decision: no learner had a record to carry over). The code that only a record of format 1 could reach was removed with that decision: the reader of the one-file JSON exports in `transfer.py` (and the `archive/history.jsonl` it wrote, which `store.iter_events` no longer reads), the rules in `quizlog.py` for a quiz record without a log, and the catching up of a relabel that an earlier engine had left out of the quiz record's own copy of the mistakes (`quizflow._catch_up_relabels`, with the `in_record` mark a relabel carried).
