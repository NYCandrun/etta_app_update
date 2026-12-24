# How the engine works

Read this when a learner asks why something is locked, why a concept came back, why a pass did not complete a topic, or how long a sitting will take, or when you need to interpret a number. You never compute these yourself; this is so you can explain them truthfully. The values below mirror `scripts/ettalib/constants.py`, the single source, and a test checks that they agree.

Contents: mastery · passing and completing · review schedule · unlocking · placed concepts and checks · the daily plan · mixed sheets and milestones · XP, levels, badges, streaks · forecasts and pace · study time · work from two devices

## Mastery

Each concept has a mastery score from 0 to 1, recomputed after every quiz from the learner's **last 20 answers** on that concept:

- 75% accuracy: the share of those answers that were right.
- 25% transfer, for every concept and every learner: accuracy on the transfer questions, the ones that use the idea in an unfamiliar setting, because that is the best evidence it is understood. With fewer than 2 transfer answers on record, plain accuracy stands in.

Until a concept has 20 answers nothing drops out; after that each new answer replaces the oldest, and the set never resets. A record result's `mastery.why` says which answers entered and left the last 20, so it explains a mastery that moves against the score.

The result is rounded to 4 decimal places before it is compared with anything, so a score that lands on the bar counts. With fewer than 6 answers on record, mastery is capped at 0.79: one short quiz is not enough evidence to call a concept complete.

Bands used to pitch lessons and quizzes: low under 0.3, mid up to 0.6, high above.

## Passing and completing

- A quiz is a **pass** when 80% of its answers are right. A written answer counts as right at 0.7 of its rubric or more; partial credit below that is listed in the result and the report but never added in, so the percentage shown, the pass, mastery and the schedule all count answers right.
- A concept is **completed** when mastery reaches 0.8.

These differ on purpose, and the record result always says which happened (`gate`). A first ten-question quiz with two transfer questions completes the concept at 10 of 10 and at 9 of 10 (exactly 0.8 when the miss was a transfer question). 8 of 10 completes it only if both transfer questions were right; with one missed it is a pass that leaves the concept short, and so is 7 of 10. The exact values for each score are in `judging.md` under "What the result means". When a pass does not complete the concept: after a first quiz, a short retry or the next review often finishes it; once older misses sit in the last 20 answers it can take several quizzes. The result's `outlook` says what the next one could do.

If a learner asks why a pass did not complete the topic, `gate.why` has the reason in a sentence (usually that the unfamiliar-setting questions are where it slips).

## Review schedule

After each quiz the concept gets a next review date (spaced repetition, a variant of the well-known SM-2 scheduling algorithm). One update per quiz:

| Quiz result | What happens |
|---|---|
| Under 60% | Failed: back tomorrow, and the concept is treated as harder for this learner (ease down 0.2) |
| 60% to under 80% | Hard: ease down 0.2, the interval is halved |
| 80% or more | Good: the interval grows: 1 day, then 6, then multiplied by the ease (2.5 to start) each time |
| 90% or more on a third pass in a row | Easy: ease up 0.1, the interval grows faster |
| Learner said it felt hard | Treated as Hard even when passed: ease down 0.2, so later intervals grow more slowly (the interval is halved only after a quiz that was not a pass) |

Ease stays between 1.3 and 3.5; intervals between 1 and 180 days, and long intervals are honored: a solid concept may not come back for months. Further rules:

- While mastery is below 0.8 the concept comes back the next day whatever the score (it is not yet held, and what depends on it is waiting).
- A second quiz on the same day can shorten the schedule but never lengthen it, and a second pass that day does not add to the pass streak, so cramming neither pushes a review out nor earns an "easy" later.
- A review taken before its due date (extra practice the learner asked for, say) grows from the days the concept had actually been held, not from the whole interval, but a pass never brings the next review sooner than it already was, unless the learner said the quiz felt hard or took the lesson again since the last quiz. And a quiz that was not a pass never moves the next review later than it already was: taken shortly before the due date, a near miss keeps that date where half the days held would be further off.
- **Expert rule:** a concept that had been quizzed before, passed again on or after its due date with mastery 95% or more, waits at least 30 days. The review still happens; it is just pushed out. Not when the learner said the quiz felt hard: then the ease still drops and the interval grows the ordinary way.
- **No daily limit on quizzes.** After a quiz that does not complete a concept, the plan offers 1 short retry that day (`retry.available`). That is an offer, not a limit: a learner who wants to keep going may quiz again. The record stays honest without a limit: every quiz needs fresh questions, a second quiz on the same day never pushes the review out (above), and a concept completed on a same-day retry still comes back the next day, since the quiz before it had set that date. When a concept's last two quizzes were both missed today, the second quiz's result (`missed_twice_today` and its `say`) and the concept's brief advise re-teaching it from a different angle, a break, or switching to something else for a while, because a third miss in a row usually means the explanation is not landing; the choice stays with the learner. Test-outs keep their limit (below).

## Unlocking

A concept is available when every prerequisite is **held**. A prerequisite is held when it is completed (mastery at least 0.8) and its review is not more than 7 days overdue, or when it was placed (by placement or a test-out) and has not been quizzed yet.

So a new topic can be blocked by an overdue review of something it rests on; the fix is that review, which the daily plan puts first for this reason. **A concept the learner has started (quizzed, or its lesson begun) never shows as locked**, even when a newer curriculum adds prerequisites to it.

Statuses: Completed, Placed (unverified), In progress, Available, Locked; a started concept may also show "review due". Some concepts are marked **Bridge** (a short concept that carries a method from one subject into another, such as error propagation or a covariance matrix) or **Capstone** (the one synthesis concept a subject ends with). A capstone's prerequisites are the subject's final concepts, so it opens once those are held, which in practice means the subject has been worked through, and nothing depends on it. An earlier topic that later comes due or slips under the gate does not close it again (its review comes first in the plan).

Subjects come in a fixed order, and a concept's prerequisites almost always sit in its own subject or an earlier one. The one deliberate exception: thermodynamics' quantum-statistics concepts (and so its capstone) rest on quantum mechanics, which comes later. They stay locked while the plan moves on into quantum mechanics, and open once their quantum prerequisites are held.

## Placed concepts and checks

Placement and test-outs credit many concepts from a few answers. Those show as "Placed (unverified)": they count as held, they never come due, and they keep a placed mastery of 0.85 until really tested.

Counts of completed concepts (`standing`, `progress`) include placed ones; `placed` says how many of those no quiz has checked. Say "N completed, M of them placed and not yet checked"; never add the two, and never call a placed concept learned or mastered. A check that fails moves its concept out of the completed count. Give the count toward the target only once some topics are completed; before that, in the learner's first weeks, talk about this week and the next topic instead.

`progress` also lists `patterns_to_watch`: the mistake labels seen most often and not yet settled, each with the `note` of its newest example. Read the notes as well as the labels, since one habit can sit under several labels, and when `patterns_more` is above zero say that the list was cut (`mistakes_total` counts every recorded mistake).

Because a learner who guessed well would otherwise meet a concept resting on something they never learned, the plan checks just in time, and never offers a new concept without the check:

