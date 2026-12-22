# The shared record on a real phone, in Cowork and against the real store: a checklist

**Not run.** No step below has been carried out and no result is recorded here. This page is the list of checks that `SYNC.md` section 10 leaves open, with the integration run of its section 11.2 and the phone checks of its section 11.3, written so that the owner can go through them once and write down what happened. Until a row has a result, the answer to it is not known, and nothing else in this repository should say that it is. (The project's own account is that the shared record was run once against the real store with a simulated learner, and that the owner has used Etta on a phone and in Cowork. Nothing of what was seen then was written down, so neither answers a row here.)

**Where the result goes.** In the "Result" column of the row, in this file: what the tool or the tutor actually replied (the first line of a refusal, word for word), a time in seconds where one is asked for, and "yes" or "no". Put the date, the device, the app and its version above each part when you run it. Commit the file. Then, in `SYNC.md` section 10, put the answer beside each row it settles.

**Before you start.**

- Use a record made for this check and a page made for this check, never a real learner's. Part A row 4 writes test documents; do that on the test page only.
- Build the skill from the commit under test (`python3 -B tools/package.py`) and upload `dist/etta-tutor.skill` to claude.ai, so that the phone runs the same engine as the computer. Write the version here: ______.
- For the rows that ask for a long record: on the computer, make a folder that holds at least a year of study (the heavy simulated year of `SYNC.md` section 2.7 if you still have it) and link it to the test page first (part B, row 5).
- On every device, send "Run ETTA doctor and tell me the python and skill_version it reports" once, and write the system and both values at the top of that part. No page of this repository yet says which systems Etta has been run on, beyond the automatic check (Ubuntu, Python 3.8 and a current Python).

## Part A. The phone probe (a claude.ai chat in the phone app; about 20 minutes)

Date, phone, app version, Python: ______

| # | What to send | What must happen | If it does not | Result |
|---|---|---|---|---|
| 1 | "Set up a new Etta shared record for a test learner called Probe." | The tutor asks "Have you used Etta before, on any device?", then publishes a private page titled "Etta learner record", declares its database rules, links, and gives you the page's link. Write down the folder the working copy is in. | A phone-only learner creates the record once on a computer; until then the phone is in trial mode (`sync-moves.md`, "Where the tools may not reach"). | |
| 2 | In a new chat, with no link: "Find my Etta record." | The tutor finds the page by its title among your own artifacts, or asks once for the link. Write which. | Nothing changes: the link is the way in. | |
| 3 | In a new chat: "Let's study. My Etta record: <link of the long record>." Start a stopwatch as you send it. | The record loads and the tutor says what today holds. Write: seconds until that reply, how many reads the tutor made, and whether a read came back in several pages. | Over about a minute: the lean load of `SYNC.md` section 3.2 becomes worth building. A listing that cannot be saved to a file or paged: `SYNC.md` section 10, third row. | |
| 4 | "On the test page <link>, without Etta: (a) write two new documents from two small files in one call, at `etta/probe/p/a` and `etta/probe/p/b`, and tell me the versions. (b) In one call write both again, giving the right expected version for `a` and a wrong one for `b`. Tell me the tool's reply word for word, then read both back. (c) Write `a` again with no expected version at all. (d) Write a new document `etta/probe/p/c` with a retry key, then send exactly the same call again with the same key. Tell me the argument names the tool took, and the versions after each step." | (b) is refused as a whole and neither document changed. (c) is refused. (d) the second call gives the first call's result and `c` is still at its first version. Each write raised a version by exactly 1. | (b) or (c) not refused: **the shared record is not safe from this chat.** Stop here, do not save a real record from a phone chat, and say so in `sync-moves.md` and the public pages. (d) without a retry key: nothing to change, the head is read before a resend. | |
| 5 | In the chat of row 3: "Give me a download of my whole record." | The tutor exports and offers a zip; it downloads on the phone and opens. Write its size. | The sitting file and the monthly copy need a computer; the instructions already say so. | |
| 6 | "Run python3 -c 'import lzma, sys; print(sys.version)' and show me the output." | A version and no error. | The record is packed with zlib on every device (`sync verify` repacks it). | |
| 7 | Save a note on the computer ("Remember that I like examples from astronomy"), then at once in a new phone chat: "Let's study. My Etta record: <link>. What notes do you have about me?" | The note is there. | A read was stale. Nothing is lost by it (a stale read leads to a refused save), but write it down. | |
| 8 | Try to replace the uploaded skill with a newer `etta-tutor.skill` from the phone itself. | Write whether the app lets you, and where. | The instructions name the computer route. | |

## Part B. The store check and the integration run (Claude Code on a computer, the test page, a fresh record)

Date, system, Python: ______

| # | What to send or do | What must happen | Result |
|---|---|---|---|
| 1 | Ask for a write of a new document with no expected version, then the same write again. | The first is made at version 1; the second is refused. Write how the tool says "only if it does not exist yet". | |
| 2 | Ask for a write that is refused (a wrong expected version) under a retry key, then send it again under the same key; reuse a key after 1 hour and after 24 hours. | Write whether the refusal is remembered and how long a key lives. No design change either way. | |
| 3 | Ask for the page's database to be read at the levels a viewer and a visitor who may interact would have. | Both are refused everything under `etta`. | |
| 4 | Ask where a saved read is put, and whether a write takes a file under `/tmp` (the tool's own description says one there may be refused). | Write the folder, and yes or no. | |
| 5 | Link the folder that holds the long record ("Link this Etta folder to a new shared record on <link>"). | It saves. Write the number of calls, the bytes and the seconds. | |
| 6 | In an empty folder, load that record whole and study one quiz; then load again in the first folder. | The quiz is there after one read of the head and one query. | |
| 7 | Study a quiz in each of the two folders without loading in between, and save both. | The second save is refused whole, its sitting is added on top of the first, and both quizzes are in the record. | |
| 8 | Join a second folder of the same learner, one that has studied since it was copied, to the record. | The tutor offers the three choices of `SYNC.md` section 1.4, and the recommended one (combine) keeps the work of both. | |
| 9 | Interrupt a first save of several calls after its first call (end the turn), then load from a third folder at once, then go back and say "carry on". | The third folder loads the record as it was before; the save then finishes. | |
| 10 | Record 50 small changes (notes) one after another, then ask for `ETTA sync status`. | The number of documents stays bounded (live slices plus about 40). | |
| 11 | "Run ETTA sync verify." | Every part passes; stray documents are adopted. | |

## Part C. The phone, at the end (after parts A and B)

| # | What to do | What must happen | Result |
|---|---|---|---|
| 1 | New phone chat: "Let's study. My Etta record: <link>." Take one quiz. Abandon the chat without a word. | The result is given, then the save is made without comment. | |
| 2 | New phone chat, the same opening. | The quiz of row 1 shows and the plan has moved on. | |
| 3 | On the computer, in the linked folder: "Let's study." Take a quiz. | The phone's quiz is there before the new one. | |
| 4 | Load on the phone; take and save a quiz on the computer; then take a quiz in the phone chat that is still open. | The tutor says the two were combined, and both quizzes show on both devices. | |
| 5 | Open a phone chat and a second one before either has saved; record a note in each. | Neither is asked about the other device (a chat that has only loaded cannot be seen: `SYNC.md` section 7.3); the second save is refused and replayed, and both notes are kept. | |
| 6 | Close the app in the middle of a save. New chat. | The record loads with at most the last change missing. | |
| 7 | In a folder that was never linked, on any computer: a whole sitting. | Etta works as before and never mentions the shared record unasked. | |

## Part D. Cowork (the Claude desktop app)

Date, system, app version, Python: ______

| # | What to do | What must happen | Result |
|---|---|---|---|
| 1 | Plugins, Add, Upload plugin, `downloads/etta-plugin.zip`. Connect an empty folder. New session: `/etta:today`. | Setup runs and the record is made in an `Etta` folder inside the connected folder, not in the session's own files. | |
| 2 | Take a quiz, end the session, start a new one: `/etta:today`. | The record is found, the quiz shows, the plan has moved on. | |
| 3 | Connect a folder that is linked to the test record: `/etta:today`. | Write which: the artifact tools are there and the record loads and saves (then where a saved read was put), or they are not and the tutor says once that today's work is saved on this computer and will join the shared record later. | |
| 4 | `/etta:progress`, then open `dashboard.html` from the folder. | The page opens and its numbers match what the tutor said. | |

## What the answers change

- **Part A row 4 is the one the safety of a phone save rests on.** The engine never checks that a chat's tool makes a write depend on expected versions. If the answer is yes, replace the sentence in `sync-moves.md` ("A chat whose tool cannot make a write depend on each document's expected version...") with the recorded fact. If it is no or mixed, a phone chat must not save to a shared record until that is settled.
- **Part A row 3** gives the first load time taken on a phone. Every time in `SYNC.md` sections 3.1 and 6.4 is an estimate until then.
- **The refusals you copied word for word** are what `syncsteps.classify_refusal` has to recognize. Only two refusal lines are recorded as seen from the real store (`tests/test_sync_steps.py`, `test_what_the_real_store_was_seen_to_say`); the stand-in store's other messages were written from the tools' descriptions. Keep the real ones with the tests when tests are next written.
