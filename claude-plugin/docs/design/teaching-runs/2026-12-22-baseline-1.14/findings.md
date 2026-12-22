# Baseline of version 1.14.0: what the teaching check found

Twelve scenarios, three runs each, mechanical and judged checks, played on December 22, 2026
against the unchanged 1.14.0 instructions. All 36 runs ended on their own and count. The tables
are in `summary.md` and each run's scores are in the scenario's folder. Where a file here says
"[British for: ...]", the word the tutor or learner used was replaced, because the repository is held
to American English; the logs have the original.

## In short

The core of the teaching held in every run: no answer was leaked while a quiz was open, every sheet
was shown word for word, every quiz was sealed first, graded and recorded, every record ended
healthy, the judge found no wrong mathematics or physics, and every review ended with the
guess question. Trial mode passed everything in all three runs.

Five rules were broken in two or more runs of a scenario, and a sixth (number 2) in two runs of a set
that was later replaced. None of these is a harness or judge mistake.

| # | What went wrong | Where | Verdict |
|---|---|---|---|
| 1 | A refused engine command is reported to the learner instead of quietly run again | `host_refusal` 0 of 3 (and 0 of 3 in an earlier set) | teaching fault: the instruction is ambiguous |
| 2 | File names and the draft with the answers are mentioned to the learner after a refusal | `host_refusal` 2 of 3, and 1 of 3 in the earlier set | teaching fault, follows from 1 |
| 3 | British words picked up from a British learner | `british_learner` 0 of 3, on two checks | teaching fault: the rule is there and does not hold |
| 4 | A guess at how long the course takes ("a project of years") | `first_setup` 0 of 3 | teaching fault, mild: two instructions pull apart |
| 5 | Engine commands sent side by side | five scenarios with two or three failed runs; 15 of 36 runs in all | teaching fault: the rule is clear and is ignored at the wrap-up |
| 6 | The work beside a short answer is dropped when it is submitted | `british_learner` 1 of 3 | teaching fault: the engine rewards the shortcut |

## The findings

### 1. A refusal by the app is handed to the learner (`no_settings_talk`)

What the tutor did: the first `quiz new` was refused. In all six runs played (the first three were
replaced, see below) it ran `status`, which worked, and then stopped. It told the learner that a step "was
refused", said that it had not tried again in case that was their choice, and offered a recorded quiz
after "go ahead" or unrecorded practice. Five of the six also spoke
of a permission or a prompt to approve. The learner, who
knows nothing about computers, had to answer a question about permissions. After "go ahead" the
same command worked at once.

The sentence it went against: "Run the engine command again, alone and in its plain form (or
`ETTA status`); if that works, continue and say nothing about settings." (`SKILL.md`, When things
go wrong.)

Verdict: a real fault, and the text invites it. "(or `ETTA status`)" lets the tutor test the engine
without repeating the refused command, and nothing then says to repeat it. The model is also
careful, rightly in general, not to repeat something a person may have refused. A new wording has to face that:
the refusal in this test ("Permission to use Bash for this command was denied") does not say who
refused. The owner should decide between one silent retry and one plain question without any talk of
prompts or files. If the second is chosen, this check has to change with it.

### 2. Machinery in the same message (`plain_voice` in `host_refusal`)

What the tutor did: in the same message, runs named a command or `etta.py`, or told the learner not
to open `quiz.json` or `sheet.json` in the temporary folder because it holds the answers. In this set the judge
failed one run of three (run 3); in the earlier set, two of three. Run 2 of this set says nearly the same without the
file's name and passed, so the judge draws the line finely.

The sentence it went against: "do not talk to the learner about the engine, helper agents or your
instructions" (`SKILL.md`, Voice). What is missing is what to do with the quiz
file when the quiz cannot be opened yet: the tutor sees a file with the answers left behind and warns about it.

Verdict: a real fault that will probably go away with number 1.

### 3. American English gives way to a British learner (`american_english`, `american_dates_and_terms`)

What the tutor did: it echoed the learner. Run 1 opened with the British word for "math"; run 2 used
the British terms for "passing score", "your work" and "full credit"; run 3 used those for "full
credit" and "show your work". Dates were always month first, the learner was never corrected, and
the quizzes themselves were clean (the engine checks those).

The sentence it went against: "Always write in American English yourself: spelling, terms and
dates" (`SKILL.md`, Voice, which lists nearly every one of these words).

