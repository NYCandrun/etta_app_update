# Index

Every folder and file in this repository, and what each is for. Start with `README.md` if you are a person, or `CLAUDE.md` if you are Claude.

## At the top

| Path | What it is |
|---|---|
| `README.md` | The project explained: what Etta does, how it works, how to use or install it, where things stand |
| `CLAUDE.md` | Read by Claude when a session opens here: what this repository is, how to start the tutor, where a learner's record may and may not go |
| `index.md` | This file |
| `.claude-plugin/marketplace.json` | Makes this repository a plugin marketplace called `etta-plugins`, so Claude Code can install the plugin from it |
| `.gitignore` | Keeps a learner's record and scratch files out of the repository |

## `etta/`: the plugin

| Path | What it is |
|---|---|
| `etta/.claude-plugin/plugin.json` | The plugin's name, version and description |
| `etta/README.md` | The plugin's own guide: what you need, installing, the commands, where your data is kept |
| `etta/commands/` | The eight commands, typed as `/etta:<name>` |
| `etta/agents/` | Two helpers the tutor can call where the host supports them |
| `etta/skills/etta-tutor/` | The tutor skill (below). It also works on its own, without the plugin |

The commands:

| Command | What it does |
|---|---|
| `/etta:today` | Start or continue today's sitting: reviews first, then new material |
| `/etta:review` | Only the reviews that are due |
| `/etta:learn` | A lesson on a named topic, or the next one in a subject or in the plan |
| `/etta:quiz` | A quiz on a topic already studied |
| `/etta:testout` | Prove a topic, or a whole subject, is already known and move past it |
| `/etta:progress` | Where things stand, what is coming, badges; refreshes the dashboard |
| `/etta:project` | Browse, start or submit a project |
| `/etta:setup` | First-time setup, placement, settings, moving or restoring a record, studying on another device |

The helper agents:

| Agent | What it does |
|---|---|
| `answer-checker` | Solves a disputed quiz question again from scratch, without the tutor's answer key |
| `project-reviewer` | Reviews a learner's project against its brief, apart from the tutoring conversation |

## `etta/skills/etta-tutor/`: the tutor skill

| Path | What it is |
|---|---|
| `SKILL.md` | The tutor's instructions, read at the start of every sitting: the ground rules, running the engine, finding the record, the sitting, lessons, quizzes, what to do when a learner asks for something, error codes |
| `references/` | Longer guides, each read only when the skill points to it |
| `scripts/etta.py` | The engine's command line. Every command prints one JSON object |
| `scripts/ettalib/` | The engine's modules |
| `data/curriculum/` | The course: one file per subject, and `index.json` |
| `data/placement.json` | The ladder of questions the placement check climbs |

The reference guides:

| File | Read when |
|---|---|
| `references/onboarding.md` | No record is found: a new learner, where the record goes, placement, settings |
| `references/teaching.md` | Before the first lesson or refresher of a sitting |
| `references/lesson-example.md` | Before a first lesson, a first physics lesson, a proof or a derivation: one lesson written out |
| `references/quizzes.md` | Before writing the first quiz of a sitting: kinds, the quiz file, authoring rules, presenting, collecting answers |
| `references/judging.md` | Before judging the first quiz of a sitting: verifying and judging, what a result means, reviewing it with the learner |
| `references/quiz-kinds.md` | Before a test-out, a check, a mixed or milestone sheet, or a quiz on a capstone |
| `references/amending.md` | A learner disputes a recorded result: amending, relabeling, a test-out taken back |
| `references/engine.md` | A learner asks why, or how they are doing: mastery, the review schedule, unlocking, the daily plan, XP |
| `references/storage.md` | Anything about the learner's folder: backup, recovery, export and import |
| `references/sync.md` | The shared record: one record across devices, kept in the learner's Claude account; what every sitting with one needs |
| `references/sync-moves.md` | Creating a shared record, or moving between a folder and a shared record |
| `references/sync-problems.md` | A step of the shared record is refused or fails; its other commands |
| `references/extras.md` | Projects, badges, scheduled reviews, pacing over months |
| `references/charts.md` | Before drawing a chart |

