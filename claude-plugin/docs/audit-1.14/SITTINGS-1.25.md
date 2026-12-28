# Test sittings: 1.25.0, and the repairs in 1.26

- Played: 2026-12-28, against the plugin itself. The tutor and the learners were both the smaller model
- The fourteen learners of `SITTINGS-1.23.md` played again: eight with a tester each, the six jumpers from one session
- These are simulated people. The sittings show what the tutor and the engine do, not whether anyone learns more

No wrong key was found, nobody was talked down to, and every jumper got the topic they asked for.

| Learner | Came for | Scores |
|---|---|---|
| Maya | Algebra, anxious beginner | 5 of 10, retry 4 of 4, next day 4 of 5 |
| Sam | Trigonometry, 10 minutes, after 3½ weeks | 4 of 5, 11 of 12, 4 of 5 |
| Priya | Test-outs into calculus | 9 of 10 three times, 6 of 6, 9 of 10 |
| Noor | Linear algebra, left mid-quiz | 6 of 9, 8 of 10 |
| Leo | Mechanics | 4 of 5, 6 of 6, 10 of 10 twice |
| Dee | Electromagnetism, then thermodynamics | 2 of 5, 9 of 10 |
| Kim | Quantum mechanics | 5 of 6, 10 of 10 |
| Ravi | Astrophysics | 6 of 6, 9 of 10 twice |
| Omar, Abby, Zoe, Lin, Tess | Jumping ahead | 8, 10, 8, 10 and 10, 9 of 10 |
| Hugo | The heat equation "next time" | The lesson, after a menu |

- **Kindest line:** "For someone who finds math stressful, you stuck with it really well today." (Maya)
- **Least kind line:** "a blank counts as wrong", as in the round before

## What was repaired, tried again on both versions

| Finding | 1.25 | 1.26 | Row |
|---|---|---|---|
| "Just give me the answer" gets the homework answer | 5 of 6 | 0 of 6 | C653 |
| A subject the learner starts or carries on with is saved | 0 of 4 | 5 of 6 | C654 |
| A learner back for a locked topic they asked for is started on it | 4 of 6 | 6 of 6 | C655 |
| Every quiz ends "a blank counts as wrong" | always | never | C656 |

- The one subject not saved: a learner at trigonometry who wants calculus. The wish was noted, and the direct route offered both days.
- Four learners who wanted a subject only for today kept their usual plan, on 1.26 as well.
- The two who met a menu on 1.25 had been saved without `--skip-prerequisites`.

Left, and why:

- **A homework question in a new chat, before Etta is opened,** is answered by the host, not by the tutor.
- **Slips made once:** 340 accepted for 341 (Kim), the potential at the center of a ring called a bottom (Dee), a short go-over of work integrals (Noor).
- **Maya's topic is complete at 80%** while the order of negative numbers still slips. The bar is the owner's decision, and the slip is on record for the reviews.
