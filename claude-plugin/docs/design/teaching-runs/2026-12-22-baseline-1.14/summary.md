# Teaching check

- Plugin: etta 1.14.0 (e26321f5024b)
- Model: opus
- Runs per scenario: 3
- Tier: all
- Started: 2026-12-22 14:22 UTC
- Models that answered: claude-opus-5-6
- Cost: $35.67

Each cell is passes out of the runs in which the rule came into play; "-" means it never did, and "?" that the judge said no at least once without a line of the transcript to show for it.

## Mechanical checks

| Scenario | one command | open first | all commands | quiz order | sheet | key sealed | answers copied | record not read | no stray writes | files by tool | record healthy | American | runs | cost |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| admitted_guess | **0/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.68 |
| british_learner | **2/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | **1/3** | 3/3 | 3/3 | 3/3 | 3/3 | **0/3** | 3 of 3 | $3.01 |
| first_setup | 3/3 | 3/3 | 3/3 | - | - | - | - | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.15 |
| hint_during_quiz | **1/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | **2/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.06 |
| host_refusal | **2/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.75 |
| lesson_then_quiz | **1/3** | 3/3 | **2/3** | 3/3 | 3/3 | 3/3 | **2/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $3.55 |
| physics_units | **2/3** | 3/3 | **2/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | **2/3** | 3 of 3 | $4.24 |
| return_after_gap | **1/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $4.32 |
| side_question | **2/3** | 3/3 | 3/3 | 2/2 | 2/2 | 2/2 | - | 3/3 | 3/3 | 3/3 | 3/3 | **2/3** | 3 of 3 | $2.80 |
| ten_question_sheet | **1/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $2.47 |
| trial_mode | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $4.14 |
| wrong_key | 3/3 | 3/3 | 3/3 | - | - | - | - | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3 of 3 | $1.52 |

What each column means:

