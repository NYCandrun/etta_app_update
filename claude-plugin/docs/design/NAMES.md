# Names in the stored record: a glossary

Written for version 1.15 (issue C378 of the audit of 1.14). Some names in the files Etta stores mean different things in different files, and some ideas have more than one name. Nothing misbehaves because of it: each writer and its reader agree, and the tests pin the names. This page is for a person changing the code, so that a name is not misread. No stored field is renamed: a rename would change every stored format for a small gain.

Every statement here was checked against the code. Code is named by module and name, never by line. `ettalib/shape.py` is the one table of what the state holds; this page only says what the names mean where they collide.

## 1. The number of a format

Each kind of file has its own format number, and the field that holds it has a different name in each kind:

| Where | Field | The constant | Read by |
|---|---|---|---|
| `state.json` and the marker `etta.json` | `schema_version` | `constants.SCHEMA_VERSION` (the data format) | `store.load`: a higher number, or one below `constants.SCHEMA_OLDEST_READ`, is refused whole |
| The head of the shared record | `skill.schema` | the same `constants.SCHEMA_VERSION` | `syncstate.check_head`, before any part is read in |
| An export zip (`etta-export.json` inside it) | `export_version` | `constants.EXPORT_VERSION` | `transfer.py`, in the dry run of an import |
| The documents of the shared record (each part and slot) | `etta` | `constants.SYNC_FORMAT` | `syncpack.py` |
| The files in `.etta-sync/`, a set-aside sitting and a sitting file, a project review's `evaluation-<date>.json` | `format`, beside a `kind` that says which file it is | one per kind: `syncstate.STATE_FORMAT`, `syncload.FORMAT`, `synccmds.VERIFY_FORMAT`, `replay.REPLAY_FORMAT`, `replayaside.ASIDE_FORMAT` and `SITTING_FORMAT`, `projects.EVALUATION_FORMAT` | the module that writes the file |
| A quiz record (`quizzes/YYYY-MM/<quiz id>.json`) | none | none | It is read as the data format of the record it belongs to. |
| A history event | none; `engine` is the version of the engine that wrote the event, for a person to read | `constants.SKILL_VERSION` | Nothing compares it. |

So "the format" or "the version" on its own says nothing: say which file. Only `schema_version` decides whether a learner's record can be opened.

## 2. `seeded`

"Seeded" is the stored word for what the learner is told is "placed": a concept counted as known because a placement check or a passed test-out vouched for it, without a quiz of its own. The status replies call the same thing `unverified`. The one word is stored as three different kinds of value:

| Where | What it holds |
|---|---|
| A concept's row in the state: `seeded` | A flag: this concept was placed. `seeded_by` beside it says by what (`placement`, or the quiz id of the test-out), and `seeded_also` names further test-outs that vouched for it. |
| A quiz record: `seeded` | A list of concept ids: the concepts this quiz placed. Empty on a quiz that placed nothing. |
| The placement the state holds (`onboarding.placement`) and the replies of `placement skip`, of a recorded placement check and of a passed test-out: `seeded` | A count: how many concepts were placed. `seeded_by_domain` in a placement's reply splits that count by subject. |

## 3. `correct`

| Where | What it holds |
|---|---|
| A quiz record's `score.correct`, and `correct` in the placement the state holds | A count of right answers. |
| The payload of a `quiz_record`, `testout_failed` or `quiz_amend` event: `n_correct` | The same count as `score.correct`, under another name. |
| An answer handed to `placement.apply_result` (`correct`), and a question's `verdict` (the text `"correct"`) | Whether one answer was right. |
| A kept mistake (`concepts.<id>.mistakes`): `correct` | Text: the right answer to the question that was missed (a quiz record's result calls it `correct_answer`). |

## 4. The error pattern

The tutor names the mistake behind a wrong answer in a judgment, under `error_pattern` (`grading.apply_judgment`; `quizflow.JUDGMENT_KEYS` lists the keys a judgment may hold). The same text is stored under `pattern`: in a quiz record's result, in the questions of a quiz event's payload, in a kept mistake and in the `was` of a relabel. The quiz log keeps what the tutor sent, so it says `error_pattern` again (`quizlog.py`). A judgment that says `pattern` is refused with the name that was meant (`quizflow.JUDGMENT_KEY_MEANT`).

## 5. `passed`

| Where | What it holds |
|---|---|
| A quiz record: `passed` | A flag: the quiz was passed (`quizflow._set_score`). |
| An entry of a row's `recent`: `passed` | A flag, written only for a concept's share of a mixed sheet, which may pass with one slip; for any other quiz the entry's `percent` decides (`session.quiz_passed`). |
| The placement the state holds: `passed` | A list: the ids of the probes answered right. |

## 6. The events that record a quiz

`store.RECORDING_EVENTS` is the pair `quiz_record` and `testout_failed` (a failed test-out is an event type of its own). `replay.RECORD_TYPES` is the same object. `syncjoin._QUIZ_ENDS` is a different list on purpose: the events that close a quiz in progress, so it also holds `quiz_discard` and `quiz_expired`.

## 7. For a new field

- One name for one idea. Before adding a field, look for the idea in `shape.py` and use the name it already has.
- A name already stored with one kind of value is not used for another kind (a flag here, a count there).
- A new kind of file names its format number `format`, beside a `kind`.
- The field gets its line in `shape.py`, in the table of the thing it belongs to.