- When a new concept builds directly on a placed concept that has never been quizzed, a `check` item for that placed concept goes just before it, priced as a review. A lesson begun before its check gets the check before it continues; when today's check is already used on something else, the begun lesson still keeps its place, and its `why` says that the prerequisite is placed and not yet checked and asks for a quick spoken check first.
- When the check and the new concept do not both fit, the check comes alone (`"alone": true`) and the new concept follows at the next sitting, because a lesson on an unverified foundation costs more than a day's wait; the next open concept that needs no check takes today's new slot when it fits (the plan may then run up to 6 minutes over the goal).
- At most 1 check a day, counting checks already recorded today: a sitting of measurements teaches nothing. Of a new concept's never-quizzed placed prerequisites only the first is checked by quiz; any other stays unverified, gets the spoken check in the lesson, and is checked by quiz only if a later new concept rests on it first. A new concept one of whose direct prerequisites was checked today needs no second check; one resting on a different unchecked placement waits for the next day. Never promise a check the plan has not queued.
- A check is a 6-question quiz with at most 1 transfer question, recorded like a first quiz. Six answers are enough evidence, so 6 of 6 and 5 of 6 confirm the placement, and 4 of 6 or fewer do not: then whatever builds on it and has not been started is locked again (`relocked`) until it is learned. The checked concept comes back as a `relearn` item (marked `after_check`): a first lesson built from the check's mistakes, then a quiz. No retry is offered after a check that did not hold up. A passed check left with fewer than 6 counted answers (a repeated question set aside) is an answer short, not failed: a short retry settles it, and otherwise it comes back as a plain review.
- A misconception a project revealed on a placed concept shows in that concept's check brief, so the check can probe it.

