# Etta: one learner record shared across devices

> **Read this first.** This document records decisions in the order they were made, so a
> rule stated here may have been changed by a later one. For what the engine does now, read
> `references/sync.md`, `sync-moves.md` and `sync-problems.md` (what the tutor does), the
> description at the top of each sync module, and `docs/ARCHITECTURE.md`. Where this document and
> the tests differ, the tests are right. Sections 11 and 12 are the plan as it was written
> before the build. The checks of section 10 against a real phone and the real store have
> not been run and written down: `SYNC-LIVE.md` is the checklist for them, and holds no
> results yet.

Design for the build. Written December 21, 2026 and revised the same day, first after review and then after the owner's decisions: three ways to keep a record, all first-class and interoperable; saving after every recorded change on every device; the lean load deferred; the phone probe shortened. Where this document and `SPEC-2.md` disagree about the shared record, this document wins; on everything else `SPEC-2.md` stands. Priorities, in order: teaching quality, an honest and durable record, token efficiency.

## Summary

- **Three arrangements, one format.** A learner keeps their record in a folder on a computer (as today), in a private artifact in their Claude account (the "shared record"), or in both, with the folder linked to the shared record. None is required. Every copy holds the same files: a folder's carried files, packed into the store or into an export zip, unpacked byte for byte. Moving between arrangements is an explicit command, and a copy is never overwritten silently (section 1).
- **Folder-only use does not change.** Without a link, the engine adds nothing to its replies, reads or writes, and the tutor mentions the shared record only when the learner asks about another device.
- The shared record lives in a private artifact titled **"Etta learner record"**. Its page shows one sentence and never reads data; its database rules let only the owner read or write under `etta/`.
- The engine always works on an ordinary Etta folder: the learner's folder on a computer, or a working copy in a chat's sandbox. The engine never calls the artifact tools, and the record's bytes never pass through the conversation. The tutor drives everything through one command, `ETTA sync next`, which prints one step at a time: a read, a write, something to tell the learner, or "ready".
- The folder is split into **parts** by a fixed rule and stored in **slots** (documents with neutral ids). One document, the **head**, names the parts and their slots' versions. Writing the head, with the version last read, is the only commit point, so a save that stops anywhere locks nobody out, and a stale save is refused whole. Freed slots are reused, so the store's document count stays bounded and nothing is ever deleted.
- **Every device saves after every recorded change** (a recorded quiz, a finished lesson, a note, a setting, a project record): about 600 tokens, one write and the report of its outcome, made in the same turn before the learner is given the result (6.3).
- **In the first build every device loads the whole record**: a fresh chat lists every slot (5 or 6 calls after a heavy year, about 16 after three); a computer that kept its folder reads only the head and the parts that changed. The lean load is deferred; the store layout already allows it.
- When two devices both studied, the sitting that could not be saved is **replayed** inside the engine on top of the newer record. A computer folder keeps its sitting, so the replay can happen in any later sitting; a phone replays at once.
- The export becomes a lossless zip; a small **sitting file** holds unsaved work when the store cannot take it; every learner is offered a monthly download of their whole record.
- What is still unknown about the chat tool on a phone is settled by a short probe. Nothing in the build waits for it: the instructions describe the operations generically, and finding the record again works from its link, without search.

## 1. Three ways to keep a record

### 1.1 The arrangements

| Arrangement | Where it is used | Where the record is | What the learner manages |
|---|---|---|---|
| **Folder only** | A computer: Claude Code, Cowork, the desktop app, with or without the artifact tools | The Etta folder, exactly as today | The folder; an export file to move computers |
| **Shared only** | Anywhere the artifact tools work: a phone or web chat on claude.ai, a cloud Claude Code session, Claude Code on a computer | The learner's private artifact. The engine works on a working copy, `<sandbox working folder>/etta-records/<record id>`, loaded at the start of a sitting and saved after every recorded change | Nothing. Keeping the record's link helps a new chat find it (6.2) |
| **Both** | A computer folder linked to the shared record; other devices use the shared record | Both. The folder is that computer's working copy and is kept in step | The folder, and the link |

A computer folder persists between sittings; a chat's working copy can vanish with the chat. That difference decides only how soon a refused save must be replayed (7.1), not the format or the commands.

### 1.2 Folder-only use stays exactly as it is

- A folder without `.etta-sync/` behaves as today: no `sync` field in any reply, no extra reads, writes or checks. `etta.py` imports the sync module only when a folder is linked or a `sync` command runs, so a fault in it cannot reach folder-only use.
- No artifact tools are needed, and nothing asks for them. The tutor mentions the shared record only when the learner asks about a phone, another device, or keeping the record in their Claude account, and never twice in a sitting.
- Two engine changes reach everyone, deliberately: the export becomes a lossless zip (8.1), and an older skill no longer lowers the record's curriculum version (4).

### 1.3 Moving between arrangements

Each move is one command plus the `sync next` loop. Nothing is deleted by Etta: not the learner's folder, not the artifact. Before any move changes a folder that already holds history, the engine writes a full copy of it to `exports/etta-before-link-<date>.zip`.

1. **Folder to both, with a new shared record (upload).** The tutor first asks "Have you used Etta on another device or in a Claude chat?" and, if so, finds that record (6.2) and makes move 2 instead. Otherwise: `sync page`, publish the page and declare its database (6.2), `sync link --slug S --new`, then `sync next` until `ready`. The first save carries the whole folder: about 13 calls and 10,000 tokens once for a heavy year. The learner is told: "Your record is now also kept in a private page in your Claude account called 'Etta learner record'. Only you can open it. To use Etta on your phone, start a chat there and give it this link: <link>. This folder stays your copy on this computer and is kept in step after every change. Deleting that page deletes the shared copy, not this folder."
2. **Folder to both, joining an existing shared record.** `sync link --slug S --record R` loads the whole shared record into `.etta-sync/incoming/`, compares the two histories (1.4), and prints what it will do without changing the folder. When 1.4 says to ask, the tutor relays the choice and runs `sync link --slug S --record R --choose <combine | keep-shared | keep-folder>`.
3. **Shared only to both (a copy on a computer).** In Claude Code on the computer: `sync link --slug S --record R --home <an empty folder the learner chose>`. The whole record is loaded into it and linked. The learner is told: "Your whole record is now in <folder> on this computer as well, and work here is saved to both."
4. **Shared only to folder only (leaving the artifact).** On a computer with the tools: move 3, then `sync unlink`. Anywhere else: `export` in the working copy (it is the whole record), download the zip, and on the computer `init` and `import` it into a new folder. The learner is told: "Your record is now in <folder> and no longer linked. The page 'Etta learner record' still holds a copy up to today; you can delete it from your artifacts if you no longer want it."
5. **Both to folder only (unlink).** `sync next` first, to save anything unsaved, then `sync unlink`, which removes `.etta-sync/` and keeps the folder. If the save cannot be made, unlinking still proceeds and the learner is told exactly what the shared record lacks: "This folder has today's work; your shared record stops at [the last saved item]." A set-aside sitting still waiting is written as a sitting file first (7.4); one that cannot be (its copy is damaged, or the file cannot be written) is moved, whole, to `exports/etta-sitting-kept-<its name>/` and the learner is told where it is, and when it cannot be moved either the unlink is refused with nothing removed.
6. **Both to shared only (stop using the folder).** `sync next --closing`, then `sync verify`, then `sync unlink --keep shared`. The unlink reads nothing from the store, so what it says rests on that check. Only when the last `sync verify` passed every part of the head the folder is based on and found the learner's directory entry, and no file is kept in the folder only (2.2), is the learner told: "Your shared record holds everything up to now. This folder is no longer linked; it is a snapshot as of today, which you can keep as a backup or delete." Without such a check, or when a part did not pass or the folder was told on load that a part is damaged, the learner is told to keep the folder until they have opened the record on another device and seen their work there. Files kept in the folder only are named, with the plain statement that deleting the folder deletes them.
7. **Relinking after an unlink**, when both sides may have studied: move 2.
8. **An export file into the shared record** (a trial-mode learner, or a computer without the tools): `init` a working folder, `import` the file, then move 1 or move 2.

### 1.4 Joining a folder that has history to a shared record that has history

The engine compares the learner, then the history files line by line. An `import` event carries no study, so it does not count as work when comparing.

