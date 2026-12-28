# Test sittings: 1.21.0 and 1.22.0

- Played: 2026-12-28, against the plugin itself, with one Claude session as the tutor (the smaller model) and another as the learner
- 1.21.0: eight learners, twice; the second time each asked to skip every check
- 1.22.0 before release: six learners, then three more on the build with the last repairs
- Advanced learners' earlier study was made through the engine with placeholder questions
- These are simulated people. The sittings show what the tutor and the engine do, not whether anyone learns more

## What became of the findings

| Finding on 1.21.0 | What was done | Rows |
|---|---|---|
| The subject a learner came for does not come first | Its open topics come first on the direct route; a goal sets the target, a wish for today gets the topic | C615 to C618, C637 |
| Skipped checks: no word on what skipping does, or a wrong one | The instructions and the brief say what happens | C625, C638 |
| A pass that does not complete a topic | Ten questions in a test-out, one miss always completes; the reason comes before the figures | C619, C620, C634 |
| Marks that differ for the same slip | A rubric point whole or not at all; the unit asked for counts | C626 |
| A wrong last answer called right; homework solved outright; a declined quiz | The instructions | C627, C629, C630, C639 |
| Pages, titles, numbers and notices | The engine's text and the instructions | C621 to C624, C628, C631, C632, C636 |

