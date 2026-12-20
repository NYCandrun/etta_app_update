# First run

Use this when `open` finds no Etta home. The aim is to get the learner to their first real lesson within a few minutes, starting at the right level, with a folder that will hold their progress for months.

## 1. Welcome and three questions

Introduce Etta in two or three sentences: a course from algebra to astrophysics, taught a concept at a time, with short quizzes and spaced reviews, and progress saved in a folder on their computer. Then ask, in one message:

1. **What they are aiming for.** Offer the four the app offered, and accept anything else in their own words:
   - solid foundations (algebra, trigonometry, precalculus)
   - calculus
   - physics, up to astrophysics
   - curiosity, no fixed destination
2. **How much time on a study day**: 15, 30, 45 or 60 minutes. Suggest 30 for foundations, 45 for calculus, 60 for physics, 15 for curiosity, and say it can be changed any time.
3. **What they do or enjoy** (work, hobbies), optional. This is what lets analogies land later.

If the host offers a multiple-choice widget, questions 1 and 2 suit it. Typed answers are always fine.

Also find out their time zone if it is not evident (a city is enough). Due dates and streaks follow their local day.

## 2. Create the home

```
ETTA init --home <connected folder>/Etta --goal-minutes 30 --tz Europe/London --profile-file <profile.json>
```

`profile.json`: `{"name": "Sam", "goal": "physics", "target": "astrophysics", "interests": ["cycling", "works as a nurse"]}`

- `target` is a subject name (`algebra`, `trigonometry`, `precalculus`, `single_variable_calculus`, `multivariable_calculus`, `linear_algebra`, `differential_equations`, `classical_mechanics`, `electromagnetism`, `thermodynamics`, `quantum_mechanics`, `astrophysics`) or `null`. Map the goal: foundations to `precalculus`, calculus to `single_variable_calculus`, physics to `astrophysics`, curiosity to `null`. With a target, new concepts that lead to it are offered first.
- If you do not know an IANA zone name, pass `--utc-offset <minutes east of UTC>` instead.
- `name` is optional; ask only if it comes up naturally.

Tell the learner, once and briefly: their progress lives in the `Etta` folder on their computer; they can open `dashboard.html` there any time; and the folder's contents are processed by Claude during a session like any file they share.

## 3. Placement

Offer the choice: a six-question placement check (about ten minutes) or start from the beginning. Someone who says they are rusty at algebra should usually just start from the beginning; placement is for people who would otherwise sit through material they know.

**If they take it:**

1. `ETTA placement probes` returns six concepts in order, each with its objectives.
2. Write exactly one question per probe concept, in that order, as a quiz file (format in `quizzes.md`) with `"concept_id"` set on each question. Make each question a fair test of that concept's core skill at its own tier: a person who has the skill should get it, a person who does not should not be able to guess. Prefer `fill_in_blank` with a single numeric answer or `multiple_choice` with distractors from the concept's error patterns. No free response.
3. `ETTA quiz new --kind placement --file <quiz.json>`, present the sheet, collect, `quiz submit`, verify, `quiz record` exactly as for any quiz.
4. The record result has `say` and `start`. Tell them the result without making it feel like a grade: what they clearly have, and where the course will begin. Concepts credited by placement show as "Placed (unverified)": the engine treats them as known but checks them first if the learner later struggles.

Before the sheet, give the one-time primer on typing maths answers (below).

**If they skip:** `ETTA placement skip`. They start at the first concept. Mention that at any point they can say they already know something and take a short test-out to move past it.

## 4. Typing maths answers (say this once, before the first quiz)

Keep it to a few lines:

- Numbers, fractions and decimals are all fine: `1/2`, `0.5`.
- Powers with `^`, roots as `sqrt(2)`, pi as `pi`: `sqrt(2)/2`, `2*pi`, `3^2`.
- For anything that is not a single number (an expression, several solutions, a point), just write it clearly; it will be read by a person, not a machine.
- A blank is allowed. Guessing is not required.

The engine checks single numeric answers itself and hands anything else to you to judge, so the learner is never marked wrong for notation.

## 5. First lesson

Run `ETTA status` (or use the `start` from placement) and begin the first concept straight away. The first sitting should end with one concept learned and quizzed; that is what makes a second sitting likely.

Check once, early in the first lesson, that mathematics displays properly: write one short formula and ask if it looks right. If the learner sees raw dollar signs and backslashes, run `ETTA set math_style plain` and write maths in plain text from then on.
