

######## JUDGE platform

## local-first: 7.5
+ Only design with a complete degradation ladder: `open` probes write/rename/read-back and returns `direct|bridge|trial`, every mutating command returns a `sync` list, and SKILL.md carries a degradation matrix and recovery table.
+ Best corruption and sync handling: checksum, `.bak`, newest backup, then rebuild; `seq` behind history replays the tail; conflict-copy siblings are merged by event id (the only design that plans for iCloud/Dropbox or two devices).
+ Machine-readable errors (`ok:false`, `E_...` code, `fix` string, exit 2) and a uniform `--home`, which suits smaller models and fresh-context scheduled runs.
+ Unverified rendering has explicit fallbacks: first-run math render check stored as `settings.math: latex|plain`, typed letters when options contain math, `PROGRESS.md` text twin, SVG title/desc.
+ Timezone uses `zoneinfo` with a `utc_offset_minutes` fallback, covering the undocumented sandbox Python and tzdata.
+ The scheduled task is specified for a fresh start (self-contained prompt, `open` plus `session --brief`, never starts a quiz), has its own eval, and the description names the scheduled run as a trigger.
+ Monthly history files and minutes derived from history timestamps (no separate clock file to write) keep per-write size and write count lower than the other journal designs.
+ A single `engine_profile: v2|exact` switch keeps the Rust fixtures runnable without seven independent code paths.
- `pending/quiz.json` stores the full quiz in plain text. In bridge mode Claude copies that file back through its own context, which defeats the quiz-author sub-agent, and the learner can open the key in their folder.
- Heaviest write surface per session (lesson page, quiz report, journal, dashboard, PROGRESS.md, backup, history, state, .bak). In bridge mode every one is a copy-back; the design copies all of `data/` (history and backups included) with no size or token budget.
- About 13 script calls for a 10-question one-per-turn quiz, each a persistence point and possibly a permission prompt.
- `project submit` hashes submissions with sha256, which cannot work in bridge mode where the script cannot see the folder.
- Two sub-agents assume a filesystem shared with the tutor (`/tmp/q.json` written by the agent, read by the main session). That is unverified and there is no stated check that the file exists before falling back.
- Widget use is gated on the tool existing, not on it rendering; the research records a report that it fails to render from a skill.
- The learner folder has a `data/` directory while SKILL.md says never to open `data/` (meaning the skill's), which is an ambiguous rule for the model.
- The description uses "I don't get it" and "teach me" as triggers, which will fire in unrelated conversations.
- Trial export is offered only at wrap-up; chat sessions usually end without one.
- Roughly 3,900 to 4,300 lines of Python against the platform guidance that unreviewed uploaded skills stay short and auditable.
## fidelity: 7
+ Treats folder reachability as the top risk: `locate` runs write, rename and append probes and reports `fs_mode: direct|shuttle`; every mutating command reports `persisted` and `dirty`; `status` compares `journal_head` with the folder copy to catch a stale working copy.
+ Best key handling: the key is zlib+base64 in `pending/quiz.json`, so it stays opaque even when Claude shuttles the file; grading exists only inside `submit`; `submit` needs an exact id permutation; free response is two-phase with script-side clamp and threshold.
+ Typed `a` to `d` answers are canonical and the widget is per-question opt-in (`widget_ok`), so the quiz never depends on the widget.
+ Dashboard is explicitly self-contained (inline CSS and SVG, no script, no network) with a `Progress.md` mirror for surfaces that cannot preview HTML.
+ Lock file with stale timeout, torn-last-line quarantine, snapshot rebuilt on `journal_seq` mismatch, and a crash-between-append-and-replace test.
+ Fixed `utc_offset_minutes` has no tzdata dependency; `--today` makes tests and scheduled runs deterministic.
+ Plugin wrapper avoids `bin/`, hooks and MCP (Cowork refuses a top-level `bin/`), and the inner skill is uploadable alone.
+ `selftest` under 2 s on install catches a wrong Python or broken port before any learner data is written.
- Most tool calls: 10 `quiz answer` calls plus `next`, `submit`, `finalize`, and each call also stamps `pending/session.json` for minutes. In shuttle mode that is two dirty files to copy back per answer.
- Shuttle mode copies the whole `Etta/` folder to `/tmp/etta-work` (journal, consumed quizzes, lessons, backups) with no minimal set; if the bridge is file tools, that passes through Claude's context.
- The hash-chained yearly journal is brittle on a synced folder: any conflict copy, partial sync or manual edit breaks the chain, and there is no conflict-merge path. A growing yearly file is also re-synced whole on every append.
- Journal rebuild "never recomputes history", yet `quiz amend` "recomputes that concept forward" and a guest session must be merged later. Those are inconsistent and leave guest `import` unspecified.
- Guest mode is thin: one backup file at wrap-up; sessions that end without a wrap lose everything.
- Default path relies on plugin sub-agents sharing the sandbox filesystem with the tutor (the agent calls `quiz new` against the working copy). That is unverified, especially in shuttle mode.
- `quiz answer QID --text "..."` puts learner text and LaTeX through bash double quotes, where a dollar sign, backtick or `$(...)` is expanded or executed.
- Seven independent engine switches multiply code paths to test on three model tiers.
- SKILL.md at about 18 KB sits at the edge of the 5k-token body guideline; `Etta Dashboard.html` has a space in its name.
- Rewriting ids to the newer prefixes makes all 12 prefixes collide with newer-app ids that name different concepts, a hazard for import and support.
## learner: 6
+ Depends on the fewest unverified features: bare skill, no sub-agents, no plugin, widget never used for quiz questions, typed answers in any format.
+ Sheet quizzes cut a quiz to two or three script calls and two turns: far fewer writes, copy-backs and permission prompts, and no between-question turns in which to leak a verdict.
+ Best Desktop-offline story: guest mode with a downloadable `etta-carry.json` and `sync --from` union by event id, plus a carry-then-sync round-trip test.
+ The `say` field gives relay-verbatim text, removing model arithmetic and paraphrase errors on smaller models.
+ Does not depend on a wrap-up: minutes are credited lazily at the next `start`; `wrap` always states the next due date, so reminders are optional.
+ Mobile is planned for: value table beside every chart, `math_style: latex|plain`, `quiz_style: one`, and a manual render check on desktop, web, iOS and Android before release.
+ sha256 read-back after every state write detects a bridge that silently drops writes.
+ IANA `tz` with a fixed-offset fallback when the sandbox lacks tzdata.
- No bridge or shuttle mode. `start --search` assumes bash can see the folder path; the research says cloud sessions reach local files through the Desktop app as copies. If bash cannot see it, every session becomes a guest session and durability depends on the learner moving carry files by hand.
- No rename/append probe; atomic rename on a bridged folder is listed as a risk without a fallback mode.
- `.pending/` is a hidden directory inside the connected folder; sync clients and the bridge may skip dot-directories (unverified, no fallback).
- `quiz submit --answers '{...}'` and `quiz record --fr '{...}'` pass learner text and feedback as single-quoted argv; an apostrophe or LaTeX backslash breaks the command. There is no file or stdin alternative.
- State file allowed to reach 150 KB and a yearly log file: both expensive on a synced or bridged folder and unusable through a context-mediated bridge.
- Guest state lives in `/tmp/etta-guest` and the carry file is emitted only by `wrap`; survival of `/tmp` across an idle stop is unverified.
- No lock, and no handling of a scheduled run overlapping an interactive session.
- A 5 to 8 question LaTeX sheet in one message is the least verified rendering case (fallbacks exist but are settings, not auto-detected).
- Equates mobile with "no folder"; the safety doc says web and mobile tasks can reach a linked computer while Desktop is open.
- No `exact` engine profile, so the Rust session fixtures cannot run unchanged.

## per decision
**D1 curriculum source, ids, bundling** winner=local-first
  choice: Older-repo content with ids verbatim and the relaxed pattern `^[a-z][a-z0-9]{1,7}_[0-9]{3}$`; a script-only `index.tsv` plus per-domain JSON; `concept`, `outline`, `search`, `prereqs` as the only access path; `curriculum {id, version}` in the folder marker; add learner's `aliases` table for retired ids. Rename the learner-folder directory so it is not also called `data/`.
  why: Verbatim ids make the Astrolabe database import a direct id match and avoid fidelity's rewrite, which makes every prefix collide with newer-app ids that mean different concepts. All three keep whole subjects out of context equally well.
**D2 learner-state storage** winner=local-first
  choice: JSON snapshot plus append-only history, no SQLite. Keep local-first's probe (`direct|bridge|trial`), recovery cascade and conflict-copy merge. Add fidelity's zlib+base64 key in the pending file, `persisted` flag and lock; add learner's continuous carry file and `sync --from`. Change three things: write history as per-day or per-session segment files, never a growing monthly or yearly file; set a state size budget (sparse concepts, XP derived from per-concept bits, seeds derived from placement); define the bridge set as state plus pending plus new history segment only. Use a non-hidden pending directory and keep the working copy outside `/tmp`.
  why: It is the only design that handles both an unreachable folder and a synced folder. Its gaps (plain-text key, wholesale `data/` copy) are fixed by parts the other two already have.
**D3 script surface** winner=local-first
  choice: Local-first's CLI shape (`--home` everywhere, one JSON object, `E_` codes with `fix`, exit 2) plus learner's `say` field and fidelity's `dirty`/`persisted`. All learner-typed text, feedback and reasons go in by file or stdin, never argv. Run with `python3 -B` so no bytecode is written beside the skill. Add `doctor --env` for a capability report.
  why: Structured errors with a fix string are what a fresh-context or smaller model can act on. All three have an argv quoting hazard; only fidelity and local-first also offer a file route.
**D4 quiz protocol** winner=learner
  choice: Sheet delivery with one `quiz submit` per quiz, answers passed as a file, typed answers only, no widget in quizzes. Take fidelity's script internals: opaque key, exact-permutation check, `needs_fr` two-phase grading, regenerate on reject, retake hash check. Offer one-per-turn as a setting that still batches to a single submit with an optional checkpoint. Inline authoring by default; a quiz-author sub-agent only as an opt-in once evals show a leak problem. Quiz length is a pedagogy call; whatever it is, deliver in sheets of at most five.
  why: Two or three script calls instead of thirteen or more removes most persistence points and removes the turns where a verdict can leak, without relying on sub-agents or the widget.
**D5 adaptive engine** winner=local-first
  choice: One `engine_profile` flag with `exact` kept for fixture verification; latency dropped; explicit seed lists in `placement.json`. Which fixes default on is for the pedagogy judges; from this lens, prefer one profile flag over fidelity's seven switches.
  why: None of (a) to (g) depends on a platform feature once latency is gone. A single profile and data-driven placement give the fewest code paths. All three sets of re-picked anchors are valid ids with the stated tiers (checked against the older curriculum).
**D6 study minutes** winner=local-first
  choice: Derive minutes from history event timestamps with capped gaps (5 minutes, 12 inside a lesson), labelled estimated; credit lazily at the next `open` as learner does; optionally present the goal weekly.
  why: It needs no separate clock file and no extra write per call (fidelity stamps `pending/session.json` on every call), and it does not need a wrap-up.
**D7 gamification** winner=fidelity
  choice: Exactly-once ledger keyed by source, with events in history; state holds a total and compact per-concept award bits; levels and badges derived at render time; announce at wrap-up only. The XP table and level cost are a product choice.
  why: Derived achievements add no stored state to corrupt or shuttle. The expanded ledgers store up to about 2,000 source strings in the state file.
**D8 charts** winner=learner
  choice: Bundle the spec, parser and static SVG renderer (all three agree). Use local-first's single tokenizer with two grammars and its limits; SVG with title and desc; learner's value table in chat and `math_style` setting. In bridge mode leave the SVG as a session file beside the conversation; do not copy it into the folder.
  why: The renderer is the same in all three; learner alone has a fallback that works where neither file preview nor inline visuals render.
**D9 projects** winner=fidelity
  choice: Fidelity's mechanics (`project brief`, `project record --score --files` with names only, projects never touch the schedule by default) with local-first's strict JSON evaluation. Accept chat attachments as a submission path when no folder is reachable. A reviewer sub-agent is optional, with inline review as the stated fallback.
  why: It works in every folder mode. Local-first's sha256 snapshot needs the script to see the folder, and its reviewer agent adds an unverified dependency.
**D10 learner-facing surfaces** winner=fidelity
  choice: Self-contained dashboard HTML with no script and no network, plus a markdown twin, generated on request and at wrap-up. Lesson notes are short and written by Claude straight to the folder with file tools. Script-generated large files stay beside the conversation in bridge mode. Drop per-quiz markdown reports and the daily journal from v1. No spaces in file names.
  why: Leanest surface with an explicit no-network guarantee and a text mirror; local-first's extra files each cost a copy-back.
**D11 packaging and reminders** winner=learner
  choice: Self-contained skill as the primary deliverable; a thin optional plugin wrapper with commands only; no sub-agents by default. Reminders opt-in, specified as in local-first but read-only (no dashboard write); `wrap` always states the next due date. Offer a pure-cloud reminder with the due dates written into its instructions for when the computer is off.
  why: A bare skill has the simplest install and fewest plan and org prerequisites. Commands are verified and cost one JSON file; sub-agents are the part with unverified filesystem behaviour.
**D12 SKILL.md and description** winner=local-first
  choice: Local-first's outline (golden rules, modes, command table, recovery table, degradation matrix) trimmed to about 330 lines and under 5k tokens; no dollar signs in the body; table of contents in every reference over 100 lines; add `compatibility` frontmatter. Description: fidelity's text plus "Astrolabe" and "a scheduled Etta review"; drop "I don't get it" and "teach me".
  why: The recovery table and degradation matrix are what make the platform fallbacks happen in practice. All three descriptions are under 1,024 characters (885, 783, 873).
**D13 pedagogy features** winner=local-first
  choice: Local-first's set (real learner question, enumerated amend bases, amend replays from a stored `before` snapshot), with the explain rung tracked in conversation and reported once at `lesson done` as in learner. Accept photographed working as a chat attachment.
  why: Storing a before-snapshot per quiz makes amend a bounded local operation. Tracking the rung in conversation removes a script call and a write per "I don't get it".
**D14 import, migration, export** winner=local-first
  choice: Local-first's importer (dry run first, Astrolabe SQLite from a read-only `/tmp` copy, title-match for newer-app exports, restorable export v2) plus learner's carry and `sync --from`. Add: require the `-wal` and `-shm` sidecars or a closed app, since both apps use WAL; fall back to JSON export if `sqlite3` will not import; accept the file as a chat attachment.
  why: Most complete and safest, and compatible with verbatim ids.
**D15 test strategy** winner=fidelity
  choice: Fidelity's `selftest` (Rust cases under both profiles, golden replay, rebuild equals incremental, crash between append and replace). Add local-first's evals (corrupt state, scheduled run from a fresh context), learner's carry round-trip and four-surface render check, and a real-Cowork smoke checklist: folder visibility from bash, rename semantics, `/tmp` after idle, clock, widget, LaTeX delimiters, sub-agent filesystem.
  why: Strongest deterministic core. The open platform questions can only be closed by a live checklist, which no design fully specifies.

## errors found
- All three: `--home DIR`, `--root P` and `--search DIR` assume the connected folder is a path bash can address. /tmp/claude-0/s/597588452013/scratchpad/docs/cowork_safety.md (line 119) says a cloud session reaches local files through the Desktop app; "mounted" appears only in the legacy on-computer projects doc. Fidelity and local-first hedge with a probe; learner has no fallback except guest mode.
- Learner: guest mode is described as the mobile / Desktop-closed case. The same doc (line 121) says web and mobile tasks can reach a linked computer while Desktop is open, so the condition is "Desktop offline", not "mobile".
- Fidelity and local-first: the widget is used "when the tool exists". The research records an unverified report that it fails to render when called from a skill, so tool presence is not a sufficient check and neither design says how a failed render is detected.
- Fidelity D6: "at most 600 a day". In /home/user/etta_app_update/src-tauri/src/commands_m3.rs:563 the 0..600 bound is per `add_study_minutes` call, not a daily cap.
- Local-first D7: `domain:<d>` 250 XP exceeds the newer app's `amount.clamp(0, 100)` (/home/user/etta_app_update/src-tauri/src/gamification.rs:43) and is not flagged; learner does flag it.
- Fidelity D2 vs D13: the journal "never recomputes history", yet `quiz amend` "recomputes that concept forward". These cannot both hold, and the hash chain rules out merging a guest session.
- Fidelity D1: the remap is justified as making the id regex hold, but `mech_NNN` already matches it; only six prefixes (203 ids) fail.
- Local-first: "about 4,300 lines of Python" does not match its own module list, which sums to about 3,860.
- Fidelity: SKILL.md at about 18 KB is roughly 4.5k to 5k tokens, at the limit of the documented under-5k-token body, not "comfortably under".
- Checked and correct (not errors): 421 concepts, 122 modules, 38 projects, tiers 90/229/102, 286,328 bytes minified, single root `alg_001`, 177 cross-subject edges; `precalc_001` has 13 ancestors; `astro_001` has 25; learner's five rungs leave 28 algebra concepts unseeded; all re-picked anchors exist with the stated tiers; 93 `#[test]`s in the engine, grading and state modules (141 in the whole crate); 12 titles, 15 badges, level N costs N x 100; `exp(-1/4.5)` = 0.8007; all descriptions under 1,024 characters.

## missing from all
- A costed bridge protocol. No design states the minimal file set that must cross, its size, or what happens if the only bridge is file tools passing content through Claude's context. Needed: a state size budget, small per-session history segments, script-generated large files (dashboard, SVG) left as session files, and Claude-authored files written straight to the folder.
- A third execution mode was not considered: running the script on the learner's computer when Python exists there. This harness's own tools can target an attached machine per call, which suggests the bridge is per-call routing, not a mount (inference from this session, not from the Cowork docs).
- Bytecode: importing the `ettalib` package from the skill directory writes `__pycache__` there if it is writable. Needs `python3 -B` or `sys.dont_write_bytecode`.
- Shell quoting: learner answers and LaTeX contain quotes, backslashes, dollar signs and backticks. No design has a rule that such text never goes through argv.
- Working and guest state are under `/tmp`, whose survival across an idle stop is unverified; and the guest export is produced only at wrap-up. The carry file should be rewritten after every recorded event.
- An environment capability probe and declared requirements: minimum Python version, `sqlite3`/`zoneinfo`/`zlib` availability, clock sanity, `compatibility` frontmatter, and what the learner is told when "Code execution and file creation" is off.
- Forward-compatibility guard: an older skill version opening a folder with a newer `schema_version` or curriculum version must refuse to write. Also no stated update path for a bare skill.
- SQLite import details: both apps use WAL (/home/user/etta_app/src-tauri/src/db/init.rs:20, /home/user/etta_app_update/src-tauri/src/db.rs:49), so a copied `.db` without sidecars is stale; the database lives outside the connected folder; the `sqlite3` module is unverified in the sandbox.
- Chat attachments as an alternative to the folder for project submissions, photographed working and import files, which works when Desktop is offline.
- Reminder fallbacks: a pure-cloud reminder that needs no computer, and behaviour when a scheduled run's permission request goes unanswered.
- Tool-call approval friction: none counts permission prompts per session or tells the learner to allow the script once.
- Privacy note for the learner that folder contents opened by a session are processed on Anthropic's servers (research gotcha 10).
- Protocol for several learners or several Etta folders under the connected roots (learner returns `multiple` but no selection rule).
- Tables of contents for reference files over 100 lines (documented best practice; several references here are 110 to 160 lines).
- An account-side fallback store was not evaluated (artifact storage, a Drive connector, or a project-memory pointer to the folder), even as an optional path.


######## JUDGE pedagogy

## learner: 7.5
+ Sheet quizzes (all questions in one message, all answers in one reply) make the no-feedback-until-submit rule structural and cut a quiz from about 10 answer turns to 2. This is the only protocol of the three that stays tolerable daily for months.
+ The session is budgeted in real chat minutes (about 2 per review concept, 15 per new concept) with reviews served first, plus a catch-up mode after a 7-day gap or backlog. Its 8-message, 23-minute day is the only credible walkthrough.
+ Best treatment of the decay/schedule gap: the gate uses stored mastery plus being on schedule (at most 7 days overdue), started concepts never re-lock, and decay only ranks reviews.
+ The two-beat lesson with an ungraded 'your turn' gives active practice before the quiz. A specific question is answered directly without using a ladder rung, and a prerequisite detour is offered after rung 4.
+ Error patterns reach every question type deterministically (distractor tags, common_wrong on fill-ins), and recent mistakes feed both lessons and quizzes, which the app never did.
+ Unparseable fill-in answers come back as 'uncertain' for adjudication before any verdict, and the checker is extended for pi, sqrt, tuples and tolerance. That means fewer false 'Incorrect' results.
+ Weekly goal and week streak (3 days a week by default), gamification announced only at wrap-up, and 5 XP per review per day so review days are rewarded.
+ Target-aware ordering and 'distance to target' use the real graph. I measured the astrophysics closure at 258 of 421 concepts.
+ The test-out quiz gives the learner an evidence-based way to skip material.
+ The simulator asserts learner-facing invariants: due reviews served within two sessions, no re-lock while on schedule, weekly load within capacity.
- Short quizzes break the mastery gate, and the design does not analyse this. On a 5-question sheet with one transfer item, a single ordinary miss gives mastery 0.74 and a single transfer miss gives 0.49. With one transfer row at 0, mastery cannot exceed 0.75 until a transfer item is answered correctly or 20 answers pass, and the 2-question reviews do not specify transfer items. Combined with its own rule 'mastery under 0.8 forces interval 1', any slip on a new-concept quiz still sends the concept back tomorrow and keeps dependents locked.
- No bridge mode. It assumes sandbox scripts can search and write the connected folder, but the platform report says cloud tasks fetch copies. Losing progress is the top churn risk, and the carry-file sync is only a manual fallback.
- Two-question reviews give a three-level grade (0, 0.5, 1) per concept, and one slip halves the interval. The 0.5/0.8 bands, the -0.15 ease step and prerequisite credit are uncalibrated, as the design admits.
- Placement over-seeds. Rung 4 probes alg_053 (Domain and Range, 12 ancestors, none in modules 9 to 11) yet seeds modules 9 to 12: rational expressions, radicals, quadratics and functions.
- The 350-word cap on lesson beat 1 and the 200-word note cards are hard caps that will be too tight for tier-3 material such as the formal definition of a limit. Depth should follow band and tier.
- Answers are passed as an inline shell JSON argument. Apostrophes, backslashes and LaTeX in free-response text will be mangled; a file should be used.
- No guard against same-day repeats lengthening the interval. The retry quiz's effect on the schedule is unspecified.
- The key stays in the tutor's context. Sheets remove the mid-quiz leak, but 'grade by eye' and soft challenges remain behavioural.
- The init example uses astro_001 as the target, which has only 25 ancestors. The learner would reach the first astrophysics concept and then fall back to rank order.
## local-first: 6
+ The v2 engine is the default and fixes what a learner would notice: score-banded quality, a Hard signal from self-report or two or more explain rungs (the best replacement for latency), and same-day repeats that never lengthen an interval.
+ Most conservative and transparent placement: explicit seed lists, and trigonometry seeded only if the trigonometry probe was right.
+ It spotted that frontier-first ordering starves trigonometry on the real graph and reserves a slot outside the frontier subject.
+ Richest notebook: condensed lesson pages, quiz reports, journal, dashboard with error patterns and a 30-day forecast, and a text twin.
+ Bridge mode, a recovery ladder and conflict-copy union give the most robust persistence story.
+ Review length adapts to ease and streak (5, or 3 when strong). Mastery is capped at 0.79 until the window has 6 rows, the only minimum-evidence rule among the three.
+ The amend taxonomy (key_error, equivalent_answer, ambiguous_prompt voids the question, shown_work) and the needs_judgement pass for fill-ins that fail only the text fallback make grading honest.
+ A failed project records patterns and never touches the schedule, and an isolated reviewer limits sycophancy.
- The default is one question per turn with 10-question quizzes and 5-question reviews. Its own day has 25 answer turns, a 'how did that feel?' turn and about 13 tool calls per quiz. The '31 minutes' is not credible, and sheet mode is only an option.
- The review reserve is still max(1, cap//3), which is 1 at the default goal. Its own walkthrough shows 4 due and 1 served. The gatekeeper rule adds reviews but not capacity.
- The tau change closes the gap only at mastery exactly 1.0. At 0.9 a prerequisite crosses 0.8 at about 53% of the interval (day 8 of 15), so the schedule says '6 days' while the gatekeeper queues it sooner. That gives the learner inconsistent messages.
- The decayed gate is kept for unattempted dependents, so after a break the frontier still closes behind a queue served one or two a day.
- A quiz-author sub-agent on every quiz adds latency and loses lesson context (which examples were used, what confused the learner). That weakens quiz relevance.
- A 5-minute gap cap undercounts paper work. Daily-streak 'at risk' notifications are more pressure than an adult studying three days a week needs.
- The 8-minutes-per-concept sizing is inherited unchanged, so the session plan over-promises every day.
## fidelity: 4
+ Most rigorous numeric story: exact port, bit-level vectors, Rust fixtures run on install, and journal events that store computed results so a rebuild never rewrites history after an engine change.
+ Strongest key isolation and audit: script-held key, exact-permutation submit, key_holder logged, an independent grader agent for challenges, and doctor metrics for upheld challenges and Failed share.
+ Extends error patterns to distractors and fill-ins by default, and saves full lesson notes.
+ The blocking-prerequisite review clause is a minimal, explainable fix for the gap.
+ Shuttle mode with dirty-file lists, a lock file and torn-line quarantine.
+ Explicit, honest switches for every deviation, with the right risks named.
- All-or-nothing Failed stays the default on 10-question quizzes. At 90% per-question accuracy only about 35% of quizzes are perfect, so roughly two thirds of quizzes reset the interval to 1 and cut ease by 0.2. Ease reaches the 1.3 floor within about six quizzes. Its own risk 2 says so, yet the fix is opt-in via a doctor hint.
- Starvation is fixed only nominally: 1 review slot at the default goal, while 2 new concepts a day create more than one next-day review under the Failed rule. The backlog grows without bound.
- Every review is review-mode content plus the standard 10-question quiz, one question per turn. That is about 30 answer turns a day for 2 new and 1 review. The '24 minutes' comes from the app's 8-minute constant.
- The decayed gate is kept. A 9/10 concept (0.86) falls under 0.8 in 2.5 days and a perfect one in 7.8, so dependents re-lock constantly and the learner sees status flip-flop.
- Hard is never produced. Reviews earn no XP (quiz XP is once per concept), so review-heavy days show zero reward.
- Placement at 4 of 5 seeds all 28 trigonometry concepts even when the single trigonometry probe was missed.
- Unparsed fill-in answers are marked wrong and the learner is invited to challenge, instead of being adjudicated before the verdict.
- A fixed UTC offset drifts at daylight-saving changes. Same-day retakes update SM-2 each time, so cramming inflates intervals.
- Its guiding rule (anything that changes what is recorded defaults off) optimises for parity with an app the learner is leaving, not for the learner.

## per decision
**D1 curriculum** winner=learner
  choice: Older content with ids verbatim and a relaxed id pattern. Access only through concept, outline, search and path commands. Add fidelity's '--for lesson|quiz|review' payload shaping. Define the goal target as a whole-domain closure (258 concepts for astrophysics), not astro_001.
  why: Verbatim ids keep older-app imports trivial and avoid remapped ids that look like newer-app ids but mean different concepts. The target path is a real learner feature on the authored graph.
**D2 storage** winner=local-first
  choice: JSON snapshot plus append-only history, with local-first's open probe (direct, bridge or trial), recovery ladder and conflict union. Add fidelity's rule that each event stores its computed result, and learner's guest carry file. Before building, test live how sandbox scripts reach the folder, and keep state compact in case it must pass through file tools.
  why: Lost progress ends a months-long habit faster than anything else. Learner has no bridge mode, and replaying history under a changed engine would rewrite the learner's past.
**D3 CLI** winner=learner
  choice: Learner's bookend surface (start, quiz open/submit/record, lesson-done, wrap; about 10 calls a sitting, with a short 'say' field). Pass answers and judgements by file, never as inline shell JSON. Add local-first's error codes with a fix hint.
  why: Tool calls are latency the learner feels. Thirteen calls per quiz is not tolerable daily.
**D4 quiz protocol** winner=learner
  choice: Sheets by default with a one-per-turn option. The script holds the key and grades objective items. Free response is two-phase with clamping and the 0.7 pass mark. Fill-ins that are uncertain or fail only the text fallback are adjudicated before any verdict. Add fidelity's blank lint and retake content-hash check; use typed answers only for quiz items; resume pending quizzes within 48 hours. No quiz-writer agent on the hot path. Length: 5 or 6 for a 15 or 30 minute goal, the app's 10 (as two half-sheets) for longer goals, with at least one transfer item in every review.
  why: A batch reply removes the mid-quiz leak without sub-agent latency and lets the learner work on paper. Length has to be set together with the mastery gate (see D5).
**D5 adaptive engine** winner=learner
  choice: (a) Learner's reviews-first time budget and catch-up mode. (b) Score bands, with local-first's same-day-repeat guard. (c) Local-first's Hard from optional self-report or two or more explain rungs, folded into the answer message. (d) Learner's schedule-based gate where started concepts never re-lock. (e) A placement sheet with two questions per rung, contiguous rungs, conservative seed lists like local-first's, and learner's test-out. (f) Consistency 0 below 50% accuracy. (g) Learner's distractor tags and common_wrong. Keep an 'exact' profile for fixtures only. Recalibrate the gate for short quizzes: use the transfer term only with at least 2 transfer rows, and simulate sittings-to-Completed by quiz length.
  why: Learner fixes what is felt over months, but only a hybrid closes its short-quiz gate hole and the over-seeding.
**D6 minutes** winner=learner
  choice: Sum of gaps between script calls, capped at about 12 to 15 minutes because sheet answers involve paper work. Label it approximate and frame it as a weekly target (days times minutes).
  why: A 5-minute cap undercounts sheet work, and a weekly frame suits adults who study three days a week.
**D7 gamification** winner=learner
  choice: Source-keyed exactly-once ledger including a per-day review grant. Week streak as the headline with the day streak ported underneath. Levels at N times 400 and derived badges, announced only at wrap-up. No freezes.
  why: Rewarding reviews aligns XP with what retention needs. Fidelity gives zero XP on review days.
**D8 charts** winner=local-first
  choice: Bundled etta-chart to static SVG with the app's constants, alt text, dash plus marker per series, and one tokenizer with two grammars. Add learner's small value table in chat. Charts in lesson and explain only.
  why: Most complete and accessible spec. The table covers surfaces where the file does not open inline.
**D9 projects** winner=local-first
  choice: Local-first's brief, file snapshot, criteria JSON, pass at 70 adding one transfer row per required concept, and a fail recording patterns only. Offer projects at module boundaries and gate on held concepts (learner), not decayed mastery. The isolated reviewer is optional.
  why: Feeding project errors into reinforcement while never punishing the schedule is the best use of projects. Module-boundary pacing stops them interrupting daily flow.
**D10 surfaces** winner=local-first
  choice: Dashboard plus a text twin, condensed lesson pages, quiz reports, a forecast and error patterns to watch. Add learner's distance-to-target and mastery trend. Status always shown as glyph plus word.
  why: A growing personal notebook is the durable value a chat tutor otherwise lacks.
**D11 packaging** winner=learner
  choice: Bare skill first, laid out to drop into a plugin. Add commands later. Agents only off the hot path (independent re-derivation for challenges, project review). Reminders opt-in after a few sessions and never starting a quiz.
  why: Per-quiz sub-agents cost latency and lesson context for a leak that sheets already remove.
**D12 SKILL.md** winner=learner
  choice: Learner's outline with onboarding in a reference file, a short unbendable-rules block at the top (fidelity) and a failure and degradation table (local-first). No dollar-sign math in the body. Description as in learner, plus 'graded only after the whole quiz is submitted'.
  why: Keeps the body about the daily loop, which is what is loaded on every sitting.
**D13 pedagogy features** winner=learner
  choice: Two-beat interactive lesson without a hard word cap (depth by band and tier). Ladder with local-first's visual rung and labelled strategy; a real question does not use a rung; prerequisite detour at the top. Mistake-targeted lessons and quizzes with a short retry. Struggle detour with unverified seeds first. Local-first's amend bases, with Claude re-deriving before upholding.
  why: Active practice and targeted retry are the pedagogical core. The amend taxonomy keeps challenges honest.
**D14 import and export** winner=local-first
  choice: Older-app database import by id (read-only copy), newer-app export via the 71 title matches plus a seeding proposal the learner confirms, dry-run first, and a restorable export that includes streak, seeds and onboarding.
  why: Most complete. Learner confirmation prevents silent over-seeding.
**D15 tests** winner=learner
  choice: Learner's 180-day simulator invariants as release gates, extended with sittings-to-Completed and review load by quiz length. Fidelity's Rust fixtures under the exact profile. Local-first's evals: mid-quiz 'was that right?', resume, corrupt state, scheduled run, challenge the key.
  why: Only the simulator tests what the learner experiences. The fixtures guard the arithmetic.

## errors found
- Learner: the thesis says one slip no longer resets a schedule, but its own rule (d) forces interval 1 whenever mastery is under 0.8. On a 5-question sheet any single miss gives 0.74 (ordinary item) or 0.49 (the one transfer item), by the app's formula. The claim holds only for ease.
- Learner: with one transfer row at 0, composite mastery cannot exceed 0.75 however many non-transfer answers follow. The 2-question reviews do not specify transfer items, so the concept can stay un-Completed and its dependents locked for up to 20 answers.
- Local-first D5(d): the tau change reaches 0.8 on the due date only for mastery exactly 1.0 (exp(-1/4.5) = 0.8007). At mastery 0.9 with interval 15 it crosses 0.8 on day 8. The gap is narrowed, not closed.
- Fidelity D5(a) is labelled 'Fixed', but the default gives 1 review slot while default (b) returns every imperfect 10-question quiz the next day. At 90% per-question accuracy P(10/10) is 0.35, so 2 new concepts create about 1.3 reviews a day against 1 served.
- Fidelity's '24 minutes' and local-first's '31 minutes' days rest on the app's 8-minutes-per-concept constant (session.rs MINUTES_PER_CONCEPT). Nothing supports that figure for a lesson plus a 10-question one-per-turn quiz in chat.
- Learner placement: rung 4's probe alg_053 has 12 ancestors, none in alg_m09 to alg_m11, yet seeds alg_m09 to alg_m12. Rung 3's probe alg_047 sits in alg_m11, which only rung 4 seeds. Checked against /home/user/etta_app/src-tauri/resources/curriculum/algebra.json.
- Learner's 'init --target astro_001' is right about 25 ancestors but misleading as a goal. The full astrophysics domain closure is 258 concepts, and astro_047 alone has 204 ancestors.
- Learner assumes scripts can search and write the connected folder directly. The platform report says local files are reached through Claude Desktop and the cloud task fetches copies. Fidelity and local-first design for this; learner only lists it as a risk.
- Fidelity D6 'at most 600 a day': the app's 0..=600 bound is per add_study_minutes call (commands_m3.rs:563), not per day. Minor.
- Fidelity's '93 #[test]s in the engine, grading and state modules' could not be reproduced. The crate has 141 in total, with 35 in adaptive and grading; the figure depends on an unstated module selection.
- Checked and correct: precalc_001 has 13 ancestors; astro_001 has 25; tiers split 90/229/102; 122 modules; 177 cross-subject edges; 28 algebra concepts are left unseeded by ancestor-only seeding; fidelity's probe tiers are 1, 2, 3, 1, 1; the monotonic consistency change keeps all four Rust mastery fixtures; the older app has 12 level titles and 15 badges.

## missing from all
- Calibrating composite mastery and the 0.8 gate to quiz length. The formula clears the gate with one miss only at about 9 or more questions (9/10 gives 0.86, 7/8 gives 0.83, 5/6 gives 0.78, 4/5 gives 0.74), and one transfer miss costs 0.25. No design sets a minimum-evidence rule for the transfer term or measures sittings-to-Completed.
- Proactive answer-key verification. Model-written keys are sometimes wrong, and all three wait for the learner to challenge. Before showing any 'Incorrect', Claude should re-derive each missed objective item and auto-amend key errors; at authoring time the script should check that every blank parses.
- Free-response grading calibration over months. Nothing anchors scores against leniency drift (for example rubrics as enumerated points with score equal to the fraction met), and none keeps the older app's non-punitive fallback when grading is uncertain.
- A mid-quiz help policy. Evals cover 'was that right?' but not 'I'm stuck on 3, give me a hint'. It needs a rule (skip as blank, or a hint that marks the item wrong) and a clear statement that hints are free in lesson practice.
- The token and latency cost of bridge mode. If state must pass through Claude's file tools, a 40 to 150 KB state file enters context every sitting, which is the cost the owner wants to avoid. None sizes this or proposes a compact or sharded state, and none tests the folder access path before committing.
- Honest long-horizon pacing. At 1 or 2 new concepts a sitting and 3 sittings a week, 258 concepts is roughly one to one and a half years. No design shows the learner a projected date or lets them trade breadth for speed.
- Cumulative checkpoints. There are no module or domain mixed tests, and no monthly milestone review (the README promised one and it was never built). Projects are the only integrative assessment.
- Short-session and learner agency controls: 'I only have 10 minutes', 'skip new today', 'more practice on this'. Only learner's test-out and catch-up come close.
- Long-conversation hygiene. A learner may keep one Cowork chat for weeks, and old quizzes and plans in context go stale. No design says to re-run the start step when the date changes, treat the state file as the only truth, or suggest a fresh conversation per sitting.
- A one-time primer on typing maths answers (sqrt(2)/2, x^2, pi) and what the checker accepts, so learners are not marked wrong for notation.


######## JUDGE engineering

## fidelity: 8
+ Every constant and formula I checked against the Rust source is right: window 20, 0.50/0.25/0.25, exp(-days/(14*max(ease,1))), gate 0.8, re-entry 0.6, 60-day force, grow = 6 if i<=1 else floor(i*e+0.5), ease 1.3..3.5, interval 1..180, cap clamp(goal//8,3,12), LESSON_XP 10, QUIZ_XP 20, 0.7 free-response pass, 120-char label cap, MIN_QUESTIONS 3.
+ Its fixes (a) and (d) leave the three Rust session tests passing: I re-derived each case in /home/user/etta_app_update/src-tauri/src/adaptive/session.rs:677-790 by hand (20 overdue + 2 new at goal 15 still gives 2 new, 1 review).
+ Placement claims verified on the older curriculum: probes alg_010/alg_025/alg_042/precalc_001/trig_007 are tiers 1,2,3,1,1; precalc_001 has 13 ancestors; the linear rule seeds 84.
+ Journal events store inputs and the computed result row, so a rebuild folds results and never recomputes history. That is the only storage design that survives a later engine change.
+ One Python module per Rust source file (mastery, sm2, session, mathq, grading, quizschema, placement, gamify) makes the port auditable line against line.
+ Grading and plot parsers stay separate, so the opposite unary-minus rules (-2^2 = 4 in answers, -x^2 = -(x^2) in plots) cannot leak into each other.
+ --today on every command makes the chrono::Local::now()-dependent Rust tests reproducible.
+ Strongest test plan: transcribed Rust cases under an exact profile, golden-journal replay, rebuild equals incremental, crash between append and replace, the 0.69 vs 0.70 boundary eval.
+ Amend recomputes the concept forward and is bounded (once per question, 7 days); the other two replay only from a pre-quiz snapshot.
+ Description is 885 characters (limit 1024) with precise triggers, including the etta.json marker.
- Rewriting ids to the newer prefixes makes all 12 prefixes collide with newer-app ids that mean different concepts. It also forces rewriting 421 ids, every prerequisite reference and 38 projects' required_concepts, and loses by-id import of older-app data. The only gain is an unchanged regex.
- Seven independent engine switches plus a profile give up to 128 configurations; the selftest covers two.
- placement record --results q1=1,q2=0,... takes verdicts asserted by Claude, contradicting its own rule that the script holds the key. The app graded placement through the canonical quiz path.
- Fix (d) with the decay constant unchanged: mastery 1.0 at ease 2.5 drops below 0.8 on day 7.8 and mastery 0.9 on day 4.1, whatever the SM-2 interval. The new clause therefore makes most concepts with an unfinished dependent due within a week, against a reserve of one review per 30-minute session.
- Exact all-or-nothing Failed stays the default with 10-question quizzes. Ease falls to 1.3, which shortens the decay constant to 18 days and compounds the flaw above. The design names this as its own risk 2.
- Fill-in answers that defeat the parser are recorded wrong and then repaired by challenge, so a known-uncertain verdict is written and the amend path becomes routine.
- Shuttle mode copies the whole Etta/ folder (lessons, charts, quizzes) and the year-long journal through file tools; no size or token budget is given.
- The hash-chained journal has no merge story for conflict copies or a guest session.
- 'At most 600 a day' misreads the source (see errors).
- Level cost left at N×100 with about 14,530 XP available puts the top title at 6,600 XP, roughly 45% of the way through.
## local-first: 7.5
+ Single engine_profile switch (exact / v2): two configurations to test, and every Rust fixture can run under exact.
+ Ids verbatim with a relaxed pattern; I confirmed ^[a-z][a-z0-9]{1,7}_[0-9]{3}$ passes all 421 ids.
+ Verified claims: tiers 90/229/102, single root alg_001, precalc_001 has 13 ancestors, level N×400 against about 29.5k XP (29,565 by my sum).
+ Explicit seed lists in placement.json are data, so they can be audited without reading code. The 4+ target precalc_001 is not locked under its seeding (alg_052 and alg_053 are seeded).
+ Best storage recovery chain: probe with direct/bridge/trial modes, checksum, .bak, newest backup, rebuild, tail replay, conflict-copy union; monthly history files; only data/ is copied in bridge mode.
+ Machine-readable error contract: {ok:false, code:E_…, fix} with exit 2.
+ Two-phase grading adjudicates fill-ins that failed only the text fallback before the single atomic record.
+ Most complete chart constants (640×400, 240 samples, 4× span break, 2nd–98th percentile, 8 KB, 256 characters, depth 32), all matching the source, plus a golden-SVG test.
+ Enumerated amend bases; project submissions snapshotted by name and sha256 with a strict JSON score; reviewer runs in an isolated context.
+ Monotonic-mastery fix checked: consistency = 0 below 0.5 accuracy is monotonic for every window up to 20 and the Rust mastery fixtures still hold.
+ Import from an older-app SQLite database carries the last 20 answers per concept, so mastery can be recomputed under the new formula.
- The v2 default changes five engine behaviours at once. 'Only never-attempted concepts can show Locked' abandons gating on effective mastery for started concepts.
- The tau change does not close the gap it targets except at mastery exactly 1.0: at mastery 0.86 (9 of 10) the concept crosses 0.8 at about a third of its interval (4.9 days at interval 15), so the extra due rule overrides SM-2 for most concepts.
- Quality is computed from the sum of partial scores while mastery uses booleans; the app never lets partial scores affect scheduling.
- 'Trigonometry starves on the real graph' is not supported by my simulation (see errors), so the outside-frontier slot rule fixes an unshown problem.
- Domain XP of 250 exceeds the app's 0..100 per-event clamp without saying so.
- ambiguous_prompt voids a question, which breaks the N-of-canonical-N denominator and can drop a quiz below 3 questions.
- One tokenizer for both grammars risks plot features (implicit multiplication, functions) leaking into grading, where the app deliberately returns None.
- errors{pattern:{n,last}} and seen_prompts are unbounded and keyed by model-written text.
- Amend replays one quiz from its 'before' snapshot; later quizzes on the same concept are not handled.
- Five-rung ladder adds 'visual' from the older app without labelling it a change.
- Largest build: about 4,300 lines, two agents, six commands.
## learner: 5.5
+ Measured claims verified: astro_001 has 25 ancestors; ancestor-only seeding leaves 28 algebra concepts unseeded; 122 modules; alg_048 is Completing the Square.
+ Sheet quizzes make 'no feedback before submit' structural in time and cut a quiz to two or three script calls.
+ Its fix (d) is internally coherent (gate on schedule, overdue prerequisites queued first, mastery under 0.8 forces interval 1) and is the only one that does not turn the gap into extra reviews.
+ Ids verbatim, never reused, with an alias table for retirements: the best id-maintenance policy.
+ Write verification by re-reading and comparing sha256; guest-mode carry file with sync by event id.
+ Acknowledges that the XP clamp must rise from 100 to 250.
+ The session arithmetic in the worked day is consistent with its own formulas (4 reviews + 1 new = 23 minutes).
- No exact profile. The Rust session, gating and classify fixtures cannot be carried, so the port cannot be regression-tested against the source.
- Unlabelled constant changes: struggle at attempt_count >= 2 and mastery < 0.5 (source: >= 3 and < 0.3); Hard ease −0.15 (source −0.2); default new concepts 2 (source 3).
- Placement rung 3 probes alg_047, which is in alg_m11, but seeds alg_m07-08. Rung 4 (alg_053, Domain and Range) seeds m09-m11, 13 concepts on rationals, radicals and quadratics it does not test.
- No copy-in/copy-out mode: it assumes scripts reach the connected folder directly, where the research says the cloud task fetches copies. If that holds, every session falls into guest mode.
- Five-question quizzes against the unchanged composite and 0.8 gate: 4 of 5 gives 0.69–0.74, and missing the single transfer item gives 0.49, so only a perfect first quiz completes a concept. Two-question reviews often carry no transfer row.
- Passing a quiz rewrites next_review and last_evidence on prerequisites: several concept rows change per quiz, which complicates rebuild and regrade and stretches 'one SM-2 update per quiz'.
- Mixed review sheets update up to four concepts from one quiz with no stated test that each gets exactly one update.
- --answers '{...}' puts learner text on the command line.
- Target astro_001 has only 25 ancestors, so 'ancestors of target first' is exhausted after 25 concepts.
- Session formula is discontinuous: one due review cuts new concepts from 2 to 1, giving 17 minutes against a 30-minute goal.
- No placement target, seed mastery or skip command specified; quiz regrade takes no quiz id.
- Extended fill-in checker treats commas as tuples while the app deletes them as thousands separators; 1,000 is ambiguous.
- Hidden .pending/ directory may be skipped by sync tools.

## per decision
**D1** winner=learner
  choice: Older-repo content with ids verbatim; relax the pattern to ^[a-z][a-z0-9]{1,7}_[0-9]{3}$; ids never reused, retirements in an alias table (learner). Add fidelity's concept ID --for lesson|quiz|review scoped output and its orphans bucket for unknown ids. Load domains in the fixed domain-rank order, not directory order. Keep authored tiers 1–3. Build-time validate runs the six checks.
  why: Verbatim ids avoid rewriting 421 ids, their prerequisite references and the projects, and keep by-id import of older-app data. Fidelity's rewrite makes every prefix collide with newer-app ids of different meaning. I confirmed the relaxed pattern passes all 421 ids.
**D2** winner=local-first
  choice: JSON snapshot plus monthly append-only history, no SQLite on the folder. Marker-file discovery; open probes write, rename and read-back and reports direct/bridge/trial; only data/ is copied in bridge mode; checksum, .bak, backups, rebuild. From fidelity: each event stores inputs and the computed result, rebuild folds results, every command accepts --today, and a lock file. From learner: sha256 re-read after write and a guest carry file. Drop the hash chain in favour of a per-line checksum. Stamp engine profile and version on each event.
  why: Local-first has the most complete recovery chain and the smallest bridge payload. Fidelity's results-in-journal rule is what keeps history stable when constants change. The hash chain blocks the conflict-copy merge local-first needs.
**D3** winner=fidelity
  choice: Fidelity's command set and one-module-per-Rust-file layout, with local-first's error contract ({ok:false, code, fix}, exit 2) and --home on every call. Accept answers in one batch file. Learner text always goes through a file, never a shell argument. Route placement through the quiz pipeline, not placement record --results. Outputs at most 2 KB.
  why: The module layout maps one to one onto the Rust sources, which is the cheapest way to audit the port. Fidelity's surface also has doctor, rebuild, selftest --profile and curriculum validate. Its placement command is the one piece to replace.
**D4** winner=fidelity
  choice: Script-sealed key; a quiz-author sub-agent writes the quiz and calls quiz new itself when available, inline otherwise, with key_holder logged. New quizzes 10 questions (4/2/2/2), reviews 5 (2/1/1/1), 5 on request. Answers saved with no verdict returned; submit requires an exact permutation, explicit blanks count wrong. Two-phase grade with one atomic record; the judgement phase also covers fill-ins that failed only the text fallback (local-first). Offer the learner's sheet presentation as a style, using the same batch submit. Retake checked by content hash. Pending quiz resumes; discard after 7 days without penalty. quiz new deletes the keyed temp file.
  why: Fidelity gives the strongest enforcement (tutor never sees the key, grading exists only inside submit) and ports quiz_schema.rs exactly. Ten questions with two transfer items is what the composite and the 0.8 gate were tuned for; at five, one missed transfer item gives 0.49.
**D5** winner=local-first
  choice: Local-first's single profile switch, with exact reproducing Rust and used by selftest. Default profile: (a) reserve = min(due, max(1, cap//3)), new = min(budget, cap − reserve); (b) score thresholds on correct/n booleans, not summed partial scores, with mastery under 0.8 forcing interval 1 (learner); (c) latency None, Hard only from an optional self-report; (d) decide by simulation between learner's schedule gate and the review-clause approach, because the clause approach makes concepts due at a third of their interval or sooner; (e) fidelity's probes (tiers 1,2,3,1,1) with seed lists as data in placement.json; (f) consistency = 0 below 0.5 accuracy; (g) distractor tags recorded by the script. Drop local-first's outside-frontier slot rule.
  why: One switch means two tested configurations instead of 128. Fixes (a) and (f) are verified safe against the Rust fixtures. Fix (d) is the one item no design has shown to work: both clause-based versions flood reviews by my arithmetic, and learner's version drops decayed gating.
**D6** winner=local-first
  choice: Sum gaps between consecutive learner events from history timestamps with per-activity caps (5 minutes default, 12 in a lesson, a larger cap for a sheet quiz). Keep the app's whole-minute flush, 30-second round-up and streak touch only when minutes are above zero. Label as estimated. No daily cap of 600.
  why: A single 5-minute cap under-credits lesson reading and sheet quizzes; local-first is the only design with activity-specific caps. All three are estimates and say so.
**D7** winner=fidelity
  choice: Fidelity's structure: the ported ledger (lesson:<id> 10, quiz:<id> 20, total = sum, touch_streak exact, snapshot fixture unchanged) plus a derived achievements view. In that view use the older app's milestone types and 15 badges, level cost N×400 so 12 titles span the curriculum, last title renamed, and either keep every award at 100 or below or raise the clamp explicitly.
  why: Keeping the ported snapshot separate from derived achievements preserves the Rust gamification fixtures and exactly-once XP. Fidelity's N×100 curve tops out at about 45% of the available XP, so the curve should come from the other two.
**D8** winner=local-first
  choice: Bundle the etta-chart spec and a static SVG renderer with local-first's constant list and golden-SVG test, but keep two separate parsers as fidelity does. Charts in lesson and explain only; quiz new rejects etta-chart. Add learner's small value table for mobile.
  why: Local-first lists the constants most completely and they match Chart.tsx and chartSpec.ts. Separate parsers remove the risk of plot grammar leaking into answer grading.
**D9** winner=fidelity
  choice: Projects unlock when every required concept is Completed on effective mastery. They are a separate ledger that never touches SM-2, attempt_count or the answer window by default; the transfer-row option stays off. Add local-first's submission snapshot (names and sha256), strict JSON score, isolated reviewer and 'a fail changes nothing on the schedule'. Pass at 0.7.
  why: Appending window rows outside a quiz is under-specified for seeded, never-attempted concepts and creates a second writer of mastery. Fidelity's default keeps one write path.
**D10** winner=local-first
  choice: Self-contained dashboard.html (no script, no network, glyph plus word status) with a PROGRESS.md twin, condensed lesson pages and script-written quiz reports. Use fidelity's forecast rule (next_review plus the computed re-entry day 14*max(ease,1)*ln(mastery/0.6)). Generate on wrap or on request only, since every file must be copied back in bridge mode.
  why: Local-first has the fullest set of surfaces and a text twin. Fidelity's forecast is the only one consistent with all the review clauses.
**D11** winner=local-first
  choice: Build and verify the self-contained skill first; ship a thin plugin wrapper around it with commands and one agent (quiz author) in the first version. Add a reviewer or grader agent later. Scheduled review is opt-in, requires the computer, uses a self-contained prompt and never starts a quiz.
  why: Local-first states the degradation path for every extra and tests the scheduled run from a fresh context. One agent keeps the number of code paths to evaluate at two (inline and agent).
**D12** winner=local-first (outline) with fidelity (description)
  choice: Local-first's roughly 370-line outline, including the command table, recovery table and degradation matrix, with references for engine constants, quiz authoring, grading, storage and math formatting. Use fidelity's description text. Test that the constants in the engine reference match the code.
  why: All three descriptions fit (885, 783 and 873 characters). Local-first's includes 'teach me' and 'I don't get it', which would trigger outside Etta; fidelity's triggers are precise and name the marker file.
**D13** winner=fidelity
  choice: Four-rung ladder in the app's order, capped, reset per concept, the learner's real question replacing the fixed string. Reinforcement from the 3 most recent distinct recorded mistakes, also passed to the quiz author; offered under 0.8, at most two rounds a day. Struggle at attempt_count >= 3, mastery < 0.3, streak 0. Review mode wired. Amend recomputes forward, once per question within 7 days, with local-first's enumerated bases minus voiding. Learner's two-beat lesson is compatible.
  why: Fidelity is the only design that keeps every source constant here and handles later quizzes when amending. Learner changes the struggle thresholds silently; local-first's void option breaks the score denominator.
**D14** winner=local-first
  choice: Import is a dry run unless applied. Older-app SQLite: copy to the sandbox, open read-only, carry schedule columns and the last 20 answers, recompute mastery. Newer-app export: map the 71 (subject, title) matches, turn the rest into a seeding proposal the learner confirms (learner), never invented attempts (fidelity). Export is the app shape plus streak, seeded set, onboarding and curriculum version. Degrade cleanly if sqlite3 is unavailable.
  why: Carrying the answer window lets mastery be recomputed under the new formula instead of trusting the older app's different mastery model. Verbatim ids make this import exact.
**D15** winner=fidelity
  choice: Fidelity's plan: transcribed Rust cases under the exact profile, golden-journal replay, rebuild equals incremental, crash between append and replace, curriculum checks, boundary evals. Add local-first's monotonic property test, golden SVG and 180-day simulation of both profiles, and learner's assertion that every due review is served within two sessions. Compare with Rust vectors at a tolerance, not bit for bit.
  why: Fidelity ties the port to the source most tightly. Bit-for-bit agreement on exp() between Rust and Python is not guaranteed, and the vector dump needs a Rust toolchain the build pass may not have.

## errors found
- learner: placement rung 3 probes alg_047 (Solving Quadratics by Factoring), which is in alg_m11, yet it seeds alg_m07-08. Rung 4 (alg_053, Domain and Range, alg_m12) then seeds alg_m09-11, 13 concepts it does not test. Checked against /home/user/etta_app/src-tauri/resources/curriculum/algebra.json.
- learner: struggle rule given as attempt_count >= 2 and mastery < 0.5 with no note that it differs; the source is >= 3 and < 0.3 (/home/user/etta_app/src-tauri/src/engine/struggle.rs:4-6).
- learner: Hard ease change of −0.15 and default new_concepts_per_session of 2; the source values are −0.2 (sm2.rs) and 3 (settings.rs). Presented as part of the design, not flagged as changes.
- learner: platform assumption that scripts can read and write the connected folder directly. The platform report says the cloud task fetches copies of local files; the design has no copy-in/copy-out mode.
- learner: gate on raw mastery plus schedule replaces gating on effective mastery, a stated invariant; the Rust classify and decay-relock fixtures cannot pass and no exact profile exists.
- fidelity: 'at most 600 a day' for study minutes. In the source 600 is the per-call input bound on add_study_minutes (/home/user/etta_app_update/src-tauri/src/commands_m3.rs:563); there is no daily cap.
- fidelity: placement record --results q1=1,... accepts verdicts from Claude, which contradicts the design's own rule that the script holds the key and grades.
- fidelity: fix (d) is presented as closing the decay-versus-schedule gap, but with the decay constant unchanged mastery 1.0 at ease 2.5 crosses 0.8 on day 7.8 and mastery 0.9 on day 4.1 regardless of interval, so the new clause overrides SM-2 for most prerequisites.
- local-first: 'trigonometry starves on the real graph' under the exact ordering. In a simple ideal-learner simulation of the older graph (no decay, every quiz passed) trig_001 is the 7th concept at budget 3 and the 11th at budget 2, after which trigonometry is the frontier.
- local-first: 'a perfect concept reaches 0.8 on its due date' holds only at mastery exactly 1.0 (0.8007 at interval 15). At mastery 0.86 the concept crosses 0.8 after 4.9 days of a 15-day interval.
- local-first: domain award of 250 XP exceeds the app's 0..100 per-event clamp and is not flagged (learner flags the same change).
- local-first: ambiguous_prompt voiding a question conflicts with scoring against the canonical question count.
- local-first: the five-rung ladder with 'visual' is not the newer app's four-rung ladder; 'visual' comes from the older app and the mix is unlabelled.
- local-first (caveat, not an error): 'no forward references in file order' is true only when domains are loaded in domain-rank order (0 forward references); in directory order there are 96.
- Verified correct, for the record: precalc_001 has 13 ancestors; the linear rule seeds 84; fidelity's probe tiers 1,2,3,1,1; astro_001 has 25 ancestors; 28 algebra concepts unseeded by ancestors alone; tiers 90/229/102; single root; 15 badges, 12 titles, N×100 in the older app; description lengths 885, 783, 873.
- Not verified: fidelity's count of 93 Rust tests (one plausible 15-module subset does sum to 93; the crate has 141 #[test] in total) and learner's 251 KB for minified concept files (the curriculum report gives about 285.6 KB for the full set). Nothing was run in Cowork by me or by any design.

## missing from all
- Shell safety for learner text. All three pass answers on the command line (--text "...", --answers '{...}'). LaTeX dollar signs, quotes and backticks will be expanded or break quoting, and a crafted answer could run commands. Rule needed: learner text is written to a file and the script reads the file.
- A platform spike before building: how sandbox bash sees a connected folder (mount or copies), whether rename and fsync work there, and whether copying state in and out passes through the model's context. No design gives a per-session token or byte budget for bridge mode, and a growing history file re-copied each command could be large.
- The pass condition in learner terms. With the unchanged composite and the 0.8 gate, a first 10-question quiz completes a concept only at 10 of 10, or 9 of 10 with both transfer items right (0.86); 9 of 10 with one transfer miss gives 0.735. No design states this, tests it as a table, or says what the review message should tell the learner.
- Evidence for fix (d). No design simulated review load on the older graph, where 323 of 421 concepts have dependents. The choice between a schedule gate and extra review clauses should be made from that simulation before the default is fixed.
- Schema migration: all carry schema_version but none describes forward migrations, a backup before migrating, or refusing a state file newer than the script.
- Engine version on stored events and what a rebuild or merge does after constants change. Fidelity stores results, which helps, but none stamps the profile and version per event.
- Amend interactions: effect of a regrade on later quizzes of the same concept (only fidelity recomputes forward), on awards keyed to mastery, and on prerequisites where a design writes to them.
- Key hygiene in inline mode: deleting the keyed temp file after sealing, and the fact that the key sits in the tool-call transcript when Claude writes the quiz itself.
- A single source for constants: the engine reference file and the code can drift; none generates one from the other or tests them against each other.
- Treating folder content as data: project submissions, imported exports and saved notes can contain instructions. Only local-first isolates project review; none states the rule for imports or for stored strings echoed back to Claude.
- Concurrent writers: a scheduled task and a live session, or two devices. Fidelity has a lock file and local-first a lock and conflict-copy merge, but none says what the scheduled run may write.
- Caps on model-written keys in state (error-pattern labels, seen-prompt hashes) so the snapshot stays small.
- A privacy note for the learner that files in the connected folder are processed on Anthropic's servers during a session.
- Provenance: my checks were run with scripts in /tmp/claude-0/s/597588452013/scratchpad/judge/ (cur.py, sim.py, desc.py) against /home/user/etta_app/src-tauri/resources/curriculum and the Rust sources in /home/user/etta_app_update/src-tauri/src. Memory held no notes and nothing here comes from memory.