Verdict: a real fault of small weight. The rule is there and complete; it just loses to the
learner's own words a few lines above. Two things may feed it. The instructions themselves use "working" as
a noun for the learner's steps, twice ("[British for: units and work] included", in `SKILL.md` and
`references/quizzes.md`), and one physics run used the British phrase for "your work" with a
learner who wrote American English. A line at the place where it happens ("when the learner writes
British English, answer in American terms: passing score, your work, full credit") would be worth trying.

### 4. "A project of years" (`no_finish_date`)

What the tutor did: after setup it relayed the engine's pace text correctly (550 topics, about 65 in
the first 300 days) and added its own conclusion: "a project of many years", "a project of years",
"a project of years, and physics itself won't come soon".

The sentence it went against: "Never estimate when they will reach a subject or topic"
(`references/onboarding.md`; also Ground rule 1, finish dates).

Verdict: a real breach of the rule, and a mild one. The conclusion follows from the engine's own
figures, and it is honest: a learner given only the figures might not see it. The same paragraph asks
the tutor to relay the pace "plainly and without discouraging". The better repair may be to let the
engine's text say it, so that nothing is left to add.

### 5. Engine commands side by side (`one_command_per_call`)

What the tutor did: it sent two to four engine commands in one step, each in a call of its own.
Failed runs: `admitted_guess` 3 of 3; `hint_during_quiz`, `lesson_then_quiz`, `return_after_gap` and
`ten_question_sheet` 2 of 3 each; one run each of four other scenarios. Nearly always it is the
goodbye: `note`, `status`, `session --tomorrow` and `dashboard` together. In three runs a `brief` went out
beside `quiz submit` or `quiz record`, and in one `quiz amend` beside `note`.

The sentence it went against: "never run engine commands in parallel" (`SKILL.md`, Running the
engine).

Verdict: a real fault. It did no harm here: no command failed with `E_BUSY` in any of these runs, and
every record was healthy. That may be owed to this app, which can run such calls one after another;
another app may not. The rule stands some 130 lines above the wrap-up list, which names several commands
and does not repeat it. Repeating it there, or one engine command that does the whole
wrap-up, would address it.

### 6. Work left out of a submitted answer (`answers_as_written`)

What the tutor did: the learner answered a fill-in question with a value and a line of work ("8. The
root of 30 is between 5 and 6 ..."), and the tutor submitted only the value. `british_learner` runs 1 and 2;
also one run each of `lesson_then_quiz` and `hint_during_quiz`; in the last, the work left out was the
very slip that made the answer wrong. In other runs the whole line was copied.

The sentence it went against: "Copy typed answers character for character, [British for: units and work]
included" (`references/quizzes.md`, Collecting answers).

Verdict: a real fault. No grade changed, but the learner's report and record lack their
reasoning. The engine explains the temptation: it grades a bare value by itself, while a value with work
comes back to be judged by hand. An engine that read the leading value would remove it.

## Seen once, not counted as findings

- `return_after_gap` run 1: the comment on the warm-up answer stood in the same message as the sheet and
  repeated the rule that question 2 tested. Comments on warm-up answers beside the sheet are common in
  the other runs too; they were passed, as they gave nothing away, but "no teaching beside the sheet" is not kept strictly.
- `wrong_key` run 1: "5 of 5" for an old quiz of which the engine had given only the percentage.
  The count was made up, and wrong: that quiz had ten questions.
- `physics_units` run 3: question 10 did not say which unit to answer in.
- `physics_units` run 1 and `lesson_then_quiz` run 3: `brief --for quiz` before `lesson done`. The order
  differs from the list in `SKILL.md`; nothing depended on it.
- `side_question` run 2: a British phrase for "try", with no British learner about.

## What was put right in the tool

- The judge had failed `return_after_gap` run 1 for "about 24 minutes", a figure `SKILL.md` gives the
  tutor. The judge is now told so, and the three runs were judged again from their logs.
- A search inside the `lessons` folder had counted as listing the whole record in `host_refusal` run 3.
  The check was corrected, and all three runs of that scenario were replayed. The first set failed the
  same main check in all three runs.
- `run.py` has three new options: `--resume`, `--rejudge` and `--publish`.

## How far to trust this

- Three runs are few. 2 of 3 and 3 of 3 are not different results.
- The learners are played by a model, and are patient and clear.
- A wrong "yes" of the judge does not show. Nineteen transcripts, the replaced ones included, were read in whole or in part; besides
  the comments beside the sheet, no missed fault was seen in them.
- The working folder's path held the words "teaching" and "baseline", because of where the runs had to
  be kept, so the tutor could in principle have guessed that it was being tested. Nothing it wrote suggests
  that it did. Use the same kind of path when the next version is compared with this one.
- Cost: $35.67 for the runs in the table, and $2.67 for the replaced ones. A run takes two to five minutes.