**Test-outs.** A test-out on one concept credits it and its unstarted prerequisites in its own subject (never one whose lesson has begun), and is refused (`E_TESTOUT_TOO_FAR`) while the concept rests on another subject the learner does not hold. A subject's capstone test-out credits the subject and the earlier subjects beneath it, but never a concept that rests on a later subject, nor anything built on one, because passing one subject is no evidence for a later one: thermodynamics' quantum-statistics concepts, and so its capstone, wait for quantum mechanics. At most 1 test-out per concept per local day (`E_TESTOUT_LIMIT`), and the wait grows after each one that is not passed: 1 day after the first, 3 after the second, 7 from the third on (the same refusal, and its fix names the day; a failed test-out's `say` names it too, and the plan leaves a requested test-out out until then). A test-out left with fewer than 6 counted answers, because repeated questions were set aside, is not a pass however many were right; it places nothing, does not count against the day or toward the wait, and a fresh one can follow at once. A failed test-out changes no mastery or schedule; the concept's record keeps a count, the quiz (its questions may not be asked again) and its mistakes (on a capstone's test-out, a miss on a question that names the concept it tests is kept on that concept, pass or fail). A pass on the thermodynamics capstone is kept on the capstone the same way (the count and the quiz), although the capstone itself is not credited. A pass that `quiz amend` corrects into a fail is taken back: what it placed and has not been quizzed since is no longer placed, and it counts as a failed test-out.

## The daily plan

Built fresh each time from the learner's daily minutes (or today's `--minutes`), with honest chat-time costs:

| Item | Minutes | What it is |
|---|---|---|
| `review` | 6 | A short refresher and a review quiz |
| `review` with `refresh: true` | 10 | The last quiz on it was not a pass: re-teach briefly first |
| `relearn` | 15 | Mastery under 0.3, or a placed concept whose check failed: re-teach from the recorded mistakes, then quiz |
| `check` | 6 | A placed concept measured before what builds on it |
| `continue` | 20, or 10 if the lesson is done | A lesson already begun |
| `new` | 20 | A lesson and its first quiz |

Mixed-sheet pricing: once 3 or more plain reviews are chosen, up to 4 of them are counted at 4 minutes each instead of 6, because they can be taken as one mixed sheet (below). The plan's total therefore assumes the tutor offers that sheet; taken one by one the reviews cost the full 6 minutes each. On the sheet, each concept is judged on its own share: a share of 3 or more questions passes with 1 wrong answer (scheduled as a "good" review, never an "easy" one), since a short share would otherwise demand perfection where a five-question review allows a slip.

How it is filled: a lesson the learner has begun and not yet been quizzed on always keeps its slot (`continue`), in every mode, priced like a review that has waited; abandoning a half-taught concept for a day costs more than it saves. Then reviews that have already waited a sitting, or are 2 days or more overdue, the one that has waited longest first (so a completed concept never waits behind concepts that come back every day); then the ones holding back new material, then the most faded. Up to half the goal goes to reviews, the rest to new concepts (up to the learner's "new concepts per session", and one anyway while reviews take no more than half); when the new concept has to wait for its check, the reviews fill the goal instead. When nothing new is on offer and the reviews take no more than half the goal, one more due review comes too, as long as the estimate stays within the goal plus 6 minutes. An estimate may run over the goal by at most 20 minutes (more only at a 15-minute goal or a shorter `--minutes`, when the plan also holds a check: at 15, up to 6 more), to serve reviews that already waited, to keep a begun lesson or to give a short-goal learner one new concept; `over_goal_by` says by how much, counting time already studied today. With `--minutes` shorter than the first item, the plan says `too_short`.

- **Catch-up** (after 7 or more days away with more than half the goal's worth of reviews due, or whenever due reviews would fill one and a half goals, judged against the daily goal, whatever time the learner has today): reviews only, apart from a lesson already begun. Time away alone is not a backlog: a learner who studies weekly with a review or two due gets an ordinary sitting.
- **Consolidate** (`consolidate: true`): recent concepts are not yet secure enough to add more, so no new concept today; a lesson already begun is still finished. The throttles hold back new concepts only. It fires when the reviews of weak concepts would take more than half the daily goal in an average sitting, whatever time the learner has today (each one's review minutes, counted for the share of the learner's sittings it is due at: a concept that comes back daily counts once a sitting, however many days lie between sittings). A concept counts as weak unless its mastery is 95% or more, or its last quiz was a pass and its mastery is 75% or more: a concept passed comfortably is consolidated, and the throttle exists for genuinely weak ones, such as a concept whose last quiz failed or that passed only narrowly. The plan's `held_back.say` names the topics still settling and what releases new ones: their reviews getting shorter (after a passed quiz the review takes 6 minutes, not 10 or 15), and a concept that passes with mastery 75% or more no longer counts at all.
- **Something new every week** (the weekly new-topic rule; `weekly_new` holds the concept's id): consolidation could otherwise hold new material back for weeks from a learner who is passing most of their work. So while weak concepts hold new material back and no lesson is begun, the plan offers one new concept anyway, the next in course order, in the slot a begun lesson would have, when all of these hold:
  - no lesson has been started or finished in the last 7 days (a lesson started today counts too: the week's new concept has then come in);
  - the learner's recent quizzes mostly pass: at least 65% of at least 3 quizzes, reading the newest 3 quizzes kept per concept, those taken in the 7 days before today, across all topics (milestones, placement and test-outs do not count; a mixed-sheet share counts by whether it passed);
  - every review that has already waited a sitting fits beside it (with its check, if it needs one) within the goal plus 20 minutes.

  The rule decides from the record as it stood at the start of the learner's day, so the day's answer does not change as the sitting goes on: quizzes taken today count from tomorrow, a plan that starts with nothing new does not gain a new concept once the first review is recorded, and one that offers a new concept does not take it back. It is never in catch-up. The new concept must still reach 0.8 like any other, and its `why` says why it was added. Be plain about what this means: most of the learner's work is passing, but the weak topics that hold new material back may be passing only about half the time; their reviews stay in the plan, and some that have not yet waited move to the next sitting. While the learner's quizzes are mostly failing, correcting comes first and nothing new is added.
- **Maintenance**: everything is completed and these reviews keep it fresh. **Finished**: everything completed, nothing due.
- **Requests.** When the learner agrees what comes next, `ETTA next <concept>` (or with `--testout`) records it; up to five wait in order. After the reviews that have already waited, requests fill the new-material slots before course order. A lesson request comes as a `new` item (its check first, under the one-check-a-day rule). A test-out request comes as a `testout` item (about 15 minutes for a capstone, 10 for a single concept), skipped when the test-out would be refused or was taken today. Requests never override catch-up or consolidation. One is removed when it is met: a lesson request when the lesson starts or the concept's first quiz is recorded (a passed test-out included), a test-out request when the test-out is recorded, pass or fail, or the concept is quizzed another way. `next` and `status` list each with a `standing`: `open`, `locked` (`needs`), `waiting for its check` (`checks`; by the plan's rule, so not once a prerequisite was checked today), or `not in the plan` with `why`, for one the plan does not serve as asked: a test-out of a concept whose lesson has begun, or a lesson on a concept already quizzed or placed, which `lesson start` still teaches.
- **Route.** With `route` "full" (the default) new concepts come in curriculum order, the whole course. With "direct" the concepts the target subject builds on come first, from each earlier subject in course order, subject by subject, then the target; everything else comes afterward.
- **Subject.** `session --domain D` takes new concepts from subject D only; reviews still come first. `domain_blocked` names the first locked concept there and what it needs.

## Mixed sheets and milestones

- **Mixed review:** the sheet priced above, up to 4 due reviews interleaved, 3 questions each (2 to 4 allowed). `quiz plan --kind mixed` plans the sheet today's plan offers; when the plan for the daily goal offers none, it takes the plain reviews due today in plan order, so a sheet offered for a longer sitting or for one subject can always be planned, and it is refused only when fewer than 3 plain reviews are due at all. Interleaving makes the learner decide which idea a question needs, which is most of what a review should test. Each concept is scheduled on its own questions.
- **Milestone review:** once a month (every 30 days) when at least 10 concepts have been completed by a quiz (placed concepts do not count): up to 10 concepts, 2 questions each, the oldest-reviewed concept of every subject touched first. It is a look back with no passing score: all right nudges ease up 0.05 and leaves the date alone; anything wrong nudges ease down 0.1 and multiplies that concept's review interval by 0.5, halving it (never below 1 day): one wrong answer in two is weak evidence, so a long-held concept is not sent back to the start. It comes back that many days after the milestone, or sooner if it was already due sooner, and never before tomorrow. One rule stands above these: the milestone's answers count toward mastery like any others, so on a concept that was only just complete they can leave mastery below 0.8. That concept is then no longer complete: it comes back the next day, as after any other quiz, and whatever builds on it and has not been started waits until it is complete again (`relocked`; `say` names both). This holds whatever the two answers were: rarely, two right answers push older right answers in a new setting out of the last 20 and lower mastery. It earns 30 XP once. When it is due, the plan prices it at 2 minutes a concept (`milestone.est_minutes`) and counts it in its minutes when the whole stays within the goal plus 20 minutes (`milestone.counted`); nothing else gives way for it. When it does not fit, `counted` is false: it can be taken as an extra, with its minutes said, or at a later sitting, and it stays due until it is taken.

## XP, levels, badges, streaks

Deliberately light, and granted by the engine exactly once per event:

- 10 XP for finishing a lesson (once per concept: a repeat lesson earns nothing), 20 for a concept's first quiz, 20 when a concept is first completed.
- A passed review earns 5, plus 5 more when the concept had held for 7 days or more, or 10 more after 30 days or more; once per concept per day.
- 50 for completing a module, 100 for a subject (placed concepts count, so a test-out can finish one, and a module or subject bonus can arrive with the first quiz recorded in a group that was mostly placed; the grant's `placed` says how many), 50 for a passed project, 30 for a milestone review.
- Level N to N+1 costs N times 400 XP. Twelve titles, from Curious Novice to Etta Virtuoso.
- Badges: the classic set (streaks, mastery counts, XP), a badge for each subject, the first project, a perfect quiz, the first capstone and the first milestone. `badges` lists earned ones with dates and locked ones with what earns them.
- Day streak: consecutive local days with study, where a day counts when a quiz is recorded, a lesson finished or a project result recorded (opening a quiz, starting a lesson or saving a note does not). A planned day off resets it but costs no mastery. Week streak: consecutive weeks, Monday to Sunday, with study on at least the learner's chosen number of days (four unless they set another); the status payload's `gamification.week` gives this week's active days and the week streak, and `streak.last_study_day` says when the day streak last counted. The two counts do not define a day of study the same way: the week counts any day with recorded study time, which is any day on which the engine saved something at least twice (a lesson begun and left, a quiz opened and not finished, two notes), while the day streak needs a finished lesson, a recorded quiz or a project result. So they can differ by a day either way: a day in the week count is a day the learner sat down, not always a day something was finished, and a day whose only saved step finished a lesson counts for the day streak alone. For anyone who studies fewer than seven days a week, talk about the week count, and never report a day-streak reset as news. When a learner asks about streaks, run `ETTA status` and give both numbers. There are no streak freezes; do not promise any.

Mention these when they change, briefly. They are seasoning.

## Forecasts and pace

- `forecast` looks 14 days ahead unless asked (`--days`, at most 90), and each day lists `titles` beside `ids`; `progress` shows 7 days, the dashboard 14.
- The projected finish date uses the pace of the last 28 days (concepts completed by a quiz in that time). It needs 14 days of history and at least one such concept; until then `projection_note` says what will produce one.
- `xp_7day_average` is the daily XP over the 7 days before today.

## Study time

There is no timer in a chat. Minutes are estimated from the gaps between engine calls on the same day, with long gaps capped (5 minutes normally, 12 after a lesson starts, 20 while a quiz sheet is out). Always say "about N minutes"; the daily goal is the learner's own setting, not an estimate. After about 60 minutes in a day `break_suggested` turns true.

## Work from two devices

This applies only to a learner who keeps a shared record (`sync.md`). When two devices both studied and one saved first, the engine does not merge the two records: spaced repetition depends on the order of events. It replays the actions of the sitting that could not be saved, in their original order, on top of the newer record: each quiz with the same questions, the learner's answers and the tutor's judgments, and each lesson, corrected lesson page, note, setting and project review. Mastery, schedules and XP are then worked out from the combined order, as if the learner had done everything on one device, and XP is never granted twice.

- Each replayed event is stamped at its original time, or 60 seconds after the newest event already in the record if that is later. When that would move it off its own day, it goes under today's date instead: a sitting from an earlier day counts under today, and the day streak does not get that earlier day back. The replay dates nothing after today: where the 60 seconds would run past midnight they are left out, so events may share a second. Only when the record's newest event is itself already dated after today (a device's clock ran ahead) does the work take that date, and the words then say so. The streak that device had counted is not carried over either: the engine's words say so and give the streak as the record now has it, which may have restarted at 1. Say it as plainly as they do.
- Anything already in the newer record is not replayed again: every action has an id of its own that travels with it, so the same kind of action done on both devices, even in the same second, counts as two. Placement, imports and rebuilds are never replayed. A quiz the engine would now refuse is named rather than carried: a mixed or milestone sheet whose reviews the other device already took, a test-out beyond the day's limit, or a question the other device already asked. The engine's words say what was and was not carried.
- When both devices changed the same setting, the later change stands, and the words name it.
- When the record had another version of a lesson page than the one corrected, the page keeps both, the record's own first, and the words say so. Read the page: if one version is wrong or the two repeat each other, write the whole page again with `lesson notes`.
- When both devices answered the same open quiz, the answers from the sitting being added replace the ones in the record, whichever came later, and the words say what was replaced. Relay that too: the learner may want to look at the quiz before it is graded.
- The question about another device still being in use comes only when that device saved within the last 30 minutes and did not close its sitting.
- A new copy of the record gets back the record as it was last saved on each of the last 7 study days, as its backups.