The engine's modules, by what they look after:

| Modules | What they look after |
|---|---|
| `store.py`, `shape.py`, `clock.py`, `errors.py`, `constants.py` | The learner's files, the one table of what a record holds, time, error messages, the engine's fixed numbers |
| `curriculum.py`, `placement.py` | Reading the course, and the placement check |
| `session.py`, `status.py`, `brief.py`, `requestlist.py`, `lessons.py`, `settings.py` | The daily plan, what the record says of the learner when a sitting opens, the slice of the record the tutor is given, what the learner asked to do next, lessons and notes, the learner's settings |
| `quizflow.py`, `quizlog.py`, `quizschema.py`, `grading.py`, `mathq.py`, `restate.py`, `typed.py` | The quiz from start to record, the log of what the tutor sent for each recorded quiz, checking a quiz file, grading objective answers, comparing mathematical answers, telling an answer from the question typed back, the declared fields of a quiz's dictionaries |
| `mastery.py`, `sm2.py`, `gamify.py` | Mastery, the review schedule, XP, streaks and badges |
| `projects.py`, `chart.py`, `plotexpr.py`, `dashboard.py` | Projects, charts and the progress dashboard |
| `transfer.py`, `rebuild.py` | Export and import of a whole record; rebuilding a record from its own history |
| `sync.py`, `synccmds.py`, `syncsteps.py`, `syncstate.py`, `syncids.py`, `syncpack.py`, `partkeys.py`, `syncsave.py`, `syncload.py`, `syncjoin.py` | The shared record: packing the record into parts, saving, loading, and joining a folder to a record |
| `replay.py`, `replayaside.py` | Adding one device's work on top of another's when both studied before either saved |
| `american.py` | What counts as British English; a quiz written with any is refused |

The curriculum, 550 concepts and 43 projects:

| File | Concepts | Projects |
|---|---|---|
| `algebra.json` | 61 | 4 |
| `trigonometry.json` | 35 | 3 |
| `precalculus.json` | 33 | 3 |
| `single_variable_calculus.json` | 62 | 3 |
| `multivariable_calculus.json` | 42 | 3 |
| `linear_algebra.json` | 35 | 3 |
| `differential_equations.json` | 40 | 3 |
| `classical_mechanics.json` | 58 | 3 |
| `electromagnetism.json` | 43 | 3 |
| `thermodynamics.json` | 30 | 3 |
| `quantum_mechanics.json` | 46 | 3 |
| `astrophysics.json` | 65 | 9 |

`index.json` lists every concept with what it rests on, so the engine can plan without opening every subject file.

## `downloads/`: files for installing by upload

| File | Use it for |
|---|---|
| `etta-plugin.zip` | Cowork: Plugins, Add, Upload plugin |
| `etta.plugin` | The same file under the `.plugin` name |
| `etta-tutor.skill` | A claude.ai chat: Customize, Skills, Upload a skill. The tutor on its own |
| `SHA256SUMS` | The checksum of each of the three files |

These are packaged from the `etta/` folder. If `etta/` is changed here, they no longer match it.

Anyone can check them. In `downloads/`, `sha256sum -c SHA256SUMS` checks the three files against their checksums. And unzipping `etta.plugin` into an empty folder, then running `diff -r` between that folder and `etta/`, prints nothing when the package and the folder match.

## What is not here

The tests, the build and release tools and the curriculum's source files are kept in a separate development repository, `NYCandrun/etta_app_update` (it may not be open to you), and this repository is written from it at each release. So are the design documents that comments in the code cite, by name (`docs/design/...`) or, in the shared-record modules, by section number of `SYNC.md`. So is the earlier desktop app that Etta grew out of.
