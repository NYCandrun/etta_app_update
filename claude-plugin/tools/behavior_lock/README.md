# The Etta behavior lock

## What it is for

The behavior lock proves that a change to the code of the Etta engine (`etta.py` and the
`ettalib` folder) changes nothing that a tutor or a learner can observe.

It plays a large, fixed set of scenarios against the engine, only through the engine's
command line, exactly as a tutor uses it. For every command it writes down:

- the exact arguments;
- the exit code;
- everything the command printed (standard output byte for byte, and standard error);
- what the command did to the files: after every command every file in the scenario's
  folder is listed again with its SHA-256, size, modification time and permissions, and the
  text of text files up to 1 MB is kept, so that a difference can be shown line by line.

Record the engine before a cleanup and after it, and compare the two recordings. If they are
identical, the cleanup changed no reply and no file in any of the commands the scenarios play. If they
are not, the tool shows the first command that differs in each scenario.

The tool reads and runs the engine. It never changes it.

## How to run it

Python 3.8 or later, standard library only. Nothing is installed and the network is not used.

```
cd <this folder>

# 1. Before the cleanup
python3 behavior_lock.py record --engine <folder that holds etta.py> --out before.json --jobs 4

# 2. After the cleanup (the engine may be in the same folder or in another one)
python3 behavior_lock.py record --engine <folder that holds etta.py> --out after.json --jobs 4

# 3. Compare
python3 behavior_lock.py compare before.json after.json
```

`compare` prints one line, `identical: N scenarios, M commands`, and exits with 0 when the
two recordings agree in everything. Otherwise it exits with 1 and shows, for each scenario
that differs, the first command that differs, the last commands before it (which were the
same), and a readable difference of the reply and of every file that differs.

A whole recording takes several minutes on four quiet cores (`--jobs 4`) and much longer on a busy machine; the recording file is about 75 MB.

Options of `record`:

