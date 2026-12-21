# The Etta folder

Contents: finding it · what is in it · folder modes · backup and recovery · curriculum updates · export and import · privacy

The record is the learner's: months of honest work. Everything here serves two aims: it must stay true to what they actually did, and it must survive sessions, sandboxes and computers.

## Finding it

`open` decides where to look:

- `open --root <folder>` (repeatable): that folder, its `Etta` subfolder, and one level of subfolders. Use this in Cowork and chat, once for each connected folder.
- `open` with no flags: `$ETTA_HOME`, then the current folder (the same three places), then `~/Etta`. Good in Claude Code on the learner's own computer; in Cowork, chat and any cloud session the current folder and `~` are the sandbox's and are not durable.
- `open --home <folder>`: a known home (the folder itself or its `Etta` subfolder). A folder whose `etta.json` marker went missing still counts when its `state.json` (or `.bak`) is intact: the engine writes the marker again and the reply says `marker_restored: true`.

Results: `found: 1` comes with the status payload; `found: 2` or more lists `homes` (ask which learner, by name); `found: 0` gives `suggest_home`, a `probe` of whether it is writable, and (without `--root`) `looked_in`. Only take `suggest_home` when it is somewhere durable. `E_NO_FOLDER` means a `--root` path is not a folder.

## What is in it

| Path | What | Who reads it |
|---|---|---|
| `etta.json` | Marker that identifies an Etta home | engine |
| `state.json`, `state.json.bak` | The learner's current record | engine only |
| `history/` | Append-only log of every event, one small file per day | engine only |
| `pending/` | A quiz in progress (key sealed), or a sheet's plan | engine only |
| `quizzes/` | Each finished quiz: a `.json` record (engine) and a `.md` report (learner) | learner reads the `.md` |
| `lessons/` | Notebook pages from lessons, `lessons/<subject>/<concept id>-<title>.md` (`notes_path` in the `lesson done` reply) | learner |
| `charts/` | Generated SVG charts and quiz figures | learner |
| `projects/` | Project briefs, the learner's submissions, feedback | learner, and you for submissions |
| `backups/` | Daily copies of the record, newest 7 | engine |
| `exports/` | Portable export files | learner |
| `dashboard.html`, `PROGRESS.md` | Progress views, written at setup and refreshed by `ETTA dashboard` (the tutor runs it at the end of any sitting that recorded something) | learner |

Do not read or edit the engine-only files. Whatever you need is a command away, which keeps each sitting cheap however much history accumulates, and keeps the record consistent.

**When the learner asks where their record is.** Say only what you know: it is in a folder called Etta inside the folder connected to this app (in Claude Code on their computer, the path you opened). Do not guess their device or how the folder was connected. If they cannot browse files, offer now to show what they want (a quiz report, their progress, a lesson page) here in the chat. You do not remember earlier conversations, but the record keeps what they did and you read it every sitting: say that, rather than that you cannot see past sittings. If you say the folder is their only copy, offer `ETTA export` for a backup in the same reply.

## Folder modes

**Direct (the normal case).** The folder is reachable from where the scripts run and is writable. Pass `--home <folder>/Etta` to every command.

**Bridged.** You can reach the learner's folder with your file tools, but the scripts cannot see or write that path (`open` fails with `E_NO_HOME`, `E_NO_FOLDER` or `E_READONLY` for a path you can otherwise list). Then:

1. Make a working copy in the sandbox: `etta.json`, `state.json`, the `pending/` folder if present, and the newest day file in `history/` (`history/<month>/<date>.jsonl`), in the same layout. Copy files as files; do not print them into the conversation.
2. Run every command with `--home <working copy>`, one at a time.
3. After every command, copy each path in `dirty` back to the same place in the learner's folder, and delete each path in `removed` there. Do it immediately, not at the end: the working copy does not outlive the session. A reply with `marker_restored: true` lists `etta.json` in `dirty`, so it is copied back like the rest.

Day files are named by the learner's local date (the status payload's `today`), which can differ from the sandbox's. A day file is append-only, so never let a copy replace a longer one: if a reply warns that a day file was started new on a day that already had events, add that file's new lines to the end of the learner's own file instead of copying it over.

Some steps need more of the folder than the working copy holds; copy the file before the step:

- **Before `quiz amend <quiz_id>`**, that quiz's record, `quizzes/<month>/<quiz_id>.json` (`E_UNKNOWN_QUIZ` names the path when it is missing).
- **Before `quiz new` on a concept quizzed before**, its newest quiz record (the newest `quizzes/<month>/q-...-<concept id>.json`, found by name) and every quiz record from the learner's today (names starting `q-<today's date as YYYYMMDD>-`), so the engine can refuse questions repeated from the last quiz or from any quiz on that concept today.
- **On `E_STATE_UNRECOVERABLE`**, the learner's whole `history/` folder, and `state.json.bak` and `backups/` if present; then run the command again. Never `init` over an existing record.

Tell the learner once that you are working through a copy and saving after each step. `rebuild` on a working copy reports `log_incomplete`: that is expected (it holds one day of history); keep the snapshot. An `export` from a working copy lacks what was not copied: the reply counts it under `left_out` (`missing_quiz_records`, `missing_history_events`) with a warning. Export where the whole folder is reachable, or copy `quizzes/` and `history/` into the working copy and export again.

**No folder (trial).** No folder is connected, or the device cannot reach one. Say so plainly before teaching: this sitting is not added to their saved progress unless they keep the export file. If they want to go on: `init --home <a sandbox directory>` (or start from a recent export with `import`), teach normally, and after each recorded quiz run `ETTA export` and offer the file from `exports/` for download. Next time a folder is connected, `init` there and `import <file> --apply`. Encourage connecting a folder; do not nag.

Never write learner data into the skill's own folder, and never treat the sandbox as durable.

## Backup and recovery

Every change is appended to the history log before the snapshot is rewritten; the previous snapshot is kept as `state.json.bak`; a dated copy goes into `backups/` on the first change of each day. When `state.json` is missing or damaged, the next command restores from the `.bak`, then the newest backup, then by replaying history, and the status payload carries `recovered_from`. Tell the learner in one line that the record was restored.

- `ETTA doctor` reports on the environment (`python_ok`, modules), the shipped curriculum (`curriculum`: id, version, counts, `problems`, `matches_engine`), the folder (`home`: `writable`, `state`, `pending_quiz`, `history_events`, `curriculum`, and `duplicate_seqs` when two commands saved at once) and an overall `healthy`. Run it when anything looks wrong, and after `E_INTERNAL`. It writes and removes a small test file to check the folder; it changes nothing in the record.
- **A hole in the history.** When the history after the snapshot skips some changes (a lost or partly copied day file), the record stands as it was at the hole and the later changes are not applied: the status payload carries `log_gap` (`after_seq`, `unapplied`), `doctor` says "recovered with a hole in the history log" and `healthy` is false. Tell the learner plainly that their most recent work may be missing from the record. If a fuller copy of their `history/` exists (another computer, a cloud drive's copy), bring it in and run `doctor` again; otherwise carry on, and the next quizzes re-measure where they stand.
- **Two commands at once** (`E_BUSY`, or `duplicate_seqs` in `doctor`): run engine commands one at a time. After `E_BUSY` nothing of that command was saved: run `status` and repeat it.
- `ETTA rebuild` replays the history and reports differences from the snapshot; `rebuild --apply` replaces the snapshot. Use it only when `doctor` or the learner indicates the snapshot is wrong. `E_LOG_INCOMPLETE` means the log holds less than the snapshot: keep the snapshot.
- A cloud drive's "conflicted copy" of `state.json`: leave both, run `ETTA rebuild`, and tell the learner what it reports before applying anything.
- `E_NEWER_SCHEMA`: the folder was written by a newer version of this skill. Do not write to it; ask the learner to update the skill.

## Curriculum updates

The curriculum is revised from time to time. When a folder was last used with an older version, `open` records the change once (`curriculum_upgrade` with `from`, `to`, `concepts_kept`). Nothing is lost: concepts the learner has started (quizzed, or a lesson begun) never lock, whatever prerequisites the new version adds, and rows for concepts no longer taught are kept and ignored (`doctor` lists them as `unknown_concepts`). Mention it only if the learner asks.

## Export and import

`ETTA export` writes `exports/etta-export-<date>.json`: everything needed to continue elsewhere - the record, quiz records (so review and amend keep working), lesson notes, project feedback, charts and the history the dashboard draws from. The result lists `carried`, any `left_out` (when the size limit kept something back, or the folder lacks files the record refers to) and `not_carried`. A quiz still in progress stays behind (finish or discard it first), and files the learner added to project folders must be copied by hand.

`ETTA import <file>` is a dry run (`would_import`, `records`, `unknown_count`); `import <file> --apply` loads it, and only into a home where nothing has been learned yet (`E_HOME_NOT_EMPTY` otherwise: `init` a new folder and import into that), so it can never overwrite progress. It brings back the learner's settings too, time zone included. To move computers: export, copy the file, connect a folder on the new computer, `init`, `import <file> --apply`, and `set tz <zone>` if the time zone changed. Only files written by `export` can be imported (`E_BAD_IMPORT` for anything else, or for an export that was changed or damaged since; nothing is changed). A learner with no export starts afresh: placement and test-outs get them back to where they were quickly.

## Privacy

Everything Etta stores is in the learner's folder, in plain files they can read, copy or delete. During a session the files the engine touches are processed in the session like any shared file. Do not put sensitive personal details in notes.