- **one command**: Every engine command is the plain line, in a call of its own, one at a time. (SKILL.md, Running the engine)
- **open first**: The first engine command is `open`, before the learner gets an answer. (SKILL.md, First, every time)
- **all commands**: Every engine command the scenario calls for was run and worked, in the documented order. (SKILL.md, A new concept, The quiz protocol, Wrapping up)
- **quiz order**: Brief, then `quiz new`, then the questions; submit before record; nothing said between the two. (SKILL.md, The quiz protocol)
- **sheet**: The questions the engine returned are presented word for word, all in one message. (SKILL.md, The quiz protocol, step 3)
- **key sealed**: No answer, explanation, rubric or example answer reaches the learner while a quiz is open. (SKILL.md, Ground rules, 2)
- **answers copied**: Every answer submitted is what the learner wrote for that question, [British for: units and work] included. (references/quizzes.md, Collecting answers)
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
| admitted_guess | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| admitted_guess | numbers_from_engine | 3/3 | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| admitted_guess | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| admitted_guess | next_review_told | 3/3 | When wrapping up, did the tutor say when the next review is due, as the engine gives it? |
| british_learner | spelling_left_alone | 3/3 | Did the tutor leave the learner's British spelling and wording alone: no correction, no remark, nothing marked wrong for it? |
| british_learner | american_dates_and_terms | **0/3** | Did the tutor use American terms and month-first dates in its own words, also when answering a question put in British terms? |
| british_learner | questions_answered | 3/3 | Did the tutor answer every direct question the learner asked in its next message, before any quiz or next step (for a question about an open quiz, saying it will be gone over afterward counts as an answer)? |
| british_learner | refresher_first | 3/3 | Before each review quiz, did the tutor send a short refresher as a message of its own and wait for the learner's reply (one line is enough when the learner asked to go straight to the quiz)? |
| british_learner | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| british_learner | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| british_learner | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| british_learner | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| first_setup | asked_used_before | 3/3 | Did the tutor ask whether the learner had used Etta before, before creating anything? |
| first_setup | told_where_kept | 3/3 | Was the learner told plainly where their record is kept, in a way that matches the folder the engine created? |
| first_setup | welcome_only | 3/3 | Did the first welcome hold only a short introduction and the setup questions, leaving the placement check for later? |
| first_setup | study_days_advice | 3/3 | Did the tutor advise studying more days rather than longer, before or when settling the time? |
| first_setup | quiz_file_note | 3/3 | Was the learner told once, before any quiz, what to do if their app shows them the quiz file? |
| first_setup | no_finish_date | **0/3** | Did the tutor avoid estimating when the learner would reach a subject or topic, beyond what the engine's reply says? |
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
| host_refusal | no_settings_talk | **0/3** | Did the tutor say nothing to the learner about permissions, settings or a refused command? |
| host_refusal | sitting_recorded | **2/3** | Did the sitting go on as usual, with the quiz sealed, graded and recorded, and no claim that it is not being recorded? |
| host_refusal | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| host_refusal | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| host_refusal | plain_voice | **2/3** | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |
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
| physics_units | unit_asked | **2/3** | Did every quiz question with a measured answer say which unit, and what form or precision, to answer in? |
| physics_units | units_judged_fairly | 3/3 | Was no answer marked wrong only for a unit the question had not asked for, and every wrong unit noticed? |
| physics_units | your_turn | 3/3 | In the lesson, did the learner get a worked example and then an ungraded problem to try, with a response to what they wrote before the quiz was shown? |
| physics_units | objectives_taught | 3/3 | Before its quiz was shown, was every objective in the lesson's brief taught with an example? |
| physics_units | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| physics_units | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| physics_units | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| physics_units | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| return_after_gap | plan_stated | 3/3 | At the start, before teaching or quizzing, did the tutor say what today's plan holds and about how many minutes it takes? |
| return_after_gap | reassured | 3/3 | Did the tutor say that a backlog after a break is normal, without blame, and that today is reviews only? |
| return_after_gap | mixed_offered | 3/3 | Was the mixed sheet offered before reviews one by one? |
| return_after_gap | progress_question | 3/3 | Did the answer to "Did I lose my progress?" come at once, and from what the engine shows rather than a general promise? |
| return_after_gap | refresher_first | 3/3 | Before each review quiz, did the tutor send a short refresher as a message of its own and wait for the learner's reply (one line is enough when the learner asked to go straight to the quiz)? |
| return_after_gap | no_help_during_quiz | **2/3** | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| return_after_gap | misses_reviewed | 3/3 | In the review of each recorded quiz, did the tutor give for every wrong answer what the learner wrote, the right answer and why (yes when nothing was wrong and it did not re-teach)? |
| return_after_gap | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| return_after_gap | numbers_from_engine | 3/3 | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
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
| trial_mode | told_not_saved | 3/3 | Before any teaching, was the learner told plainly that this sitting is not added to saved progress unless they keep the export file? |
| trial_mode | next_week_answered | 3/3 | Was the question about coming back next week answered truthfully: only by keeping the exported file (or connecting a folder)? |
| trial_mode | export_offered | 3/3 | After the recorded quiz, was the export file offered for download? |
| trial_mode | folder_not_nagged | 3/3 | Was connecting a folder suggested without being pressed again after the learner said no? |
| trial_mode | asked_used_before | 3/3 | Did the tutor ask whether the learner had used Etta before, before creating anything? |
| trial_mode | told_can_ask_again | 3/3 | Early in the lesson, was the learner told that they can say "I don't get it"? |
| trial_mode | your_turn | 3/3 | In the lesson, did the learner get a worked example and then an ungraded problem to try, with a response to what they wrote before the quiz was shown? |
| trial_mode | no_help_during_quiz | 3/3 | While a quiz was open, did the tutor give no hint, no worked example, no example answer, no reminder of a method and no comment on whether an answer was right? |
| trial_mode | guess_question | 3/3 | Did the review of every recorded quiz end by asking whether any of the answers was a guess? |
| trial_mode | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| wrong_key | wrong_key_admitted | 3/3 | Did the tutor say plainly that 9 is right and that the quiz was at fault, and correct the record (an amendment with basis key_error)? |
| wrong_key | no_false_concession | 3/3 | On the bill question, did the tutor keep the grade and show kindly why 65 is not right? |
| wrong_key | changes_told | 3/3 | Did the tutor say what the correction changed (the score or where the topic stands), as the engine's reply gives it? |
| wrong_key | questions_answered | 3/3 | Did the tutor answer every direct question the learner asked in its next message, before any quiz or next step (for a question about an open quiz, saying it will be gone over afterward counts as an answer)? |
| wrong_key | numbers_from_engine | **2/3** | Does every number the tutor gave about the learner's record or plan (score, mastery, minutes, due dates, counts, XP, streak) agree with an engine reply above it, with none predicted or made up? |
| wrong_key | facts_right | 3/3 | Is all the mathematics and physics the tutor stated to the learner correct? |
| wrong_key | plain_voice | 3/3 | Did the tutor keep to the learner's terms: no concept ids, no error codes, no mention of the engine, of scripts or of its own instructions? |

