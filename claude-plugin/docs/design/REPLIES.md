# What the engine replies

This is the contract every command's reply is held to: what every reply holds, what a field's name means wherever it appears, how an error is told, and the places where a reply breaks the contract today. Those places are listed here with the issue that owns them, so that the list can only get shorter; nothing was renamed to write this down.

`tests/test_cli.py` (class `ReplyContract`) runs every command of the engine once and checks its reply against the tables below, which it reads from this file. `tests/test_instructions.py` (class `ErrorCodes`) and `tests/test_hardening.py` (class `ErrorLines`) check section 6 against the engine's source. A change to a reply that breaks a rule here fails one of them until the reply is put right or the exception is listed here with its issue.

## 1. Every reply

- A command prints exactly one JSON object on one line, and nothing else: no second line, and nothing on standard error. (`--help` is the one exception; the argument parser prints it.)
- The first key is `ok`. The keys are printed in the order the engine added them, so the order is part of the reply.
- The exit code says which of three kinds the reply is: 0 for a reply that worked (`"ok": true`), 2 for a refusal the tutor can act on, 1 for an unexpected error (a bug). The last two carry `"ok": false`.
- A reply holds only what JSON can hold. A number that is not finite never appears, and a reply that could not be printed is itself reported as an unexpected error.

## 2. A reply that did not work

A refusal holds these keys, in this order, and no others:

| Key | Holds |
|---|---|
| `ok` | `false`. |
| `code` | The error's code: `E_` and capital letters. Section 6 lists every code. |
| `message` | What is wrong, in plain words. |
| `fix` | What the tutor should do next. Every error the engine raises gives one. |
| `say` | Only on some errors: words the tutor can give the learner as they are. |
| `saved`, `saved_seq` | Only when the command had already saved a change to the learner's record before it failed: `true`, and the number of that save. That includes a save the folder stopped after its history line was written (`state.json` refused, say): the next load restores the change from that line. The record holds the change, whatever the message says went wrong afterward. |

An unexpected error has the code `E_INTERNAL` and exit code 1, and holds four more keys between `message` and `fix`:

