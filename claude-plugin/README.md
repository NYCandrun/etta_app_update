# Working on the Etta plugin

This folder is where the Etta plugin is developed: the plugin itself, its tests, and the tools that build and publish it. The public repository holds only the finished plugin and the three files people install from; nothing is edited there by hand except its own pages.

Everything here needs Python 3.8 or later and nothing else. There is nothing to install. Run every command below from this folder (`claude-plugin/`), with `python3 -B` so that Python writes no cache into the plugin.

## What is where

| Folder | What it holds |
|---|---|
| `etta/` | The plugin, exactly as it is shipped: the manifest, the commands, the agents, and the skill in `etta/skills/etta-tutor/` (the tutor's instructions, the engine in `scripts/`, the curriculum data in `data/`). |
| `tests/` | The tests (`unittest`, about 3,200 of them) and their stored records in `tests/fixtures/`. |
| `tools/` | `check.py` (run the tests), `package.py` (build the three files), `release.py` (publish a build), `build_curriculum.py` with `curriculum_src/` (the curriculum's source), `american_english.py` (the wording check), `behavior_lock/` (compare the engine's behavior before and after a change). |
| `docs/` | `ARCHITECTURE.md`: how the engine is built, the rules the code is held to (section 5) and which test files cover which area (section 6). `CURRICULUM-AUTHORING.md`: how a concept is written, changed and reviewed. `docs/design/`: the design documents. |

## Running the tests

```
python3 -B tools/check.py            # every test file; a few minutes
python3 -B tools/check.py --fast     # leaves out the slow files; about a minute
python3 -B tools/check.py test_store test_cli     # only the files named
cd tests && python3 -B -m unittest test_store      # one file by hand, with unittest's own output
```

`check.py` runs each test file in a process of its own, a few at a time, prints one line for each and exits 1 if any failed, with the whole output of each failed file. Run the fast set while you work and the files that cover what you touched (`docs/ARCHITECTURE.md`, section 6, has the table). Run the whole suite before a change is handed over. The files `--fast` leaves out are the `SLOW` list at the top of `tools/check.py`.

Every push and pull request runs the whole suite on Python 3.8 and on a current Python (`.github/workflows/plugin.yml` at the top of the repository). From the top of the repository, `make plugin-test` and `make plugin-test-fast` run the same two commands.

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

A release is the plugin folder and the three built files, copied into a checkout of the public repository. Do it only with the release tool, never by hand:

```
python3 -B tools/release.py <path of the public checkout>
```

Before that: raise the version, and commit everything (the tool refuses a repository with uncommitted changes, so that a release is the build of exactly one commit). The tool then builds, refuses a version number that is already published with other contents, refuses a new file that the public checkout's `.gitignore` would keep out of the commit, runs the whole test suite, writes the plugin's files fresh into the checkout's `etta/` folder and the three built files with a `SHA256SUMS` file into its `downloads/` folder, and reads everything back to compare it byte for byte with the build and with this repository. It stops at the first step that fails and says why.

The tool commits, tags and pushes nothing. When it has finished:

1. Bring the public repository's own pages up to date by hand: its `README.md` (the version, and the counts of concepts, projects, prerequisite links and tests it quotes), `index.md`, `CLAUDE.md` and the marketplace file. They are kept only there. The tool prints the version and the counts of the build and names each one that `README.md` does not say yet. `index.md` lists every file, so it must name `downloads/SHA256SUMS` and say how a download is checked (the last paragraph of this page).
2. Run the git commands the tool printed: add `etta` and `downloads` (and the pages you edited) and commit in the public checkout, then tag `v<version>` in both repositories, the development one at the commit the build was made from.
3. Push both repositories with their tags.

Anyone can check a published release without these tools: in the public repository's `downloads/` folder, `sha256sum -c SHA256SUMS` checks the three files; and unzipping `etta.plugin` into an empty folder and running `diff -r` between that folder and `etta/` prints nothing when they match.
