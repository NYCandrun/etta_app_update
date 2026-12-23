# The shared record: when something goes wrong

Contents: when something goes wrong · other sync commands

Read `sync.md` first: it has the loop and the steps these rows name.

## When something goes wrong

Every message says exactly what was and was not saved. Most come from the engine as `say` steps: relay those.

| What happens | What you do | What the learner is told |
|---|---|---|
| A write is refused, perhaps because another device saved first | `if_refused`, then the steps: the engine loads the newer record, adds this sitting's work on top, and saves | Only the steps' `say`: what was added, and anything that could not be carried. A correction or a relabel made in the sitting is added as a step of its own, to a quiz from before the sitting as well, so the quiz's record and report show it as they did on the other device. A question the other device had already corrected or relabeled in another way keeps that device's change, and the `say` names the question; it also names a mistake left out of a relabel because the other device has since marked that answer right. If the `say` names a change as not added because an earlier change to that quiz was not fully saved, run `ETTA doctor`, finish the change it lists under `quiz_files_behind` (`amending.md`), then send the change that was not added with `quiz amend` |
| A reply lost, or the chat cut off in the middle of a save | `if_no_reply`, or `ETTA sync next --check` in a later turn | Nothing, unless work was lost |
| A save of several calls stopped partway, or a load was interrupted (`E_SYNC_LOAD_UNFINISHED`, from any command but `sync`, `open`, `doctor` and `selfcheck`) | `ETTA sync next`: it continues, or plans again; then repeat the refused command. The record was never locked | Nothing |
| `E_SYNC_UNKNOWN_OUTCOME` | `ETTA sync next --check` | Nothing |
| The store asks for a pause | The `wait` step | Nothing |
| A part fails its check on load (a `say` step names it, or `E_SYNC_DAMAGED`) | After `E_SYNC_DAMAGED`, `ETTA sync next` again: it reads once more and loads every part that passes. The part stays damaged in the shared record until a computer folder that holds it intact repairs it, and no device is told what another one found: so pass the `say` on whole, with where the repair can be made. On a computer, when the learner says another device reported this, or asks to check their shared record: `ETTA sync next`, then `ETTA sync verify`, and the loop | The `say` step: which part, where it can be repaired, and what cannot be done today |
| `E_SYNC_KEPT_CHANGING` | Wait a minute and load again | If they are studying on another device right now, it is best to finish there first |
| The store is full, or refuses a save for its size | The steps say so and, in a chat, write a sitting file: offer it | The `say` step |
| The chat's workspace was reset (`E_NO_HOME` for a working copy, or a file a step names is gone) | Load again with the same `sync next --start`. Then, from the conversation, issue an unfinished quiz again (`quiz new` with the same questions; submit the answers if they were in), and re-enter a quiz recorded after the last save (the same questions, the learner's answers, your judgments) | "This chat's workspace was reset. Your record is safe up to [the last saved item]; I've [re-entered or re-issued] [what]." |
| `E_SYNC_NEWER_FORMAT`, or `E_NEWER_SCHEMA` on a loaded record | Stop using the record on this device | "Your record was last saved by a newer version of Etta than the one in this chat, so I can't open it here. To fix it, update the Etta skill: [in Claude Code, update the plugin; in claude.ai, upload the new skill file in Claude's settings, from a browser on a computer]. Until then I can explain topics and practice with you, but I can't see your plan or save anything." |
| `E_OLDER_SCHEMA` | The shared record was last saved by an earlier version of Etta, in a data format this version does not read. Nothing was read into the folder. Do not link, load or save. If the learner agrees, start a new record as the `fix` says | The reply's `say` |
| `E_SYNC_WRONG_RECORD` | Stop, check which learner this folder belongs to, and offer what the fix offers: two learners in the same page, or the shared record in a new empty folder. Two learners' records are never combined. When the refusal has a `say` (from `sync adopt`: a sitting file that may be someone else's), follow its fix: load again and repeat the command; if it is refused again, ask the `say`, wait for the learner's own answer, and run the command again with `--same-learner` only after a yes | "This folder belongs to a different learner's record, so I haven't touched either.", or the refusal's `say` |
| `E_SYNC_TOO_LARGE` | If the store left a document out of a listing: read it on its own (a `get` of its path, saved to a file) and give the file to `sync next --saved`, as the fix says. If the record has grown too large to save from here: keep teaching; the folder or working copy holds everything | Nothing, unless work cannot be saved (the steps then say so) |
| `E_SYNC_NEEDS_LZMA` | This device's Python cannot read the record | That it can be used from their other devices |
| `E_SYNC_NOT_LINKED` | The folder keeps its record on its own; nothing to save | Nothing |
| `E_USAGE` from a sync command | Run the printed command again exactly, only its placeholders filled in | Nothing |
| Another device saved in the last half hour and did not close its sitting | The question comes as a `say` step. A chat that has only loaded cannot be seen, so no question is no sign that no other session is open | "Are you still in the middle of a session on your other device? If so, it's best to finish there first." |

## Other sync commands

| Command | What it is for |
|---|---|
| `ETTA sync status` | Linked or not, the page's link, unsaved work, a save not yet confirmed, files kept on this device only, how much of the page's store is used, `warnings`, `last_whole_export`, `whole_export_offer_due` |
| `ETTA sync sitting-file` | The work the shared record lacks, as `exports/etta-sitting-<date>.zip`, small enough to download. Offer it whenever work cannot reach the store before the chat may end |
| `ETTA sync adopt --file <file>` | After the load: brings a sitting file, or an export of the same learner, onto the shared record, then the loop. It may ask, as joining does. `--same-learner` goes on it only after the learner's yes to an `E_SYNC_WRONG_RECORD` that asks (above) |
| `ETTA sync verify` | Checks every part of the shared record and its entry in the page's list of learners, lists stray documents for a later save to reuse, and repairs a damaged part this folder holds intact or a missing entry. The loop, then give its `say` |