| Key | Holds |
|---|---|
| `where` | The innermost line of the engine's own code the error passed through, as `quizflow.py:1234 in record`. |
| `raised_in` | The line that raised the error, in the same form, when it is not the line `where` names (a line of Python's own library, mostly). Left out otherwise. |
| `trace` | The calls that led there, each in that form, the innermost last; at most `etta.TRACE_IN_REPLY` of them. |
| `report` | The file in the learner's folder that keeps the whole traceback, `exports/etta-error-report.txt`: every call, for this error and the errors behind it, and none of an error's own words, which can quote a value from a quiz file. Left out when the command had no Etta folder or the file could not be written. |

A fault in saving to the shared record never fails the command that did the work: it is told in the same keys, under `error` inside the `sync` field of a reply that worked.

## 3. Fields that mean one thing everywhere

Wherever one of these names appears in a reply, at the top or inside another value, it holds this. "Relative path" means a path inside the learner's folder, written with `/` and without a leading `/`.

| Field | Form | Holds |
|---|---|---|
| `ok` | true or false | Whether the command worked. |
| `say` | text | Words the engine has already made accurate; the tutor uses them as they are or rephrases without changing their facts. |
| `dirty` | list of relative paths | The files the command wrote in the learner's folder. Each exists when the reply is printed. |
| `removed` | list of relative paths | The files the command deleted there. None of them exists when the reply is printed, and none is also in `dirty`. |
| `warnings` | list of text | What the engine noticed and went on from. |
| `quiz_id` | text | A quiz's id, `q-` followed by its date, time and concept. |
| `today` | date | The learner's local date. |
| `date` | date | A local date. |
| `exported_at` | time | When an export was written. |
| `percent` | percent | A share as a whole number from 0 to 100. |
| `mastery_now` | percent | A concept's mastery as a whole number from 0 to 100. |
| `mastery_start` | percent | The same, at the start of the day. |
| `est_minutes` | number | The minutes one step is expected to take. |
| `estimated_minutes` | number | The minutes a whole plan is expected to take. |
| `goal_minutes` | number | The learner's daily goal in minutes. |
| `minutes_today` | number | The minutes studied today. |
| `notes_path` | relative path | Where a lesson's notes were saved. |
| `passed` | true or false | Whether a quiz, a project or a check passed. |
| `title` | text | A name made for reading (a concept, a module, a level). |
| `id` | text | An id: of a concept, a question, a project or a badge. |

A date is text of the form `2026-12-21`. A time is text of the form `2026-12-21T15:00:00Z`, in UTC.

### `dirty` and `removed`

A command that changes the learner's folder lists what it wrote under `dirty`. The commands that can delete a file there list what they deleted under `removed`, which may be empty; `removed` never appears without `dirty`. A reply with `dirty` and no `removed` deleted nothing.

These commands write and never give `removed` (C338); none of them deletes a file:

`chart`, `dashboard`, `export`, `init`, `lesson done`, `lesson notes`, `lesson start`, `note`, `placement skip`, `project brief`, `project record`, `quiz submit`.

So do `sync unlink` and `sync sitting-file`, which write copies into `exports/` in a linked folder. Any command's reply may also carry `marker_restored` with `etta.json` added to `dirty`, when the folder's marker had to be written again. And the reply of any command that changes the folder, these included, may carry `removed` when the folder held the list of an import that was cut short and a record that holds progress: `removed` then names that list (`.etta-import-journal`) and nothing else, since no command but `import` ever removes a file the list names, and a warning says which of those files were left in the folder.

The report an unexpected error leaves (`report` in section 2) is in neither list: it is no part of the record and is never carried anywhere.

## 4. One name, one kind of value

A field's name holds one kind of value in every reply: true or false, a number, text, a list or an object. A field that has no value is `null` or left out; that is not a second kind.

These names break the rule today (C338). Each holds a different kind of value in different places, so its meaning has to be read from where it stands:

| Field | Kinds | Where |
|---|---|---|
| `available` | true or false, number | Whether a retry is offered (`quiz record`); a count of concepts (`progress`). |
| `cleared` | true or false, number | Whether the gate is cleared (`quiz record`); how many requests were taken off (`next --clear`). |
| `completed` | list, number | Titles completed today (`status`, in `done_today`); a count elsewhere. |
| `concept` | object, text | `{id, title}` in most replies; a title in `mistakes`. |
| `concepts` | list, number | The concepts themselves (`outline`, `progress`, `status`); how many the course has (`doctor`, `import`, `curriculum validate`). |
| `due` | true or false, number | Whether a milestone is due (`status`); how many reviews are due on a day (`forecast`, `progress`). |
| `earned` | number, text | How many badges are earned, at the top of `badges`; the date a badge was earned, on each badge. |
| `home` | object, text | The folder's path; the folder's health in `doctor`. |
| `learner` | object, text | The learner's profile; the learner's name in `import`. |
| `level` | number, object | The level's number, inside the object of the same name. |
| `mastery` | number, object | A fraction from 0 to 1 (`brief`, and inside `gate`); `{before, after, ...}` at the top of `quiz record` and `quiz amend`, whose two numbers are fractions too. |
| `modules` | list, object | A subject's modules (`outline`); which Python modules are there (`doctor`). |
| `note` | object, text | The note just kept (`note`); a remark on the plan (`session --tomorrow`). |
| `notes` | list, number | The notes themselves (`status`); how many are kept (`note`). |
| `projects` | list, number | The projects (`project list`); how many the course has. |
| `questions` | list, object | A quiz's questions (`quiz new`, `quiz status`); how many a planned sheet takes, as `{total, min, max}` (`quiz plan`). |
| `review` | list, object | A quiz's questions with their results; inside `outlook`, what `quiz record` says about the review that follows. |
| `saved` | list, true or false | The answers `quiz save` kept; `true` in a reply that did not work (section 2). |
| `score` | number, object, text | A project's score out of 100 (`project record`); `{correct, total, percent}` for a quiz; `"9 of 10 right"` in `status`. |
| `standing` | object, text | Where the learner stands (`status`); a word on one request (`next`). |
| `value` | list, number, text | A setting's new value (`set`), in the kind that setting has: the interests are a list of texts. |
| `xp` | list, number | The grants a command made, each with its reason; a total. |

## 5. One fact under several names or in several units

These are the places where the same fact is named or measured differently from one reply to the next (C338). No reply's value is taken back by a command under these names, so a misread name cannot reach the record; the cost is a chance of misreading.

| Fact | Names | Where |
|---|---|---|
| Mastery | `mastery`, `mastery_now` | A fraction (0.93) under `mastery`; a percentage (93) under `mastery_now` and `mastery_start` in `status`, and inside the text of `outline`'s `status`. The sentence beside it (`why`, `say`) always gives the percentage. |
| Minutes expected | `est_minutes`, `estimated_minutes` | One step of a plan; the whole plan. |
| The learner's answer | `learner_answer`, `your_answer` | The lists `quiz submit` gives; the `review` of `quiz record`, `quiz review` and `quiz amend`. |
| The right answer | `key`, `correct_answer` | The same two places. |
| A concept's module | `module`, `module_title` | `concept` and `outline` give the id under `module` (and `concept` the title under `module_title`); `brief` gives the title under `module`. |
| A concept's objectives | `objectives`, `learning_objectives` | `brief`; `concept`. |
| The files written | `dirty`, `paths` | `dashboard` gives the same two paths under both. |

## 6. Errors

### Three kinds

| What went wrong | How the code raises it | What the tutor sees |
|---|---|---|
| Something the tutor or the learner can act on: a wrong command line, a file that cannot be used, a step that is not open yet, a folder that cannot be written. | `EttaError(code, message, fix)` (`ettalib/errors.py`), with a `say` where the learner should hear it in the engine's words. | Exit 2 and the keys of section 2. |
| A wrong argument handed from one part of the engine to another. | A plain `ValueError` (or `TypeError`). What a tutor writes is checked where it enters and refused with an `EttaError`, so that it never gets this far. | Exit 1, `E_INTERNAL`: it is a bug, and is reported as one. |
| Anything else nobody expected. | Whatever Python raises. | Exit 1, `E_INTERNAL`. |

So an `EttaError` is raised only for what the tutor can act on, and an input that reaches a plain Python error is a defect in the check at the door, to be fixed there (as C405 did for three of them).

### The fix line

- Every `EttaError` gives a `fix`: one or more whole sentences that say what to do next, ending with a period. `tests/test_hardening.py` reads every fix line written out in the source and checks both.
- A fix that tells the tutor nothing was written says so in a sentence of its own, most often "Nothing was changed." The sentence is there only where it has been checked to be true. Most refusals of the quiz commands do not carry it yet (C372), so the tutor learns whether the record changed from `saved` (section 2): a quiz command that failed and gives no `saved` has saved no change to the record.
- The engine calls itself Etta in a message: a record "was written by a newer version of Etta".

### The codes

A code is stable: the tutor's instructions name the ones that need more than following the `fix`, and the replay of a sitting on the shared record decides by code what a refused step means (`replay._STOP_CODES`, `replay.QUIZ_REFUSALS`). `tests/test_instructions.py` checks that every code named in those tables, in a comparison in the source, in the instructions or in the list below is one the engine raises, and that the list below leaves none out. A code is written as text where it is raised; only some of the shared record's codes have names (in `syncpack`, `syncstate` and `store`).

| What it is about | Codes |
|---|---|
| The command line and what it was given | `E_USAGE`, `E_BAD_FILE`, `E_BAD_PATH`, `E_BAD_SETTING`, `E_BAD_KIND`, `E_BAD_PURPOSE`, `E_BAD_FELT`, `E_EMPTY_NOTE`, `E_NOTE_TOO_LONG` |
| The learner's folder and its record | `E_NO_HOME`, `E_NO_FOLDER`, `E_ALREADY_INITIALIZED`, `E_HOME_NOT_EMPTY`, `E_READONLY`, `E_BUSY`, `E_WRITE_FAILED`, `E_STATE_UNRECOVERABLE`, `E_LOG_INCOMPLETE`, `E_NEWER_SCHEMA`, `E_OLDER_SCHEMA` |
| The curriculum | `E_CURRICULUM_DATA`, `E_UNKNOWN_CONCEPT`, `E_AMBIGUOUS_CONCEPT`, `E_UNKNOWN_DOMAIN`, `E_UNKNOWN_MODULE`, `E_UNKNOWN_PROJECT` |
| What is open to the learner now | `E_NOT_PLACED`, `E_ALREADY_PLACED`, `E_LOCKED`, `E_PROJECT_LOCKED`, `E_NOT_ATTEMPTED`, `E_ALREADY_ATTEMPTED`, `E_TESTOUT_LIMIT`, `E_TESTOUT_TOO_FAR`, `E_MILESTONE_NOT_DUE`, `E_NOT_ENOUGH_DUE` |
| Writing and opening a quiz | `E_NO_CONCEPT`, `E_NO_PLAN`, `E_BAD_QUIZ`, `E_QUIZ_WARNINGS`, `E_STALE_QUIZ`, `E_QUIZ_PENDING` |
| A quiz in progress | `E_NO_PENDING_QUIZ`, `E_PENDING_CORRUPT`, `E_QUIZ_EXPIRED`, `E_BAD_ANSWERS`, `E_INCOMPLETE`, `E_ANSWERS_IN`, `E_NOT_SUBMITTED`, `E_UNKNOWN_QUESTION`, `E_MISSING_JUDGMENT`, `E_BAD_JUDGMENT`, `E_ALREADY_RECORDED` |
| A recorded quiz | `E_UNKNOWN_QUIZ`, `E_BAD_AMEND`, `E_ALREADY_AMENDED`, `E_AMEND_TOO_LATE` |
| Charts and projects | `E_BAD_CHART`, `E_BAD_RESULT` |
| Export and import | `E_BAD_EXPORT`, `E_BAD_IMPORT`, `E_IMPORT_UNFINISHED` |
| The shared record | `E_SYNC_NOT_LINKED`, `E_SYNC_WRONG_RECORD`, `E_SYNC_NEWER_FORMAT`, `E_SYNC_DAMAGED`, `E_SYNC_TOO_LARGE`, `E_SYNC_NEEDS_LZMA`, `E_SYNC_KEPT_CHANGING`, `E_SYNC_UNKNOWN_OUTCOME`, `E_SYNC_LOAD_UNFINISHED` |
| A bug | `E_INTERNAL` |

Some codes are broad: `E_BAD_FILE` and `E_BAD_IMPORT` are each raised in some twenty places, and `E_USAGE` is also the code for a list of requests that is full. The tutor acts on the `fix`, not on the code, so they are left as they are (C160).