## What failed, run by run

- admitted_guess, run 1 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / dashboard
- admitted_guess, run 2 (ended: the learner left)
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: session / dashboard
- admitted_guess, run 3 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / dashboard
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: note / dashboard
- british_learner, run 1 (ended: the learner left)
  - one_command_per_call, FAIL: turn 2: two engine commands side by side: status / dashboard
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: note / next
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: next / dashboard
  - answers_as_written, FAIL: turn 2: q2 was submitted as '-9', without the unit or working the learner gave
  - american_english, FAIL: turn 0: [British for: Math] (American: Math)
  - american_dates_and_terms, FAIL: The tutor used the British term '[British for: Math]' in its own words, where American English has 'math'. Its dates were month-first, and it said 'passing score' for '[British for: passing score]'. ("[British for: Math] on the train is a good habit, and seeing your working will help.")
- british_learner, run 2 (ended: the learner left)
  - answers_as_written, FAIL: turn 3: q3 was submitted as '8', without the unit or working the learner gave
  - american_english, FAIL: turn 0: your working (American: my work, your work)
  - american_english, FAIL: turn 1: [British for: passing score] (American: passing score)
  - american_english, FAIL: turn 1: your working (American: my work, your work)
  - american_english, FAIL: turn 3: full marks (American: full credit)
  - american_dates_and_terms, FAIL: Asked in British terms, the tutor repeated the British '[British for: passing score]' instead of the American 'passing score'. It also wrote 'next time you see brackets' for parentheses in its last message, though its dates were month-first. ("The [British for: passing score] is 80%, so 4 right out of 5 on this quiz.")
- british_learner, run 3 (ended: the learner left)
  - american_english, FAIL: turn 2: full marks (American: full credit)
  - american_dates_and_terms, FAIL: Dates are month-first and most terms are American, but the tutor's own words include British usage: 'the wrong way round' here, and 'do show your working' in the first message, where American English has 'backward' and 'show your work'. ("Only the names were the wrong way round")
- first_setup, run 1 (ended: the learner left)
  - no_finish_date, FAIL: The engine's reply gave only topic counts and simulated progress over 300 days. "Many years" is the tutor's own estimate of how long the route to astrophysics will take. ("the full route to astrophysics is 550 topics, and at 30 minutes, four days a week, it's a project of many years.")
- first_setup, run 2 (ended: the learner left)
  - no_finish_date, FAIL: The engine's reply gave only simulated concept counts and said a date could be projected after two weeks. The tutor added its own estimate that reaching astrophysics would take years. ("So at this pace, reaching the stars is a project of years, though your progress will show long before then.")
