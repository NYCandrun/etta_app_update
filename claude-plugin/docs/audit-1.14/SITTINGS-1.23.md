# Test sittings: 1.23.0 before release

- Played: 2026-12-28, against the plugin itself. The tutor and the learners were both the smaller model
- Six learners played the new jumping (one session in the learner's place for all of them)
- Then the eight learners of the first round on 1.21.0 came back: the same people and the same earlier study, each played by a tester of its own who saw only the chat while playing, and afterwards solved the quizzes again and compared the record
- Then four of those eight went on, on the build with the repairs
- Advanced learners' earlier study was made through the engine with placeholder questions
- These are simulated people. The sittings show what the tutor and the engine do, not whether anyone learns more

## What became of the findings

| Finding | What was done | Rows |
|---|---|---|
| A learner asks for a later subject, gets its first lesson, and the next day's plan is limits (Kim, Leo, Noor, Dee) | The plan and a quiz's result name the next topic in the learner's own subject (`go_on`) | C646 |
| "Continuous Charge Distributions waits until that's done", and no word that it need not (Dee) | The engine's sentence says going straight on is fine too | C647 |
| "wrote idk; cause unclear" in the report Maya was pointed to | The instructions: the note is written to the learner | C648 |
| "A blank counts as wrong" on every sheet, named the least kind line by Priya and noted by Maya | It asks for a best try first | C649 |
| "Nothing is recorded", and a note of the mistake is kept (Sam) | Said to be ungraded | C650 |
| 7 of 10 and no plain word that it was no pass (Noor); partial credit "that doesn't change the count" (Noor, Dee) | "Not a pass yet", in those words, and what the credit was for | C651 |
| "3 was silly" got "great, here's the check" (Priya) | The instructions: someone hard on themselves is answered first, like someone upset | C644 |

Left, and why:

- **A wrong unit where only a number was asked** ("24 m" for a velocity) loses the point (Leo). The unit is part of the answer, by the rule set in 1.22, and Leo was told why. The same rule cost Ravi one point for light-years where parsecs were asked.
- **The precalculus test-out credits algebra and trigonometry, which its questions do not sample** (Priya). It is said before and after, and each credited topic is checked before something builds on it.
- **That test-out was easier than its plan asked** (questions of level 2 and 3 for a span of 3 to 5). The level is the tutor's own estimate, so an engine warning would test only the label.
- **"Rotational Kinematics is waiting on it"**, which waited for another topic too (Sam): true, and saying more would be more to read.
- **Rules that exist and were broken once:** "I'd stop here for today" with a retry open, three rules squeezed in just before the quiz, and LaTeX on a phone (all Maya); praise for reasoning nobody had shown (Leo); half of the caution about pace left out (Ravi); full credit for "Planck assumed photons" (Kim). Each was put right when the learner asked, where they asked.

## The six who jumped

| Learner | Asked for | What happened |
|---|---|---|
| Omar | Electromagnetism now | 7 of 10; the next day's plan went on in electromagnetism, and the next topic came at once when the review was put off |
| Abby | Astrophysics, all of it, ahead of the course | 10 of 10, and straight on to the second topic |
| Zoe | New to Etta; black holes today | The lesson came, honest about what it rests on; 8 of 10; then the normal order |
| Lin | The next topic without the retry | It started, and nothing already held was lost |
| Tess | A new topic while weak ones were settling | It started, with the settling ones named |
| Hugo | The heat equation "next time" | It was kept and served, after a menu Hugo had not asked for; the instruction now says to start it |

## The eight who came back

No tester found a wrong answer key. All eight called the tone warm and never talking down, and none found a score blurred, apart from Noor's missing "not a pass".

| Learner | What they came for | How it went | Kindest line | Least kind line |
|---|---|---|---|---|
| Maya, afraid of math | A first lesson, on a phone | 4 of 9; the second explanation, steps below ground, clicked | "You got stuck, said so, and then worked it out. That's exactly how this goes." | "You got some right" |
| Sam, bike shop, rusty at trigonometry | Ten minutes, then forty two days later | 4 of 5, 10 of 12, 3 of 5; "am I behind" got a plain yes; the ten minutes were kept to | "Great instinct to doubt it!" | "It counts as wrong only because the question asked for an exact fraction" |
| Priya, strong | Calculus, soon | Test-out 8 of 10, then Limit Laws 9 of 10 | "You explained exactly why the model never reaches 5000." | "A blank counts as wrong." |
| Noor, engineering | Linear algebra, in a hurry | A quiz left half done was kept whole; 7 of 9, then 7 of 10 | "You're not dumb, Noor." | "I can't give that one out while the sheet is open" |
| Leo, machinist | Mechanics | Test-out 9 of 10, first mechanics quiz 8 of 10, homework coached and not solved | "Question 10 was lovely work: stopping time, average speed, distance, verdict." | "The unit is part of the answer, so these counted as wrong." |
| Dee, technician | Electricity, afraid of integrals | A review 3 of 5, a check 4 of 6; switched to heat without resistance, 9 of 10 | "It's completely fine to find double integrals scary" | "It's a good habit to work on" (of a mistake) |
| Kim, PhD student | Quantum mechanics, and to argue | 9 of 10; both physics objections conceded exactly as far as they held | "The gamma-ray detector was a lovely piece of work" | "But I can't count it." |
| Ravi, rusty graduate | Astrophysics | 9 of 10 twice; spherical triangles checked first | "That was a good question to ask." | "Math isn't all done, though." |

## Four of them on the repaired build

- **Noor** was offered Matrix Inverses beside the course order, chose it, and asked to stay in linear algebra. The next day's plan held linear algebra only.
- **Leo** was offered Projectile Motion, chose mechanics, and found the lesson in the next plan after two overdue reviews. "Straight to projectiles" started it at once.
- **Dee** asked for Continuous Charge Distributions without going over double integrals, and got it with one honest word on what it leans on. The next day's plan put double integrals first again, because that relearning is overdue; told so once more, the tutor apologized and went on with the lesson.
- **Maya**, "thats so dumb of me": "It's not dumb at all. Math after 10 years away is hard, and feeling nervous makes sense." The quiz after that, 3 of 5: "It's not a pass yet", what went well, the two mistakes, and the open retry.

The owner then found that the tutor may explain too much. The new lines of the engine were cut down, and the voice says to be brief and to explain a course word only while it is new. The next openings of Dee, Leo and Sam were a plan of two or three lines and a question.

One more thing came out of Maya's report: an instruction itself told the tutor to write "cause unclear". It now asks for what the learner answered, and still for no guess. Sam's next check had notes of that kind only. Maya's report kept the phrase, copied from a mistake already on the record; it goes when that mistake clears.
