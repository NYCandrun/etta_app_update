# Etta

Etta is an adaptive maths and physics tutor that runs inside Claude. It takes a learner from foundational algebra to university-level astrophysics, one concept at a time: a placement check, lessons pitched to the learner, quizzes that are graded only once the whole quiz is in, spaced reviews, mastery-gated progress through 421 concepts in 12 subjects, 38 projects, charts, and a progress dashboard.

Claude does the teaching. A bundled engine (plain Python, standard library only, no network) does everything that has to be exact: grading objective answers, mastery, review scheduling, what is unlocked, XP and streaks, and reading and writing the learner's record.

## What you need

- Claude with code execution turned on (Cowork, Claude Code, or chat).
- A folder on your computer connected to the session. Etta keeps everything in an `Etta` subfolder there: your progress, a full history, daily backups, lesson notes, charts, project work, and `dashboard.html`. Without a folder Etta still teaches, but progress is only kept if you save the export file it offers.

## Using it

Just say what you want ("start my Etta session", "what's due for review?", "I already know trigonometry, can I skip ahead?"), or use a command:

| Command | What it does |
|---|---|
| `/etta:today` | Start or continue today's sitting |
| `/etta:review` | Only the reviews that are due |
| `/etta:learn <topic>` | A lesson and quiz on a specific concept |
| `/etta:quiz <topic>` | A quiz on something already studied |
| `/etta:testout <topic>` | Prove you know a topic and move past it |
| `/etta:progress` | Where you stand, what is coming, refresh the dashboard |
| `/etta:project` | Browse, start or submit a project |
| `/etta:setup` | First-time setup, placement, settings, backup and restore |

## What is inside

- `skills/etta-tutor/` - the tutor: its instructions, reference guides, the engine (`scripts/`), and the curriculum (`data/`). This folder also works on its own as a standalone skill.
- `commands/` - the slash commands above.
- `agents/` - two helpers used where the host supports them: an independent answer checker for disputed quiz results and an isolated project reviewer. Etta works without them.

## Your data

Everything Etta stores is in your own folder, in plain files you can read, copy, back up or delete. Nothing is sent anywhere by the engine; it has no network code. During a session, the files Claude touches are processed like any other file you share with Claude.
