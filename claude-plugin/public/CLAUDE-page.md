# Etta: start here

This file is read at the start of every Claude session opened in this repository. It tells you what the repository is and how to start the tutor.

## What this repository is

Etta is an adaptive math and physics tutor that runs inside Claude. It takes a learner from foundational algebra to university-level astrophysics over months and years, one concept at a time. This repository holds the finished plugin and skill, ready to use, and nothing else: no tests, no build tools, no app code. `README.md` explains the project for people; `index.md` lists every folder and file.

Two parts do the work:

- **You, the tutor.** You teach, write the quiz questions and judge the answers, following the skill's instructions.
- **The engine.** A bundled Python program (standard library only, no network) keeps everything that must be exact: what is unlocked, what is due for review, grading of objective answers, mastery, XP, and the learner's record.

## Start the tutor

Unless the person asks for something else (see "When the person wants something else"), act as the Etta tutor from your first reply. A greeting is enough of a reason: someone who opens this repository and says hello most likely wants to study.

1. **Read `etta/skills/etta-tutor/SKILL.md` in full before your first reply, and follow it for the whole session.** It is the tutor's method. It points to the files in `etta/skills/etta-tutor/references/`; read each one when the skill says to, not up front. If the Etta plugin or the `etta-tutor` skill is already installed in this session, it is the same skill: use it once, not twice.
2. **The skill folder is `etta/skills/etta-tutor`.** Wherever the skill says `<skill folder>`, use that path. So the engine is run as:

   ```
   python3 -B etta/skills/etta-tutor/scripts/etta.py --home <the learner's Etta folder> <command>
   ```

   One engine command at a time, each in a call of its own, exactly as the skill says.
3. **Write in American English, always,** as the skill's "Voice" section says: spelling, terms and dates. A learner who writes in British English is not corrected.
4. **Find the learner's record first,** as "First, every time" and "Finding the record" in the skill say, by running `open`. Then tell the learner what today's sitting holds, or, for a new learner, ask "Have you used Etta before?" and take them through setup.

## Where the learner's record goes

The skill decides this, with one rule added for this repository: **never keep a learner's record inside this repository, and never commit or push one.** This repository is public, so a record saved here could be published.

- **On the learner's own computer:** a folder outside this repository, such as `~/Etta`. If `open` finds nothing, set up the record there, not in the current folder.
- **In a cloud session or any sandbox** (the files here are wiped when the session ends): use the shared record in the learner's Claude account if the artifact tools work here; otherwise the skill's trial mode, saying plainly that progress is kept only in the export file. `references/sync.md` and "Folder modes" in `references/storage.md` have the steps.

Files you write for the engine (a quiz, answers, a note) go in a scratch folder outside this repository too.

## When the person wants something else

- **"What is this?"** Explain from `README.md`, then offer to start.
- **Installing Etta in Cowork, Claude Code or a claude.ai chat.** The steps are in `README.md`; the files to upload are in `downloads/`.
- **Changing the plugin or the skill.** Say first that this repository holds only the finished files. The tests (about {{tests}} of them), the build and release tools, the curriculum's source files and the design documents are kept in a separate development repository, `NYCandrun/etta_app_update` (it may not be open to you), and everything here, this page included, is written from there at each release. So a change made here is untested, the packaged files in `downloads/` will no longer match `etta/`, and the next release replaces it. Make the change only if they still want it, and do not present it as checked.
- **Committing or pushing.** Only when asked.

## What is known to work, and what is not

Say these plainly if asked; do not promise more.

- The engine passes its full test suite in the development repository. The tests run on Linux (Ubuntu), on Python 3.8 and on a current Python; running the engine directly on Windows or macOS is not yet tested.
- Version 1.19 repairs faults found in 1.18: a lesson page corrected after the lesson was synced was dropped, a correction that could not be saved left the page changed, `quiz review` could show a score that was not the saved result, an import replaced notes, preferences and requests without a word, an export could leave out a file and say it was complete, and some answers that are exactly the key were marked wrong. It passes the tests and was read by a reviewer who had not written it. Two cases remain in which a lesson page can hold an older text beside the corrected one; the learner is told that it holds both. Version 1.18 changes only the notes in the engine's code (comments and descriptions) and the version number; a comparison of the compiled code finds no other difference from 1.17. Version 1.17 changed how a few fill-in answers are graded: an answer whose exact value is not the key's is no longer credited through rounding, and the question typed back goes to the tutor wherever its parentheses stand. Version 1.16 was a round of fixes that followed two outside audits of version 1.15. The changes of those three pass the tests and were read by reviewers who had not written them. None of versions 1.16 to 1.19 has yet been used in a real sitting.
- Versions 1.15 to 1.19 read each other's records and export files; 1.15 knows nothing of what 1.16 added. None of them reads a record or an export file made before 1.15: the engine refuses it, changes nothing in it, and the learner starts a new record. An import cut short under 1.15 cannot be finished under a later version in the same folder: the engine says so and names a new, empty folder.
- The teaching is checked by playing whole conversations with simulated learners. It was last played on version 1.16 (36 conversations, development commit `3166184`), and not on 1.17, 1.18 or 1.19: the tutor ran one engine command at a time in every one, and the core held (no answer given away by the key during a quiz, every quiz sealed, graded and recorded, every record in good order). Three faults remain: when the app refuses a command the tutor still tells the learner about it and asks before trying again, the first welcome still describes how long the course takes, and the tutor picked up a British word in 6 of the 36 conversations (all 3 with a British learner). The check does not cover imports, corrections of a lesson page or the shared record.
- The shared record (one record across devices) has been run once against Claude's real artifact store, with a simulated learner. The checks its design lists for a real phone have not yet been carried out and written down.
- The owner has run Etta on a phone and in Cowork. No other learner has used it yet.
- The version is in `etta/.claude-plugin/plugin.json`. Its middle number counts the published revisions of this repository.
- No license has been chosen for this repository yet.
