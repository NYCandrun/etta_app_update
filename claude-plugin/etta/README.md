# Etta

Etta is an adaptive math and physics tutor that runs inside Claude. It takes a learner from foundational algebra to university-level astrophysics, one concept at a time: a placement check, lessons pitched to the learner, quizzes that are graded only once the whole quiz is in, spaced reviews, mastery-gated progress through 550 concepts in twelve subjects, 43 projects, charts, badges, and a progress dashboard.

Claude does the teaching. A bundled engine (plain Python, standard library only, no network) does everything that has to be exact: grading objective answers, mastery, review scheduling, what is unlocked, XP and streaks, and reading and writing the learner's record.

## What you need

- Claude with code execution turned on (Cowork, Claude Code, or chat). Anthropic requires everyone who uses a Claude account to be 18 or older.
- A folder on your own device for your record. In Cowork and chat, connect a folder to the session: the sandbox's own files do not last beyond the session. In Claude Code on your own computer an ordinary folder such as `~/Etta` works; Claude Code on the web, like any cloud session, runs in a sandbox that does not last, so treat it like chat. Etta keeps everything in an `Etta` folder there: your progress, a full history, daily backups, lesson notes, charts, project work, and `dashboard.html`. Without a folder or the shared record below, Etta still teaches, but progress is kept only if you save the export file it offers.
- Or, the shared record: where Claude can use artifacts (for example a phone or web chat on claude.ai, or Claude Code), your record can live in a private page in your Claude account called "Etta learner record", so you can study on your phone, on the web and on a computer with one record. A computer folder can be kept in step with it, or you can use either on its own. Study in one chat or on one device at a time, and finish a sitting before starting another: when two are open at once, the work of the one saved second is added on top of the other's, and a quiz from it may not carry over. Ask Etta about studying on another device to set it up.

## Installing

Etta comes as three files, in the `downloads` folder of its repository (`NYCandrun/etta` on GitHub): `etta.plugin` (the whole plugin), `etta-plugin.zip` (the same file under a `.zip` name, for upload forms that accept only `.zip`) and `etta-tutor.skill` (the tutor skill alone). Whichever you use, "Code execution and file creation" must be on under Settings > Capabilities (newer layouts call it "Create and edit files"); on Team and Enterprise plans an administrator must also allow Cowork, plugins and skills for the organization.

**Cowork.** Open Plugins in the sidebar (or claude.ai/customize/plugins), choose Add, then Upload plugin, and pick `etta-plugin.zip`. Turn it on. Cowork loads the plugins enabled on your Claude account when a session starts, so start a new session afterward. The commands below are typed with the plugin's name in front, for example `/etta:today`. Uploading again saves a new version.

**Claude Code.** Add the repository as a marketplace and install the plugin from it:

```
/plugin marketplace add NYCandrun/etta
/plugin install etta@etta-plugins
```

Or simply open a Claude Code session in a copy of the repository: its `CLAUDE.md` starts the tutor without installing anything. Cowork does not read Claude Code's own folder (`~/.claude`), so installing Etta in Claude Code does not by itself make it appear in Cowork.

**claude.ai (chat).** From a browser on a computer, go to Customize > Skills, press +, then Create skill > Upload a skill, and pick `etta-tutor.skill` (if the form refuses the `.skill` ending, rename the file to end in `.zip`). Turn it on. This is the tutor on its own: the `/etta:` commands and the two helper agents come only with the plugin. Ask for Etta in plain words ("teach me calculus"), or type `/` and pick the skill.

If you use Etta in more than one place, update it everywhere. An older version may be unable to open a record or an export file saved by a newer one, and where it can open one it knows nothing of what the newer version added. Version 1.15 and the versions before it do not read each other's records or export files at all: each refuses the other's and leaves it as it is.

## Using it

Just say what you want ("teach me calculus", "quiz me", "what should I study today?", "continue my physics", "I already know trigonometry, can I skip ahead?"), or use a command:

| Command | What it does |
|---|---|
| `/etta:today` | Start or continue today's sitting |
| `/etta:review` | Only the reviews that are due (as one mixed sheet when several are) |
| `/etta:learn <topic or subject>` | A lesson and quiz on a specific concept, or the next one in a subject |
| `/etta:quiz <topic>` | A quiz on something already studied |
| `/etta:testout <topic or subject>` | Prove you know a topic, or a whole subject, and move past it |
| `/etta:progress` | Where you stand, what is coming, badges, refresh the dashboard |
| `/etta:project` | Browse, start or submit a project |
| `/etta:setup` | First-time setup, placement, settings, moving to another computer, backup and restore |

## What is inside

- `skills/etta-tutor/` - the tutor: its instructions, reference guides, the engine (`scripts/`), and the curriculum (`data/`). This folder also works on its own as a standalone skill.
- `commands/` - the slash commands above.
- `agents/` - two helpers used where the host supports them: an independent answer checker for disputed quiz results and an isolated project reviewer. Etta works without them.

## Your data

Everything Etta stores is in your own folder, in plain files you can read, copy, back up or delete. Nothing is sent anywhere by the engine; it has no network code. During a session, the files Claude touches are processed like any other file you share with Claude.

If you keep a shared record, Claude's own artifact tools also save a copy of those files in a private page in your Claude account. Only you can open it; please don't share or publish it. Deleting the page deletes that copy but not any folder on your computer. Artifact data is not part of Claude's data export, so Etta offers you a download of your whole record about once a month (`export`, a `.zip` file).