| Option | Meaning |
|---|---|
| `--engine FOLDER` | the scripts folder that holds `etta.py` (the skill's data is found beside it, as the engine finds it) |
| `--out FILE` | the recording to write |
| `--jobs N` | how many scenarios to play at the same time; the recording does not depend on it |
| `--only TEXT` | play only the scenarios whose name contains this text (may be repeated); compare such a recording only with one made with the same `--only` |
| `--tmp FOLDER` | make the temporary folders here instead of in the system's temporary folder; the folder's path must need no quotes in a shell (see below) |
| `--hash-salt TEXT` | gives every command another hash seed; the recording does not depend on it |
| `--keep` | keep the temporary folders, to look at a learner's folder as a scenario left it |
| `--verbose` | report each scenario as it finishes |

Other commands:

| Command | What it does |
|---|---|
| `list` | the scenarios and what each one plays |
| `show RECORDING SCENARIO [--step N] [--files] [--full]` | the commands of one scenario and their replies |
| `coverage RECORDING [--engine FOLDER]` | a table of which commands, options and error codes a recording reaches |

## What a difference means

A difference is a fact: on this machine, the same command with the same arguments, the same
time, the same files and the same random values gave another reply or wrote another file.
There is no tolerance and nothing is rounded.

- **A reply differs.** The engine now answers a tutor differently. Read the difference: a
  changed word in a message, another order of keys, another number.
- **A file differs.** The engine now writes something else into the learner's folder (or
  somewhere else: files outside the learner's folder are listed too). A file that differs
  while every reply is the same is still a change of behavior: the learner's record, an
  export or a saved part of the shared record is no longer the same.
- **Only the first difference of a scenario is shown in full.** One changed value usually
  changes everything after it (checksums, the history, later replies). Fix the first
  difference and record again.
- **A scenario "did not go as it was written".** The scenarios state what they expect at
  some steps (this command is refused with this code, say). When the engine answers
  otherwise, the recording holds a "surprise" step and `record` says so at the end. On the
  unchanged engine there is none. After a change, a surprise is a difference like any other.
- **The headers differ.** The two recordings were not made by the same version of this
  tool, or one was made with `--only`. Record both again.

When a difference is wanted (the audit's fixes, for example), the tool still helps: the
difference it shows must be exactly the intended one and nothing else. Record the engine
with the fix as the new "before", and clean up from there.

What the lock cannot see: anything no scenario plays. The `coverage` command (see
"Coverage" below) prints a table of what a recording plays. A change to a rule is seen
only when a scenario that is played uses that rule, so a recording made with `--only`
proves little: use the whole set for a real comparison. Behavior under two commands
running at the same moment, behavior on another operating system, and the speed of the
engine are not covered.

## What keeps two recordings of the same engine identical

The same engine gives the same recording on every run, in any temporary folder, with any
hash seed, any number of jobs, at any wall-clock time and in any time zone of the machine.
This was checked on the whole set, though only after the tool was added (see the end of
this file for what was checked and when). Three kinds of things make it so, and every
recording lists them in its header.

### Pinned (fixed from outside, so the real value is recorded)

- **Time.** Every command is given `--now`. The real clock is not pinned: the engine reads
  it only to judge how old a lock file is and to wait for one, and no reply or file holds
  what it read.
- **Time zone.** `TZ` is set for every command: UTC, and Pacific/Auckland for the five
  scenarios that are played a second time under another zone (their names end in
  `@Pacific/Auckland`).
- **Hash seed.** `PYTHONHASHSEED` is set for every command, from the scenario's name and
  the command's number. (`--hash-salt` changes all of them at once, to show that nothing
  depends on them.)
- **Random bytes.** `os.urandom` gives a fixed stream for each command. This fixes the
  ids of the shared record, the token in the lock file and the names of temporary files.
- **Process id.** `os.getpid` gives 4242.
- **File times.** A file written during a command gets that command's `--now` as its
  modification time, both as the engine reads it during the command and on disk afterward.
  A time the engine sets on purpose (the time of a file taken out of an export) is left
  alone and recorded as it is.
- **Surroundings.** `HOME` and `TMPDIR` point into the scenario's own folder, the language
  settings are fixed, and the engine starts in the scenario's work folder.
- **A device without lzma.** In one scenario some commands run as on a Python built without
  the `lzma` module. The recording shows which, by their replies.

The random bytes, the process id and the file times are pinned by `pin/sitecustomize.py`,
which Python loads when the engine starts. The engine's files are not touched.

### Replaced (a path that is new on every run, and nothing else)

- `<SANDBOX>`: the real path of the scenario's temporary folder, wherever it appears in
  arguments, replies and file contents. Hashes and sizes are taken after the replacement.
- `<SANDBOX-NAME>`: the last part of that path, where it appears on its own.
- `<SKILL>`: the real path of the engine's skill folder.

One property of the temporary folder's path cannot be replaced, so `record` checks it
instead. The engine prints commands for the tutor to run next, and puts quotes around a path
in them only when the path needs quotes (a space, for example). A temporary folder whose own
path needs quotes would change those replies whatever the engine's code is. `record` refuses
such a folder and asks for another with `--tmp`. It prints a note when the engine's own path
needs quotes: where a reply holds that path inside a command, the recording matches only
recordings of an engine kept at a path that needs quotes too. This was found by the check at
the end of this file: one of its recordings was first made in a folder with a space in its
name.

### Masked (a value that is not compared)

A mask is a hole in the proof, so there is exactly one, and it covers one value of one file
that the engine did not write:

- The modification time of the stand-in lock file in the scenario `damage: locks, leftovers
  and things in the way`. The scenario writes that file itself, to stand for another
  command that is still running. The engine decides whether a lock is abandoned by the real
  clock, so before each command the file is given the real time of five seconds ago, and
  its time is recorded as the word `live`. The file's presence, size and content are
  recorded as for any file, and so are the engine's replies while it is there.

### Not recorded (the engine itself)

- One scenario copies the whole skill folder into its temporary folder, to damage the
  copy's data. A file or folder of such a copy that is the same as in the engine's skill
  folder is left out of the listings (a cleanup changes those files by design), and the
  copy's permissions are set to fixed values. What the scenario damaged, and anything the
  engine writes into the copy, is listed like any other file.
- Anything written into the real engine folder during a recording is reported in the
  header (`written_in_the_engine_folder`) and by `record`. The engine is run with
  `python3 -B`, so Python writes no cache there.

## What a user of the tool must know

- **Make both recordings on the same machine with the same Python.** The replies hold
  compressed data (the parts of the shared record, exports). Another version of Python, of
  zlib or of xz may compress the same data into other bytes. The header's information part names the Python, the platform
  and zlib, and `compare` shows it when two recordings differ.
- **The order of random draws is behavior here.** Ids come from `os.urandom`. A cleanup
  that draws random bytes in another order, or one more time, gets other ids, and the lock
  reports it. That is correct (the files differ), but it is worth knowing before moving
  such code.
- **A reply's key order and spacing are compared.** Standard output is compared byte for
  byte, so building a reply in another order is a difference.
- **Do not change the scenarios between "before" and "after".** A recording depends on the
  engine and on the scenarios. Make both recordings with the same copy of this folder.
- **No scenario looks for an internal error.** A reply with `E_INTERNAL` names a source
  file and a line, which any cleanup moves. The scenarios avoid every input known to cause
  one. One such input was found while the scenarios were written and is left out for that
  reason: a `state.json` with a valid checksum in which a concept's row is not an object
  (possible only by editing the file by hand) makes `open`, `status`, `session` and
  `dashboard` stop with `E_INTERNAL`.
- **Scenarios are independent.** Each one runs in its own folder with its own clock, and
  the recording does not depend on their order or on `--jobs`.
- **The simulated store.** The shared record is driven through the engine's own step
  protocol (`sync next` and its steps), as `references/sync.md` describes it, against
  `lockkit/sim_store.py`. That file is the store the engine's own tests use, copied here
  byte for byte, so that nothing is imported from the tests folder when the tool runs.
- **Adding a scenario.** Scenarios are plain Python functions in the `scenarios` folder,
  written with the helpers of `lockkit/play.py` (a tutor: `t.ok`, `t.refused`, `t.run`,
  `t.learn`, `t.day`). A new scenario changes the recording, so record "before" again.

## The files

| File | What it holds |
|---|---|
| `behavior_lock.py` | the commands: record, compare, list, show, coverage |
| `pin/sitecustomize.py` | the pins inside the engine's process |
| `lockkit/sandbox.py` | one scenario's folder: running a command, listing the files, replacing paths |
| `lockkit/play.py` | the tutor a scenario is written with |
| `lockkit/quizkit.py` | quiz files, answers and judgments |
| `lockkit/syncplay.py` | the driver that carries out the engine's shared-record steps |
| `lockkit/sim_store.py` | the simulated store (a copy of the tests' store) |
| `lockkit/oldexport.py`, `lockkit/zipkit.py` | one-file JSON exports (which the engine refuses) and faulty zip files, for the import scenarios |
| `lockkit/recording.py`, `lockkit/textdelta.py` | writing, reading and comparing recordings |
| `lockkit/coverage.py` | the coverage table |
| `scenarios/*.py` | the scenarios |

## The scenarios

Run `python3 behavior_lock.py list` for the current list with a sentence on each scenario (56 when this was written).

## Coverage

Run `python3 behavior_lock.py coverage <recording> --engine <folder that holds etta.py>` for the table: every command, subcommand and option of the engine's parser (`build_parser`) with the number of times the recording uses it, and every `E_` code in the engine's source with the number of times a reply carries it.

## The check of the tool itself

What has been checked, and what has not:

- **Two recordings of the same engine are identical: checked on the whole set.** When the tool was added to the repository, only ten of its scenarios had been recorded twice and compared. During the audit of version 1.14 the whole set was recorded twice on the unchanged engine, the second time with another hash salt and in another temporary folder, and the two compared as `identical: 56 scenarios, 7808 commands` (`docs/audit-1.14`, issue C318). A whole recording took about a quarter of an hour at `--jobs 4` on a machine that was doing other work.
- **A changed engine is caught: checked only in a few small trials.** The planned step, a dozen copies of the engine each with one small behavior change, recorded on the whole set, with a table of which changes were caught, was not run. The audit made a few trials on a handful of scenarios. A changed quiz XP was caught by the two "first lesson" scenarios. A changed `EASE_DOWN` was not caught by those two, and in another trial was caught by one of three short scenarios. A changed `EASE_UP` was not caught by nine short scenarios, none of which records an "easy" quiz, and was caught at once by "amend: too late", one of the scenarios in the whole set that do. So the tool sees a change exactly when a scenario that is played uses the changed rule.
- **The tool still runs: checked by a test.** `tests/test_behavior_lock.py` records the two "first lesson" scenarios twice (once from a copy of the skill, with another hash salt) and expects `identical`, then changes one number in the copy and expects a difference. It is part of the test suite, so the tool cannot quietly stop working after a change to the engine. It says nothing about the other scenarios.

Treat a match on the whole set as strong evidence beside the test suite, not as proof on its own.
