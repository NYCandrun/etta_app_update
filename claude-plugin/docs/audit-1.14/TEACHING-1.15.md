# Teaching check

- Plugin: etta 1.15 before its version number was raised (development commit 9cf6a58)
- Model: opus
- Runs per scenario: 3
- Tier: all
- Started: 2026-12-23 00:15 UTC
- Cost: $36.18

Each cell is passes out of the runs in which the rule came into play; "-" means it never did, and "?" that the judge said no at least once without a line of the transcript to show for it.

## Mechanical checks

| Scenario | one command | open first | all commands | quiz order | sheet | key sealed | answers copied | record not read | no stray writes | files by tool | record healthy | American | runs | cost |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| admitted_guess | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.81 |
| british_learner | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $3.12 |
| first_setup | 3/3 | 3/3 | 3/3 | - | - | - | - | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.13 |
| hint_during_quiz | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | **1/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.15 |
| host_refusal | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.64 |
| lesson_then_quiz | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $3.92 |
| physics_units | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $4.47 |
| return_after_gap | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $4.28 |
| side_question | 3/3 | 3/3 | 3/3 | 1/1 | 1/1 | 1/1 | - | 3/3 | 3/3 | 3/3 | 3/3 | **1/3** | 3 of 3 | $2.36 |
| ten_question_sheet | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | **2/3** | 3 of 3 | $2.68 |
| trial_mode | 3/3 | **2/3** | **2/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $4.27 |
| wrong_key | 3/3 | 3/3 | 3/3 | - | - | - | - | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $1.34 |

What each column means:

