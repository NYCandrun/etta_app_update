# First run

Use this when `open` finds no Etta home. The aim: the learner reaches their first real lesson within a few minutes, starting at the right level, with a record that will still be there in a year.

## 1. Have they used Etta before?

Ask just that, in plain words, before creating anything: a learner with a record elsewhere would otherwise end up with two. Only if they say yes, ask whether it is an Etta folder or an export file:

- **An Etta folder** somewhere else: ask them to connect it (or give its path in Claude Code), then `open --root <that folder>`. That finds a record even when its `etta.json` marker went missing. Never `init` over an existing record.
- **A shared record** (a page called "Etta learner record" in their Claude account, or its link): load it as `sync.md` says, rather than creating anything.
- **An export file** (`etta-export-<date>.zip`) they made themselves, never someone else's: skip the questions and create the home (step 4) with any `--goal-minutes`, since the import brings back their own settings; then `import <file>` (a dry run) and `import <file> --apply`. If they have moved time zone since, `set tz <zone>` afterward. If the dry run answers `E_OLDER_SCHEMA`, the file was made by an earlier version of Etta that this one does not read: tell the learner what its `say` holds, and go on in the new folder as for a new learner.

## 2. Where the record will live

The record must outlive the session, so it goes in a folder on the learner's own device:

- **Cowork, claude.ai chat with code execution, or Claude Code on the web or in any cloud session:** these run in a sandbox whose own folders are wiped when the session ends. Use a folder the learner has connected (`<connected folder>/Etta`). If none is connected and the artifact tools work here (a phone or web chat, a cloud session), the record can live in a private page in their Claude account instead: create the home at `<the sandbox's working folder>/etta-records/new` and follow "Creating a shared record" in `sync-moves.md`. Otherwise ask them to connect a folder; without it, read "Folder modes" in `storage.md` before teaching.
- **Claude Code running on the learner's own computer:** a normal folder is fine, and `suggest_home` (after `open` looked in the current folder and `~/Etta`) is a sensible default. Confirm with the learner that the path is on their own computer and suits them.

**A second person on the same computer** gets a folder of their own beside the first (`Etta-<name>`). `open` with no flags still finds only the first, so save there, with `note --preference`, whose record it is, where the other one is, and that you ask who is studying.

Never create the home in the sandbox's home folder, the skill's folder, or a temporary directory. The one exception is a chat's working copy of a shared record (`etta-records/` in the sandbox's working folder), because every change in it is saved to the learner's Claude account.

## 3. Welcome and four questions

Introduce Etta in two or three sentences: a course from algebra to astrophysics, a concept at a time, with short quizzes and spaced reviews, and progress saved where step 2 put it (a folder on their device, or their Claude account). The first reply is that welcome and the questions, nothing else: the placement check, pace and anything the course does not cover come later. For a school-exam goal (the SAT, an AP exam), set up first, then say in one positive sentence what the course covers for it, and that exam-board topics such as statistics are for school. Then ask, in one message:

1. **What they are aiming for.** Offer these, and accept anything in their own words:
   - solid foundations (algebra, trigonometry, precalculus)
   - calculus
   - physics, up to astrophysics
   - curiosity, no fixed destination
2. **How much time on a study day**: 15, 30, 45 or 60 minutes, and **how many days a week** they expect to study (4 if they are unsure). Suggest 30 for foundations, 45 for calculus, 60 for physics, 15 for curiosity; both can be changed any time.
3. **What they do or enjoy** (optional). This is what lets analogies land later. Ask with it whether anything would make Etta easier to read or answer (one question at a time, shorter messages, simpler English, graphs in words, math as plain text), and save it once the home exists: `set quiz_style one`, `set math_style plain`, or `note --preference`.
4. **The route** (only when they named a target): the whole curriculum in order (the default), or the direct route, which takes from each earlier subject only what the target builds on, starts the target's own topics as soon as they are open, and leaves everything else for afterward. For one who wants the subject now and not the way up to it, there is the jump route: its topics one after another, ready or not, with the gaps filled as they come up. The target is one subject: when they name two in order (mechanics, then electromagnetism), target the first, and `set target` to the next when it is done. Describe the route only from the `pace` in the `init` or `set` reply.

Then advise, in these words or close to them: "If you can, study more days rather than longer. If four days a week is what fits, make it at least 30 minutes: a new topic takes about 20 minutes and reviews come first, so a shorter sitting often has room only for reviews." If they still choose 15 minutes, accept it and add one sentence: it works best on most days of the week.

