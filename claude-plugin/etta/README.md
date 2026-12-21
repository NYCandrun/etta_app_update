# Etta

Etta is an adaptive maths and physics tutor that runs inside Claude. It takes a learner from foundational algebra to university-level astrophysics, one concept at a time: a placement check, lessons pitched to the learner, quizzes that are graded only once the whole quiz is in, spaced reviews, mastery-gated progress through 550 concepts in twelve subjects, 43 projects, charts, badges, and a progress dashboard.

Claude does the teaching. A bundled engine (plain Python, standard library only, no network) does everything that has to be exact: grading objective answers, mastery, review scheduling, what is unlocked, XP and streaks, and reading and writing the learner's record.

## What you need

- Claude with code execution turned on (Cowork, Claude Code, or chat).
- A folder on your own device for your record. In Cowork and chat, connect a folder to the session: the sandbox's own files do not last beyond the session. In Claude Code on your own computer an ordinary folder such as `~/Etta` works; Claude Code on the web, like any cloud session, runs in a sandbox that does not last, so treat it like chat. Etta keeps everything in an `Etta` folder there: your progress, a full history, daily backups, lesson notes, charts, project work, and `dashboard.html`. Without a folder or the shared record below, Etta still teaches, but progress is kept only if you save the export file it offers.
- Or, the shared record: where Claude can use artifacts (for example a phone or web chat on claude.ai, or Claude Code), your record can live in a private page in your Claude account called "Etta learner record", so you can study on your phone, on the web and on a computer with one record. A computer folder can be kept in step with it, or you can use either on its own. Ask Etta about studying on another device to set it up.

## Installing

Etta comes as three files: `etta.plugin` (the whole plugin), `etta-plugin.zip` (the same file under a `.zip` name, for upload forms that accept only `.zip`) and `etta-tutor.skill` (the tutor skill alone). Whichever you use, "Code execution and file creation" must be on under Settings > Capabilities; on Team and Enterprise plans an administrator must also allow plugins and skills, and user-created skills, for the organisation.

Steps marked *(unverified)* are how these products are expected to work but have not been checked against their current documentation; if a menu or command differs, follow what the product shows.

**Cowork.** Upload `etta.plugin` or `etta-plugin.zip` under Customize > Plugins (Add, then upload), then turn it on. Cowork loads the plugins enabled on your Claude account when a session starts, so start a new session afterwards. The commands below are typed with the plugin's name in front, for example `/etta:today`. Re-uploading saves a new version. Alternatively, add this project's GitHub repository (`NYCandrun/etta_app_update`, which holds a plugin marketplace called `etta-plugins`) as a marketplace, so updates are picked up from it. Where Cowork's menus offer adding a marketplace is *(unverified)*.

**Claude Code.** Add the marketplace and install the plugin from it *(unverified: command syntax)*:

```
/plugin marketplace add NYCandrun/etta_app_update
/plugin install etta@etta-plugins
```

Cowork does not read Claude Code's own folder (`~/.claude`), so installing Etta in Claude Code does not by itself make it appear in Cowork.

If you use Etta in more than one place, update it everywhere: an older version cannot open a record saved by a newer one, nor read the newer export files (`.zip`).

**claude.ai (chat).** Upload `etta-tutor.skill` where skills are managed: Customize > Skills, Add, Upload skill (or claude.ai/customize/skills/yours), then turn it on. This is the tutor on its own: the `/etta:` commands and the two helper agents come only with the plugin. Ask for Etta in plain words ("teach me calculus"), or type `/` and pick the skill. On Team and Enterprise plans a skill can also be shared or published to the organisation.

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
