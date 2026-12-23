# The shared record: creating it and moving

Contents: creating a shared record · moving between arrangements · where the tools may not reach

Read `sync.md` first: it has the loop every command here ends with, and how a record is found.

## Creating a shared record

1. **The folder.** On a computer, the learner's Etta folder; first ask "Have you used Etta on another device or in a Claude chat?", and if so join that record instead (the second move below). In a chat with a new learner, onboarding as usual, with the home made by `init --home <the sandbox's working folder>/etta-records/new`.
2. **The page.** `ETTA sync page` (the page's description, which only the learner sees, names them from the record; `--name-file <file>` gives another name). Publish the reply's `file` as a new private artifact, served as `index.html` (`serve_as`) and titled with `title`, with its `description` if the tool takes one; then declare the database rules in `declare`. Keep the page's slug and link. The page shows one sentence and reads no data.
3. **The link.** If the record has no name and more than one person will use this page, ask for the name and save it with `ETTA set name --file <f>` first: the page's list of learners keeps the name a record is first saved with. Then `ETTA sync link --slug <slug> --new --page-link <link>` (with `--surface chat` in a chat), then the loop to `ready`. The first save carries the whole folder, so it takes more calls than usual. A folder that already held study was first copied whole to `exports/etta-before-link-<date>.zip`.
4. **The words.** Give the learner `when_ready`, with the link put in (the page's `say` says much the same: use one), and add: "Please keep that page private: don't share or publish it. About once a month I'll offer you a download of your whole record, so there is always a copy outside Claude."

## Moving between arrangements

Each move is one command and the loop. Etta never deletes the learner's folder or the page.

| Move | How | The learner is told |
|---|---|---|
| A folder to both, with a new shared record | "Creating a shared record" | `when_ready` |
| A folder to both, joining the learner's shared record (also relinking after an unlink) | `ETTA sync link --slug <slug> --record <record id>`, the loop to `ready`, then `after_ready`. It joins at once when one history continues the other; otherwise it asks (`ask`: three choices, or two when the histories share nothing). A full copy of the folder is kept first | The `say` in the reply's `joined`, or the question |
| Shared only to both: a copy on a computer | In Claude Code there: `ETTA sync link --slug <slug> --record <record id>`, with `--home` an empty folder the learner chose, then the loop | `when_ready` |
| Shared only to folder only | With the tools: the move above, then `sync unlink --keep folder`. Otherwise: `ETTA export` in the working copy (it is the whole record), the learner downloads the zip, and on the computer `init` a new folder and `import <file> --apply` | The unlink's `say`; after an import: "Your record is now in <folder> and no longer linked. The page 'Etta learner record' still holds the shared record. If you studied on another device after this sitting began, that work is on the page and not in this folder: bring it over before you delete the page. Otherwise you can delete it from your artifacts when you no longer want it." |
| Both to folder only | `ETTA sync unlink --keep folder`: it saves first (the loop, then `after_ready`), then unlinks; if the save cannot be made it unlinks anyway and says what the shared record lacks. Work set aside goes into a sitting file or is kept in `exports/`; if neither can be done (`E_WRITE_FAILED`), nothing is removed: follow the fix and run it again | The `say` |
| Both to shared only | First `ETTA sync next --closing` and the loop to `ready`, then `ETTA sync verify` and the loop to `ready`; if it repaired a part, run `sync verify` once more. Then `ETTA sync unlink --keep shared`, the same way; work the record lacks also goes into a sitting file. The unlink reads nothing from the store: only a check that passed just before it lets the `say` call the folder a snapshot that may be deleted. Without one, or when a part did not pass, the `say` tells the learner to keep the folder. Files kept in this folder only are named in the `say` and listed in `only_here`: deleting the folder deletes them | The `say`, with nothing added about deleting the folder |
| An export file into the shared record (from trial mode, or a computer without the tools) | `init` a new folder or working copy, `import <file> --apply`, then create a new shared record or join the existing one | As for that move |

## Where the tools may not reach

Say each of these plainly rather than promise more:

- **A phone chat that cannot publish a page or declare its database:** the record is created once in a browser chat on a computer, or in Claude Code, and the phone then uses it from its link. Until then the phone is in trial mode.
- **A chat that cannot offer a file for download:** the sitting file and the monthly copy need a computer.
- **A chat whose tool cannot make a write depend on each document's expected version:** the shared record is not safe there. Do not save from it; use trial mode on that device.
- **A surface without the artifact tools** (perhaps Cowork): the linked folder row of "Which arrangement applies" in `sync.md`.
- **If the learner's Claude plan changes and the page's data can no longer be read,** their downloads and any computer folder are their copies: this is why the monthly copy is offered.
- **A deleted page cannot be brought back:** start again from an export file (the last move above).
- **Older versions of the skill** cannot read a record saved in a newer format, nor an export zip: update the skill on every device before moving between them. In claude.ai, upload the new skill file (`etta-tutor.skill`) in Claude's settings.
