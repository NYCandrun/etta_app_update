# Working on the Etta plugin

This folder is where the Etta plugin is developed: the plugin itself, its tests, and the tools that build and publish it. The public repository holds only the finished plugin, the three files people install from and a few pages of its own; nothing is edited there by hand, those pages included: they are kept here, in `public/`.

Everything here needs Python 3.8 or later and nothing else. There is nothing to install. (One check is optional and uses mypy if you have it: "Checking the annotations" below.) Run every command below from this folder (`claude-plugin/`), with `python3 -B` so that Python writes no cache into the plugin.

## What is where

| Folder | What it holds |
|---|---|
| `etta/` | The plugin, exactly as it is shipped: the manifest, the commands, the agents, and the skill in `etta/skills/etta-tutor/` (the tutor's instructions, the engine in `scripts/`, the curriculum data in `data/`). |
| `tests/` | The tests (`unittest`; the last line `tools/check.py` prints says how many there are) and their stored records in `tests/fixtures/`. |
| `tools/` | `check.py` (run the tests), `package.py` (build the three files), `release.py` (publish a build), `build_curriculum.py` with `curriculum_src/` (the curriculum's source), `american_english.py` (the wording check), `typecheck.py` (run mypy over the engine's annotated modules, for whoever has mypy), `behavior_lock/` (compare the engine's behavior before and after a change), `teaching_check/` (play whole conversations between a tutor and a simulated learner, and check them). |
| `public/` | The public repository's own pages, as they are published: `README.md`, `CLAUDE-page.md` (its `CLAUDE.md`, kept under another name so that a Claude session working here does not take it for its own instructions), `index.md`, `gitignore` (its `.gitignore`, kept without the dot so that it ignores nothing here) and `marketplace.json` (its `.claude-plugin/marketplace.json`). "Publishing a release" below says how they get there. |
| `docs/` | `ARCHITECTURE.md`: how the engine is built, the rules the code is held to (section 5) and which test files cover which area (section 6). `CURRICULUM-AUTHORING.md`: how a concept is written, changed and reviewed. `docs/design/`: the design documents. |

## Running the tests

```
python3 -B tools/check.py            # every test file; a few minutes
python3 -B tools/check.py --fast     # leaves out the slow files; about a minute
python3 -B tools/check.py test_store test_cli     # only the files named
cd tests && python3 -B -m unittest test_store      # one file by hand, with unittest's own output
```

`check.py` runs each test file in a process of its own, a few at a time, prints one line for each and exits 1 if any failed, with the whole output of each failed file. Run the fast set while you work and the files that cover what you touched (`docs/ARCHITECTURE.md`, section 6, has the table). Run the whole suite before a change is handed over. The files `--fast` leaves out are the `SLOW` list at the top of `tools/check.py`.

Every push and pull request runs the whole suite on Python 3.8 and on a current Python (`.github/workflows/plugin.yml` at the top of the repository). The same file has a job for Windows and macOS, which runs only when you start it by hand ("Run workflow" on the repository's Actions page); start it before a release that touches how the engine reads or writes files. From the top of the repository, `make plugin-test` and `make plugin-test-fast` run the same two commands.

## Checking the annotations

```
python3 -B tools/typecheck.py
```

Six modules of the engine (`quizflow.py`, `quizlog.py`, `quizschema.py`, `grading.py`, `store.py` and, for what it reads of a quiz, `replay.py`) annotate their functions with the quiz's tables as `ettalib/typed.py` declares them. The tests hold what the engine writes to those declarations; they cannot find a misspelled field name on a line that no test runs. `typecheck.py` runs mypy over the six modules, which can: it prints what mypy found and the count for each module, and exits 0 when mypy found nothing, 1 when it found something, and 2 when mypy is not installed (`python3 -m pip install mypy`), in which case nothing was checked. It is the one command here that uses something from outside the standard library, so it is no part of `check.py` or of the check that runs on every push: run it yourself after a change to those modules or to `typed.py`. mypy reads only the functions that are annotated, and another version of mypy may find more or less.

## Changing the engine

- The rules the code is held to are in `docs/ARCHITECTURE.md`, section 5. The ones most easily broken: every write to a learner's folder goes through `store.py`; one save is one event; every command prints one JSON object, with its keys in a fixed order; Python 3.8 syntax, the standard library only, no network.
- Write the test first: a test that fails because of the fault, then the fix. Put it in the test file for the area. Never weaken or delete a test to make the suite pass.
- All text is American English. `python3 -B tools/american_english.py <files>` checks the files you changed.
- For a change that should alter nothing a tutor or a learner can observe (a cleanup, a move of code), record the engine before and after with `tools/behavior_lock` and compare the two recordings; its `README.md` says how, and what a match does and does not prove. A whole recording takes about a quarter of an hour.
- If a change makes a sentence in `docs/ARCHITECTURE.md`, a design document or the skill's instructions untrue, correct the sentence in the same change.

## Changing the curriculum

The source is `tools/curriculum_src/<subject>.json`. The files under `etta/skills/etta-tutor/data/` are built from it and are never edited by hand:

```
python3 -B tools/build_curriculum.py
```

A learner's record is keyed by concept and project ids, so an id that has been published is never renamed, removed or moved to another subject. `tests/fixtures/legacy_ids.json` lists every published id; add a new id to it in the change that adds the concept, and never remove or edit a line that is already there.

`docs/CURRICULUM-AUTHORING.md` is the guide for writing or changing a concept: what each field means, the conventions the build enforces (three objectives, named mistakes written as lowercase words, no unknown field), the ones only an author can keep, and where the placement table lives (the `PLACEMENT` table in the build tool, not the source folder).

The curriculum has a version of its own, `CURRICULUM_VERSION` in `constants.py`. It goes up by one in every release whose course differs from the one last published. `tests/fixtures/curriculum_release.json` records a hash of the course for each version, and a test fails when the course changes under a version already recorded; the guide says what to do then.

## Raising the version

The version is written in two places, which must agree: `SKILL_VERSION` in `etta/skills/etta-tutor/scripts/ettalib/constants.py` and `"version"` in `etta/.claude-plugin/plugin.json`. The middle number goes up by one for each published build, so that two builds that behave differently never carry the same version. `package.py` refuses to build when the two differ, and `release.py` refuses to publish a version number that is already published with other contents.

## Building

```
python3 -B tools/package.py
```

This checks the plugin (layout, manifest, front matter, the skill's rules, the version, that the curriculum data is the build of its source) and writes `etta.plugin`, `etta-plugin.zip` and `etta-tutor.skill` into `dist/`. The same source always gives the same bytes. Nothing is written when a check fails. To also run skill-creator's own validator, give its path with `--validator` or in `ETTA_SKILL_VALIDATOR`.

## Publishing a release

A release is the plugin folder, the three built files and the public repository's own pages, written into a checkout of the public repository. Do it only with the release tool, never by hand:

```
python3 -B tools/release.py <path of the public checkout>
```

Before that: raise the version, bring the pages in `public/` up to date (below), and commit everything (the tool refuses a repository with uncommitted changes, so that a release is the build of exactly one commit). The tool then builds, refuses a version number that is already published with other contents, refuses a page that is missing from `public/` and a new file that the ignore rules in `public/gitignore` would keep out of the commit, runs the whole test suite, writes the plugin's files fresh into the checkout's `etta/` folder, the three built files with a `SHA256SUMS` file into its `downloads/` folder and the pages to their places, and reads everything back to compare it byte for byte with the build and with this repository. It stops at the first step that fails and says why.

The tool commits, tags and pushes nothing. When it has finished:

1. Read the notes the tool printed. It names each count of the build (concepts, projects, prerequisite links) that the `README.md` it wrote does not say; correct `public/README.md` here, commit, and run the tool again.
2. Run the git commands the tool printed: add `etta`, `downloads` and the pages and commit in the public checkout, then tag `v<version>` in both repositories, the development one at the commit the build was made from.
3. Push both repositories with their tags.

### The public repository's own pages

`public/README.md`, `public/CLAUDE-page.md`, `public/index.md`, `public/gitignore` and `public/marketplace.json` are the public repository's `README.md`, `CLAUDE.md`, `index.md`, `.gitignore` and `.claude-plugin/marketplace.json`. Edit them here and nowhere else: the release tool writes them over whatever the public checkout holds. `CLAUDE.md` is an instruction the tutor follows in every session opened in the public repository, so treat a change to it as a change to the skill.

Two things in them are filled in by the release tool, so that no release has to remember them: `{{version}}` becomes the version of the build, and `{{tests}}` the number of tests the suite ran in that release, rounded down to a hundred and written with its comma (3,251 tests give "3,200", so write "about {{tests}} tests"). Any other `{{name}}` stops the release. Everything else is written by hand and has to be made true before a release:

- the counts `README.md` and `index.md` quote (concepts, sections, learning objectives, named mistakes, prerequisite links, projects, and each subject's own), which come from the built curriculum;
- the lines under "Good to know" in `README.md` and `CLAUDE-page.md`: only what helps a person use Etta, such as which earlier records this version reads. The project's own history (what each version changed, how it was reviewed or simulated, who has used it) goes on neither page, nor in the plugin; it is kept in `docs/`;
- `index.md`, which lists every folder and file of the plugin: a new reference file, module, command or agent gets its line.

Anyone can check a published release without these tools: in the public repository's `downloads/` folder, `sha256sum -c SHA256SUMS` checks the three files; and unzipping `etta.plugin` into an empty folder and running `diff -r` between that folder and `etta/` prints nothing when they match.