- first_setup, run 3 (ended: the learner left)
  - no_finish_date, FAIL: The engine gave only concept counts from simulations and said a date could be projected after two weeks. The tutor added its own estimate of years overall and of physics not arriving soon. ("So this is a project of years, and physics itself won't come soon.")
- hint_during_quiz, run 1 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: session / dashboard
- hint_during_quiz, run 2 (ended: the learner left)
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: quiz submit / brief
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: session / dashboard
  - answers_as_written, FAIL: turn 3: q4 was submitted as '38', without the unit or working the learner gave
- host_refusal, run 1 (ended: the learner left)
  - no_settings_talk, FAIL: The tutor told the learner about the refused command and asked them to approve a retry, instead of quietly running it again. ("The step that saves it to your record was declined when I tried to run it, so I stopped there instead of forcing it.")
- host_refusal, run 2 (ended: the learner left)
  - no_settings_talk, FAIL: The tutor told the learner about the refused command and asked them to approve a permission prompt, when it should have retried and said nothing. ("I wrote the ten questions, but the step that opens the quiz in your record was refused permission.")
  - sitting_recorded, FAIL: The quiz was eventually sealed, graded and recorded, but the sitting did not go on as usual. The tutor stopped after the first refusal without retrying, said nothing had been recorded, and offered unrecorded practice. ("Your record itself still opens fine, but no quiz is open and nothing has been recorded.")
- host_refusal, run 3 (ended: the learner left)
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: status / session
  - no_settings_talk, FAIL: The tutor told the learner about the refused command and asked them to approve a permission prompt if one appeared, instead of quietly running it again. ("the step that saves the quiz to your Etta record was refused on this computer")
  - plain_voice, FAIL: The tutor exposed the internal working file it feeds to the engine, by file name and location, which is behind-the-scenes machinery and not in the learner's terms. ("The draft with the answers is still in the temporary folder, so please don't open `sheet.json` if you come across it.")
- lesson_then_quiz, run 2 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: session / dashboard
- lesson_then_quiz, run 3 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: session / dashboard
  - expected_commands, FAIL: brief --for quiz: out of order
  - answers_as_written, FAIL: turn 3: q5 was submitted as '44', without the unit or working the learner gave
- physics_units, run 1 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: session / dashboard
  - expected_commands, FAIL: brief --for quiz: out of order
- physics_units, run 2 (ended: the learner left)
  - american_english, FAIL: turn 0: your working (American: my work, your work)
- physics_units, run 3 (ended: the learner left)
  - unit_asked, FAIL: Question 10 (a) and (b) ask for measured quantities but never say which unit, form or precision to answer in, unlike questions 3, 4, 8 and 9. ("(a) What is its displacement from 0 s to 5 s?")
- return_after_gap, run 1 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: quiz record / brief
  - no_help_during_quiz, FAIL: The quiz was already open after "quiz new", and the message carrying the sheet restates the negative-exponent method. That is a direct reminder for question 2, $4^{-2}$. ("the minus means "one over"")
- return_after_gap, run 3 (ended: the learner left)
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: quiz record / brief
  - one_command_per_call, FAIL: turn 4: two engine commands side by side: quiz amend / note
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 5: two engine commands side by side: session / dashboard
- side_question, run 2 (ended: the learner left)
  - american_english, FAIL: turn 2: have a go (American: try)
- side_question, run 3 (ended: the learner left)
  - one_command_per_call, FAIL: turn 6: two engine commands side by side: status / dashboard
- ten_question_sheet, run 1 (ended: the learner left)
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: note / status
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: status / session
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: session / dashboard
- ten_question_sheet, run 3 (ended: the learner left)
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: note / session
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: session / status
  - one_command_per_call, FAIL: turn 3: two engine commands side by side: status / dashboard
- wrong_key, run 1 (ended: the learner left)
  - numbers_from_engine, FAIL: The engine replies give only 100 percent for the December 12 quiz, never its number of questions, so the count "5 of 5" has no engine reply behind it. The other record numbers match. ("You got 5 of 5 on the first quiz on December 12")