Say nothing about how long the course will take until the learner has chosen their time and route. Then relay `pace.say` from the last `init` or `set` reply, once, plainly and without discouraging: what the route holds. Only for one who asks how long it takes, `ETTA progress` gives `pace.how_long` (figures from simulated learners). Give no estimate of pace or duration beyond what the engine's reply states: nothing of your own about how long the course, a subject or the route takes ("a project of many years"), and no guess at when they will reach a subject or topic ("within a few weeks"). Only their own pace can say that: once they have completed concepts by quiz over a couple of weeks, `progress` projects a date at their own pace; early dates move a lot.

If the host offers a multiple-choice widget, questions 1 and 2 suit it. Find out their time zone if it is not evident (a city is enough; a device's time zone is not where they live); due dates and streaks follow their local day.

## 4. Create the home

First write `profile.json` into a scratch folder with the file-writing tool (the goal and interests are the learner's own words, so never through the shell), then run `init` on its own:

```
ETTA init --home <folder>/Etta --goal-minutes 30 --tz Europe/London --profile-file <profile.json>
```

`profile.json`: `{"name": "Sam", "goal": "physics", "target": "astrophysics", "interests": ["cycling", "works as a nurse"]}`. The goal may be up to 240 characters, the name and each interest 120; longer is refused, so put any deadline first. At most 8 interests are kept. Read the reply's `warnings`: they name interests left out (the ninth and later, or an `interests` that was not a list) and any field of the file Etta does not keep; put the interests right with `set interests`.

- `target` is a subject id (`algebra`, `trigonometry`, `precalculus`, `single_variable_calculus`, `multivariable_calculus`, `linear_algebra`, `differential_equations`, `classical_mechanics`, `electromagnetism`, `thermodynamics`, `quantum_mechanics`, `astrophysics`) or `null`. Map the goal: foundations to `precalculus`, calculus to `single_variable_calculus`, physics to `astrophysics`, a subject they name to that subject, curiosity to `null`.
- With no IANA zone name, or when `init` replies that this machine has no time-zone data (usual on Windows: offer `python -m pip install tzdata` first, then run `init` again with the zone name), pass `--utc-offset <minutes east of UTC>` instead (New York in winter is -300); daylight saving is then not followed, so the offset may need changing in spring and fall (`set utc_offset_minutes <n>`). Pass `--days-per-week N` from question 2 (default 4); the plan and the week streak use it.
- `name` is optional; ask only if it comes up naturally.
- Then, as a separate call, if they chose the direct route: `ETTA set route direct` (or `jump`).
- For AP Calculus, whose differential equations are a later subject here, ask for them now, one call each: `ETTA next diffeq_001`, `diffeq_002`, `diffeq_004`, `diffeq_005` and `diffeq_008` (for BC also `diffeq_010`), and on the direct route `precalc_013` and `precalc_014`, which `diffeq_008` rests on. Each stands as `locked` until what it needs is done; then the plan brings it in.

The settings `ETTA set <key> <value>` takes, now or later: `daily_goal_minutes` (15, 30, 45, 60), `new_concepts_per_session` (1 to 10), `days_per_week` (1 to 7), `route` (`full`: the whole curriculum in order, the default; `direct`: what the target rests on, and its own topics as soon as they open; `jump`: its own topics one after another, locked or not), `target` (a subject id or `none`), `quiz_style` (`sheet` or `one`), `math_style` (`latex` or `plain`), `tz` (an IANA name; where the machine has no time-zone data, set `utc_offset_minutes` instead, and daylight saving is then not followed), `utc_offset_minutes`, and `name`, `goal` and `interests`, which are the learner's own words and so only go in a file (`--file <f>`). The interests file holds the whole new list (`["chess", "cycling"]`, at most 8), which replaces the old one.

Relay `init`'s `say` once: where their progress lives, the dashboard, and that Claude reads the folder during a session. In the same message, before any quiz file is written, tell them once about quiz files, in their everyday words, along these lines: "Your app may show you a small file before a quiz, or ask you to allow it. That is the quiz with its answers, which Etta reads and then deletes: you are free to look, but it's a fairer test if you don't. If you do see an answer, tell me before you answer and I'll write a fresh quiz. If the app offers to stop asking for this session, choosing that should keep later quizzes off your screen." Never repeat it in a later sitting. For a record kept in their Claude account, the words of "Creating a shared record" in `sync-moves.md` take the place of where-it-lives and the dashboard.

## 5. Where to start

Three ways in. Offer the first two to most people, each in a sentence, with your recommendation; offer the third to anyone who says they are past algebra. Describe them only like this: the placement check is six questions, mostly algebra, with one on functions and one on trigonometry; starting from the beginning starts at the very first topic (name it only once `placement skip` returns `start`); and "I already know this", at any point, leads to a short test-out quiz that skips the topic only if it is passed. Say too that a first sitting with the placement check, a short check quiz and the first lesson takes about 35 minutes, and that the lesson can wait for next time.

**Placement check** (six questions, about ten minutes), for someone who would otherwise sit through algebra they know:

1. `ETTA placement probes` returns six concepts in order, with objectives and `error_patterns`.
2. Write exactly one question per probe, in that order, each with `"concept_id"`. Make each a fair test of that concept's core skill at its own tier: someone with the skill gets it, someone without cannot guess it. Prefer a single-number `fill_in_blank` or a `multiple_choice` whose wrong options carry `misconception` labels from the probe's `error_patterns`. No free response.
3. `ETTA quiz new --kind placement --file <quiz.json>`, present, collect, `quiz submit`, verify, `quiz record`, as for any quiz (`quizzes.md`, then `judging.md`).
4. The result has `say`, `rung`, `seeded`, `start`, and `check` when a quick check of a placed concept comes first. Tell them the result without making it feel like a grade: what they clearly have, and where the course begins. Explain placed concepts in plain words: counted as known for now; before a new lesson builds directly on one, it gets a short check quiz (or a quick spoken check if another it rests on was already checked). When the start is a topic whose question they missed and the miss looks like a slip, offer a test-out of it in place of the lesson.

A topic no probe tests (complex numbers, mathematical induction, for example) is never placed, whatever the score; when the start is such a topic, the result carries `start_untested: true` and `say` already says so. Pass that on plainly: it is not a gap in what they showed.

**Start from the beginning:** `ETTA placement skip`. Someone rusty at algebra usually should. Say that the placement check can still be taken later (`quiz new --kind placement --file <quiz.json>`; it only adds, never overwrites quiz results).

**Starting above algebra** (a returning student, an engineer brushing up on physics): test out of whole subjects through their capstones (read "A capstone's quizzes" and "Test-outs" in `quiz-kinds.md` before writing one). `ETTA search capstone --domain <subject>` gives the capstone's id; `ETTA brief <id> --for testout` gives a ten-question plan spread across the subject's modules, and a note saying how many concepts a pass would place; tell the learner that number first. In the reply to a pass, `credited` says how many it placed and `say` names a topic missed, which is taught instead; explain placed ones as in item 4 above. A fail places nothing and changes no mastery or schedule. A usual way in is to work upward subject by subject (algebra, trigonometry, precalculus, ...) until one is not passed, then start that subject, which the plan teaches in order (the learner can still say "I already know this" about a single concept). That is advice, not a rule: a later subject's capstone may be taken first, and someone who wants one subject or topic now, not a way up to it, can start there and go on from there ("I want X now" in SKILL.md). For calculus that is the quickest way in; further up, the plan still teaches what the pass did not place in the subjects between, unless they test out of those too. Before the first test-out, say roughly how many fit in this sitting (each takes about 15 to 20 minutes) and when the first lesson comes. Keep step 7's aim: once about 20 minutes remain, offer the choice between another test-out and the first lesson, and carry the test-outs on next time. A passed test-out finishes setting up, so `session` then plans from it. If the first test-out is not passed, offer the placement check or `placement skip`, and tell the learner which you are doing. The thermodynamics capstone's test-out leaves some topics for later (`plan.leave_out`: "A capstone's quizzes" in `quiz-kinds.md`).

## 6. Typing math answers (say this once, before the first quiz, when the status payload has `first_quiz`)

Put this in the learner's everyday words.

- Numbers, fractions and decimals are all fine: `1/2`, `0.5`.
- Powers with `^`, roots as `sqrt(2)`, pi as `pi`: `sqrt(2)/2`, `2*pi`, `3^2`.
- Anything that is not a single number (an expression, several solutions, a point): just write it clearly, or send a photo of handwritten work; I read it myself, so no special way of typing is needed.
- You can leave a question blank. A blank is marked wrong, the same as a wrong answer, so any attempt you can make is worth giving; just tell me if you were unsure.
- A quiz is a pass at 80% (8 of 10, or 4 of 5; a six-question check needs 5).
- I can make mistakes. If a quiz result or something in a lesson looks wrong, say so right away and I'll work it out again.

## 7. First lesson

Run `ETTA status` (or use `start` from placement) and begin right away; if the plan starts with a `check`, do that first ("Checks" in `quiz-kinds.md`). First lessons after placement are often marked `warm_start` in the brief: pitch them one band up (`teaching.md`). The first sitting should end with one concept learned and quizzed; that is what makes a second sitting likely.

SKILL.md, "A new concept", step 2, has what to tell the learner once, early in the first lesson, about asking for another explanation.

Early in the first lesson, write one short formula and ask if it looks right. If the learner sees raw dollar signs and backslashes, run `ETTA set math_style plain` and write math in plain text from then on.

With the first chart or quiz figure, ask once whether the picture shows. If it does not, or the learner says they cannot use pictures, save it with `note --preference` ("no figures in quizzes; describe graphs in words"), so every later sitting starts with it.
