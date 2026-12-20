# First run

Use this when `open` finds no Etta home. The aim: the learner reaches their first real lesson within a few minutes, starting at the right level, with a record that will still be there in a year.

## 1. Have they used Etta before?

Ask this before creating anything. A learner who already has a record would otherwise end up with two, and progress split across them is progress half lost. If they have:

- **An Etta folder** somewhere else: ask them to connect it (or give its path in Claude Code), then `open --root <that folder>`.
- **An export file** (`etta-export-<date>.json`): create the home (step 3), then `import <file>` (a dry run) and `import <file> --apply`.

## 2. Where the record will live

The record must outlive the session, so it goes in a folder on the learner's own device:

- **Cowork, or claude.ai chat with code execution:** the sandbox's own home folder is wiped when the session ends. Use a folder the learner has connected (`<connected folder>/Etta`). If none is connected, ask them to connect one; without it, read "Folder modes" in `storage.md` before teaching.
- **Claude Code** (running on the learner's computer): a normal folder is fine. `open` with no flags already looked in the current folder and `~/Etta` (`looked_in` lists where); `suggest_home` is a sensible default. Confirm it with the learner.

Never create the home in the sandbox's home folder, the skill's folder, or a temporary directory.

## 3. Welcome, three questions, and the route

Introduce Etta in two or three sentences: a course from algebra to astrophysics, a concept at a time, with short quizzes and spaced reviews, and progress saved in a folder on their device. Then ask, in one message:

1. **What they are aiming for.** Offer these, and accept anything in their own words:
   - solid foundations (algebra, trigonometry, precalculus)
   - calculus
   - physics, up to astrophysics
   - curiosity, no fixed destination
2. **How much time on a study day**: 15, 30, 45 or 60 minutes, and **how many days a week** they expect to study (4 if they are unsure). Suggest 30 for foundations, 45 for calculus, 60 for physics, 15 for curiosity; both can be changed any time.
3. **What they do or enjoy** (optional). This is what lets analogies land later.

Be honest about what the time buys, because every concept learned keeps costing a little review time for as long as the course runs, and reviews come first. In the engine's simulations, a learner who gets nearly everything right first time finishes the whole course in about a year at 60 minutes every day, about two years at 30 minutes every day, about four years at 30 minutes four days a week, and seven years or more at 15 minutes four days a week, where most of each sitting goes to keeping earlier work fresh. Real learners take longer. So for someone with a far target (calculus or physics) who studies three or four days a week, suggest at least 30 minutes; 15 suits curiosity, or a learner who would rather go slowly than not at all. Once there are two weeks of history, `progress` gives a projection at their own pace.

If the host offers a multiple-choice widget, questions 1 and 2 suit it. Find out their time zone if it is not evident (a city is enough); due dates and streaks follow their local day.

**The route** (when they named a target): ask whether they want the whole curriculum in order (the default, `route full`), or the direct route: what their target needs first, everything else afterwards (`route direct`). The whole curriculum builds broader foundations; the direct route gets to the target sooner. Either can be changed later.

## 4. Create the home

```
ETTA init --home <folder>/Etta --goal-minutes 30 --tz Europe/London --profile-file <profile.json>
```

`profile.json`: `{"name": "Sam", "goal": "physics", "target": "astrophysics", "interests": ["cycling", "works as a nurse"]}`

- `target` is a subject id (`algebra`, `trigonometry`, `precalculus`, `single_variable_calculus`, `multivariable_calculus`, `linear_algebra`, `differential_equations`, `classical_mechanics`, `electromagnetism`, `thermodynamics`, `quantum_mechanics`, `astrophysics`) or `null`. Map the goal: foundations to `precalculus`, calculus to `single_variable_calculus`, physics to `astrophysics`, curiosity to `null`.
- With no IANA zone name, pass `--utc-offset <minutes east of UTC>` instead (New York in winter is -300). Pass `--days-per-week N` from question 2 (default 4): the plan uses it to judge how much review load a sitting must carry, and the week streak counts those days.
- `name` is optional; ask only if it comes up naturally.
- Then, if they chose the direct route: `ETTA set route direct`.

Tell the learner, once and briefly: their progress lives in that `Etta` folder; `dashboard.html` there shows it any time; and the folder's contents are processed by Claude during a session like any file they share.

## 5. Where to start

Three ways in. Offer the first two to most people, and the third to anyone who says they are past algebra.

**Placement check** (six questions, about ten minutes), for someone who would otherwise sit through algebra they know:

1. `ETTA placement probes` returns six concepts in order, with objectives (the status payload's `placement_probes` holds the same list on a first run).
2. Write exactly one question per probe, in that order, each with `"concept_id"`. Make each a fair test of that concept's core skill at its own tier: someone with the skill gets it, someone without cannot guess it. Prefer a single-number `fill_in_blank` or a `multiple_choice` with distractors from the error patterns. No free response.
3. `ETTA quiz new --kind placement --file <quiz.json>`, present, collect, `quiz submit`, verify, `quiz record`, as for any quiz (`quizzes.md`).
4. The result has `say`, `rung`, `seeded`, `start`, and `check` when a quick check of a placed concept comes first. Tell them the result without making it feel like a grade: what they clearly have, and where the course begins. Placed concepts show as "Placed (unverified)"; they are checked just before anything builds on them.

Placement covers algebra (plus one probe each in functions and trigonometry). A topic no probe tests (complex numbers, the distance formula, mathematical induction, for example) is never placed, whatever the score; when the start is such a topic the result carries `start_untested: true` and `say` already tells them ("Placement does not test ..., so we'll start there"). Pass that on plainly: it is not a gap in what they showed.

**Start from the beginning:** `ETTA placement skip`. Someone rusty at algebra usually should. Mention that they can say "I already know this" at any point and take a test-out, and that the placement check can still be taken later (`quiz new --kind placement --file <quiz.json>`; it only adds, never overwrites quiz results).

**Starting above algebra** (a returning student, an engineer brushing up on physics): test out of whole subjects through their capstones. `ETTA brief "<Subject> Capstone" --for testout` (for example `brief "Algebra Capstone" --for testout`) gives a ten-question plan sampling every module of the subject, and a note saying how many concepts a pass would place; tell the learner that number first. A pass places the whole subject and everything beneath it as unverified (`credited` says how many); a fail changes nothing. Work upward subject by subject (algebra, trigonometry, precalculus, ...) until one is not passed, then start there. Checks catch a placement that was too generous, just before a new lesson builds on it. Thermodynamics is the one subject whose capstone reaches forward into quantum mechanics (see "A capstone test-out" under "Kinds" in `quizzes.md`).

Before the first sheet, give the one-time primer on typing maths answers (below).

## 6. Typing maths answers (say this once, before the first quiz)

- Numbers, fractions and decimals are all fine: `1/2`, `0.5`.
- Powers with `^`, roots as `sqrt(2)`, pi as `pi`: `sqrt(2)/2`, `2*pi`, `3^2`.
- Anything that is not a single number (an expression, several solutions, a point): just write it clearly, or send a photo of handwritten working; a person reads it, not a machine.
- A blank is allowed. Guessing is not required.

## 7. First lesson

Run `ETTA status` (or use `start` from placement) and begin straight away; if the plan starts with a `check`, do that first (see `quizzes.md`). First lessons after placement are often marked `warm_start` in the brief: pitch them one band up (`teaching.md`). The first sitting should end with one concept learned and quizzed; that is what makes a second sitting likely.

Early in the first lesson, write one short formula and ask if it looks right. If the learner sees raw dollar signs and backslashes, run `ETTA set math_style plain` and write maths in plain text from then on.
