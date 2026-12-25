# Teaching check: 1.20

- Plugin: etta 1.20.0 before release. The full set was played on development commit 32ac8fc, the two replayed scenarios on the commit that adds this page.
- Models: two, a larger one (as for 1.14 to 1.16) and a smaller one, tried here for the first time
- Runs: all 12 scenarios, three times on each model; then `host_refusal` and `physics_units` three times each again
- Played: 2026-12-25

## Result

| | Checks passed |
|---|---|
| 1.16, larger model | 661 of 696 |
| 1.20, larger model | 663 of 693 |
| 1.20, smaller model | 669 of 695 |

A check is one rule in one conversation. The counts say how closely the tutor follows its instructions, not whether anyone learns more.

## What was repaired because of it

- **A step the app refuses.** The tutor was told to run it again without a word. In six of six conversations it asked instead, and spoke of commands, files and the answer key. It is now told to ask once, in one plain sentence. In six new conversations it did just that, and every judged check passed.
- **Units in a question with several parts.** The rule now says "for each part". On the larger model all three new conversations kept it, where none had before; on the smaller one two of three.

## What remains

- **The larger model** says in its own words that the course is long, beside the engine's figures (three of three).
- **The smaller model** hands in a right physics answer without the line of work written beside it (five of six conversations). No mark changed, but the record then lacks the work. It also names acceleration-time graphs in a table and shows no example before the quiz (five of six).
- **Both** now and then use a British word ("working", "have a go"), mostly with a learner who writes British English.
- Single slips, one conversation in three: a question shown with a small change, a miss reviewed without the learner's own answer, `open` skipped in a chat without a folder.

## How evenly written answers are scored

Twenty written answers, good, middling and poor, were scored five times each by both models. With the smaller model one of the twenty landed on both sides of the pass line (0.7), with the larger one three. Each time a single score of the five stood apart.

## Not covered

No person took part: the learner is played by a model. The shared record, the chat app and Cowork were not played.
