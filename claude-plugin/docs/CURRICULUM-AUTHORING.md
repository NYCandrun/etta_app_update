# Writing and changing the curriculum

This guide is for anyone who adds a concept to the course, changes one, or reviews such a change. It says where the course lives, what each field of a concept means, the conventions every concept keeps, and what to run before a change is handed over. The build tool enforces what a machine can check; the rest is held by the author and the reviewer, and this guide says which is which.

All paths are relative to `claude-plugin/`.

## Where the course lives

- **The source** is `tools/curriculum_src/<subject>.json`, one pretty-printed file for each of the twelve subjects. This is the only place a concept or a project is written.
- **The placement table** (which concepts a placement quiz marks as known) is not in that folder. It is the `PLACEMENT` table at the top of `tools/build_curriculum.py`, with the reason for each step in a comment beside it.
- **The shipped data** under `etta/skills/etta-tutor/data/` (`curriculum/*.json` and `placement.json`) is built from those two and is never edited by hand. A test compares it with a fresh build.

The order of the course is the order of the files: the subjects in `constants.DOMAIN_ORDER`, then each subject's modules in their `order`, then the concepts as they are written in the module. A learner meets the concepts in that order. An id is a name, not a position.

## One concept, in full

```json
{
  "id": "alg_060",
  "title": "The Pythagorean Theorem and Similar Triangles",
  "prerequisites": ["alg_043", "alg_014", "alg_009"],
  "learning_objectives": [
    "Find a missing side of a right triangle with the Pythagorean theorem, in simplest radical form, and use it to compute the triangle's perimeter and area",
    "Use the converse of the Pythagorean theorem to decide whether three side lengths form a right triangle",
    "Show that right triangles with an equal acute angle are similar, and use the equal ratios of their corresponding sides to find unknown lengths"
  ],
  "error_patterns": [
    "adds_the_squares_when_solving_for_a_missing_leg_instead_of_subtracting",
    "writes_the_square_root_of_a_squared_plus_b_squared_as_a_plus_b",
    "tests_the_converse_without_using_the_longest_side_as_c",
    "pairs_non_corresponding_sides_in_similar_triangle_ratios"
  ],
  "difficulty_tier": 1
}
```

A concept may also carry `"kind"`: `"bridge"` (a short concept that carries a method from one subject into another) or `"capstone"` (the one synthesis concept a subject ends with). An ordinary concept leaves `kind` out. Any of a subject, a module, a concept or a project may carry `"notes"`, a remark for other authors; the build leaves it out of the data. Any other field name stops the build, so that a misspelled `kind` cannot pass unseen.

## The fields and their conventions

**Build** marks a rule the build tool refuses to break. **Author** marks a rule no machine checks.

### Id

- **Build:** a short lowercase prefix, an underscore and three digits (`alg_060`); unique in the whole course. A module's id is the prefix with `_m` and two digits (`alg_m15`), and a subject's modules are listed with their `order` rising.
- **Author:** the prefix is the subject's own. A new concept takes the next free number of its subject, wherever in the subject it is placed. Never renumber, and never sort concepts by id.
- **Author, and a test:** an id that has been published never changes its meaning or its subject and is never removed, because a learner's record is keyed by it. Add each new concept or project id to `tests/fixtures/legacy_ids.json` in the same change (the test fails until it is there), and never edit or remove a line of that file. To replace a concept, change its text under the same id only if it is still the same topic; otherwise leave it and add a new one.

### Title

- **Build:** not empty, and used once in a subject (a learner may ask for a concept by its title).
- **Author:** the name a textbook chapter would give the topic. The tutor and the progress pages show it to the learner.

### Prerequisites

A concept opens when the learner holds every concept in its own `prerequisites` list. The engine looks at that list only, not further back, though each of those concepts needed its own list in turn.