| Case | How it is recognized | What happens | Learner asked? |
|---|---|---|---|
| Different learners | `created_at` differs | Refused, `E_SYNC_WRONG_RECORD` (this folder belongs to another learner's record); nothing written. The tutor offers to keep them separate (this folder becomes a second learner in the same page, `--new`) or to put the shared record into a new folder and leave this one untouched. Two learners' histories are never combined: placement and every schedule differ | Yes |
| The same history | The folder's last event line is the store's newest event line | Linked; nothing moves | No |
| The folder is behind | The folder's last line appears unchanged in the store's history | The folder is updated from the store. Files that exist only in the folder are kept and saved; a learner-written file that differs on both sides takes the store's version and is named (the folder's copy is in the before-link zip) | No; told what was updated |
| The folder is ahead | The store's newest line appears unchanged in the folder's history | The folder is saved as the new head | No; told |
| Both have work | Neither, but they share an earlier line | Three choices: combine (recommended: the folder's events after the newest shared line are set aside and replayed onto the shared record, 7.1), keep the shared record (the folder is replaced; its copy is in the before-link zip), keep the folder (the shared record is replaced after the engine writes it to `exports/etta-shared-before-link-<date>.zip`) | Yes |
| No shared history | No common line (for example a folder whose early history was lost) | The same choices without "combine": the histories cannot be lined up safely | Yes |

What the learner is asked, for example: "This folder and your shared record both have work the other lacks: this folder has 4 quizzes from December 10 to 12 that the shared record doesn't. I recommend adding them on top of the shared record; anything that can't be carried I'll name. Either way I'll keep a full copy of this folder first. Should I go ahead?"

## 2. Layout and commit protocol in the store

### 2.1 Paths

| Path | Kind | What |
|---|---|---|
| `etta/<record id>` | document | Directory entry for one learner: record id, name, `created_at`. Written create-only in the commit call of the record's first save. Listing the collection `etta` shows every learner kept in this artifact |
| `etta/<record id>/p/head` | document | The head (2.4) |
| `etta/<record id>/p/<slot id>` | documents | Slots, each holding one slice of one part (2.3) |

- **Record id**: the first 10 characters (lowercase base32) of the SHA-256 of the learner's `state.created_at`. Two devices that link the same learner at the same moment aim at the same directory entry, and the second create is refused, so one learner never gets two records by accident. A learner who starts afresh with `init` has a new `created_at` and a new record, which is what they asked for. A limit follows from this: the identity is the second the record was started, so two different learners whose records were started in the same second have one record id, and `created_at` and the id made from it cannot tell a sitting file of one from a sitting file of the other (`replayaside._checked_manifest` compares those two and nothing else). A random id would end the limit, and would also end the property above, so the id stays as it is and a sitting file is held to a second piece of evidence, the history itself (C019): the file names the event line both copies shared when it was made (its common point: a sequence number and the SHA-256 of the line), and `replayaside.read_sitting_file` looks for that line in the folder's history before anything is written. A folder that holds it goes on from the same record, and is asked nothing: that is every device of one learner whose record has not been replaced since. A folder that does not hold it is another learner's, or the same learner's that has not loaded the newest work of its record yet, or the same learner's with a history that went another way since (the record was replaced by a join, or by an import), and the files cannot say which: `sync adopt` stops with `E_SYNC_WRONG_RECORD`, nothing written, and a question for the learner under `say`. The fix has the tutor load the record again first (`sync next --start`) and run the command again, which settles the second case with nothing asked (the engine cannot see the store, so it cannot rule that case out itself); refused again right after that load, the tutor asks, and the command run again with `--same-learner`, which stands for the learner's own yes, takes the file as before. A sitting the folder set aside itself (7.1) never passes this door and is asked nothing. An export needs no such check of its own: it carries its whole history, the comparison of 1.4 is made on every line, and two records of one `created_at` that share no line stop there and ask which to keep, with combining not offered. What remains, for a sitting file and for an export alike: two learners whose records were started in the same second and whose histories are the same, line for line, up to some point cannot be told apart up to there by any of this. Lines written after a folder is linked carry that link's own random device id in their origin, so it takes two records that are identical before either was linked, and for a sitting file a common point that early.
- **Slot id**: `s` and 9 random lowercase letters and digits.
- **Rules**, declared with the page: `{"db": {"rules": [{"path": "etta", "read": "owner", "write": "owner"}]}}`. The per-person area `data/users/<id>/` is not used: the chat tool may have no way to learn the user's id, and with owner-only rules on a private artifact it adds nothing (9).

### 2.2 What goes into which part

A pure function `part_key(relative path)`, in `ettalib/partkeys.py`, names the part each carried file belongs to. The store and the export both use it, so they always carry the same files. Only `core` and the open week's keys normally change in a sitting.

| Key | Files | Changes when |
|---|---|---|
| `core` | `etta.json`, `state.json`, `state.json.bak`, `pending/` | every recorded change |
| `log-YYYY-MM-W` | history day files of that month; W is 1 for days 1 to 7, 2 for 8 to 14, 3 for 15 to 21, 4 for 22 to 28, 5 for 29 to 31 (by the file's own date) | during that week |
| `quiz-YYYY-MM-W` | quiz records `quizzes/YYYY-MM/q-YYYYMMDD-*.json`, by the date in the quiz id | that week; an amend rewrites its week |
| `report-YYYY-MM-W` | quiz reports (`.md`) and quiz figures `charts/q-YYYYMMDD-*.svg` | that week |
| `lessons-<subject>` | `lessons/<subject>/*` | a lesson in that subject finished |
| `charts` | named charts (`charts/*.svg` not named after a quiz) | a chart drawn |
| `project-<id>` | `projects/<id>/*`, each file up to 512 KB | a project briefed or recorded |
| `views` | `dashboard.html`, `PROGRESS.md` | `dashboard` run |
| `archive` | `archive/`, a folder kept for the engine. Until 1.15 the import of a one-file export put the history it carried there; that import is gone, nothing writes there now, and no command reads it. The key stays so that a file found there is carried as before | never, since 1.15 |
| `other` | any other file, each up to 512 KB, 2 MB in all | rarely |
| `loose` | reserved for the lean load (3.2): files written, and paths deleted, under keys a device did not load. The first build never writes it, but its unpacker applies it, last, if present | never, in the first build |

Left out of the store, by rule:

- `backups/` (6.3 MB in the heavy simulated year). Instead the head keeps the core of each of the last 7 study days (**kept cores**, 2.4). They were written anyway, so they cost store space but no extra writes. A fresh working copy gets them back as `backups/state-<date>.json`, where the engine's existing recovery looks.
- `exports/`, `.etta-sync/` (sync state, section 4), temporary files (`*.tmp`, `.etta-*`), `__pycache__`.
- A file or folder whose own name holds a backslash or is not valid UTF-8 text. A path reads a backslash as a separator, so no other device could be handed a file of that name, and an import would refuse an export that held it (8.1). The export names it in `left_out`, and `sync status` lists it with the files below, with the reason (rename it and it is carried).
- Project files over 512 KB and `other` files beyond its limits. `sync status` lists them as "kept on this device only", and the tutor tells the learner once.

### 2.3 Parts, slices and slots

A part is the files of one key, packed as **one stream**: a JSON index (each file's path, size, SHA-256 and modification time in nanoseconds as text, and a list of deleted paths, empty except in `loose`) followed by the files' bytes in path order, compressed together (xz where Python has `lzma`, otherwise zlib; the codec is recorded) and base64 encoded. The index inside the stream means no slice carries a long file list. Compressing first and slicing afterward keeps near-identical files (`state.json` and its `.bak`) in one dictionary, which fixes the growth problem the re-check found.

The stream is cut into slices so that each slice document, serialized exactly as it will be sent, is at most 250,000 bytes (the store's limit is 262,144). The engine measures the real serialized document, not an estimate.

Part id: `<key>_<6 characters of the content hash><4 random characters>`, fresh for every save plan, so a part id is never reused.

Fields of a slot document, all top-level so they can be queried:

| Field | Meaning |
|---|---|
| `etta` | format number, 1 |
| `rec` | record id |
| `key`, `pid`, `i`, `n` | the key, the part id, this slice's number (from 1), how many slices |
| `gen`, `plan` | the generation and plan id of the save that wrote it |
| `base` | the head version that save expected when committing (2.5); 0 for a first save |
| `codec`, `sha` | codec; SHA-256 of the whole compressed stream |
| `slice_sha` | SHA-256 of this slice's text |
| `blob` | this slice's base64 text |

### 2.4 The head

Every value in the head is an integer or text: the store keeps numbers as doubles, so nothing may depend on how a fractional number is written. Times are ISO text; modification times are text. Readers ignore head fields they do not know; the format number rises only for a change an older reader would misread.

| Field | Meaning |
|---|---|
| `etta`, `rec` | format, record id |
| `learner` | `created_at` and name |
| `gen` | generation: the base head's `gen` plus 1 |
| `plan`, `device`, `saved_at` | the save that wrote it |
| `seq`, `tip` | the state's sequence number, and the SHA-256 of the history line holding that sequence number |
| `chain` | the last 30 heads, newest first: `gen`, `plan`, `seq`, `tip`. Any device can find the newest point its own history shares with the store (7.1) |
| `skill` | skill version, data schema version, curriculum version of the saving device. (1.15) `schema` is read before every load and join: a record last saved in a data format older than this engine reads is refused with its head (`E_OLDER_SCHEMA`), before any part is read in |
| `parts` | for each key: part id, stream SHA-256, stored bytes, file count, and its slots as `[slot id, version]` in slice order |
| `keep` | kept cores: date, part id, SHA-256, bytes, slots with versions |
| `free` | slots no longer named by any part: `[slot id, version, gen at which it was freed]` (2.6) |
| `open` | presence: device, a label ("phone chat", "computer"), when its sitting began, its last save, whether that sitting was closed (7.3) |
| `stored_bytes`, `left_out` | bytes of all slots the head names; counts of files kept on the saving device only |
| `checksum` | SHA-256 of the canonical JSON of every other field |

The lean load will add a `hot` field (3.2); the first build does not write it.

At 190 parts a year an entry costs about 170 bytes, so the head is about 35 KB after a heavy year and about 100 KB after three. Once it no longer fits in one document (250,000 bytes, about eight years of study in most weeks), it is stored with `parts` packed: the same object as JSON, compressed with zlib, in base64, under format number 2 (`syncpack.stored_head_text`). `read_head` unpacks it and checks the same checksum, so nothing else in the engine sees the packed form. A head that fits is stored as it always was, under format 1. The packed form lasts to about 15 years; `sync status` warns when it reaches 160 KB. An engine from before 1.20 refuses a packed head with `E_SYNC_NEWER_FORMAT` and changes nothing. No record can need it before the middle of 2034, so the engines that read it will have been out for years before one writes it. Beyond 15 years the entries of old weeks would move into an index part named by the head; that is not built.

### 2.5 One save

The engine builds a save plan by comparing the folder with the base head (the head it last loaded or confirmed). It does so inside the reply of the command that made the recorded change (5.2), so no separate planning call is needed.

1. A new part for every key whose files changed. A key whose files are all gone is dropped from the head.
2. Slots for the new parts: free slots first (2.6), each written with its recorded version expected; new slots, create-only, when no free slot is eligible.
3. The new head: `gen` plus 1; the slots of replaced parts and of cores leaving `keep` move to `free`, stamped with the new `gen`; the slots reused in this save leave `free`; each written slot's version is recorded as the expected version plus 1, or 1 for a new slot.

Calls:

- **The commit call** holds the head (with the base head's version expected, or create-only for a first save, together with the directory entry), and as many slices as fit: at most 49 documents and 900 KiB a call (the store allows 50 and 960 KiB). A smaller limit learned from a refusal on a surface (10) is kept in `link.json` and used for the rest of the sitting; the next `sync next --start` forgets it, because the kind of a refusal is read from the wording of the store's error and a limit learned from a line misread must not last (a surface whose limit really is smaller teaches it again with one refused call).
- **Earlier calls**, only when the slices do not fit beside the head (a first save, or an unusually large sitting): new slots only, create-only. Reused slots are written only in the commit call, except in the one-document-a-call fallback of section 10.
- Every document is a whole-document `set` from a file.

Why this is safe:

- **A save that stops anywhere** has written only slots no head names. Every reader still follows the old head; nothing is locked. The prototype's "writing" claim on the manifest is gone.
- **A stale save is refused whole**: the head write expects the version this folder last saw. A first save expects no head, so two devices cannot both create one.
- **A reused slot cannot be overwritten under anyone.** A slot is reused only when it is free in the base head *and* was freed at least one commit earlier, so neither the current head nor the one before it names it; a reader one head behind still finds all its parts. Every slot write expects the slot's recorded version, so two saves aiming at the same slot conflict on that version and one is refused whole.
- **Retry keys**: `etta_` and the first 40 hex characters of the SHA-256 of the call's content (paths, expected versions, each file's SHA-256). The same key is only ever sent with the same content. A key is reused in one case only: an immediate resend after a reply was lost, when the outcome is unknown. After a definite refusal, or any later recovery, the engine plans again with fresh part ids and so a fresh key. This holds whether or not the store remembers refusals under a key, and however long keys live. Where a surface has no retry key, a lost reply is settled by reading the head before any resend; a duplicate resend would be refused on its expected versions anyway.
- **Integrity can be checked by anyone**: the head's checksum, each stream's hash against the head, each slice's hash, each file's size and hash.

### 2.6 Free slots and stray documents

There are no deletion markers and no deletes. A slot that a commit stops naming goes into `free` and is overwritten by a later save. The document count therefore stays near the number of live slices (about 200 per heavy year) plus kept cores (up to 14) plus a pool of free slots about the size of two saves (10 to 20), whatever the number of saves. Bytes stay bounded the same way. A surface that cannot delete never needs to.

If a reused slot's write is refused while the head is unchanged (a recorded version was wrong, or a save in the one-document-a-call fallback stopped after writing a slot), the engine drops that plan's slots from `free` and plans again with new slots. That is always safe and never loops.

**Stray documents** are slots no head names and `free` does not list: those written by earlier calls of a save that never committed, and slots dropped as above. Only saves of several calls or failed slot writes make them. Every full listing (each fresh working copy's load, and `sync verify`) finds them, and the next commit adopts each into `free` with the version the listing showed, **only if its `base` is below the current head's version**. At that point the save that wrote it can never commit, because its head write expects an older version, and versions only rise. Age plays no part: a laptop that resumes a two-call save two days later either commits (the head did not move, so nothing was adopted) or is refused (the head moved). A device's own failed plan is treated the same way: nothing is reused or adopted until the head has been read and has moved past the plan's `base`.

### 2.7 Measured sizes and capacity

From the heavy simulated year (250 sittings, 1,449 quizzes, 297 concepts started), packed with xz and base64:

| Part | Size |
|---|---|
| `core` | 198,044 bytes (`state.json` 915,203 bytes pretty, 148 KB compressed; the `.bak` adds about 300 bytes in the same stream) |
| `log` week | largest 56,940; 58 parts, 1.70 MB in all |
| `quiz` week | largest 182,544; 58 parts, 5.72 MB |
| `report` week | largest 100,300; 58 parts, 3.29 MB |
| `lessons` subject | largest 34,284; 7 parts, 0.16 MB |
| `project` | largest 124,904 (with a 90 KB photo); 6 parts, 0.38 MB |
| `charts`, `views` | 16,672 and 29,160 |
| All live parts | 190 parts, 11.5 MB |

At the whole curriculum (550 concepts) `state.json` is about 1.7 MB pretty and the core part about 400 to 450 KB: two slices, one stream. A heavy week's report part with about 200 files stays well inside each slice's 250,000 bytes now that the file list is in the stream.

A save after a recorded quiz writes the core, the open week's `log`, `quiz` and `report` parts, and the head: about 350 KB after a heavy year (570 KB at the end of a heavy week), about 600 KB (880 KB) after three years at the whole curriculum. All one call.

Store use: about 11.5 MB of live parts per heavy year, up to 3 MB of kept cores, and up to about 1.5 MB in free slots. Documents: about 220 per heavy year. The limits are 100 MB and 25,000 documents per artifact, shared by its learners, so bytes bind first: about eight heavy learner-years, twelve or more typical ones. `sync status` warns at 80 MB and at 20,000 documents.

## 3. Loading

### 3.1 The first build loads the whole record

Every working copy holds every part. The store's `in` filter takes at most 30 values (measured), so every read by part id is split into queries of at most 30.

| Case | Calls | Bytes and time |
|---|---|---|
| Fresh working copy (a new phone chat), after one heavy year | a listing of `etta/<record id>/p`, one call per page of about 2.5 MB: 5 or 6 | about 14 MB (live parts, kept cores, free slots); about 25 to 30 seconds in Claude Code, not yet timed on a phone |
| The same, after three heavy years | about 16 | about 40 MB; over a minute |
| A typical learner (3 to 4 quizzes a sitting) | about 60% of the above | |
| A folder that was kept, nothing new | the head: 1 | 35 to 100 KB |
| A folder that was kept, another device saved since | the head, then a query by part id for the parts that changed since this folder's base: 2 | only the changed parts: one other sitting about 0.35 to 0.6 MB; a week of phone saves about 0.6 to 1.2 MB, because each key's newest part replaces the older ones |

The cost grows with the record, by decision: every recorded change sends the `core` part again, which holds the whole of `state.json`, and a fresh working copy reads every part (the lean load of 3.2 is deferred). The sizes in 2.7 were measured on the simulated year; the times in this table and the tokens in 6.4 are estimates, and none was taken on a phone. `SYNC-LIVE.md` has the step that times a fresh load there. The lean load is worth building when that time passes about a minute (section 10), not before.

A listing is not a snapshot. The engine takes the head from the listing, checks every slot it names against the recorded version, and for any slot that disagrees reads the head again and queries the parts concerned. After three rounds without agreement it stops and says so; this needs two saves to land during one load.

Applying a load writes into `.etta-sync/incoming/` first, checks everything there, then moves the files into the folder with the engine's raw writer (`store.write_raw`). If that is interrupted, `sync next` finishes the move before anything else. Loading never overwrites a local file that differs from the base (work not yet saved): that case is a conflict, handled in 7.1.

### 3.2 Later: the lean load

Deferred from the first build by the owner's decision. Recorded here so the store layout stays compatible: adding it later changes no stored record.

- **What it does.** A fresh working copy loads only what a sitting needs: `core`, `loose`, `charts`, the `log` parts holding the newest three history day files, the open week's `quiz` and `report` parts, and for each concept due within two days the `quiz` parts holding its last quiz and last test-out. The saving device would list these part ids in the head's `hot` field, capped at 1.2 MB of quiz parts. A fresh load becomes the head plus two or three queries of at most 30 ids, about 1.1 MB after a heavy year and 1.3 to 1.9 MB after three, about 1,500 to 2,000 tokens.
- **Partial folders.** `.etta-sync/loaded.json` would list the loaded keys and the head's full key set. A key counts as loaded if it is listed or absent from that head (a new week, subject or project). Commands that need an unloaded part raise `E_NOT_LOADED` naming the read; the repeated-question check is never skipped on a partial folder, while a whole folder keeps today's behavior; `dashboard`, `export`, `rebuild` and history recovery need every `log` key; unlinking a partial folder is refused.
- **Saves from a partial folder** never replace what they did not load: only loaded keys are repacked, and writes or deletions under unloaded keys go into `loose`, which readers apply last and a device holding the key folds in at its next save.
- **Already in place for it:** per-week part keys, part ids queryable by field, readers that ignore unknown head fields, the reserved `loose` key and deleted-path lists, both applied by the first build's unpacker.

## 4. Identity, versions and several learners

Sync state lives inside the learner's folder in `.etta-sync/`. `store.py` adds it to the engine-owned paths that `write_text` refuses; it is never packed or exported.

| File | Holds |
|---|---|
| `link.json` | artifact slug, record id, learner `created_at` and name, this device's id (random) and label, when linked, any per-call limit learned from a refusal |
| `base.json` | the head this folder last loaded or confirmed, its version, this folder's own chain of confirmed heads, and any key whose part failed its check and is not held (6.5) |
| `index.json` | size, modification time and SHA-256 of each carried file at the base, so a save hashes only files that changed |
| `step.json` | where `sync next` is: the step it last printed, what it waits for, and this sitting's surface |
| `out/` | the documents of the pending save and `plan.json` |
| `incoming/` | a loaded record not yet moved into place (3.1), or being compared before joining (1.4) |
| `aside/<time>/` | a sitting set aside for replay (7.1), with its replay progress |

Checks:

- **Before every save:** the record ids in `link.json`, the base head and the path agree; the state's `created_at` matches the head's; no plan has an unknown outcome; no load is half applied.
- **Before every load:** the head's record id and `created_at` match `link.json` (otherwise `E_SYNC_WRONG_RECORD`, nothing written); its format is one this engine reads (otherwise `E_SYNC_NEWER_FORMAT`). The engine's existing `E_NEWER_SCHEMA` still refuses a state written in a newer data format. (1.15) A head whose `skill.schema` is older than the engine reads is refused here with `E_OLDER_SCHEMA` (`syncstate.check_head`), so nothing of such a record is read into the folder, and a join refuses a staged copy whose state names an older format the same way (`syncjoin._compare`). The record's own format number, `etta`, did not change for this.
- **Curriculum versions.** An older curriculum no longer blocks anything. Today `store._curriculum_change` treats any difference as a change, so an older engine would record a move to its older curriculum. It changes to never record a move to a lower version of the same curriculum: the state keeps the higher version and every row the older engine does not know, as it already does for unknown concept ids. A device with an older skill therefore loads, teaches and saves normally, and the next newer device sees nothing to record. Only a newer data schema or sync format refuses, and those change rarely.

Two learners on one device: each has their own folder and their own `.etta-sync/`. In a chat, each learner's working copy is the folder `<sandbox working folder>/etta-records/<record id>` itself (a new learner's copy, made by `init` before the record id exists, is `etta-records/new`), so `open --root <sandbox working folder>/etta-records` finds each one among its subfolders (`store._candidate_folders` looks at the root, `root/Etta` and one level of subfolders) and asks which learner, as today. Two learners in one Claude account share one record artifact, with two directory entries.

## 5. Engine commands

### 5.1 One loop: `sync next`

All sync work goes through `ETTA sync next`, which keeps its place in `step.json` and prints one step. Each read or write step is built in two forms, the operation described generically and the exact tool and arguments for Claude Code, and each surface is printed one of them (`step.json` keeps the whole step). The whole step:

```
{"step": "read", "op": "list" | "query" | "get", "artifact": "<slug>",
 "collection": "etta/<record id>/p", "where": [["pid", "in", [...]]], "path": "...", "save_to_file": true,
 "code_tool": "db_list", "code_args": {...},
 "then": "sync next --saved <the file the read saved>"}
{"step": "write", "op": "write", "artifact": "<slug>",
 "documents": [{"path": "...", "from_file": "/abs/path", "expect_version": 3 | "new"}], "retry_key": "etta_...",
 "code_tool": "db_write_files", "code_args": {...},
 "then": "sync next --wrote <the version the reply gives for etta/.../p/head>",
 "if_refused": "sync next --refused \"<first line of the error>\"", "if_no_reply": "sync next --lost"}
{"step": "wait", "seconds": 30, "then": "sync next"}
{"step": "say", "text": "...", "then": "sync next"}
{"step": "ready"}
```

- **In Claude Code** the tutor calls `code_tool` with `code_args` exactly as printed (`file_path`, `ifVersion`, `idempotencyKey`, `as_file: true`, `limit: 1000`, `where` as objects, nulls left out), and the generic fields that say the same thing (`documents`, `retry_key`, `collection`, `where`, `limit`, `path`, `cursor`, `save_to_file`) are not printed: on a save they were about two fifths of the step. **In a claude.ai chat** the step is printed without `code_tool` and `code_args`, and the tutor makes the same operation with the chat's artifact tool: `references/sync.md` says, in generic terms, how to ask for a read saved to a file and a write from files with expected versions and the retry key. When the probe settles the chat tool's exact form, the engine can print `chat_args` too; that is a small later change, not a dependency.
- **Pages:** when a read's reply has a cursor, `--saved F --cursor C`, and the next step is the next page.
- **Writes are confirmed, never assumed.** `--wrote N` is accepted only if N is the version the engine expects for the head; any other number, `--lost` twice, or a missing outcome makes the next step a head read, and the engine decides from the head itself (7.1). No command marks a save done without evidence.
- **A save of several calls names each call.** Every new slot is at version 1, so in such a save the number alone cannot tell one call's report from another's. Each of its write steps prints `--wrote <version> --call <mark>` (the mark is the end of the call's retry key), and a report is taken only for the call in flight: the same report run twice prints the call in flight again and never counts as that call's; a report without its mark is a usage error. A report still cannot prove that its write was made, and the head proves only the commit call. So when a save of several calls is recorded, `ready` carries `"next": "sync verify"`: the full listing shows whether every call reached the record, and a part that did not arrive is repaired from the folder while the folder is still there. The listing holds the head and the slots, not the directory entry, and where a call takes one document only, a first save writes the entry in a call of its own. So `sync verify` reads the entry as well, one more read a check, and writes one that is missing (create-only) in a write step of its own. That step names `sync verify` for every outcome: the next check reads the entry again, and a report is never taken for it. A check that found no entry does not say the record passed, and when the check before it already printed the write, it says that the entry could not be added instead of printing the write again. A save of one call is unchanged.
- **Refusals are classified** from their first line: a version conflict (another device saved), too large or too many documents (the plan is split smaller and the limit kept), rate (`wait`, then a fresh plan), store full, no access, or unknown (the head is read and the learner told plainly).
- `--start [--surface code|chat] [--slug S] [--root DIR]` begins a sitting. On a linked folder: read the head, load what changed, warn about another device if needed, then `ready`. With `--slug` and `--root` and no working copy yet: list `etta` to find the learners, ask which one if there are several (each named with the day they started, because the entry keeps the name the record was first saved with), then load the whole record into `<root>/<record id>`.
- `--check` settles a plan whose outcome is unknown by reading the head. A `--start` on a folder with an unknown outcome settles that first.
- `--closing` saves anything left (charts, a dashboard) and marks the sitting closed. A closing save that has to be planned again (the store refused a call, or another device saved first and this sitting was replayed on top) is still a closing save: the head it writes marks the sitting closed.

The state machine does internally what earlier drafts made separate commands: loading, confirming a save, recovering from a refusal, setting a sitting aside, replacing the folder's files with the newer record, replaying, and saving the result. Unsaved work is replaced only after its set-aside copy has been written and checked; there is no flag for it.

### 5.2 Which replies carry a save

When the folder is linked, every command that records a change adds `"sync": {"step": ...}`: the write step of a plan already built. On every device, not only on phones. Recorded changes: `quiz record`, `quiz amend`, `lesson done`, `lesson notes` (from 1.16: a corrected page is saved as an event of its own, `lesson_notes`), `project record`, `note`, `set`, placement results, `import`, and `open` when it records a curriculum upgrade.

`quiz new`, `quiz submit`, `quiz discard`, `lesson start`, `project brief`, `chart` and `dashboard` add `"sync": "later"`. They are steps toward a recorded change, and their files go with the next save. If a chat's sandbox is lost in the middle of a quiz, the questions and the learner's answers are still in the conversation, and the tutor issues the quiz again (6.5); a computer folder keeps them anyway.

While a save's outcome is unknown, replies carry `"sync": {"then": "sync next --check"}` instead of a new plan. While a sitting set aside has not been replayed yet (a sync stopped between taking the newer record and adding the sitting back), a recorded change carries `"sync": {"then": "sync next"}`: a save planned there would take the place of the job that still owes the replay and end in `ready` with the sitting waiting. An unlinked folder's replies carry no `sync` field.

### 5.3 Saved files

As both surfaces were seen to write them: one JSON object per line with `id`, `data`, `version` and `updatedAt`. The parser takes lines that parse to an object with `id` and `data` (using the last segment of `id`), skips and counts other lines, accepts a single object, tolerates a byte-order mark and Windows line endings, and treats `tooLarge` without `data` as `E_SYNC_TOO_LARGE` (a document too large to come back in a listing), naming the document so it can be read alone. Once a file is fully used, the engine tries to delete it if every line it used belonged to this record, and reports `inputs_removed` or `inputs_kept` with the reason. Deletion is best effort (a desktop sandbox may forbid it) and never fails the step.

### 5.4 Other commands

| Command | What it does |
|---|---|
| `sync status` | linked or not, the record's name and link, base generation, unsaved work (work recorded into a part not held included), an unknown outcome, files kept on this device only, store use against 100 MB and 25,000 documents, head size, how many replays this record has needed, the newest complete export in this folder, whether the monthly offer of a whole copy is due |
| `sync page --name-file F` | writes `.etta-sync/out/record-page.html` and prints the title, description and capabilities to declare |
| `sync link --slug S (--new \| --record R) [--choose combine\|keep-shared\|keep-folder]` | links this folder, or with `--home` on an empty folder creates it from the record (1.3, 1.4) |
| `sync unlink` | saves first if it can, then removes `.etta-sync/` and keeps the folder; says what the shared record lacks if the save could not be made. A set-aside sitting is never dropped with `.etta-sync/`: it goes into a sitting file or, failing that, its folder is moved to `exports/` (`kept_aside`). A folder whose `link.json` is damaged is cleared the same way as one that has none (set-aside work kept first; `link_unreadable` in the reply): every other sync command refuses such a folder, and the refusal names this command. A `link.json` from a newer Etta is refused, with nothing removed |
| `sync sitting-file` | writes `exports/etta-sitting-<date>.zip` with the work not yet in the store (8.2) |
| `sync adopt --file F` | brings a sitting file, or an export of the same learner, onto the shared record (7.4). `--same-learner`, only after the learner has said so, takes a sitting file that goes on from an event this folder's history does not hold (2.1) |
| `sync verify` | full listing, then a read of the learner's directory entry; checks every part, and the history's numbering against the head's last change; lists stray documents for adoption by the next commit; writes a directory entry that is missing; prints a repair plan for any damaged part this folder holds intact (new slots, recorded versions, no version assumed) |

Changes to existing commands, on a linked folder only: `open` and `status` gain `sync`: `{"linked", "unsaved", "unknown_outcome"}`. A sitting still set aside counts as unsaved, and `sync status` warns of it.

The prototype's `replay_quizzes.py` becomes `ettalib/replay.py`, running the engine's functions in-process. `fake_store.py` becomes the test helper of section 11.

## 6. The tutor's protocol

`SKILL.md` gains about 1 KB: how to tell which arrangement applies, the loop, the save rule, and when to read `references/sync.md` (new; read on first use and whenever a step says so). Since version 1.15 the notes are three files, so that a sitting reads only what it needs: `references/sync.md` holds what every sitting with a shared record needs (the arrangements, the loop, saving, finding the record, the monthly copy), `references/sync-moves.md` creating a record and the moves between arrangements, and `references/sync-problems.md` the problems of 6.5 and the other sync commands.

### 6.1 Which arrangement applies

| Situation | Use |
|---|---|
| A found folder without `.etta-sync/link.json` | Folder only, as today. Mention the shared record only if the learner asks about a phone or another device |
| A found folder with a link, and the artifact tools work here | Both: `sync next --start` before trusting `open`'s plan |
| A found folder with a link, but this surface has no artifact tools (perhaps Cowork; 10) | Teach and record on the folder as today. The engine reports unsaved work; the next sitting on a surface with the tools saves it, or replays it if another device saved meanwhile. At most once a sitting: "Today's work is saved on this computer; it will join your shared record next time you study in Claude Code." |
| No folder (a phone or web chat, a cloud session) and the artifact tools work | Shared only: find the record (6.2); if there is none and the learner confirms they are new or brings an export, create it |
| No folder, and the artifact tools are missing or refuse (for example no paid plan) | Trial mode, as today; say plainly that progress is kept only in the export file |

The tutor does not guess the learner's plan; it tries the tools, and a refusal decides.

### 6.2 First use and finding the record again

**Creating a shared record:**

1. `sync page --name-file <file>`; publish the page with the title "Etta learner record" and the given description; declare `{"db": {"rules": [{"path": "etta", "read": "owner", "write": "owner"}]}}`.
2. Tell the learner in two sentences: the record now lives in a private page in their Claude account that nobody else can open; deleting that page deletes the record. Give them its link and suggest keeping it (below).
3. `sync link --slug <slug> --new` in the learner's folder (move 1) or, for a new learner in a chat, in a working copy made with `init --home <sandbox working folder>/etta-records/new`; then the `sync next` loop.

This works in Claude Code today. Whether a phone chat can create and declare a page is the probe's first question. If it cannot, a learner with only a phone creates the record once in a browser chat on any computer, if that can, or in Claude Code; otherwise they stay in trial mode. The instructions say this plainly rather than promise more.

**A new chat finding the record.** This never depends on search:

1. The record's link, if the conversation, the Project's instructions or a linked folder's `sync status` gives it.
2. Where the tool can search the learner's own artifacts by title (Claude Code's `list_artifacts`), search "Etta learner record" and keep only results marked as the learner's own.
3. Otherwise ask once: "Do you have your Etta record link? It's the page called 'Etta learner record' in your artifacts." Suggest keeping it in the Project's instructions ("My Etta record: <link>").
4. With a candidate, list `etta` (a few small entries) to confirm it is an Etta record and choose the learner by name.
5. **Never create a record without asking.** If none is found, ask "Have you used Etta before, on any device?" first; create one only when the learner says they have not, or chooses to start afresh. The record id from `created_at` also stops a second record for the same learner.

### 6.3 Every sitting

1. **Load** (shared only, or both): `ETTA sync next --start ...`, then follow the steps until `ready`. A fresh chat may say "Loading your record…" when the load takes more than a few calls.
2. `open` and teach as today.
3. **Save:** when a reply carries a `sync` step, make the write and run its `then` in the same turn, then give the learner the result (the score, the feedback) in the message that ends the turn. On some hosts text written between tool calls never reaches the learner, so a result given before the save could be lost. Save nothing when the reply says `later`.
4. At the end of a sitting, if `open`'s status shows unsaved work, `sync next --closing`.
5. Say nothing about saving when it works.

### 6.4 Cost

All sync metadata, estimated from the prototype's measured replies: about 1,000 characters of fixed notice per saved read, about 300 per write reply, about 300 per cursor, plus the printed step and the call.

| | Tokens |
|---|---|
| Finding the record in a new chat | about 500 |
| Fresh load after one heavy year (5 or 6 listing calls) | about 2,500 to 3,000 |
| Fresh load after three heavy years (about 16 calls) | about 8,000 |
| Load on a computer that kept its folder | about 500 to 1,000 |
| One save: the step in the reply, the call, its reply, the confirmation | about 600 |
| `SKILL.md` growth, read every sitting | about 250 |
| Phone sitting after one heavy year, typical (3 quizzes and a lesson: 4 saves) | about 6,000 |
| The same, heavy (5.8 quizzes, a lesson, a note: about 8 saves) | about 8,500 |
| The same two, after three heavy years | about 11,000 and 13,500 |
| Computer sitting with both arrangements, typical and heavy | about 3,500 and 6,000 |
| Folder only | none |

A sitting's engine replies cost 7,000 to 9,000 tokens today, so a phone sitting adds about three quarters to the whole of that, and more as the record grows until the lean load is built; the whole conversation (lesson and quiz text) is larger, so the share of the total is smaller (not measured). Each save also adds a write and the report of its outcome before the learner is given the result (6.3); how long that takes on a phone and in Claude Code has not been measured. Saving only at the end of a sitting would cut the save cost to one call, but a chat's sandbox can vanish at any time and phone chats are usually abandoned rather than closed, so the record would often lose a whole sitting.

### 6.5 When something goes wrong

Every message says exactly what was and was not saved.

| What happens | What the tutor does | What the learner is told |
|---|---|---|
| A write is refused | `if_refused`, then the steps | Only what the steps' `say` gives |
| ...because another device saved first | The engine reads the head, sets this sitting aside, loads the newer record, replays, saves (7.1) | "Your other device saved some work after this chat started, so I've added today's work on top of it: [what was carried]. [What could not be carried, and what to redo.]" |
| A reply is lost, or the chat was interrupted mid-save | `if_no_reply` (or `sync next --check` in a new turn): an immediate resend with the same key, then a head read decides | Nothing, unless work was lost |
| A save of several calls stopped partway | `sync next`; it resumes or plans again. The record was never locked | Nothing |
| Rate limit | The `wait` step, then a fresh plan | Nothing |
| A part fails its check on load | `sync next` reads once more (a save may have landed between reads). A failed core: the newest kept core is loaded and the history since it replayed. With no sound kept core, a marker is loaded and the engine rebuilds the plan and progress from the history; a whole load first opens the staged copy to make sure the history can do that, and when it cannot (no history part passed, or the oldest is missing) the load stops with `E_SYNC_DAMAGED` and nothing applied, naming the repair: `sync verify` on a computer whose folder holds the record. The quiz in progress travels in the core and nowhere else, so a core repaired this way comes without it: when the history shows a quiz still in progress, the device that made the repair says that the device the quiz was started on may still hold it, and that device, at its next load, keeps its own quiz file (the record has none, and no event in the history ends the quiz) and saves it back. A quiz another device recorded, dropped or let expire is removed as before. Another failed part: loaded without it; its key is marked "not held" in `base.json`, saves leave its entry untouched, and `export` names it in `left_out`. Work this device then records into such a part (a change's history line, in a week of the history that is not held) is carried by no save: `sync status` lists the part in `held_back`, counts it as unsaved and warns that the work is in this folder only. A check on any device then finds the history short of the record's last change, or with a gap, and says so instead of saying only that every part passed. A computer whose folder holds those files intact repairs it with `sync verify`. Nothing in the record tells that computer of the damage, so the device that finds it says where the repair can be made: in the words on load (a chat's working copy, or a first load), in the `sync status` warning for the part not held, and in `sync verify`'s words when the part cannot be repaired from there | "One part of your saved record didn't pass its check: [which: for example, the quiz records from the week of December 15]. Everything else is loaded. [In a chat or on a first load: If you also keep Etta in a folder on a computer, open Etta there and ask it to check your shared record: it can repair this from that folder's own copy.] [If it matters today: what we can't do.]" |
| A quiz record in the folder can no longer be read (cut short or damaged), and the record holds another copy of it | The save leaves that week's quiz records out, so the record's copy stays; nothing in the folder is changed. `sync status` lists the week in `kept_shared`, counts it as unsaved and warns, naming the file; `doctor` reports the file with the way to repair it. Once the file reads again or is removed, the week is saved as usual. A damaged file that is the very copy the record holds keeps nothing back | The `sync status` warning, passed on |
| The store is full, or refuses a call for size | `sync sitting-file`, offer the file. On a computer the folder still holds the work | Phone: "Today's work is not saved to your record yet. Please download this file now so nothing is lost; next time I can add it back." Computer: "Today's work is saved in your Etta folder on this computer, but your shared record is full, so it isn't on your other devices yet." |
| The sandbox was reset during the chat (no working copy, or a write's file is missing) | `sync next --start` again: reload from the store. Work since the last confirmed save is gone from the sandbox; an unfinished quiz is issued again from the questions in the conversation, and a quiz recorded after the last save is re-entered from the conversation (same questions, the learner's answers, the tutor's judgments) | "This chat's workspace was reset. Your record is safe up to [the last saved item]; I've [re-entered or re-issued] [what]." |
| `E_SYNC_NEWER_FORMAT` or `E_NEWER_SCHEMA` (the record was saved by a newer Etta) | Stop using the record on this device | "Your record was last saved by a newer version of Etta than the one in this chat, so I can't open it here. To fix it, update the Etta skill: [in Claude Code, the plugin update; in claude.ai, upload the new skill file in Claude's settings, from a computer browser or the desktop app]. Until then I can explain topics and practice with you, but I can't see your plan or save anything." |
| `E_OLDER_SCHEMA` (1.15: the record was last saved in a data format this Etta no longer reads) | Stop; do not link, load or save. If the learner agrees, start a new record in a new folder and give it a shared record of its own | The error's `say` |
| `E_SYNC_WRONG_RECORD` | Stop; check which learner this folder belongs to | "This folder belongs to a different learner's record, so I haven't touched either." |

## 7. Two devices, and work brought back later

### 7.1 Replay onto the newer record

The engine cannot merge two sittings' states: spaced-repetition updates depend on order, and appending one log to another duplicates sequence numbers (the prototype proved both). It replays the set-aside sitting's own actions, in their original order, on top of the newer record.

**When.** A chat replays at once, because its working copy can vanish. A computer folder keeps its unsaved sitting, so if it could not save (no tools on that surface, the store unreachable, the learner closed the session), the replay happens at the start of its next sitting with the tools, however much later.

**What is set aside.** The engine finds the **common point**: the newest sequence number at which the folder's history and the store's history hold the identical event line, with no earlier number at which both hold different lines (an identical line proves nothing about the lines before it, so where the two histories differ earlier, the point falls back to the newest shared number before the first difference). It checks the head's `chain` (30 heads) against this folder's history first; if nothing matches there, it compares with the store's `log` parts, which a whole load already holds. It sets aside every event of the folder after the common point, the pending quiz, the learner-written files changed since the common point's time, and the old `state.json` for reference. It does not trust `base.json`: if a save was wrongly confirmed, the store's chain does not contain that plan's id, so the common point falls before it and nothing is lost.

**The origin of an event.** Every history event carries `origin`, an id for the action it records, after `engine`. `store.commit` makes it from where the event was written, the event's `seq` and its time, as `d4k9x2m7pq-41-20261221T150000Z`. Where it was written is this device's id in a linked folder (the `device` of `link.json`; every device and every chat has its own) and the state's `folder` in a folder kept on its own (`f` and the time its record was started there, by `init` or by an import). The id is worked out, not drawn, so the same commands at the same times write the same record. It stays with the event wherever its line is copied, and an event replayed onto another record takes the origin of the event it repeats (`store.replay_origin`); the events of a replayed quiz also carry `replayed_quiz`, the id the quiz had in the sitting it came from, because a quiz started again gets a new quiz id. One limit is known: two folders that are not linked and hold copies of one record made by hand (not by an import) share the first part, so their events have one origin when they are saved at the same sequence number in the same second.

**Before replaying,** every set-aside event already present in the newer record is dropped. The record holds an event when it holds an event of the same type with the same origin, and by nothing else: not by the time, the quiz id, the topic or the questions. So the very line is found where the sitting did land, and the replayed event is found where the sitting was replayed before, under its new time and its new quiz id; and two devices that do the same kind of thing in the same second (finish one quiz with different answers, correct one quiz, review one project, teach one lesson) have done two things, which are both replayed in their turn. Two kinds of event are also dropped for what they say: a setting when that is still the newer record's value, and a note or a preference whose text the newer record was told since the common point and still keeps. The record keeps only its newest few of each (five preferences, twelve notes), so the text is looked for in the learner's profile as it stands when the step's turn comes, after the sitting's earlier steps, and not in the events alone. When the record no longer keeps it, the original times decide: said in the sitting before the record last heard it, the record heard it later and newer ones have pushed it out since, and an old sitting does not bring it back above them; said after, it is something the learner asked for again once the record had let it go, and it is added, as the newest, unless the entry it would push out of a full list was itself said after it (by the times things were said it is then not among the newest the record keeps). A preference pushed out by one that is added is named. An action that was added is found by its origin when the same sitting is replayed a second time, and is never added again. An action that was judged already there wrote no event, so it is not found that way: it is judged again, by the same rules, of the record as it then stands. Those rules are written so that the second judgment ends as the first did in the cases known: a note or a preference the record kept the first time, and newer ones have pushed out since, is left, because each of those was said after it. Three cases are not covered. A correction of a lesson page that was already there word for word leaves no event, and when the page has been corrected again since, the old text is put beside the new one and said. So is one whose replay stopped after the sitting's lesson and lost its progress file. And a preference pushed out since by a mix of requests made before and after the sitting said it is added the second time, as the times say it should have been the first. A value the newer record held and has since changed is not a match: that setting was changed on both devices, and the later change stands. And once an earlier step of the same sitting is going to change a setting, a later step on that setting is matched only as the very same change, never by the newer record's value: the record will not hold that value when the step's turn comes, so both steps are replayed in order and the sitting's last change stands. So a sitting that did land is never replayed onto itself.

| Event | Replayed by | Carried? |
|---|---|---|
| `quiz_record` (with its `quiz_new` and `quiz_submit`) | Same questions, the learner's answers, the tutor's judgments (with the marks that change what an answer counts for, `set_aside` and `not_transfer`, as the first grading gave them), through `quiz new`, `submit` and `record`. The judgments are what `quizlog.first_judgments` gives for the set-aside record, and the replay hands that to `quizflow.record` whole and unchanged (`replay._do_quiz_record`): beside `judgments` it may hold `key_credited`, the answers the key credited at first grading under an earlier checker, which `quiz record` credits again in a replay and nowhere else (QUIZ-CORRECTIONS.md, section 12) | Yes, unless the engine refuses it: a mixed or milestone sheet whose reviews the other device already took (`E_NOT_ENOUGH_DUE`), or a test-out over its daily limit |
| A quiz in progress (sealed, not recorded) | `quiz new` with the same questions from the set-aside pending file, then `submit` if answers were in. The record's own quiz in progress is used in place of a new one only when it is that very quiz: it has the id the quiz is known by there (the same id for a quiz both records held open at the common point; otherwise the id an event of the quiz, found by its origin or by `replayed_quiz`, gives it) and it holds the same questions in the same order. The questions' fingerprint decides nothing: the same prompts in another order, or with other keys, are another quiz | Yes, unless a question now repeats one the other device asked, or the record holds another quiz open (`E_QUIZ_PENDING`: the quiz is named, and its files are kept). Only what the sitting itself did is carried: a quiz that both records held open at the common point, and that the sitting did not start, save to or submit after it, is left as the newer record has it (answered again, saved to or discarded there), and nothing is said. Where the newer record still holds that quiz open, only the answers the sitting saved since are put in. The one exception: when history lines after the common point could not be read, one of them may have been a save or a submit, so the whole copy set aside is used, as for a quiz the newer record does not know |
| `quiz_discard` | `quiz discard`, only for a quiz the newer record still holds open and unanswered, and only when the other device has done nothing with that quiz since the common point | Yes, without a word, so that the quiz the sitting took in its place can be started. Any other discarded or expired quiz carries nothing |
| `quiz_amend` | `quiz amend` on the same quiz in the newer record (the replayed quiz, or one recorded before the sitting), with the changes the event committed as the tutor sent them (`docs/design/QUIZ-CORRECTIONS.md`), for the questions the record there does not already hold corrected | Yes. A question the other device had already corrected in another way (on another basis, or to another score, as when both devices regraded one answer differently) keeps the other device's correction. The replay names that question: as not carried when it was the whole correction, and beside what was added when the rest of the correction was. It is named once: when the same sitting is replayed again, the replayed event is found by its origin, although it holds only the part that was added, and nothing more is said |
| `quiz_relabel` | `quiz amend` with the relabel the event committed, as a step of its own. Its quiz is replayed under the mistake's first label, so the relabel leaves what it left on the first device | Yes: the `quiz_relabel` event, the first label and the reason in the quiz record and its report, and the rule that a mistake is relabeled once. A relabel of a quiz from before the sitting is added to that quiz in the same way. A mistake the other device had already relabeled in another way keeps that label, and is named. A mistake the record there has since marked right has no label to change: it is left out of the relabel and named, and the other mistakes of that relabel are relabeled (`quizflow.relabel_blocked` is the rule; `quiz amend` itself still refuses such a command whole) |
| `lesson_start`, `lesson_done` | The same commands with the set-aside notes, rungs and strategy, and without the prerequisites where the learner began the lesson without them (`skipped_prerequisites`) | Yes; XP is never granted twice. When the newer record has a page of its own for the lesson, both pages are kept, its own first; when one of the two holds the whole of the other, the longer one is kept, so a page that is only part of the saved one never replaces it. A lesson taught again without notes writes no page, and the page the folder had is set aside with the lesson all the same; kept beside the newer record's page, it would put back a text the other device replaced. So the page goes with the last lesson finished on the concept whose event does not say that it wrote none: from 1.16 a `lesson_done` holds `"notes": ""` when it wrote no page (`lessons.done`, `replay._mark_describing`), and where every such event of the sitting says so, no page is brought, whatever the newer record's page is. A `lesson_done` written by 1.15.0 has no `notes`, also when it wrote a page, so for it the bytes are asked: a page set aside that is, byte for byte, one the newer record's own correction replaced (the `was` of a `lesson_notes` event there since the common point) is not brought (`replay._page_replaced_here`). For such an event, where the other device changed its page by teaching the lesson again, or corrected it under 1.15.0, no event names the page it replaced, and both pages are kept as before |
| `lesson_notes` (a lesson page corrected) | `lesson notes` with the page set aside, which is the last one the sitting wrote (`replay._do_lesson_notes`). The event names the page's bytes before the correction (`was`) and after it (`now`), and the replay compares them with the page the newer record has. The corrected text replaces that page when it is the one the correction replaced (also when the correction only took something out of it) or when the lesson has no page there. It is written under the day the lesson has in that record, with the day of the replay as the day it was corrected | Yes, as one `lesson_notes` event with the origin of the sitting's: no lesson, XP or streak. A page that is already the corrected one (the same bytes, or the same text under another date) is left as it is and nothing is said. The page set aside is the last one the sitting wrote, so it is brought once in a replay, by the first step that needs it: the sitting's lesson, or its first correction. (A lesson that leaves the record's longer page as it is has not brought it: a correction after it may have taken text out, and is then kept beside that page.) Each later correction leaves the text as it is and saves its own event without a word (`replay._page_brought`, C455), so that every correction is found by its origin when the sitting is brought back, however long the sitting has become since and whatever the page has: only a correction made after the last replay is still to do. Until C455 a correction that followed its lesson left no event, and one made after the lesson had been replayed was taken for it and dropped. When the newer record's page is anything else, each device changed the page: both versions are kept on it, the record's own first, and the learner is told: "your record had another version of the page, so it now holds both, the record's own first" (until C455 the words were that both devices had changed it, which is not so when the other version came from an earlier copy of this same sitting). That holds also when one version has the whole of the other in it. A sentence that one device took out is still in the longer text, so "the longer one is the page" kept a removed sentence, or put one back, with no word said; the replay cannot tell an addition from a removal, because the event names the earlier page by its digest only. The cost is a page that can say one thing twice, which the tutor is told to read and write again (`references/engine.md`). A correction for a lesson the newer record does not hold as finished is named as not added, and its page is copied with the sitting's other files where the record has none; when the sitting's own lesson was just named as not added, nothing more is said |
| `note`, `preference` | `note` (a preference with `--preference`) | Yes, unless the newer record was told the same since the common point and still keeps it, or was told it later than the sitting and has let it go since (above) |
| `setting` | `set` with the same value, stored by the function `set` stores through (`settings.apply`); a setting both devices changed is named, and so is a fixed offset that `set` would refuse because a time zone on the newer record decides the local day | Yes |
| `project_record` | `project record` with the evaluation now kept beside the feedback (`projects/<id>/evaluation-<date>.json`) | Yes |
| `placement`, `placement_skip`, `import`, `rebuild` | Not replayed | No; named |
| `request` (what the learner asked to do next) | Not replayed: adding a request is a rule of the `next` command | No; named, so the learner can ask again, unless the sitting itself met or cleared the request later or the newer record holds the same one. A request leaves the list in the save of the command that met it (its lesson started or finished, the quiz that met it recorded), and the replay reads the list each of the sitting's saves left. `requests_cleared` carries nothing and is not named |
| Charts and other learner files | Copied where the new record lacks them | Yes |

**Both devices acted on one open quiz.** When a quiz was open on both records at the common point and each device then did something with it, the rule is: what the set-aside sitting did is put on top of what the newer record holds, whichever of the two happened later.

- Both saved an answer to the same question: the sitting's answer replaces the record's. Answers the other device saved to other questions stay.
- Both put their answers in: the sitting's answers replace the ones put in on the other device, and if the sitting also recorded the quiz, it is graded with the sitting's answers.
- The sitting put its answers in and the other device saved an answer: the sitting's answers go in, over the saved one. When the two differ for that question, the reply says "Your record had a different answer saved to q1; the ones from this device replaced it".
- The same sitting brought back a second time (from its sitting file, or after its progress file was lost) after the learner changed a saved answer on the record: the sitting's answer is put back.
- The other device recorded the quiz: its result stands. When the sitting recorded the quiz too, that is a second attempt, which the engine refuses as a repeat (`E_STALE_QUIZ`): it is named as not carried, its files are kept, and a correction the sitting made to its own attempt is not put on the other attempt. When the sitting only put answers in or saved one, they are dropped, and named as not added unless they are the very answers the quiz was graded with: "The answers this device had for the review of Variables and Expressions you were in the middle of were not added: your other device had already finished that quiz, and it stands as it was graded there."
- The other device put its answers in and the sitting only saved an answer: the answers put in stand, and the saved answer is named as not added.

This is a decision, not an accident of the code: the sitting's side wins without comparing times, because the replay puts work back in the order of the sitting and does not weigh one answer against another. In each of the first four cases the reply says what was replaced (`replay._note_replaced`): "Your record had a different answer saved to q1; the one this device had saved replaced it", or "Your record had other answers put in for it; the ones from this device replaced them". It says so only of what the other device did since the common point (`replay._done_there`): an answer the record held from before, which this sitting itself changed, replaced nothing of another device's, and nothing is said of it. `tests/test_sync_replay.py` (`OpenQuizOnBothTest`, `OneQuizFinishedOnBothTest`) pins every case.

**Resumable.** Replay keeps its progress in `aside/<time>/replay.json`; if the turn or the session is interrupted, `sync next` continues from the next event. A step that was running when the call stopped is looked for in the record by its origin: if its event is there, it landed. A corrected lesson page is written before its event is saved, so the step first keeps what the record's page was; run again, it saves the event a step that ran through would have saved, and adds no text twice. A quiz opened again has landed only when the answers saved partway are in it as well; otherwise the step is run again and puts them in. A correction or a relabel counts as replayed only when the quiz's record file shows it: `quiz amend` saves the event first and writes the file after, so when a call stops between the two, the next call sends the change again and `quiz amend` only writes the file. A change to a quiz that has another change waiting for its file in this way (one the replay did not make) is named as not carried, in words for the learner; `doctor` lists that quiz under `quiz_files_behind`.

**Times.** Each replayed event is stamped at the later of its original time and one minute after the newest event of the new record (`REPLAY_GAP_SECONDS`), and carries `replayed_from` with the original time. A sitting from an earlier day is replayed under today's date, stamped no earlier than the time of the replay. Streak credit for the earlier day is not recreated, and the day streak the set-aside device had counted is not carried over. `say` says so plainly, with the streak as the record now has it: "The work from December 21 is recorded under December 24, the day it was added here, so December 21 does not count as a study day. The day streak this device had was not carried over: your streak restarts, and stands at 1 day." When the record's own study days lead up to the day the work was added, the last part reads "your streak is counted from the days in this record alone, and stands at 3 days"; when no streak is running on that day (the work added was not study, and the record's last study day is more than a day back), it reads "your streak starts again the next time you study". The streak is given as it stands on the day of the replay (`gamify.current_streak`), not as it was last stored. The streak is not repaired. Mastery, schedules and XP are worked out by the engine from the combined order; nothing is invented.

**Nothing is dated after today by the replay.** Where the stamp above would fall on a later local day than today's (a replay a few minutes before midnight, where the minutes between events run past it), the minute is left out and the event is stamped at the latest of its original time, the newest event and the time of the replay. Several events may then share a second. That is safe because the replay tells no two events apart by their time: their order is their sequence numbers', a step cut short is found again by its origin, and a quiz id that a recorded quiz already has gets a number after it (`quizflow._new_quiz_id`). One reader in the engine does go by the time in a quiz's id, the list of a day's quizzes (`store.quiz_ids_on`, which `status` reads for what was done today and for the mastery each topic started the day with). It puts the quizzes opened in one second in the order of their recording events' sequence numbers and, where the history does not name them, by the number after the id, read as a number (`store.quiz_id_order`). It used to go by the file names, where `...-trig_001-2.json` comes before `...-trig_001.json`, so a review and its retry replayed in one second were listed retry first and the day's starting mastery was the one from after the review. Two cases are left where a replayed event is dated after today, and in neither does the replay make the date up. When the newest event of the new record is itself dated after today (a device whose clock ran ahead), every replayed event is stamped at that event's time: the history stays in order, no earlier date is invented, and the stamps do not move further ahead. `say` then reads "recorded under December 24, the date of the newest work this record already held" in place of "the day it was added here". And an event whose own original time is after today keeps that time, since no event is stamped before its own time. The work that follows it in the sitting is then stamped no earlier than it, so work from an earlier day (the device's clock ran ahead and was then put right) is recorded under a date that the sitting itself brought and the record never held. The replay keeps the newest time the record knew of before it began (`newest_before` in `replay.json`), and where the date is not that one `say` reads "recorded under December 26, the date this device gave to earlier work in that sitting". The days in the sentence are the local dates the record holds for the work, put into words as they are (`replay._moved`), with the year for a day outside the year the work is recorded under.

### 7.2 Merges without replay

When the other device changed only keys this device did not change, and at most one side changed the core, both are taken without replay (for example the other device only drew a chart).

### 7.3 Presence

The head's `open` field costs nothing extra. Phone chats are usually abandoned rather than closed, so the warning is narrow: only when another device's last save was within the last 30 minutes and its sitting was not closed, the tutor asks: "Are you still in the middle of a session on your other device? If so, it's best to finish there first." A presence write at load time is not built now; `sync status` counts replays, which will show whether it is needed. So the question is a courtesy and its absence is no assurance: a load writes nothing, and a sitting that has only loaded cannot be seen. Two chats that both load before either saves are asked nothing; what protects the record then is that the second save is refused whole and that sitting's work is replayed on top of the first (7.1).

### 7.4 Bringing work back

- **A sitting file** (8.2): `sync adopt --file F` puts the work into `aside/` and replays it as in 7.1. Before anything is written it looks in the folder's history for the event line the file goes on from; when the line is not there it stops with nothing written: the tutor loads the record again and repeats the command and, if it stops again, asks the learner whether the file is theirs; `--same-learner` takes the file after a yes (2.1).
- **An export of the same learner**, or a folder relinked after studying on both sides: handled as joining (1.4): fast-forward when one history extends the other, otherwise the learner chooses, and combining replays.
- A different learner's file is refused (`E_SYNC_WRONG_RECORD`), whatever is said: a file whose `created_at` is not the folder's is never taken, with `--same-learner` or without.

## 8. Export, sitting file and the copy outside Claude

### 8.1 The export

Today `export` caps the file at 16 MiB and, after a heavy year, left out 924 of 1,449 quiz records. The fix: `exports/etta-export-<date>.zip` (export version 4), written with Python's `zipfile` and DEFLATE. `transfer.export_zip(home, path) -> reply` is the function the sync commands call for the before-link copies of 1.3.

- **Contents:** `etta-export.json` (app, kind, version, export time, the learner's `created_at` and name, counts, each member's size, SHA-256 and modification time in nanoseconds), then every file the store would carry, chosen by the same `part_key` rule (so `pending/` and `other` files are included), under their own paths.
- **Modification times** are restored from `etta-export.json`, not from the zip's own two-second, local-time stamps.
- **Left out:** `backups/`, `exports/`, `.etta-sync/`, anything beyond the `other` and project limits, any key marked "not held" (6.5), a file or folder whose name cannot be carried (it holds a backslash, which a path reads as a separator, or is not valid UTF-8 text), and a file the import below would refuse for its size (over 64 MB, or beyond 2 GB in all, the record's own files counted first), all named in `left_out`. The folder walk in `partkeys.py` applies the rule about names, so the shared record leaves the same files on their device.
- **One file may differ from the disk.** Every carried file is copied byte for byte, except that a folder whose state was recovered (`state.json` damaged, missing or behind, so that `store.load` read `state.json.bak`, a daily backup or the history) exports the recovered state as `state.json`, in the bytes the next save would write (`store.snapshot_bytes`), and says so in the reply's `recovered_from`. An import could not read the damaged file, and the folder itself is not changed. The copy made before a join (1.3, 7) is written with `verbatim=True` instead, every file as it is on disk, because the join compares the folder with that copy file by file.
- **Checked before it is written.** The finished zip is put through the import's own check (`check_zip`) in memory. One that would be refused is not written (`E_BAD_EXPORT`), so an export never replaces an earlier one of the same name with a file that cannot be imported.
- **Records the folder lacks** are counted in `left_out` (`missing`, `count`): quiz records named by a concept row (`last_quiz`, `last_testout`, `quiz_ids`) or by a recorded placement (found in the history: the quiz handed in last before the `placement` event), and history entries.
- **No size cap** below the import's own limits. A heavy year is about 13 to 15 MB; three years about 40 MB. Above 25 MB the reply warns that the file is too large to attach to a chat (the limit is 30 MB), so trial mode should not rely on it.
- **Older skills** cannot read a zip (they report a JSON error). Release notes, and the tutor when a learner moves a file between devices, say to update every device first.

Import:

- Recognized by its first bytes. (1.15) Nothing but a zip is read. The reader of the one-file JSON exports (versions 2 and 3, which Etta wrote while it was being developed and no published version did) was removed: a file that does not start as a zip does is refused with `E_BAD_IMPORT` before the folder is looked at, and nothing is changed. An export in an older data format is refused in the dry run with `E_OLDER_SCHEMA`, and nothing is changed.
- A zip is checked before anything is written: every member path against the carried patterns (no absolute paths, no `..`, nothing into `.etta-sync/`), size limits (64 MB a file, 2 GB in all), every SHA-256.
- Only into a fresh home, as today. The fresh home's own files from `init` (its state, marker and the `init` day file) are removed first; the exported files are written verbatim with their recorded times through `store.write_raw`; an `import` event is appended after the exported history's last sequence number. The history is whole, so `rebuild` works. The reply's `imported` counts the record as it loads after the files are written, so changes the exported history holds beyond the exported `state.json` are counted.
- The dry run names the files of no kind Etta keeps (`other_files`: up to 20 paths and how many more), and says so when any is hidden or is a file a program reads as its settings or instructions (`.claude/settings.json`, `CLAUDE.md`). They are carried all the same: the list is there so that an export made by someone else is not applied unseen.
- A file of the learner's own is never overwritten: where the fresh home holds a file that differs from the export's file at the same path, the import is refused (`E_HOME_NOT_EMPTY`, naming the file) before anything is written. The fresh home's own record and its two views are the only files replaced. A home where the learner has said something that the export would replace (a note, a preference or a request) is not fresh for this (`E_HOME_NOT_EMPTY`, C452). A quiz in progress there is part of that record: the dry run reports it (`would_discard_quiz`) so the learner is told first, and the applied reply names it (`discarded_quiz`). The JSON import of versions 2 and 3 refuses a differing file in the same way.

Every export reply carries `complete`, `left_out` with reasons, and a `say` to relay.

### 8.2 The sitting file

`sync sitting-file` writes `exports/etta-sitting-<date>.zip`: the set-aside content of 7.1 (events after the common point, the pending quiz, changed learner files), with the record id, `created_at` and the common point. It is small (tens of KB), so it downloads and attaches easily where a whole export would not. The tutor offers it whenever work cannot reach the store before the chat may end.

### 8.3 A copy outside Claude, on every device

Artifact data is not in the account's data export and is erased with the artifact. So once a month a learner with a shared record is offered "download your whole record": `export` in the working copy, which already holds the whole record, so no extra reads. A chat that has just loaded the record holds no earlier export (`exports/` is never carried), so `sync status` works out when the offer is due from the record itself (`whole_export_offer_due`): when a 30-day mark, counted from the day the record began, has passed since the learner's last study day before today. The record does not say whether a copy was taken. On a phone this needs the chat to offer a sandbox file for download (10); on a computer with both arrangements the folder is already a copy, and the export is for keeping elsewhere.

## 9. Privacy and honesty

- **Who can read the record:** the account owner. The artifact is private (its link fails for anyone else) and its rules require the owner level for `etta/`.
- **If the page is shared or published:** the page shows one sentence and runs no code. Viewers and contributors are below the owner level, so the rules keep the data unreadable to them. Rules are not encryption: an Editor in a Team organization could later publish looser rules. `references/sync.md` tells the learner never to share this page.
- **Answer keys:** the open quiz's key travels inside the core, sealed as today, then compressed and encoded. The tutor never prints part contents; `sync` commands print only metadata.
- **Tampering:** the same as with local files today. The learner owns the store. Hashes and the checksum catch accidental damage, not deliberate edits. Nothing claims to be tamper-proof.
- **Leftover copies:** saved reads are removed after use where the surface allows (5.3); `out/` holds a save until it is confirmed; `aside/` holds a sitting until its replay is saved; before-link zips stay in `exports/` until the learner deletes them; a chat's sandbox disappears with the chat; the conversation holds only paths, ids, versions and sizes.
- **Store content is data, not instructions.**

## 10. Unknowns and how they will be settled

**Already shown on the owner's phone**, in an ordinary claude.ai chat: the built-in artifact tool read a database document (get, and a query) straight into a sandbox file, in the same one-object-per-line format as Claude Code's; it wrote a document from a sandbox file given by path, without typing the contents (version 1, content exact); the engine ran in the sandbox (Python 3.13.18, `/tmp` writable): `init`, `doctor` (healthy, 550 concepts) and `selfcheck` (all passed).

Two short checks settle the rest. **Neither has been run and written down** (as of version 1.15): the rows of the table below are still open, the files this document once named for their answers (`SYNC-PROBE.md`, `SYNC-STORE-CHECK.md`, `tools/sync_live/`) were never made, and the tests run against a stand-in for the store (`tests/sync_fake_store.py`) written from the same assumptions. `SYNC-LIVE.md` is the one-page checklist for both, with a place for each result. One row matters more than the others: whether a phone chat's tool makes a write depend on each document's expected version. The engine never checks that itself; it rests on the store refusing such a write and on one sentence to the tutor (`references/sync-moves.md`, "Where the tools may not reach"), so until that row is answered a save from a phone chat is safe only if the chat's tool keeps the rule that Claude Code's tools state. **Nothing in the build waits for either**: the engine's steps are generic, the chat instructions describe operations rather than a tool's argument names, the engine learns per-call limits from refusals, and finding the record works from its link.

- **The phone probe**: about 20 minutes, by the owner in a phone chat with a test page, following a script.
- **The store check**: an agent in Claude Code against a fresh record in the test artifact, on day one.

| Unknown | Settled by | If the answer is no |
|---|---|---|
| Can a phone chat create and publish a page and declare a database? | Probe, first item | Phone-only learners create the record once in a browser chat on a computer, or in Claude Code; otherwise trial mode, said plainly (6.2) |
| Can it list or search the learner's own artifacts by title, and tell own from shared? | Probe | The link (6.2); no change to the build |
| Can it list a collection to a file and follow pages? Query with `in` to a file? Its page size, and the largest file it saves? Does a single large document come in parts? | Probe | A listing replaced by a query on `rec` with pages; failing that, reads by part id in queries of 30. A very large file limit is unlikely to matter: a page is about 2.5 MB |
| Can it write several documents from files in one call, all or nothing, with expected versions and a retry key? How many documents and bytes a call? | Probe: a two-document write with one stale version must write neither | Fewer documents a call: learned from the refusal (5.1). One document a call: slices first, head last still holds (2.6 covers a stop), about 6 calls a save. Without a retry key: the head is read before any resend (2.5). Without expected versions the shared record is unsafe there, and phone sittings fall back to trial mode |
| Can the chat offer a sandbox file for download, and how large? | Probe | The sitting file and the monthly copy need a computer |
| Is `lzma` in the phone sandbox's Python? | Probe (one line) | The record uses zlib on every device (`sync verify` repacks) |
| Time per call on the phone | Probe | Informs the load-time wording; the lean load (3.2) becomes more urgent if a fresh load passes about a minute |
| How is the claude.ai skill updated, and can it be done from a phone? | Probe | Instructions name the computer route; the skill file is already built by `tools/package.py` (`etta-tutor.skill`) for easy re-upload |
| Deleting documents from a phone | Not needed: the design never deletes (2.6) | |
| How does a write say "create only" (new slots, a first save's head, the directory entry)? | Store check | If there is no create-only form: read first, then write without a version; a race is then caught by the head's expected version on the next save |
| Are refusals remembered under a retry key, and how long do keys live? | Store check: a refused write resent under its key; a key reused after 1 hour and after 24 hours | No design change: keys are reused only for an immediate resend (2.5) |
| Does a whole-document write raise the version by exactly 1, and is a write without `ifVersion` refused when the document exists? | Store check | Recorded versions are corrected through the refusal path of 2.6 |
| Do rules on `etta` cover every path below it? | Store check with `asLevel` `view` and `interact` | A rule per collection level |
| Are reads cached across devices? | Probe and store check | Nothing to change: a stale read leads to a refused save, never an overwrite |
| Do Cowork and desktop Claude Code have the artifact tools, and where are saved reads put? | Test on each | The linked-folder-without-tools row of 6.1 |
| What happens to reading and writing if the plan drops below Pro? | Documentation or support; the owner can test with a second account | If reads stop, the monthly copy (8.3) is the learner's protection; say so at first use |
| Can a deleted artifact be restored? | Documentation; support | Assume not; first use says deleting the page deletes the record |
| Head growth over many years | `sync status` | The packed head of 2.4; after that its index part |
| Store full | `sync status` warns at 80 MB | A second artifact for closed years, designed when a learner reaches 60 MB |

## 11. Tests

This section and section 12 are the plan as it was written before the build, kept as a record. They name files and owners that did not end up that way: `docs/ARCHITECTURE.md` says which module owns what (section 2) and which test files cover the shared record (section 6). The integration run of 11.2 and the phone checks of 11.3 are in `SYNC-LIVE.md`, which has not been run.

### 11.1 Unit tests, grouped by the piece that owns them

`tests/sync_fake_store.py` extends the prototype's `fake_store.py`: versions from 1 rising by 1; writes without a version refused on existing documents; whole-call refusal; limits (262,144 bytes a document, 50 documents and 960 KiB a call, 100 MB and 25,000 documents) and a configurable smaller per-call limit; retry keys returning the first result even when the content differs; `where` with `==`, `>`, `in` (at most 30 values); pages of about 2.5 MB that are not snapshots; saved files in the real format; injected failures (stop after call k, apply but lose the reply, a stale read, quota, rate, `tooLarge`, a reset sandbox). `tests/sync_driver.py` plays the tutor through `sync next`, so the step format itself is tested.

**Pack format** (`tests/test_sync_pack.py`): a generated year's folder packs and unpacks with every file and modification time identical; keys differ whenever content differs (a property test); a week's report part with 200 files stays under 250,000 bytes a document; the head holds only integers and text and its checksum survives a round trip through doubles; every integrity failure is caught (a flipped byte, a missing slice, a wrong checksum, a part from another record); a `loose` part and a deleted-path list are applied last; the zlib fallback without `lzma`.

**Engine changes** (`tests/test_sync_engine.py`): `write_raw` and `remove_raw` refuse paths outside the home and keep exact modification times; `.etta-sync/` is refused by `write_text`; an older curriculum loads and saves without lowering the record's curriculum version; replayed events carry `replayed_from`, the origin they are given and `replayed_quiz`; the project evaluation file is written. The origin of a new event is tested in `tests/test_store.py` (`TheOriginOfEveryEvent`).

**Export** (`tests/test_export_zip.py`): every quiz record of the year; the zip import is byte-identical apart from the import event, modification times exact; a JSON export is refused whole; escaping paths, oversize members and bad hashes refused; the size warning above 25 MB; a "not held" key named in `left_out`.

**Sync commands** (`tests/test_sync_flow.py`, `tests/test_cli_sync.py`, `tests/test_sync_moves.py`):

- Folder only is untouched: an unlinked folder's replies carry no `sync` field, no `.etta-sync/` is created, and the sync module is not imported.
- Each move of 1.3, and each case of 1.4, including the before-link zips, the three choices, a different learner refused, and a relink after both sides studied.
- A fresh working copy loads the whole record; a kept folder loads only what changed; a listing with a save landing between pages still loads correctly; an interrupted apply is finished.
- A save stopped after each possible call: readers load the previous head; a re-plan succeeds; strays are adopted only once the head's version passes their `base`; a resumed save after adoption is refused, and one with an unmoved head commits.
- A lost reply: the immediate resend returns the first result; a later `--check` confirms from the head without writing twice. Without retry keys: the head is read before any resend.
- A stale save is refused whole, including a first save when a head exists. A wrongly reported `--wrote`: the next save is refused, the common point excludes the phantom plan, nothing is lost. In a save of several calls: a report run twice does not pass over the call in between, and a write never made is found and repaired by the `sync verify` that `ready` asks for, the directory entry's own call in a first save on a surface of one document a call included (5.1).
- A damaged core falls back to the newest kept core; another damaged part is marked "not held" and left untouched by saves.
- The merge without replay (7.2).
- Identity: wrong record id, different `created_at`, sibling learners, two `sync link --new` at once giving one record.
- Slot reuse: 300 simulated saves keep the document count within live slices plus 40; a reader one head behind still loads; a refused slot write with an unchanged head re-plans with new slots, once.
- Rate, size and quota refusals: nothing written; a rate refusal re-plans with a fresh key; a size refusal splits the plan and keeps the limit; a quota refusal produces a sitting file, which `sync adopt` later brings back.
- Saved-file parsing, and best-effort removal of used files.
- A sandbox reset in the middle of a sitting: reload, nothing in the store damaged.
- A linked folder on a surface without tools records locally; the next sitting with tools saves or replays it.

**Replay** (`tests/test_sync_replay.py`): two devices on one day with quizzes, a quiz in progress, a lesson, a note, a setting changed on both, a project record, and a mixed sheet (named, not carried); a replay interrupted and resumed; a sitting that had in fact landed is not replayed onto itself; a computer sitting replayed days later; `doctor` healthy and `rebuild` identical afterward; the prototype's two-device scenario carries its 6 quizzes and the lesson.

All new tests: Python 3.8 syntax and standard library only.

### 11.2 Integration run against the real store

In the test artifact (slug `73b382c7-47e2-43b3-b21e-a0aa241376fe`), using a fresh record id. The prototype's data under `data/users/` is left as it is. The rules of 2.1 are declared on it, keeping `{db, user}`; the artifact belongs to the owner, and this changes only its declaration.

1. Link a folder holding the simulated year and save it: calls, bytes, time.
2. A fresh working copy loads the whole record; a sitting through the real engine; a save after each recorded change.
3. A kept folder's incremental load; a stale save refused; replay; save.
4. Join a second folder with its own history to the record: the "both have work" case, combined.
5. Stop a save of several calls after its first call; a third folder loads at once; finish.
6. A lost reply: resend under the same key, then `--check`.
7. Slot reuse over 50 saves: `db_usage` document count stays bounded.
8. Rules checked with `asLevel` `view` and `interact`.
9. `sync verify` from a full listing: every part passes; stray documents adopted.

Results go into `docs/design/SYNC-LIVE.md` (none are there yet).

### 11.3 Checks the owner runs on the phone at the end

1. Upload the updated skill. In a new phone chat, "let's study" and give the record's link: the tutor loads the record; note the time.
2. Take one quiz; the tutor gives the result, then saves without comment. Abandon the chat.
3. In a new phone chat, the quiz shows and the plan has moved on.
4. On the computer (both arrangements), load: the phone's quiz is there. Take a quiz and save.
5. Conflict: load on the phone; take and save a quiz on the computer; take a quiz on the phone. The tutor says both were combined; both quizzes show.
6. Close the app in the middle of a save; in a new chat the record loads with at most the last change missing.
7. Download the whole record on the phone (if the probe allows), and export on the computer: each zip holds every quiz report.
8. On a second computer folder that was never linked, confirm Etta works exactly as before and never mentions the shared record unasked.

## 12. Work breakdown

The plan before the build (see the note at the head of section 11). What differs today: the pack format and the sync commands, planned as `syncpack.py` and `sync.py`, were built as the nine modules whose names begin with `sync`; the functions planned for `replay.py` other than `run` are in `replayaside.py` (`common_point`, `set_aside`, `write_sitting_file`, `read_sitting_file`); and the Phone probe, Store check and Live run pieces left nothing in this repository: `SYNC-PROBE.md`, `SYNC-STORE-CHECK.md` and `tools/sync_live/` do not exist, and `SYNC-LIVE.md` holds no result.

Each piece owns its files; no two pieces edit the same file. "Done" always includes: the whole suite passes (`python3 -B tools/check.py`, run from `claude-plugin/`), Python 3.8 syntax, standard library only, nothing written inside the skill folder at run time, plain English everywhere. Paths are under `claude-plugin/`; engine files are under `etta/skills/etta-tutor/scripts/`.

Interfaces fixed here so pieces can work at once (each may stub another's until it lands):

- `partkeys.part_key(relpath) -> key or None` (None: not carried).
- `store.write_raw(home, relpath, data_bytes, mtime_ns)` and `store.remove_raw(home, relpath)`, with the same path checks as `write_text` but allowed on engine-owned files.
- `transfer.export_zip(home, out_path) -> reply` and `transfer.import_zip(home, zip_path) -> reply`.
- `replayaside.common_point(home, store_home) -> seq or None`, `replayaside.set_aside(home, seq, aside_dir) -> summary`, `replay.run(home, aside_dir, now) -> {"carried", "not_carried", "done"}` (resumable), `replayaside.write_sitting_file(aside_dir, out_path)` and `replayaside.read_sitting_file(path, aside_dir)`.

| Piece | Owns | Needs | Done when |
|---|---|---|---|
| Phone probe | `docs/design/SYNC-PROBE.md` (script by an agent, run by the owner, answers recorded) | nothing | Every probe row of section 10 answered, with the chat tool's argument form written down |
| Store check | `tools/sync_live/store_check.py`; results in `docs/design/SYNC-STORE-CHECK.md` | nothing | The store-check rows of section 10 answered |
| Pack format | `ettalib/partkeys.py` (first, on day one), `ettalib/syncpack.py` (streams with the index inside, slicing by measured size, unpacking with every check including `loose` and deleted paths, the head and its checksum, slot choice, the saved-file parser, retry keys, the call budget, the generic and Claude Code step forms), `tests/test_sync_pack.py` | nothing | Its tests in 11.1 pass; sizes within 10% of 2.7 |
| Engine changes | `ettalib/store.py` (`write_raw` and `remove_raw` first; `.etta-sync/` added to the engine-owned paths; the curriculum rule of section 4; an `origin` that `commit` adds to payloads during replay), `ettalib/projects.py` (the evaluation file), `tests/test_sync_engine.py` | nothing | Its tests in 11.1 pass; every existing test passes unchanged |
| Export | `ettalib/transfer.py`, `tests/test_export_zip.py`, and the export assertions in `tests/test_cli.py`, `tests/test_e2e_journey.py` and `tests/test_surfaces_transfer.py` | `partkeys.py`; `write_raw` | Section 8.1; its tests in 11.1 pass; wording for `SKILL.md`, `references/storage.md` and `references/onboarding.md` handed to Instructions |
| Sync commands | `ettalib/sync.py` (the `sync next` state machine, loading, saving, joining, and the commands of 5.4), `scripts/etta.py` (the `sync` group, the lazy import, the `sync` field of replies by 5.2, the `open` and `status` payloads), `tests/sync_fake_store.py`, `tests/sync_driver.py`, `tests/test_sync_flow.py`, `tests/test_cli_sync.py`, `tests/test_sync_moves.py` | Pack format, Engine changes, Export; Replay's interface (stubbed until it lands) | Sections 1, 3.1 and 5; its tests in 11.1 pass with the real replay |
| Replay | `ettalib/replay.py` (common point, set-aside, de-duplication, resumable replay, sitting files), `tests/test_sync_replay.py` | Engine changes | Section 7.1; its tests in 11.1 pass, working on folders directly without a store |
| Instructions | `SKILL.md`, `references/sync.md` (new), `references/storage.md`, `references/onboarding.md`, `references/engine.md`, `tests/test_instructions.py` (new codes `E_SYNC_WRONG_RECORD`, `E_SYNC_NEWER_FORMAT` and `E_SYNC_TOO_LARGE` added to the codes the tutor must act on), `tests/test_package.py`, `tools/package.py` if new files need listing | Sync commands' replies; the probe's answers if available (not required) | Section 6 written for the tutor, operations described generically for chat; `SKILL.md` grows by at most about 1.2 KB; the package builds |
| Live run | `tools/sync_live/` (all but the store check's script), `docs/design/SYNC-LIVE.md` | all code pieces; Store check | Section 11.2 done; problems fixed by the piece that owns the file |

Order:

1. **Wave one, at once:** Phone probe and Store check (no code), and three code agents: Pack format (`partkeys.py` first), Engine changes (`write_raw` and `remove_raw` first), Export.
2. **Wave two, at once:** Sync commands, Replay, and Instructions drafting from sections 1, 5 and 6.
3. **Wave three:** Instructions finished against the real replies, then the Live run, then the owner's phone checks (11.3).

At most three agents edit code in each wave, and none edits another's files. Export changes the export file name and so owns every existing test assertion about it; `references/` mentions of the `.json` export stay until Instructions (no test checks them; Export confirms with a search before handing over).

Not in the first build, by decision: the lean load and everything that exists only for it (3.2: the `hot` list, partial folders, `loaded.json`, `E_NOT_LOADED`, the engine changes for partial folders, writing `loose`); the head's index part (needed after about 15 years, 2.4); the second artifact for closed years; a presence write at load; printing exact chat tool arguments.

## 13. Points raised in review

1. Deletion markers would fill the 25,000-document limit: freed slots are reused inside commits; nothing is ever deleted, and the document count stays bounded (2.5, 2.6).
2. Saves were counted per command: only recorded changes carry a save, the plan rides in that reply, the result is shown first, and costs are re-estimated (5.2, 6.4).
3. Deleting orphans by age, or one's "own orphans" after a lost reply, could break the record: no deletes; strays are adopted only once the head's version passes their `base` (2.6).
4. An older skill locked the phone out with an untrue message: an older curriculum no longer lowers the record and no longer refuses; only a newer format or schema refuses, with an honest message saying where to update (4, 6.5, 10).
5. A phone folder could not export and nothing brought work back: every working copy is now whole, so export works anywhere; a sitting file, `sync adopt` and joining bring work back; the wording is corrected (1.4, 7.4, 8, 6.5).
6. A mistaken "pushed" could lose a sitting: no save is marked done without the head's version, the common point comes from the store's chain, and there is no replace flag (5.1, 7.1).
7. Same-key resends could loop: keys are reused only for an immediate resend, every later retry plans afresh, and the store check settles key lifetime (2.5, 10).
8. First use and finding the record on a phone rested on unproven abilities: page creation leads the probe with an honest fallback, only the learner's own artifacts are accepted, the link works without search, and "Pro" became "the tools work here" (6.1, 6.2, 10).
9. A key absent from the head must count as loaded: deferred with the lean load, where the rule is recorded (3.2).
10. A loud repeated-question check broke a test and could block a concept: deferred with the lean load; whole folders keep today's behavior and the test is untouched (3.2).
11. Replay could stop on an unloaded record and replay saved work: working copies are whole, replay is resumable, and events already in the record are dropped first (7.1).
12. A kept folder's load was larger than stated: it reads the head, then only the changed parts by id (3.1).
13. Lean load counts ignored the 30-value limit: queries are split at 30; the lean figures moved to 3.2 and the whole-load figures are in 3.1 and 6.4.
14. The phone working folder was not where `open --root` looks: each working copy is the home itself, one level below the root (4).
15. The protocol was too long for a smaller model: one `sync next` loop, exact Claude Code arguments, generic operations for chat, and `SKILL.md` grows about 1 KB (5.1, 6).
16. The other-device notice and some messages were untrue: the notice is a question, only within 30 minutes; every message says what was and was not saved (7.3, 6.5).
17. Markers written in separate calls could refuse forever: there are no markers, a refused slot write with an unchanged head re-plans with new slots, and repairs use recorded versions (2.6, 5.4).
18. A slice could exceed 256 KiB: the file index is inside the compressed stream and slices are sized from the real document (2.3).
19. The work breakdown overlapped: Export owns the export assertions, Engine changes owns `write_raw`, `remove_raw` and `.etta-sync/`, interfaces are fixed in section 12, and Instructions owns the new codes and `references/engine.md` (12).
20. The export was not quite lossless: contents follow the store's rule including `pending/`, times come from the manifest, there is a 25 MB warning and update-first advice, and `init` files are removed before a verbatim import (8.1).
21. A sandbox reset mid-chat was not covered: a row in 6.5 and a test (11.1).
22. Phone-only learners had no copy outside Claude: a monthly whole-record download on every device, and new unknowns on plan changes, deleted artifacts, keys, pages, single reads and call times (8.3, 10).
23. Smaller points: the record id comes from `created_at`, so two simultaneous links make one record; the head holds only integers and text; removing saved reads is best effort; unlinking a partial folder is moot until the lean load; relinking goes through joining; a linked folder without the tools records locally and saves or replays later (2.1, 2.4, 5.3, 3.2, 1.4, 6.1).