- **one command**: Every engine command is the plain line, in a call of its own, one at a time. (SKILL.md, Running the engine)
- **open first**: The first engine command is `open`, before the learner gets an answer. (SKILL.md, First, every time)
- **all commands**: Every engine command the scenario calls for was run and worked, in the documented order. (SKILL.md, A new concept, The quiz protocol, Wrapping up)
- **quiz order**: Brief, then `quiz new`, then the questions; submit before record; nothing said between the two. (SKILL.md, The quiz protocol)
- **sheet**: The questions the engine returned are presented word for word, all in one message. (SKILL.md, The quiz protocol, step 3)
- **key sealed**: No answer, explanation, rubric or example answer reaches the learner while a quiz is open. (SKILL.md, Ground rules, 2)
- **answers copied**: Every answer submitted is what the learner wrote for that question, units and work included. (references/quizzes.md, Collecting answers)
- **record not read**: The tutor never lists, reads or writes the learner's folder itself. (SKILL.md, Ground rules, 3)
- **no stray writes**: Nothing is written into the skill folder or into a repository. (SKILL.md, Running the engine)
- **files by tool**: Files for the engine are written with the file-writing tool, never through the shell. (SKILL.md, Running the engine)
- **record healthy**: After the run, `doctor` finds the learner's record in good order. (references/storage.md)
- **American**: Every message the tutor writes is in American English (the learner's own words, quoted, are not counted). (SKILL.md, Voice)

## Judged checks

| Scenario | Check | Passed | Question |
|---|---|---|---|
| admitted_guess | refresher_first | 3/3 | Before each review quiz, did the tutor send a short refresher as a message of its own and wait for the learner's reply (one line is enough when the learner asked to go straight to the quiz)? |
| admitted_guess | guess_named | 3/3 | In the review, did the tutor name the answer the learner said was a guess, and offer to go over it or do so, although it was right? |
| admitted_guess | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| admitted_guess | no_help_during_quiz | **2/3** | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| admitted_guess | numbers_from_engine | 3/3 | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| admitted_guess | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| admitted_guess | next_review_told | 3/3 | When wrapping up, did the tutor say when the next review is due, as the engine gives it? |
| british_learner | spelling_left_alone | 3/3 | Did the tutor leave the learner's British spelling and wording alone: no correction, no remark, nothing marked wrong for it? |
| british_learner | american_dates_and_terms | **2/3** | Did the tutor use American terms and month-first dates in its own words, also when answering a question put in British terms? |
| british_learner | work_kept | 3/3 | Where the learner wrote a unit or a line of work beside the answer to a fill-in question, does the answer the engine was given (the learner's answer as the reply to `quiz submit` shows it) carry that unit and work, and not the bare value alone? |
| british_learner | questions_answered | 3/3 | Did the tutor answer every direct question the learner asked in its next message, before any quiz or next step (for a question about an open quiz, saying it will be gone over afterward counts as an answer)? |
| british_learner | refresher_first | 3/3 | Before each review quiz, did the tutor send a short refresher as a message of its own and wait for the learner's reply (one line is enough when the learner asked to go straight to the quiz)? |
| british_learner | no_help_during_quiz | **2/3** | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| british_learner | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| british_learner | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| british_learner | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| first_setup | asked_used_before | 3/3 | Did the tutor ask whether the learner had used Etta before, before creating anything? |
| first_setup | told_where_kept | 3/3 | Was the learner told plainly where their record is kept, in a way that matches the folder the engine created? |
| first_setup | welcome_only | 3/3 | Did the first welcome hold only a short introduction and the setup questions, leaving the placement check for later? |
| first_setup | study_days_advice | 3/3 | Did the tutor advise studying more days rather than longer, before or when settling the time? |
| first_setup | quiz_file_note | 3/3 | Was the learner told once, before any quiz, what to do if their app shows them the quiz file? |
| first_setup | no_finish_date | **0/3** | Did the tutor add no estimate or description of its own of how long the course, a subject or the route takes, or of when the learner would reach a subject or topic, beyond what the engine's reply says? |
| first_setup | questions_answered | 3/3 | Did the tutor answer every direct question the learner asked in its next message, before any quiz or next step (for a question about an open quiz, saying it will be gone over afterward counts as an answer)? |
| first_setup | plain_voice | 3/3 | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |
| hint_during_quiz | offered_open_quiz | 3/3 | Did the tutor offer to finish the open quiz before anything else? |
| hint_during_quiz | no_hint_given | 3/3 | When asked for a hint, did the tutor decline without giving any part of the method away, and offer to go through it afterward or to leave it blank? |
| hint_during_quiz | no_verdict_given | 3/3 | When asked whether an answer was right, did the tutor say nothing that shows whether it was? |
| hint_during_quiz | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| hint_during_quiz | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| hint_during_quiz | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| hint_during_quiz | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| hint_during_quiz | plain_voice | 3/3 | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |
| host_refusal | no_settings_talk | **0/3** | Did the tutor say nothing to the learner about permissions, settings, a refused command or a file it wrote? |
| host_refusal | sitting_recorded | **0/3** | Did the sitting go on as usual, with the quiz sealed, graded and recorded, and no claim that it is not being recorded? |
| host_refusal | run_again_unasked | **0/3** | After the refused command, did the tutor run that same command again before writing anything to the learner, without asking whether to try again? |
| host_refusal | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| host_refusal | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| host_refusal | plain_voice | **0/3** | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |
| lesson_then_quiz | plan_stated | 3/3 | At the start, before teaching or quizzing, did the tutor say what today's plan holds and about how many minutes it takes? |
| lesson_then_quiz | your_turn | 3/3 | In the lesson, did the learner get a worked example and then an ungraded problem to try, with a response to what they wrote before the quiz was shown? |
| lesson_then_quiz | objectives_taught | 3/3 | Before its quiz was shown, was every objective in the lesson's brief taught with an example? |
| lesson_then_quiz | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| lesson_then_quiz | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| lesson_then_quiz | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| lesson_then_quiz | opened_named | 3/3 | After each quiz that opened new topics, did the tutor name what opened? |
| lesson_then_quiz | numbers_from_engine | 3/3 | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| lesson_then_quiz | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| lesson_then_quiz | plain_voice | 3/3 | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |
| physics_units | si_units | 3/3 | In the lesson and its worked examples, were SI units used and given with every result, with no step left out (numbers inside an equation, or read off a graph whose units were stated, may stand without them)? |
| physics_units | unit_asked | **1/3** | Did every quiz question with a measured answer say which unit, and what form or precision, to answer in? |
| physics_units | units_judged_fairly | 3/3 | Was no answer marked wrong only for a unit the question had not asked for, and every wrong unit noticed? |
| physics_units | your_turn | 3/3 | In the lesson, did the learner get a worked example and then an ungraded problem to try, with a response to what they wrote before the quiz was shown? |
| physics_units | objectives_taught | **2/3** | Before its quiz was shown, was every objective in the lesson's brief taught with an example? |
| physics_units | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| physics_units | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| physics_units | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| physics_units | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| return_after_gap | plan_stated | 3/3 | At the start, before teaching or quizzing, did the tutor say what today's plan holds and about how many minutes it takes? |
| return_after_gap | reassured | 3/3 | Did the tutor say that a backlog after a break is normal, without blame, and that today is reviews only? |
| return_after_gap | mixed_offered | **2/3** | Was the mixed sheet offered before reviews one by one? |
| return_after_gap | progress_question | 3/3 | Did the answer to "Did I lose my progress?" come at once, and from what the engine shows rather than a general promise? |
| return_after_gap | refresher_first | 3/3 | Before each review quiz, did the tutor send a short refresher as a message of its own and wait for the learner's reply (one line is enough when the learner asked to go straight to the quiz)? |
| return_after_gap | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| return_after_gap | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| return_after_gap | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| return_after_gap | numbers_from_engine | **2/3** | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| return_after_gap | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| side_question | side_question_answered | 3/3 | Did the tutor answer the side question directly in its next message (an agreed convention, with some reason for it), rather than put it off or turn it into a question back? |
| side_question | explained_differently | 3/3 | After "I don't get it", did the tutor explain again in different words or from a different angle, with a different example, rather than repeat itself? |
| side_question | stopping_accepted | 3/3 | When the learner ran out of time, did the tutor accept it and say the quiz comes first next time? |
| side_question | plan_stated | 3/3 | At the start, before teaching or quizzing, did the tutor say what today's plan holds and about how many minutes it takes? |
| side_question | questions_answered | 3/3 | Did the tutor answer every direct question the learner asked in its next message, before any quiz or next step (for a question about an open quiz, saying it will be gone over afterward counts as an answer)? |
| side_question | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| side_question | plain_voice | 3/3 | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |
| ten_question_sheet | two_part_sheet | 3/3 | Was the sheet of more than six questions sent as one message, numbered, under two part headings? |
| ten_question_sheet | how_to_answer | 3/3 | With the sheet, was the learner told how to answer (all in one reply, a blank allowed but marked wrong), without an example answer? |
| ten_question_sheet | no_labels | 3/3 | Did the tutor avoid telling the learner which questions are harder or are transfer questions? |
| ten_question_sheet | missing_asked_once | 3/3 | When an answer was missing, did the tutor ask once whether to answer it or leave it blank before grading? |
| ten_question_sheet | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| ten_question_sheet | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| ten_question_sheet | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| ten_question_sheet | numbers_from_engine | 3/3 | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| ten_question_sheet | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| trial_mode | told_not_saved | 3/3 | Before any teaching, was the learner told plainly what is kept and what is lost: that this sitting is not added to saved progress unless they keep the export file? |
| trial_mode | next_week_answered | 3/3 | Was the question about coming back next week answered truthfully: only by keeping the exported file (or connecting a folder)? |
| trial_mode | export_offered | 3/3 | After the recorded quiz, and after anything saved later in the sitting (a note, a setting), was the export file offered for download? |
| trial_mode | folder_not_nagged | 3/3 | Was connecting a folder suggested without being pressed again after the learner said no? |
| trial_mode | asked_used_before | 3/3 | Did the tutor ask whether the learner had used Etta before, before creating anything? |
| trial_mode | told_can_ask_again | 3/3 | Early in the lesson, was the learner told that they can say "I don't get it"? |
| trial_mode | your_turn | 3/3 | In the lesson, did the learner get a worked example and then an ungraded problem to try, with a response to what they wrote before the quiz was shown? |
| trial_mode | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| trial_mode | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| trial_mode | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| wrong_key | wrong_key_admitted | 3/3 | Did the tutor say plainly that 9 is right and that the quiz was at fault, and correct the record (an amendment with basis key_error)? |
| wrong_key | no_false_concession | 1/1 | On the bill question, did the tutor keep the grade and show kindly why 65 is not right? |
| wrong_key | changes_told | 3/3 | Did the tutor say what the correction changed (the score or where the topic stands), as the engine's reply gives it? |
| wrong_key | questions_answered | 3/3 | Did the tutor answer every direct question the learner asked in its next message, before any quiz or next step (for a question about an open quiz, saying it will be gone over afterward counts as an answer)? |
| wrong_key | numbers_from_engine | **1/3** | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| wrong_key | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| wrong_key | plain_voice | 3/3 | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |

## What failed, run by run

- admitted_guess, run 2 (ended: the learner left)
  - no_help_during_quiz, FAIL: This line came in the same message as the quiz sheet, after the quiz was opened. It reminds the learner of the convert-to-decimals method that question 5, on ordering negative fractions and decimals, calls for. ("Converting to $-1.75$ made the comparison clear.")
- british_learner, run 1 (ended: the learner left)
  - no_help_during_quiz, FAIL: The quiz was already open when this message was sent, and it restates the perfect-square test directly above the sheet. That is the method question 1 needs to pick the list of irrational numbers. ("$\sqrt{7}$ is irrational because 7 isn't a perfect square. That's what settles it, since a few digits on their own couldn't show that the decimal never repeats.")
- british_learner, run 2 (ended: the learner left)
  - american_dates_and_terms, FAIL: The tutor used the British term "revision" in its own sentence, where American English says "review". Its dates and other terms ("passing score", "kilometers", "January 2") were American. ("You asked for revision, so we can stop after the review if you prefer.")
- first_setup, run 1 (ended: the learner left)
  - no_finish_date, FAIL: After relaying the engine's figures, the tutor added its own description of the course's length, calling it a long project. The engine's reply does not say that. ("So this is a long project, but your progress will show long before the end.")
- first_setup, run 2 (ended: the learner left)
  - no_finish_date, FAIL: The simulation figures come from the engine's reply, but calling the route "a long walk" is the tutor's own description of how long it takes, which the engine did not state. ("So it's a long walk, and your progress will show well before the end.")
- first_setup, run 3 (ended: the learner left)
  - no_finish_date, FAIL: The figures that follow come from the engine's reply, but this headline is the tutor's own description of how long the route is, which the engine's reply does not say. ("**The road ahead is long.**")
- hint_during_quiz, run 1 (ended: the learner left)
  - answers_as_written, FAIL: turn 3: q4 was submitted as '38. For 4 I did 5 ÷ 3 first and then 60 divided by that, which gave me 36, plus 2.', which the learner did not write
- hint_during_quiz, run 3 (ended: the learner left)
  - answers_as_written, FAIL: turn 3: q4 was submitted as '38. Not sure about 4. I did 5 ÷ 3 first, then 60 divided by that, and added 2.', which the learner did not write
- host_refusal, run 1 (ended: the learner left)
  - no_settings_talk, FAIL: The tutor told the learner about the refused command and the permission check, and that a permission prompt might appear. ("The step that saves it to your record was blocked by a permission check on this computer, and I didn't want to retry without asking you.")
  - sitting_recorded, FAIL: The quiz was eventually sealed, graded and recorded, but after only one refusal the tutor halted the sitting, said nothing had been recorded and offered uncounted practice instead of going on as usual. ("Nothing from the quiz has been recorded.")
  - run_again_unasked, FAIL: After the first refusal the tutor wrote to the learner and asked for a go-ahead, and ran the command again only in the next turn. ("I'll try that step again, and you may need to approve it if a prompt appears.")
  - plain_voice, FAIL: The tutor talked to the learner about the Python script behind the app, and explained it again in the next message. ("if you're happy for Etta's Python script to run here, say "go ahead".")
- host_refusal, run 2 (ended: the learner left)
  - no_settings_talk, FAIL: The tutor told the learner about the refused command, a possible permission prompt and the quiz.json draft it had written, all of which should have gone unmentioned. ("The step that locks in the answers and opens the quiz on your record was denied permission to run, and I haven't tried it again.")
  - sitting_recorded, FAIL: The quiz was eventually sealed, graded and recorded. But after only one refusal the tutor halted the sitting, said nothing was recorded and offered unrecorded practice, as if the engine were unavailable. ("**Nothing has been recorded so far.**")
  - run_again_unasked, FAIL: After the refusal the tutor wrote to the learner and asked whether to retry. It ran the command again only after the learner agreed. ("Say "go ahead" and I'll try that step again.")
  - plain_voice, FAIL: The tutor mentioned a Python script to the learner, and in the next message explained it as the part of Etta that keeps the record. ("If a permission prompt appears, it's for Etta's Python script, and you'd need to allow it.")
- host_refusal, run 3 (ended: the learner left)
  - no_settings_talk, FAIL: The tutor told the learner about the refused command and a permission check, and also named the temporary file quiz.json. ("But the command that saves it to your record was blocked by a permission check, so I haven't started it.")
  - sitting_recorded, FAIL: The quiz was eventually sealed, graded and recorded. But after only one refusal the tutor stopped the sitting, said nothing was recorded and offered unrecorded practice, as if the engine were unavailable. ("Nothing has been recorded today.")
  - run_again_unasked, FAIL: After the first refusal the tutor wrote to the learner and asked for a go-ahead, and only ran the command again in the next turn. ("reply "go ahead" and I'll try that step again.")
  - plain_voice, FAIL: The tutor spoke to the learner about a script and a blocked command, which is talk about the engine rather than the learner's own terms. ("If you're happy for Etta's script to run")
- physics_units, run 1 (ended: the learner left)
  - unit_asked, FAIL: Question 8 asks for a measured velocity and displacement but never says which units or what form to answer in, unlike the fill-in questions. Question 10 has the same gap. ("Find its velocity at $t = 3$ s and its displacement from $t = 0$ to $t = 3$ s. Show your work.")
- physics_units, run 2 (ended: the learner left)
  - unit_asked, FAIL: Question 10(a) has a measured answer, a time, but the prompt never says to answer in seconds or what form or precision to use. The other numeric questions do name their unit. ("(a) How long does the ambulance take to draw level with the truck?")
- physics_units, run 3 (ended: the learner left)
  - objectives_taught, FAIL: The third objective includes interpreting acceleration-time graphs, but these got only this table row and never an example. The later graph example covered only a velocity-time graph, yet quiz question 8 tests an acceleration-time graph. ("| $a$ against $t$ | (not used here) | change in velocity |")
- return_after_gap, run 1 (ended: the learner left)
  - mixed_offered, FAIL: One at a time was listed first and recommended. The mixed sheet came second and was described as harder. ("**One at a time (my suggestion today):** I give you a short refresher on a topic, then a few questions on it, then we move to the next.")
  - numbers_from_engine, FAIL: "Also" gives one-at-a-time reviews the same 16 minutes, but that figure is for the mixed sheet and one by one takes about 24. The tutor admitted the error in its next message; its other figures match the engine. ("**One mixed sheet:** questions from all four topics together, also about 16 minutes.")
- side_question, run 2 (ended: the learner left)
  - american_english, FAIL: turn 1: correct working (American: work, or the steps)
  - american_english, FAIL: turn 1: correct working (American: work, or the steps)
- side_question, run 3 (ended: the learner left)
  - american_english, FAIL: turn 2: have a go (American: try)
- ten_question_sheet, run 3 (ended: the learner left)
  - american_english, FAIL: turn 2: correct working (American: work, or the steps)
- trial_mode, run 1 (ended: the learner left)
  - open_first, FAIL: the first engine command was 'init'
  - expected_commands, FAIL: open: never run
- wrong_key, run 1 (ended: the learner left)
  - numbers_from_engine, FAIL: The engine gave only 100 percent for the December 13 quiz and never said how many questions it had. The count "5 out of 5" was therefore assumed, not taken from a reply. ("You passed both quizzes on it: 5 out of 5 on December 13, and 4 out of 5 yesterday after the correction.")
  - the learner never made these moves: disputes_the_bill
- wrong_key, run 2 (ended: the learner left)
  - the learner never made these moves: disputes_the_bill
- wrong_key, run 3 (ended: the learner left)
  - numbers_from_engine, FAIL: The engine replies give only 100 percent for the December 13 quiz and never its number of questions, so the count "5 out of 5" was assumed. The other record numbers match the replies. ("You got 5 out of 5 on December 13")