- **Build:** every id exists; no circle; nothing rests on a capstone; no id listed twice; inside a subject a prerequisite comes earlier in the file than the concept that names it (a test); and each subject's own `"prerequisites"` list (the subjects it builds on) reaches every earlier subject its concepts use.
- **Author:** everything the objectives use must be taught in the concept's prerequisites or somewhere behind them. Read each objective and ask what a learner must already be able to do; each answer must be reachable. Naming the nearest concept is enough: what lies behind it need not be repeated. If the concept that teaches the needed skill comes later and itself rests on this one, a prerequisite would make a circle: reword the objective so it does not reach ahead.
- **Author:** a link to a later subject keeps the concept locked until the learner gets there. The course has one such place on purpose (thermodynamics' quantum statistics rest on quantum mechanics), and the build names every such link in a note. Do not add another without the owner's agreement.
- A learner who has already started a concept is never locked out of it when a prerequisite is added later.

### Learning objectives

- **Build:** exactly three, none repeated, none empty.
- **Author:** each is one skill a quiz can observe, and opens with a verb that says what the learner does: compute, derive, solve, apply, classify, sketch, explain why. "Understand" and "know" cannot be quizzed. The three together are the whole concept: the tutor teaches to them and writes quiz questions from them, and the daily plan allows twenty minutes for every new concept, whatever its size. If three objectives cannot hold the topic without joining two skills with "and", the topic is two concepts.
- **Author:** state a formula exactly, with Unicode symbols as the other objectives do, and check it. An objective that is wrong is taught as written.

### Error patterns

These are the mistakes learners typically make. The tutor warns of two or three of them in the lesson, builds the wrong options of quiz questions from them, and uses them to name what a learner did wrong.

- **Build:** at least three (four is usual), none repeated, each written as lowercase words joined by single underscores.
- **Author:** each names one specific wrong action, so that the tutor can work out the wrong answer it leads to: `adds_32_before_multiplying_by_nine_fifths_when_converting_celsius_to_fahrenheit`, not `makes_errors_converting_celsius_to_fahrenheit`. A label that says only that a step was done "incorrectly" names nothing.
- **Author:** ask of every label: would a learner who did exactly this get a wrong answer? If the answer is no, or "only sometimes", the label is wrong, and the tutor would warn learners off a valid method. Labels of the form "does X instead of Y" need the most care: X and Y must really differ (for an orthogonal matrix the inverse is the transpose; the square root of a product is the product of the square roots).
- **Author:** say symbols in words (`tangential_acceleration`, not `a_T`): a symbol flattened into a name reads ambiguously.
- A learner's record groups repeated mistakes by the words of the label. Rewording a label starts a new count for learners who already hold the old one, so reword a label to correct it, not to polish it.

### Difficulty tier

The tier says how hard the concept is to learn compared with the others of its subject. The build accepts 1 to 5; the course uses 1 to 3.

| Tier | What it means | Examples |
|---|---|---|
| 1 | A first idea or a single rule, applied directly. | Order of Operations; Product and Quotient Rules; Newton's Three Laws |
| 2 | A standard method with several steps, or a choice among rules already learned. Most concepts. | The Chain Rule; Solving Systems by Substitution; Exact Equations |
| 3 | A proof or derivation, an abstraction, or a problem that combines several methods. Every capstone. | Mathematical Induction; Stokes' Theorem; Optimization Problems |

The tier changes the teaching: for a tier 3 concept the tutor always gives a second worked example at quiz difficulty and lets the lesson run longer, and a placement question is written at the concept's own tier. It does not change the plan: the engine allows the same time for every new concept, and tiers need not rise along prerequisites.

### Kind

- **Build:** `bridge`, `capstone` or left out; at most one capstone in a subject; nothing rests on a capstone; no placement step seeds one.
- **Author, and a test:** a capstone teaches nothing new and opens only when the whole subject is held. Like any concept it opens on its own prerequisites, so every other concept of the subject must lie behind it: a new concept that nothing else in the subject rests on is added to the capstone's prerequisites.

### Projects

A project has an id (`alg_proj_01`), a title, a description, `required_concepts` and its own `learning_objectives`. **Build:** every required concept exists. **Author:** a project never changes mastery; it opens when its required concepts are held, so list the concepts the work really needs.

## The placement table

`PLACEMENT` in `tools/build_curriculum.py` lists the probes of the placement quiz and the modules each one vouches for. It names modules, not concepts, so a concept added to a seeded module is seeded with it. **Build:** every set a placement can seed is closed under prerequisites, and no capstone is seeded; when a new concept or prerequisite breaks that, the build names the concept and the step and says what to change. **Author:** a probe vouches only for what answering it shows. A concept in a seeded module that the probe gives no evidence for goes in that step's `except` list, with the reason in a comment.

## The curriculum version

`CURRICULUM_VERSION` in `etta/skills/etta-tutor/scripts/ettalib/constants.py` goes up by one in every release whose course differs from the one last published, and only then. A learner's record remembers the number it was last saved with, and the first `open` under a new number writes one line into its history saying that the course changed.

`tests/fixtures/curriculum_release.json` holds one hash of the built course for each version. When a change to the source changes the course, a test fails and gives the new hash (the build prints it too). Then:

- if no release has been published with the present version number (the public repository's `etta/skills/etta-tutor/data/curriculum/index.json` says which number is published), put the new hash on that version's line;
- if one has, raise `CURRICULUM_VERSION`, rebuild, and add a line for the new number. The line of a published version is never edited or removed.

## Making a change

1. Edit `tools/curriculum_src/<subject>.json`. For a new concept: the next free id, its place in the module, three objectives, at least three error patterns, the tier, the prerequisites; then add the id to `tests/fixtures/legacy_ids.json`.
2. Build: `python3 -B tools/build_curriculum.py`. Nothing is written when a check fails, and each problem is named.
3. Test: `python3 -B tools/check.py test_curriculum test_curriculum_build`, then the fast set. A correction to a published concept gets a line in `tests/test_curriculum.py` (class `ShippedCurriculum`) so that it cannot come back. A new concept or project changes the counts that `etta/README.md` quotes; `tests/test_review_fixes.py` says so.
4. Check the wording: `python3 -B tools/american_english.py tools/curriculum_src`. All text is American English.
5. Package: `python3 -B tools/package.py`, which refuses data that is not the build of its source.

## What no machine checks

The build cannot tell whether an objective is true, whether a named mistake is a mistake, or whether a prerequisite is missing. Two outside reviews each found errors of exactly these kinds. So every change to the text of a concept is read by a second person, or checked a second time against a textbook, before it is published. Nothing yet records which concepts a subject expert has reviewed; when such a review is planned, the list belongs in a file beside the source that the build compares, not in the shipped data.