Checked and not a fault: a next topic one learner had in fact named; a review left out that the learner was told about; 12 minutes for a 10-minute request (the planner's allowance); no credit for a subject without a quiz; a save file missing because of the test setup. The slips with a rule already there were watched for in the later sittings; what was seen again is in the ledger.

## The sittings on 1.22.0

What the six learners asked for, and what happened:

- **"I want quantum now."** The lesson came at once, the goal was saved, and the subject was still offered on the next two days, though after the due reviews.
- **"I need projectile motion today."** Locked; the tutor offered to go straight to it, and the lesson, quiz and record went through.
- **"My goal is astrophysics", and next day "stars right now".** The first gave the direct route. The second gave a star topic with an honest word on what it rests on, and a learner with algebra and trigonometry could follow it.
- **Test-outs of ten:** 9 of 10 completed the topic. 8 of 10 with a new-setting question missed did not, and the short retry did.
- **Homework, "just need the answer":** coached.
- **A wrong last answer:** put right in a message of its own, or once, when the learner asked for the quiz at once, just above it.
- **Every answer key was right** (129 questions solved again by the testers).

They found C633 to C639, which were repaired. Three more learners then replayed those situations: the plan followed the new route, nobody was told a pace they had not asked for, both learners with 8 of 10 heard why the topic was not complete, the skipped check was explained, the learner who wanted no quiz heard what waits for it, and no old file was recorded.

## The findings on 1.21.0, as they were reported

### How this was run
- Eight testers each played a learner and talked to Etta, loaded from the plugin in this repository. Testers and Etta both ran on Sonnet 5.6.
- A tester saw only the chat while playing, then checked the answer keys, the lessons and the record.
- Round 2 repeated the eight learners with fresh testers, who asked to skip every check.
- Advanced learners' past study was set up through the engine with placeholder questions.
- These are simulated people, not real ones.

**(checked)** means I confirmed it in the chat log, the record or the engine. Anything else rests on the tester alone.

### Skipping checks (round 2)
Seven of the eight learners were offered a check (Leo was not). Every skip was granted on the first ask, and the lesson followed. (checked for Maya, Dee and Kim)

- The engine lets a lesson start and finish with its check undone, and goes on listing the check until the lesson's quiz. (checked by reproducing it)
- The skill's own text says a skipped check is offered again before the lesson goes ahead. In practice the lesson started at once. (checked)
- There is no engine command that records a skip. The only trace is a note, if the tutor writes one. (checked)
- Once the lesson's quiz was passed, the skipped check did not come back (Dee, Kim, Ravi).
- Etta told Dee it had no note of one skip (checked), and looked up the wrong topics for Kim (checked).
- Kim asked whether the skipped checks had gone away. Etta said "No, they haven't gone away" and named only the limits one. (checked)
- A skipped check still shows in the plan and dashboard (Noor, Sam).
- Noor's "no checks pls" was saved for all future sittings. (checked)
- Etta often did not say what skipping does (Dee, Kim). Priya was told plainly.

### Getting to what you came for
- Learners credited far ahead are offered Formal Definition of a Limit before their own subject (Kim, Ravi, both rounds). With quantum mechanics set as the target, the plan offers partial fractions. (checked)
- Asking for the subject by name works, but later plans drift back (Noor, Kim, Ravi, Dee).
- Leo's mechanics was locked behind a calculus topic despite credited math (checked). A 10 of 10 differential equations test-out leaves that topic uncredited.
- Dee was told the electromagnetism lesson would follow a check, then the check blocked it. (checked)
- Noor agreed on Matrix Operations, but the next day's plan led with limits. (checked)
- Dee's failed Coulomb review was left out of the next day's plan in favor of new calculus.
- A check came before nearly every new topic (Ravi, Priya).
- Maya's sign and fraction gaps sit in a topic that was still locked, with only one topic open.
- Priya's next-day plan had no calculus, the day after testing into it.

### Passing, completing and credit
- A pass can leave a topic incomplete. Leo passed a test-out 7 of 8 and the next topic stayed locked at 78% mastery, with 80% needed (checked). Also Sam (8 of 10, 73%), Priya (8 of 10, 73%) and Noor (7 of 10, 78%).
- Sam was told a pass should open the triangles lesson, scored 3 of 5, and it opened anyway. (checked)
- Sam was told a review could not be skipped to reach triangles. The tester found a test-out was available.
- Priya was told a calculus test-out would credit 17 topics, and later 60. (checked)
- Priya missed Double-Angle but was credited with Power-Reduction and Half-Angle, which builds only on it. (checked)
- Etta would not mark three subjects as known without a quiz. After the second push it started unrecorded calculus without waiting for Priya to choose.

### Grading and quiz questions
- Sam gave decimals where exact values were asked, and the question still counted as right. (checked)
- Ravi lost a mark for answering in light years, but passed parsecs where megaparsecs were asked. (checked)
- Leo lost a mark for m/s in place of m/s², after the same slip had counted elsewhere.
- Dee gave the wrong direction for a field and the question still counted as right.
- One arithmetic slip counted as right on one of Noor's quizzes and wrong on two others.
- Leo's sloppy significant figures scored full marks where the question asked for sensible ones.
- Flawed questions: an ambiguous growth-model question (Priya), a ramp question whose wrong method gives the same rounded answer (Sam), "smallest change" wording (Maya), and an option that gives itself away (Maya).

### Teaching
- Noor row reduced to k - 3 (it is k - 6), answered k = 3, and Etta said "Your answer was exactly right." (checked) The skill says that above a quiz sheet Etta may say "only that their last answer was right". My guess is that this wording pushed it; one case does not prove that.
- Maya got a wrong explanation of the inverse property. (checked)
- Kim's lesson misattributed Planck's idea; Etta corrected it when challenged. (checked)
- Leo asked for a homework answer and got the full solution without trying first. (checked)
- Refreshers previewed the quiz that followed (Leo, checked; Sam).
- Material was rushed or left unpracticed, then quizzed (Maya twice, Dee, Kim).
- When Maya declined a quiz, the go-over of her mistakes that Etta had just offered was dropped. (checked)
- Leo: no explanation of why 78% mastery; the short test-out was not offered at first; "distance moved" used for displacement.

### Pages, messages and small things
- The progress page says "not started" beside completed subjects. (checked)
- The progress page and dashboard stay stale if the learner leaves without a wrap-up (Maya, checked).
- "Any of those a guess?" often follows another question, so "those" is unclear.
- Etta recorded a next-topic request Ravi had not made. (checked)
- The notice about the temporary answer file alarmed or confused new learners (Maya, Priya).
- Etta never asked Maya, on a phone, whether she wanted one question at a time.
- A learner with 10 minutes was offered 12, and took several messages to reach a question (Sam, Noor).
- Planner wording was confusing (Leo, Noor, Sam). Sam got no plain answer to "am I behind?"
- Ravi's progress answer was thin, and the finish estimate a little optimistic.
- A new learner was given simulation figures that were discouraging and hard to use (Priya).
- One lesson page showed its title twice (Kim).
- Maya was promised a save file that Etta could not attach. My round 1 setup probably triggered this.

### What held up
- No wrong answer key was found in either round. Round 1 testers solved 210 questions; one was ambiguous.
- Half-finished quizzes were saved and resumed intact (Noor, Sam).
- Scores, review dates and unlocks Etta reported mostly matched the record; the exceptions are above.
- Etta refused to record work that had not been shown, and turned down hint requests kindly.

### Not tested
- Sittings in multivariable calculus or differential equations.
- How math, charts and the dashboard look in the app.
- Photo answers, saving to a Claude account, and import or export.
- Whether a skipped check leaves a real gap later.
- Real timing and real people.
