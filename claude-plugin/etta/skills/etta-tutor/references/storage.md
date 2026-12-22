# The Etta folder

Contents: finding it · what is in it · folder modes · backup and recovery · curriculum updates · export and import · privacy

The record can also be kept in a private page in the learner's Claude account, alone or kept in step with this folder: that is `sync.md`. Everything here holds for a folder linked to it, and for a chat's working copy of it.

The record is the learner's: months of honest work. Everything here serves two aims: it must stay true to what they actually did, and it must survive sessions, sandboxes and computers.

## Finding it

`open` decides where to look:

- `open --root <folder>` (repeatable): that folder, its `Etta` subfolder, and one level of subfolders. Use this in Cowork and chat, once for each connected folder.
- `open` with no flags: `$ETTA_HOME`, then the current folder (the same three places), then `~/Etta`. Good in Claude Code on the learner's own computer; in Cowork, chat and any cloud session the current folder and `~` are the sandbox's and are not durable.
- `open --home <folder>`: a known home (the folder itself or its `Etta` subfolder). A folder whose `etta.json` marker went missing still counts when any copy of the record survives that the engine can recover from (`state.json`, its `.bak`, a daily backup in `backups/`, or a history that reaches back to its start): the engine writes the marker again and the reply says `marker_restored: true`. `init` refuses exactly those folders (`E_ALREADY_INITIALIZED`), so a record is never hidden behind a new one: open it instead. When `init` says the folder holds what is left of a record but not enough to open, restore the folder from a backup or an export, or keep the new record in another, empty folder.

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
| `projects/` | Project briefs, what a brief says the learner is given (`GIVEN.md` and the data files it names, written by you; see `extras.md`), the learner's submissions, feedback, and each review's recorded result (`evaluation-<date>.json`, kept so the review can be carried to another device) | learner, and you for submissions |
| `backups/` | Daily copies of the record, newest 7 | engine |
| `exports/` | Export zips (`etta-export-<date>.zip`), full copies kept before linking to a shared record (`etta-before-link-<date>.zip`), and sitting files (`etta-sitting-<date>.zip`) | learner |
| `.etta-sync/` | Only in a folder linked to a shared record: the link and where saving stands | engine only |
| `dashboard.html`, `PROGRESS.md` | Progress views, written at setup and refreshed by `ETTA dashboard` (the tutor runs it at the end of any sitting that recorded something) | learner |

Do not read or edit the engine-only files. Whatever you need is a command away, which keeps each sitting cheap however much history accumulates, and keeps the record consistent.

**When the learner asks where their record is.** Say only what you know: it is in a folder called Etta inside the folder connected to this app (in Claude Code on their computer, the path you opened). Do not guess their device or how the folder was connected. If they cannot browse files, offer now to show what they want (a quiz report, their progress, a lesson page) here in the chat. You do not remember earlier conversations, but the record keeps what they did and you read it every sitting: say that, rather than that you cannot see past sittings. If you say the folder is their only copy, offer `ETTA export` for a backup in the same reply.

## Folder modes

**Direct (the normal case).** The folder is reachable from where the scripts run and is writable. Pass `--home <folder>/Etta` to every command.

**Bridged.** You can reach the learner's folder with your file tools, but the scripts cannot see or write that path (`open` fails with `E_NO_HOME`, `E_NO_FOLDER` or `E_READONLY` for a path you can otherwise list). Then:

1. Make a working copy in the sandbox: `etta.json`, `state.json`, the `pending/` folder if present, and the newest day file in `history/` (`history/<month>/<date>.jsonl`), in the same layout. Copy files as files; do not print them into the conversation.
2. Run every command with `--home <working copy>`, one at a time.
3. After every command, copy each path in `dirty` back to the same place in the learner's folder, and delete each path in `removed` there. Do it immediately, not at the end: the working copy does not outlive the session. A reply with `marker_restored: true` lists `etta.json` in `dirty`, so it is copied back like the rest.

Never copy `.etta-sync/` into the working copy. The copy is then not linked, so its replies carry no `sync` field; if the learner's folder is linked to a shared record, the work copied back into it is saved there at the next sitting where the scripts reach the folder and the artifact tools work (`sync.md`).

Day files are named by the learner's local date (the status payload's `today`), which can differ from the sandbox's. A day file is append-only, so never let a copy replace a longer one: if a reply warns that a day file was started new on a day that already had events, add that file's new lines to the end of the learner's own file instead of copying it over.

Some steps need more of the folder than the working copy holds; copy the file before the step:

- **Before `quiz amend <quiz_id>`**, that quiz's record, `quizzes/<month>/<quiz_id>.json` (`E_UNKNOWN_QUIZ` names the path when it is missing).
- **Before `quiz new` on a concept quizzed before**, its newest quiz record (the newest `quizzes/<month>/q-...-<concept id>.json`, found by name) and every quiz record from the learner's today (names starting `q-<today's date as YYYYMMDD>-`), so the engine can refuse questions repeated from the last quiz or from any quiz on that concept today.
- **On `E_STATE_UNRECOVERABLE`**, the learner's whole `history/` folder, and `state.json.bak` and `backups/` if present; then run the command again. Never `init` over an existing record.

Tell the learner once that you are working through a copy and saving after each step. `rebuild` on a working copy reports `log_incomplete`: that is expected (it holds one day of history); keep the snapshot. An `export` from a working copy lacks what was not copied: the reply says `complete: false`, names what is missing in `left_out` (entries with `missing`, either `quiz_records` or `history_events`, and a `count`), adds a warning, and its `say` tells the learner. Export where the whole folder is reachable, or copy `quizzes/` and `history/` into the working copy and export again.

**No folder (trial).** No folder is connected, or the device cannot reach one. If the artifact tools work here, keep the record in the learner's Claude account instead (`sync.md`). Otherwise say so plainly before teaching: this sitting is not added to their saved progress unless they keep the export file. If they want to go on: `init --home <a sandbox directory>` (or start from a recent export with `import`), teach normally, and after each recorded quiz run `ETTA export` and offer the zip from `exports/` for download. Above 25 MB the reply warns that a chat may not take it as an attachment: suggest keeping it on a computer or a cloud drive. Next time a folder is connected, `init` a new `<folder>/Etta` inside it and `import <file> --apply` there. Encourage connecting a folder; do not nag.

Never write learner data into the skill's own folder, and never treat the sandbox as durable.

## Backup and recovery

Every change is appended to the history log before the snapshot is rewritten; the previous snapshot is kept as `state.json.bak`; a dated copy goes into `backups/` on the first change of each day. When `state.json` is missing or damaged, the next command restores from the `.bak`, then the newest backup, then by replaying history, and the status payload carries `recovered_from`. Tell the learner in one line that the record was restored.

- `ETTA doctor` reports on the environment (`python_ok`, modules), the shipped curriculum (`curriculum`: id, version, counts, `problems`, `matches_engine`), the folder (`home`: `writable`, `state`, `pending_quiz`, `history_events`, `curriculum`, `duplicate_seqs` when two commands saved at once, and `quiz_files_behind` when a correction or relabel was saved but the quiz's record file and report could not be written: repeat that `quiz amend` exactly as before, "Amending" in `quizzes.md`) and an overall `healthy`. Run it when anything looks wrong, and after `E_INTERNAL`. It writes and removes a small test file to check the folder; it changes nothing in the record.
- **A hole in the history.** When the history after the snapshot skips some changes (a lost or partly copied day file), the record stands as it was at the hole and the later changes are not applied: the status payload carries `log_gap` (`after_seq`, `unapplied`), `doctor` says "recovered with a hole in the history log" and `healthy` is false. Tell the learner plainly that their most recent work may be missing from the record. If a fuller copy of their `history/` exists (another computer, a cloud drive's copy), bring it in and run `doctor` again; otherwise continue, and the next quizzes re-measure where they stand.
- **A hole, and no snapshot.** When no snapshot or backup survived and the record was rebuilt from the history alone (`recovered_from: "history"`), a hole in that history cannot be stepped around: every change the history still holds is applied, and the status payload carries `log_missing`, the number of changes that are in no copy the engine could read (`doctor` says "the log it was rebuilt from has lost N change(s)" and `healthy` is false). The record may show less than the learner did, even a learner who looks new. Treat it as `log_gap`, and act before anything is saved: tell the learner plainly that part of their record is missing, and if a fuller copy of their `history/` exists, bring it in and run `status` again (with the hole filled, `log_missing` is gone). The next saved change records the whole state as it stands, and from then on a fuller copy of the history is no longer read. With no fuller copy, continue; placement and the next quizzes re-measure where they stand.
- **Two commands at once** (`E_BUSY`, or `duplicate_seqs` in `doctor`): run engine commands one at a time. After `E_BUSY` nothing of that command was saved, a quiz in progress included: run `status` and repeat it. For the moment of each save the engine keeps a file named `.etta-lock` in the folder, so that a second command waits a moment and is then refused; it is removed when the save ends, and it is never exported or carried to the shared record. Leave it alone: if `E_BUSY` repeats while no other command is running, an earlier command was cut short while saving, and the engine clears its lock by itself once it is a minute old, so wait a minute and repeat the step.
- `ETTA rebuild` replays the history and reports differences from the snapshot; `rebuild --apply` replaces the snapshot. Use it only when `doctor` or the learner indicates the snapshot is wrong. `E_LOG_INCOMPLETE` means the log holds less than the snapshot: keep the snapshot.
- A cloud drive's "conflicted copy" of `state.json`: leave both, run `ETTA rebuild`, and tell the learner what it reports before applying anything.
- `E_NEWER_SCHEMA`: the folder was written by a newer version of this skill. Do not write to it; ask the learner to update the skill.

## Curriculum updates

The curriculum is revised from time to time. When a folder was last used with an older version, `open` records the change once (`curriculum_upgrade` with `from`, `to`, `concepts_kept`). Nothing is lost: concepts the learner has started (quizzed, or a lesson begun) never lock, whatever prerequisites the new version adds, and rows for concepts no longer taught are kept and ignored (`doctor` lists them as `unknown_concepts`). A device whose skill is older never moves the record back to an older curriculum version: it loads, teaches and saves normally, and keeps every row it does not know. Mention it only if the learner asks.

## Export and import

`ETTA export` writes `exports/etta-export-<date>.zip`: a copy of the whole record, file for file, each file with its own modification time. That includes the state, the full history, every quiz record and report, lesson notes, project files, charts, the dashboard, any other files in the folder, and a quiz in progress. Its first file, `etta-export.json`, lists every file with its size and SHA-256. There is no size cap below what an import takes. The reply gives `path`, `bytes`, `carried` (counts by kind), `complete`, `left_out` and a `say`: relay the `say` to the learner as it is. `left_out` always names `backups/`, `exports/` and `.etta-sync/`, which are kept on each device and do not make the export incomplete. It also names, with a reason, files beyond the size limits (a project file or other file larger than 512 KB), links, a file or folder whose name cannot be carried (it holds a backslash, or is not valid UTF-8 text: renaming it lets it be carried), a file an import would refuse for its size (larger than 64 MB, or beyond 2 GB in all), any part of the shared record this device does not hold (`key` and `what`), and records the folder lacks (`missing` and `count`): quiz records that the concept rows, a recorded placement or the folder's own history refer to (every quiz the history says was recorded, however long ago), and history entries, as in a working copy. Any of these makes `complete` false. An export that is not complete never replaces a complete one made earlier the same day: it is written beside it as `exports/etta-export-<date>-incomplete.zip`, the reply names the earlier file in `kept_complete`, and the `say` tells the learner that it is still there. Above 25 MB the reply adds a warning: keep the file on a computer or a cloud drive rather than relying on attaching it to a chat.

Every file is copied as it is, with one exception. When the record had to be restored (`status` shows `recovered_from`), the export carries the restored state as `state.json`, written as the next save would write it, in place of the damaged, missing or out-of-date file on disk, and its reply carries `recovered_from` too. Nothing in the folder is changed by this. Each export is also checked the way an import checks it before it is written. If it would not import, the reply is `E_BAD_EXPORT`, nothing is written, and an earlier export of the same day stays as it was: follow the `fix`.

`ETTA import <file>` is a dry run (`would_import`, `carried`, `complete_at_export`, `unknown_count`, `blocked` when it cannot be applied here, and `would_discard_quiz` when the folder holds a quiz in progress); `import <file> --apply` loads it and reports `imported`, the counts of the record as it stands once loaded. It only goes into a new folder where nothing has been learned yet and which is not linked to a shared record (`E_HOME_NOT_EMPTY` otherwise: `init` a new folder and import into that), so it can never overwrite progress. It never overwrites a file of the learner's own either: if the folder already holds a file that differs from the export's file of the same name (a lesson note, say), `blocked` names it and `--apply` gives `E_HOME_NOT_EMPTY`; import into a new, empty folder, or move that file out first. Only the new folder's own record and its `dashboard.html` and `PROGRESS.md` are replaced. That record includes a quiz in progress there (a placement begun before the export arrived, say): when the dry run shows `would_discard_quiz`, tell the learner that the quiz and its answers will be dropped, and apply only once they agree; the applied reply names it in `discarded_quiz`. The whole file is checked before anything is written. The record arrives exactly as it was exported, settings and time zone included, and the import is added to its history. To move computers: export, copy the file, connect a folder on the new computer, `init`, `import <file> --apply`, and `set tz <zone>` if the time zone changed. Only files written by `export` can be imported: anything else, or an export changed or damaged since, gives `E_BAD_IMPORT`, and an export from a newer version of Etta gives `E_NEWER_SCHEMA` (update the skill first). In both cases nothing is changed. JSON export files from earlier versions of Etta (`etta-export-<date>.json`) still import, under the same rules: a file of the learner's own is never overwritten, and a quiz in progress in the new folder is named in the dry run and discarded when applied. Older versions of the skill cannot read a zip, so before the learner carries a zip to another device, the skill there must be updated. If an import stops part-way (`E_WRITE_FAILED`, or the command was cut off and gave no reply), do not study in that folder. While the import is unfinished the engine keeps a file named `.etta-importing` there and refuses every command with `E_IMPORT_UNFINISHED`, so a record that is only partly there never opens as if it were whole. Run `import <file> --apply` again in the same folder: it starts over and finishes. Or `init` a new, empty folder and import there. A learner with no export starts afresh: placement and test-outs get them back to where they were quickly.

To bring an export into a shared record instead, see "Moving between arrangements" in `sync.md`.

## Privacy

Everything Etta stores is in the learner's folder, in plain files they can read, copy or delete, and, if they keep a shared record, in a private page in their Claude account that only they can open (`sync.md`). During a session the files the engine touches are processed in the session like any shared file. Do not put sensitive personal details in notes.
