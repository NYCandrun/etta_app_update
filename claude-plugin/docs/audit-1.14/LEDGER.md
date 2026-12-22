# Ledger: what became of each issue in the 1.14 audit triage

One row per issue in `TRIAGE.md`. Status: **open**, **fixed**, **partly** (see note), **folded in** (closed by another issue's change), **skipped** (with the reason), **not planned** (set aside by the triage or by the owner).

Totals: not planned 31, open 236

| Issue | Bucket | Stage | Status | Title | Note |
|---|---|---|---|---|---|
| C001 | easy/high | 2-replay | open | A stale chat or folder that never touched the quiz reverts saved or submitted answers, or reopens a discarded  |  |
| C002 | easy/low | 4-storage | open | Sync grades one chat's answers by position against another chat's differently ordered copy of the same questio |  |
| C003 | easy/medium | 2-syncsave | open | Retrying sync after a folder could not be deleted removes the set-aside copy of a finished sitting |  |
| C004 | easy/medium | 2-replay | open | Recovery-file import skips a quiz discard and leaves the replacement quiz readable at 10/10 but uncredited |  |
| C005 | easy/low | 4-storage | open | Replay treats a different pending quiz with the same public-question hash and answers as the set-aside quiz an |  |
| C006 | easy/low | 4-storage | open | Replay dedup by second-resolution timestamp treats distinct lessons or quizzes as already present and drops th |  |
| C007 | hard/medium | 4-storage | open | Replay identifies quiz attempts and events by heuristics instead of a durable identity |  |
| C008 | easy/low | 4-storage | open | A correction made for one chat's answer is applied to a different answer when two chats record the same quiz i |  |
| C009 | easy/low | 2-syncsave | open | A quiz submitted after a sync stopped mid-way is silently dropped by the next sync |  |
| C010 | easy/low | 3-sync | open | One conflicting question makes sync drop an unrelated valid mistake relabel, and the message does not say so |  |
| C011 | hard/low | 3-sync | open | Recovery import silently drops a queued lesson request |  |
| C012 | easy/medium | 2-syncsave | open | After some crashes during sync the engine reports 'ready' while set-aside work is still waiting to be merged |  |
| C013 | easy/low | 3-sync | open | An interrupted sync combined with a damaged sync file leaves no recovery path |  |
| C014 | easy/low | 4-storage | open | A concurrent sync join can silently overwrite a command that committed successfully |  |
| C015 | easy/medium | 2-health | open | 'open' performs a curriculum upgrade (writes history and state) while a sync apply is unfinished |  |
| C016 | easy/medium | 2-syncsave | open | Shared record verifies as complete, and open/doctor report healthy, while a history event is missing |  |
| C017 | easy/low | 3-sync | open | Sync verification can say every part passed when some parts were never checked |  |
| C018 | easy/low | 3-sync | open | Corruption in the main part of the shared record can cost a healthy device its unfinished quiz |  |
| C019 | hard/low | 6-docs | open | Record identifier is derived from the creation second, so two records can share an ID and accept each other's  |  |
| C020 | hard/low | 6-docs | open | The other-session warning is advisory and does not fire when two sessions open before either writes |  |
| C021 | easy/low | 3-sync | open | Renaming a learner does not update the shared-record chooser entry |  |
| C022 | outside-scope |  | not planned | Sync is a multi-step storage protocol that the language model must execute turn by turn | outside the base application |
| C023 | hard/medium | 6-docs | open | Sync and host behavior have not been validated against the real Claude artifact store or real hosts |  |
| C024 | hard/low | 4-storage | open | A 'quiz record' call refused with E_BUSY has already overwritten the winning grade's quiz file and report |  |
| C025 | hard/low | 4-storage | open | 'quiz save' and 'quiz submit' refused with E_BUSY have already rewritten pending/quiz.json |  |
| C026 | easy/medium | 3-quizinput | open | An answer that matches the tutor-written key is auto-credited with no check that the key is right |  |
| C027 | easy/medium | 3-quizinput | open | Saved quiz report applies the ordinary 80% pass rule to mixed reviews and milestones |  |
| C028 | hard/medium | 5-structure | open | No single evaluated quiz result: chat feedback, saved report and next-lesson brief each re-derive the outcome, |  |
| C029 | easy/low | 3-quizinput | open | The records-behind check does not detect a quiz file that contradicts the initial recording |  |
| C030 | easy/low | 3-quizinput | open | Duplicate JSON keys in a tutor-supplied file silently keep only the last value |  |
| C031 | easy/medium | 3-quizinput | open | Unknown or misspelled fields in the files the tutor writes (quiz questions and judgments) are silently dropped |  |
| C032 | easy/low | 3-quizinput | open | 'Fresh every time' is enforced only against a bounded recent window, and the tutor is given no older-question  |  |
| C033 | easy/low | 3-quizinput | open | The documented partial working copy defeats repeat-question detection without saying so |  |
| C034 | easy/low | 3-quizinput | open | A placement quiz graded four or more days after submission is missing from the day summary |  |
| C035 | easy/low | 3-quizinput | open | The engine cannot verify agent-authored assessment quality (topic fit, key correctness, exposure, figure equiv |  |
| C036 | easy/medium | 3-quizinput | open | The saved report prints the question author's explanation unconditionally, so a stale explanation appears besi |  |
| C037 | hard/medium | 4-storage | open | False credit from a wrong answer key cannot be removed: no downward correction and no invalid-item remedy |  |
| C038 | easy/low | 3-quizinput | open | A stated guess counts fully as knowledge and the credit cannot be removed |  |
| C039 | hard/medium | 4-storage | open | The correction model is effectively upward-only, so false assessment credit cannot be removed |  |
| C040 | easy/low | 3-quizinput | open | A nonfinite number (1e999 or NaN) in a correction commits to history, fails the file write, and blocks all lat |  |
| C041 | easy/low | 3-quizinput | open | Placement quizzes can never be amended, and the dispute instructions do not say so |  |
| C042 | easy/medium | 4-storage | open | A wrong answer mislabeled as a transfer question cannot be reclassified and depresses mastery |  |
| C043 | easy/low | 3-quizinput | open | Replacement feedback cannot be added after a score-only regrade (E_ALREADY_AMENDED) |  |
| C044 | easy/low | 3-quizinput | open | A correction is accepted on a quiz whose first grade was never recorded |  |
| C045 | easy/medium | 4-storage | open | A withdrawn mistake diagnosis returns to the learner profile after two separate corrections on another quiz |  |
| C046 | easy/low | 3-quizinput | open | Relabeling a mistake keeps the withdrawn question as the saved example for the old error pattern |  |
| C047 | unimportant |  | not planned | On a quiz recorded by 1.13, a retry after a failed file write can substitute a different partial score and fee | no effect on usability, quality or maintainability |
| C048 | easy/low | 3-quizinput | open | Recovery message rounds an interrupted 0.875 regrade to 0.88, which the exact-retry check rejects |  |
| C049 | easy/low | 4-storage | open | Correcting a test-out twice can leave old mastery numbers on a topic that is no longer learned |  |
| C050 | easy/low | 3-parser | open | Large integers lose precision in float evaluation and wrong answers are auto-credited |  |
| C051 | easy/low | 3-parser | open | The checker accepts 'm s' (meter-second) for 'ms' (millisecond) |  |
| C052 | unimportant |  | not planned | The checker marks '1000000000.5' correct for an expected answer of 1000000001 | no effect on usability, quality or maintainability |
| C053 | unimportant |  | not planned | The checker marks '3 -1' correct for an expected answer of 2 | no effect on usability, quality or maintainability |
| C054 | easy/low | 3-parser | open | With a tolerance set, '0.1+0.2-0.3' is marked wrong for an expected answer of 0 |  |
| C055 | easy/low | 3-parser | open | Ambiguous '(2,100.5)' is auto-credited for key 2100.5 |  |
| C056 | easy/low | 3-parser | open | The answer parser does not read notation learners normally type (a leading plus sign, '2pi', e-notation, the U |  |
| C057 | easy/medium | 2-health | open | Export and the health check accept a truncated or unreadable quiz file (and a missing referenced figure); expo |  |
| C058 | easy/medium | 2-health | open | Retrying an interrupted ZIP import erases study done since, when a working copy or older engine bypassed the i |  |
| C059 | easy/medium | 2-health | open | ZIP import deletes an unrelated learner file under archive/ |  |
| C060 | easy/low | 4-storage | open | An import refused with E_BUSY has already deleted the pending quiz (and, for ZIP, replaced the snapshot) |  |
| C061 | easy/low | 3-storage | open | Export with the initial event (sequence 0) missing still claims completeness and overwrites the good same-day  |  |
| C062 | easy/low | 3-storage | open | A half-finished import followed by importing a different learner can mix two learners' records |  |
| C063 | easy/medium | 2-health | open | Export and recovery promise completeness without comparing history, snapshot and readable files |  |
| C064 | easy/low | 3-storage | open | Export builds the whole ZIP in memory and may fail on records smaller than the documented import ceiling |  |
| C065 | easy/low | 3-storage | open | After an interrupted import, 'open' can report no record and suggest starting a new one, which 'init' then ref |  |
| C066 | easy/medium | 3-storage | open | The backup reminder reappears in a fresh chat on the same day as a complete export |  |
| C067 | hard/medium | 4-storage | open | The commit lock is narrower than a command's effects, so refused or interrupted commands leave side effects |  |
| C069 | easy/low | 3-storage | open | With two history gaps, open ignores a valid whole-state event and the next save permanently drops a recoverabl |  |
| C070 | easy/medium | 2-health | open | After an interrupted recording, open still offers the recorded quiz as pending and the suggested 'quiz discard |  |
| C071 | easy/low | 4-storage | open | Lesson notebook page is overwritten before the history append; a failure leaves the new page with the old stat |  |
| C072 | unimportant |  | not planned | doctor's write probe overwrites and deletes any existing .etta-probe or .etta-probe.tmp file | no effect on usability, quality or maintainability |
| C073 | unimportant |  | not planned | Static risk, not reproduced: a lock with a future-dated mtime could be classified as abandoned and removed, an | no effect on usability, quality or maintainability |
| C075 | unimportant |  | not planned | doctor and rebuild confirm internal consistency, not that the right evidence was recorded | no effect on usability, quality or maintainability |
| C076 | easy/low | 3-storage | open | Reteaching a lesson replaces the same notes page; earlier notes are not retained |  |
| C077 | easy/low | 3-storage | open | Crash-point behavior at each write boundary is neither specified nor exhaustively tested |  |
| C078 | unimportant |  | not planned | Possible breakage of engine command continuations when a path contains spaces | no effect on usability, quality or maintainability |
| C079 | easy/low | 3-plan | open | Removing or excluding a correct transfer answer raises mastery past the gate through the transfer fallback |  |
| C080 | easy/medium | 3-plan | open | A near-miss on a review (60% to under 80%) only halves the interval: taken early it can push the next review l |  |
| C081 | easy/low | 3-plan | open | Retaking a lesson removes the early-review floor: by design it cuts a 180-day gap to about 6 days on an early  |  |
| C082 | easy/low | 3-plan | open | Correcting a lesson's notes by re-running 'lesson done' also records fresh learning activity |  |
| C084 | unimportant |  | not planned | Mastery rests on about ten questions and misclassifies learners | no effect on usability, quality or maintainability |
| C085 | unimportant |  | not planned | Twelve rounding differences between the engine's mastery and an independent calculation | no effect on usability, quality or maintainability |
| C086 | easy/medium | 3-plan | open | Starting a dependent lesson before its prerequisite check bypasses the lock |  |
| C087 | easy/medium | 3-plan | open | A placement check left with 5/5 valid answers is reported as 'never learned', locks four topics, and offers no |  |
| C088 | easy/low | 3-plan | open | Repeat detection does not see placement questions on the immediately recommended check |  |
| C089 | hard/low | 3-plan | open | Test-out coverage is not rechecked after exclusions; one remaining answer can place 410 topics |  |
| C090 | hard/low | 3-plan | open | A subject test-out can be passed by retrying daily, and one astrophysics pass marks 410 of 550 concepts as kno |  |
| C091 | easy/medium | 3-plan | open | One shaky or unfinished topic can block new topics because the gating rule assumes daily review (a deliberate  |  |
| C092 | hard/medium | 3-plan | open | Struggling or non-improving learners stall on the same few topics and the engine never suggests another path |  |
| C093 | easy/medium | 3-plan | open | A test-out request stays in the five-slot queue after the topic is completed another way, and clearing the que |  |
| C094 | easy/low | 3-plan | open | Capstone guidance says the whole subject must be held; the engine checks only direct prerequisites |  |
| C095 | easy/medium | 6-docs | open | Trial mode can lose every change since the last quiz export |  |
| C096 | easy/medium | 6-docs | open | No instruction covers an answer key the learner has already seen |  |
| C097 | easy/high | 2-chartdoc | open | quizzes.md's partial-credit rule contradicts its own taxi example |  |
| C098 | outside-scope |  | not planned | No real learner has used Etta; whether it teaches is unmeasured | outside the base application |
| C099 | easy/medium | 6-docs | open | Display and accessibility needs are not captured up front, and nothing requires an answer-equivalent non-visua |  |
| C100 | easy/low | 6-docs | open | Interim guidance until the defects are fixed: one active chat at a time, no claims of reliable concurrent edit |  |
| C102 | hard/medium | 6-docs | open | The tutor instructions are heavy: roughly 24,000 to 27,000 tokens before a first lesson and quiz, and the two  |  |
| C103 | easy/low | 6-docs | open | Host-refusal guidance wrongly says submitted answers expire after 48 hours |  |
| C104 | easy/low | 6-docs | open | Shared-record invitation rule in SKILL.md is unscoped and conflicts with folderless onboarding |  |
| C106 | easy/low | 6-docs | open | The American English check does not quote the word it objects to when it refuses text |  |
| C108 | outside-scope |  | not planned | Enhancement: shorter default quiz sheets for low-band learners | outside the base application |
| C109 | outside-scope |  | not planned | Enhancement: learner locale and language support | outside the base application |
| C110 | hard/low | 6-docs | open | Thermodynamics depends on later Quantum Mechanics concepts, contradicting the linear subject order |  |
| C111 | easy/low | 3-curriculum | open | Thermodynamics capstone test-out leaves out six concepts, but the docs say a capstone covers the 'whole subjec |  |
| C112 | easy/medium | 3-curriculum | open | Chain rule, implicit differentiation and inverse functions use trig derivatives without requiring them first |  |
| C113 | easy/low | 3-curriculum | open | Two quantum topics use material before it is taught (qm_013, qm_040) |  |
| C114 | easy/medium | 3-curriculum | open | Four concepts list correct mathematics as a common mistake (alg_049, linalg_022, trig_024, calc1_012) |  |
| C115 | hard/low | 3-curriculum | open | Some topics are too broad for one lesson (astro_061 tensors, qm_024 perturbation theory) |  |
| C116 | easy/low | 3-curriculum | open | Five of 2,221 error patterns say only that the learner 'makes errors' instead of naming an observable mistake |  |
| C117 | easy/medium | 3-curriculum | open | First-audit curriculum slips and README corrections were not applied in 1.14.0 |  |
| C118 | outside-scope |  | not planned | Correctness of curriculum statements and of generated lessons and questions has not been reviewed by a subject | outside the base application |
| C119 | outside-scope |  | not planned | The curriculum is a syllabus, not a textbook: Claude supplies all teaching content | outside the base application |
| C120 | outside-scope |  | not planned | Curriculum gaps against a physics degree | outside the base application |
| C121 | easy/medium | 3-charts | open | The text table for a quiz chart rounds distinct values to the same number and can omit the row a question depe |  |
| C122 | easy/low | 3-charts | open | The dashboard's Subjects table makes the page scroll sideways on phones |  |
| C123 | easy/medium | 3-charts | open | A graph with nothing plotted on it, or with labels cut until they cannot be told apart, is accepted into a qui |  |
| C124 | easy/low | 3-charts | open | dashboard.py:643 swallows every exception around quizflow.status(); it is the one actionable handler among 16  |  |
| C125 | easy/low | 4-storage | open | A refused concurrent 'project record' overwrites the committed winner's feedback and evaluation files |  |
| C126 | easy/low | 4-storage | open | Retrying a project review after a write error logs a second attempt or leaves a stray feedback page |  |
| C127 | easy/low | 3-storage | open | A huge JSON integer project score crashes validation instead of returning E_BAD_RESULT |  |
| C128 | hard/low |  | not planned | No license has been chosen for the public repository, and the downloadable packages contain no license or noti | the owner will decide on a license later |
| C130 | easy/high | 1-tooling | open | No CI: tests, linters and package rebuild checks do not run automatically |  |
| C131 | hard/low | 5-structure | open | The development test suite is not in the published repository, so test claims cannot be independently verified |  |
| C132 | easy/medium | 1-tooling | open | Release verification is reproducible in practice but not self-contained or automated |  |
| C133 | easy/low | 1-tooling | open | The packaging tool/recipe is not published; no documented rebuild-and-compare command |  |
| C134 | easy/low | 1-tooling | open | Releases are not tagged in git |  |
| C135 | unimportant |  | not planned | No checksum manifest, signature or provenance record for the downloadable artifacts | no effect on usability, quality or maintainability |
| C136 | easy/low | 6-docs | open | Release archives are committed to git, and the plugin archive is committed twice under two names |  |
| C137 | easy/low | 6-docs | open | README promises 'months' but simulations show finishing the course takes years |  |
| C138 | easy/low | 6-docs | open | README states 1,209 prerequisite links; the data has 1,213 |  |
| C139 | easy/low | 6-docs | open | Compatibility guidance conflates release, schema, curriculum and export versions |  |
| C140 | unimportant |  | not planned | The 'curriculum validate' command is documented nowhere | no effect on usability, quality or maintainability |
| C141 | easy/low | 6-docs | open | Published code cites design documents that exist only in the development repository |  |
| C142 | easy/low | 6-docs | open | storage.md's inventory of the learner folder omits archive/history.jsonl |  |
| C143 | unimportant |  | not planned | Turn the audits' reproduction scripts into regression tests and release gates | no effect on usability, quality or maintainability |
| C144 | not-an-issue |  | not planned | Status record: all 20 findings from the prior (1.13) audit still reproduce on 1.14.0 (the three 1.14 regressio | a status record, not an issue |
| C145 | not-an-issue |  | not planned | The auditors' recommended remediation order | a status record, not an issue |
| C146 | easy/low | 6-docs | open | Untested platforms and interpreters: Windows, macOS, cloud-synced folders, older Python |  |
| C147 | not-an-issue |  | not planned | Stated limits of the audits themselves (scope, coverage, metrics) | a status record, not an issue |
| C148 | hard/medium | 4-storage | open | The sync subsystem is the largest part of the engine and its main risk concentration; the code base is large a |  |
| C149 | hard/medium | 5-structure | open | quizflow.py is a 3,258-line module spanning six to nine responsibilities, dashboard.py holds four jobs in 2,03 |  |
| C151 | easy/low | 5-structure | open | No static typing: none of the 2,002 functions is annotated, there are no dataclass or TypedDict models, and st |  |
| C154 | unimportant |  | not planned | Sync internals live in the flat ettalib namespace with no boundary | no effect on usability, quality or maintainability |
| C155 | easy/low | 5-structure | open | Function-level hotspots: 54 functions with seven or more parameters (peak 23), cyclomatic complexity up to 38, |  |
| C158 | unimportant |  | not planned | Orchestration modules with very high internal fan-out | no effect on usability, quality or maintainability |
| C160 | easy/low | 5-structure | open | Error taxonomy: 63 EttaError codes at 190 raise sites, plus 201 raw ValueError raises |  |
| C161 | easy/low | 5-structure | open | Dead-code and duplicate-helper hygiene: seventeen to nineteen unreferenced functions (most kept alive only by  |  |
| C164 | unimportant |  | not planned | Lazy in-function imports obscure the dependency graph | no effect on usability, quality or maintainability |
| C165 | hard/low | 4-storage | open | Code that exists only for earlier record and export formats that no real learner has: about 184 lines of quizl |  |
| C166 | unimportant |  | not planned | Exclusive printf-style string formatting despite a Python 3.9+ floor | no effect on usability, quality or maintainability |
| C167 | easy/low | 3-storage | open | Three decompress calls have no output size cap |  |
| C168 | easy/low | 3-storage | open | .gitignore does not cover archive/history.jsonl, .etta-importing or .etta-lock |  |
| C169 | easy/low | 3-storage | open | An import can write hidden settings files such as .claude/settings.json, and the import preview shows only a f |  |
| C171 | easy/low | 3-storage | open | Dashboard HTML escaping is manual and opt-in |  |
| C172 | easy/medium | 3-quizinput | open | A score-only regrade keeps the old tutor feedback, so the amendment output and the review say both 'Correct' a |  |
| C300 | easy/medium | 5-structure | open | The command-line file etta.py holds learner rules that belong in the engine's modules (the status reply, the r |  |
| C301 | hard/high | 4-storage | open | Quiz results and the learner's state have no single stored source of truth: the history records state patches, |  |
| C302 | easy/low | 5-structure | open | Among the sync modules the upper-level split is by command name, so one action such as joining a folder is spr |  |
| C303 | easy/medium | 3-quizinput | open | The answer checker has no nesting limit of its own, and the project made a rule that no function call may be a |  |
| C304 | easy/low | 1-tooling | open | The architecture's rules (which module may import which, no cycles, no use of another module's private names,  |  |
| C305 | easy/low | 5-structure | open | store.py mixes the code that guarantees the record's durability with unrelated learning rules and folder helpe |  |
| C306 | unimportant |  | not planned | Every command recompiles the engine from source, which is most of its start-up time, and `status` and `open` l | no effect on usability, quality or maintainability |
| C307 | easy/low | 5-structure | open | The engine's learner-facing wording is written inside the modules that hold the rules, with no shared place to |  |
| C308 | hard/low | 5-structure | open | The development tests use about 90 private engine names in about 230 places and pin exact sentences, so moving |  |
| C309 | easy/medium | 1-tooling | open | The development repository has no single page on how to develop, test and release the plugin |  |
| C310 | easy/medium | 1-tooling | open | The test that no concept id ever disappears covers only 421 of the 550 concepts |  |
| C311 | easy/low | 6-docs | open | The design document declared to win (SPEC-2) states a tolerance rule the engine deliberately rejects |  |
| C312 | easy/medium | 6-docs | open | The four design documents are layered history written as current rules, with stale rules beside live ones, and |  |
| C313 | easy/low | 6-docs | open | ARCHITECTURE.md has three factual errors about what is checked and built, and SYNC.md's module-ownership list  |  |
| C314 | easy/low | 3-curriculum | open | Course content changes ship under the same curriculum version, so the upgrade record never fires |  |
| C315 | easy/low | 3-curriculum | open | The curriculum check accepts structurally bad concepts, while the stricter authoring rules sit in a leftover s |  |
| C316 | easy/medium | 3-curriculum | open | No guide says how to write, change or review a concept, and nothing records which concepts were reviewed |  |
| C317 | easy/low | 3-curriculum | open | Error patterns are full sentences forced into code-style names, with no stable id, explanation or example |  |
| C318 | easy/low | 1-tooling | open | The behavior comparison tool (behavior lock) is not part of any routine, its README overstates how far it was  |  |
| C319 | easy/low | 1-tooling | open | The simulated artifact store is kept as two identical 1,256-line copies, and the behavior lock has second vers |  |
| C320 | easy/low | 1-tooling | open | A finished migration (tools/additions) was left in the tools folder as if it were live |  |
| C321 | easy/low | 1-tooling | open | The packaging tool's default skill checker is a fixed path in one account's private folder, so the packaging t |  |
| C322 | easy/low | 3-curriculum | open | The placement ladder is content written inside the build program, not in the curriculum source folder |  |
| C323 | easy/medium | 6-docs | open | The public repository's CLAUDE.md, README, index and marketplace file are kept only there, outside every test  |  |
| C324 | easy/medium | 3-quizinput | open | An unworked expression, even the question typed back, is auto-credited as a correct fill-in answer, and the tu |  |
| C325 | easy/medium | 3-quizinput | open | 'quiz new' returns its warnings only after the quiz is sealed and the source file deleted, and there is no che |  |
| C326 | easy/medium | 3-quizinput | open | A multiple-choice question with two identical or numerically equal options is accepted, and the learner who pi |  |
| C327 | hard/medium | 3-parser | open | The answer parser deletes commas, dollar signs and spaces before reading and calculates in floats, so each not |  |
| C328 | easy/medium | 3-quizinput | open | With no tolerance, a correctly rounded answer to an exact math key is marked wrong by the key, and outside the |  |
| C329 | easy/low | 3-quizinput | open | The American English check refuses a whole quiz over a word list that both refuses correct text and lets Briti |  |
| C330 | easy/low | 3-quizinput | open | A multiple-choice answer that names no option is graded incorrect, not uncertain, so the quiz can be recorded  |  |
| C331 | easy/low | 3-quizinput | open | The loose repeat check refuses a new fill-in question when its numbers and answer happen to match an earlier o |  |
| C332 | easy/low | 3-quizinput | open | The saved quiz report's partial-credit sentence is ungrammatical, and a test pins the exact wording |  |
| C333 | easy/medium | 3-quizinput | open | A fill-in written with two blanks is accepted, and filling in either one earns full credit |  |
| C334 | easy/medium | 3-charts | open | Rapidly oscillating functions are plotted as a different, wrong curve, with no warning |  |
| C335 | easy/high | 2-chartdoc | open | Functions with a jump are drawn as continuous curves |  |
| C336 | easy/low | 3-quizinput | open | A recorded test-out can be reported as a failed command, because 'quiz record' makes a second save to take the |  |
| C337 | easy/medium | 3-charts | open | The dashboard's subject map draws 58 arrows where 12 carry all the information, so it cannot be read |  |
| C338 | hard/low | 5-structure | open | The engine's replies follow no common contract: the same fact has different names, forms and units from one co |  |
| C339 | easy/low | 3-sync | open | Whether a command's change is offered to the shared record is decided by hand in each command handler |  |
| C340 | easy/low | 3-charts | open | Plot expressions with implied multiplication are refused with misleading messages, and the Markdown progress p |  |
| C341 | easy/medium | 3-charts | open | The vertical axis name is printed over the axis numbers when the numbers are long |  |
| C342 | easy/medium | 6-docs | open | The learner's interests can be dropped without a warning at setup and cannot be changed afterward |  |
| C343 | easy/low | 3-plan | open | A 'placed' concept is written by two separate functions although the code and the architecture guide say there |  |
| C344 | easy/low | 3-plan | open | The review-schedule rules are split between sm2.py and quizflow.py, although sm2.py and the architecture guide |  |
| C345 | hard/medium | 5-structure | open | The daily plan is about a dozen interacting exceptions with four different time ceilings, so its outcome can b |  |
| C346 | easy/medium | 4-storage | open | The learner's state and concept row have no declared or enforced shape: any value that serializes as JSON is s |  |
| C347 | easy/low | 5-structure | open | In-code descriptions have grown to 41 lines of prose per 100 lines of code, repeat the same rules in several p |  |
| C348 | easy/low | 3-storage | open | Three function or module descriptions promise more than the code gives, including an unqualified 'atomic write |  |
| C349 | easy/low | 5-structure | open | constants.py claims to hold every tunable number, but about 130 more numeric constants, some of them teaching  |  |
| C350 | easy/low | 3-plan | open | The per-day test-out limit is a constant the planner never effectively uses: the plan offers at most one test- |  |
| C351 | unimportant |  | not planned | The brief opens the same test-out record a second time, against its own read-once rule | no effect on usability, quality or maintainability |
| C352 | easy/medium | 3-plan | open | A recorded mistake pattern is never marked as overcome, so the brief keeps calling it recurring and asks the t |  |
| C353 | easy/low | 5-structure | open | The simulation used to tune the planning rules leaves out forgetting, and the '5 to 80' range told to learners |  |
| C354 | easy/low | 3-plan | open | The forgetting (mastery decay) calculation only breaks ties when ordering due reviews; it changes nothing else |  |
| C355 | easy/low | 3-plan | open | The reason given to the learner for holding back new topics names a condition (mastery 75% or more) that is no |  |
| C356 | easy/high | 2-syncsave | open | A shared save split over several calls can be recorded as complete when one call was never written, Etta then  |  |
| C357 | hard/low | 6-docs | open | Every recorded change re-sends the learner's whole state file, and every new phone chat downloads the whole re |  |
| C358 | easy/low | 3-sync | open | With a shared record the learner waits for the save before seeing a quiz result, and the design document state |  |
| C359 | easy/low | 3-sync | open | When the shared record's state file, kept copies and history are all unusable, a new phone is told the record  |  |
| C360 | hard/medium | 4-storage | open | The progress of a shared-record save or load is spread over about 13 state files and several nested sets of st |  |
| C361 | easy/low | 3-sync | open | The kind of a store refusal is guessed from the wording of an error line that the tutor retypes |  |
| C362 | easy/low | 5-structure | open | Changing a setting is implemented twice, in the 'set' command and in sync replay, with the two lists kept in s |  |
| C363 | hard/low | 6-docs | open | The sync code carries read support for a "loose" part that nothing writes, kept for a lighter phone load that  |  |
| C364 | easy/low | 3-sync | open | On Claude Code every save step lists the same documents twice, so about 40 percent of the step is never used |  |
| C365 | easy/low | 3-sync | open | Two leftovers in the sync code: a lookup of leftover documents that can only find nothing, and a learner list  |  |
| C366 | easy/high | 2-syncsave | open | On unlinking, Etta says the shared record holds everything and the folder may be deleted, without reading the  |  |
| C367 | easy/medium | 2-syncsave | open | Damage that one device finds in the shared record is not passed on to the device that could repair it |  |
| C368 | hard/low | 6-docs | open | The engine never confirms that a chat's tool can make a write depend on expected versions; the safeguard is on |  |
| C369 | easy/low | 3-charts | open | Mastery is turned into a percentage by two separate functions that can show the learner numbers one point apar |  |
| C370 | easy/low | 3-sync | open | When unlinking a folder, the engine searches the text of its own English error message for a folder path to de |  |
| C371 | easy/low | 5-structure | open | Out-of-range input is refused by some commands and silently adjusted by others; 'lesson done --rungs 25' store |  |
| C372 | easy/low | 5-structure | open | Error fix lines follow two conventions: the sync half usually says what was left unchanged and sets the comman |  |
| C373 | hard/medium | 5-structure | open | The development tests are filed by the audit or review round that produced them instead of by subject, and tes |  |
| C374 | easy/low | 5-structure | open | The record's file and folder names and id patterns are defined in several modules, and the patterns for the sa |  |
| C375 | easy/medium | 4-storage | open | Nothing ever raises the data format number in an existing record and there is no upgrade step, so the guard ag |  |
| C376 | hard/low | 4-storage | open | The record does not say which engine version produced anything in it: skill_version is set once at creation, a |  |
| C377 | hard/medium | 4-storage | open | Work replayed from another device is recorded under the time of the replay, not when it was done, so streak cr |  |
| C378 | easy/low | 5-structure | open | The same words mean different things in different files of the record, one idea has several field names, and t |  |
| C379 | outside-scope |  | not planned | A curriculum change keeps old rows but has no way to carry progress to a renamed, split or merged concept | outside the base application |
| C380 | easy/medium | 3-quizinput | open | Answers saved partway through a quiz are discarded when the quiz expires 48 hours after it was written, with n |  |
| C381 | hard/medium | 4-storage | open | A concept's row keeps a separate small memory for each daily rule instead of one bounded list of recent quizze |  |
| C382 | easy/medium | 3-plan | open | After a failed check of a placed concept, 'status' and the dashboard still offer a retry that 'quiz record' ha |  |
| C383 | easy/low | 5-structure | open | The ten-day journey is one test of twelve dependent steps, so its first failure hides the later steps |  |
| C384 | easy/medium | 1-tooling | open | Nothing marks which development tests are quick, so there is no known fast set to run before a change |  |
| C385 | easy/low | 1-tooling | open | Compatibility with older learner records is tested against one small stored folder and against 'version 3' exp |  |
| C386 | easy/low | 1-tooling | open | The refusal of 'set_aside' and 'not_transfer' marks on a placement check has no test, and no coverage measurem |  |
| C387 | easy/low | 5-structure | open | Leftover guards from the build period skip tests, instead of failing them, when an engine module cannot be imp |  |
| C388 | hard/high | t-teaching | open | No repeatable test shows whether the tutor instructions produce good teaching; the instruction tests check tha | Owner, December 22: build the full version (mechanical and judged checks), run on Opus. |
| C389 | easy/low | 6-docs | open | The teaching guide describes a good lesson but never shows one, and says almost nothing specific to physics or |  |
| C390 | hard/medium | 6-docs | open | The tutor has no supported way to draw the labeled figures, force diagrams, fields and circuits the course dep |  |
| C391 | hard/medium | 6-docs | open | The same tutor rules are written out in several instruction files, so each change must be made in several plac |  |
| C392 | easy/low | 6-docs | open | Learners are told to approve a quiz-file permission request without looking at it, and that the answer key is  |  |
| C393 | easy/low | 3-quizinput | open | 'quiz record' accepts wrong answers with no diagnosis and gives no warning |  |
| C394 | easy/low | 6-docs | open | The slash commands carry advice the skill lacks, and one rule conflicts, so the same request is treated differ |  |
| C395 | easy/low | 6-docs | open | The sync 'say' step and the 'Loading your record' line tell the tutor to speak mid-chain, against the rule to  |  |
| C396 | easy/low | 6-docs | open | The helper agents' independence is requested in words rather than built in |  |
| C397 | easy/low | 3-quizinput | open | The quiz plan asks for a below, at-level and above mix that its two-value difficulty range cannot express |  |
| C398 | easy/medium | 3-quizinput | open | 'quiz new' does not compare a quiz with the plan the engine itself issued (difficulty, number of transfer ques |  |
| C399 | easy/low | 6-docs | open | SKILL.md and quizzes.md disagree about what comes first in the results message after a quiz |  |
| C400 | easy/medium | 6-docs | open | Nothing tells the tutor what to do when a learner brings homework or an exam problem |  |
| C401 | easy/medium | 5-structure | open | An unexpected error reports only the innermost frame, often inside Python's own library, and the traceback is  |  |
| C402 | easy/low | 3-storage | open | When the daily backup and state.json.bak cannot be written, the save succeeds and neither the reply nor doctor |  |
| C403 | easy/low | 3-quizinput | open | A quiz file has no size limits, so a 1 MB prompt is accepted and echoed back, while answers, charts and import |  |
| C404 | easy/medium | 2-health | open | After an error that comes later than the save, the reply does not say the learner's work was saved, and the tu |  |
| C405 | easy/low | 5-structure | open | Three kinds of odd input in tutor-written files crash as E_INTERNAL instead of being refused, and the advice f |  |
| C406 | easy/medium | 2-health | open | Doctor says healthy when the quiz in progress is damaged, and doctor and status can crash on an unreadable ent |  |
| C407 | easy/low | 3-sync | open | One old export zip with a corrupted contents list makes `sync status` fail completely with E_INTERNAL |  |
| C408 | easy/low | 3-storage | open | The record's loader treats a file it cannot read at the moment as missing or damaged, and continues from an ol |  |
| C409 | unimportant |  | not planned | The cleanup traded a few very long functions for many small ones used in a single place, so following one oper | no effect on usability, quality or maintainability |
| C410 | easy/low | 3-sync | open | The sentences that tell the learner what was kept after an interrupted replay are a second copy, and the tests |  |
