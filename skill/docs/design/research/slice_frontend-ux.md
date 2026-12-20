Root for all citations: `/home/user/etta_app_update/` (paths below are relative to it). Read-only; nothing modified. No memory notes were used.

## What it does (behaviour a learner would notice)

Flow: `/onboarding` → `/placement` → `/dashboard` ⇄ `/lesson/:id` → `/quiz/:id` → review → "Next up" (`src/App.tsx:68-79`).

- **Onboarding** (4 steps, `src/pages/OnboardingPage.tsx:42-43`): goal → daily minutes → API key → theme, then "Continue to placement".
- **Placement** (`src/pages/PlacementPage.tsx`): "Placement check — question i of N" (5 questions), one at a time, with a permanent "Skip — let me choose where to start". Result: "You answered X of Y correctly. We'll start you at {title} in {domain}", then "Start {title}" or "Go to dashboard" (`:306-318`). Skip shows the curriculum map with unlocked concepts tappable (`:325-353`).
- **Dashboard** (`src/pages/DashboardPage.tsx`):
  - header with XP, streak and a daily-goal ring;
  - "Today's session": "{n} new · {m} review · about {x} min" plus the first 6 titles of the interleaved set (`:161-174`);
  - "Start Learning" and "Continue where you left off: {title}";
  - a static curriculum map with status dots;
  - a searchable concept list grouped by domain.
- **Lesson** (`src/pages/LessonPage.tsx`): streamed markdown, math and charts. Two buttons: "I don't get it" and "Ready for quiz". Each "I don't get it" replaces one explanation card, labelled with its strategy.
- **Quiz** (`src/pages/QuizPage.tsx`): "Question i of N", one at a time, "Next" then "Finish quiz". Then "Quiz complete — You scored P% (c of n correct)" with a collapsible per-question review and "Next up: {title}".
- **Progress**: a placeholder only ("built in a later milestone", `src/pages/placeholders.tsx:6-14`). There is no v1 progress UX to port from this checkout.
- **Settings** (`src/pages/SettingsPage.tsx`): API key, model picker and connection test, theme, daily goal, "Export data" to `etta-export-YYYY-MM-DD.json` (`:192`).

## Essential logic to port

**Onboarding**
- Goal → suggested minutes: foundations 30, calculus 45, physics 60, curiosity 15 (`OnboardingPage.tsx:24-29`).
- Allowed daily goals: 15, 30, 45, 60 (`:16`).
- Only `daily_goal_minutes` is persisted. The goal id is local state and does not change the curriculum (`:19-23`, `:63`).

**Lesson escalation ladder** (`LessonPage.tsx:14-22`, `:168-202`, `:236`, `:330`)
- `STRATEGIES = ["textbook","analogy","socratic","scaffold"]`, labelled "Textbook explanation", "Analogy / visual", "Socratic questioning", "Scaffold to prerequisite".
- Each press uses the current rung, then advances by one; it is capped at the last rung, so scaffold repeats.
- At the last rung the button reads "I still don't get it".
- The fixed user input is "I don't understand this yet.".
- The rung resets when the concept changes (`:140-147`).
- "Ready for quiz" awards lesson XP once (backend-idempotent) and is disabled until a complete lesson has loaded (`:206-219`, `:339`).

**Quiz and placement mechanics**
- Three input types: `multiple_choice` (radio; the answer is the option id), `fill_in_blank` (one-line text), `free_response` (6-row textarea) (`QuizPage.tsx:449-517`).
- A blank answer cannot be submitted (`answer.trim() === ""`, `:428`). There is no skip and no going back.
- Submission shape is `{questionId, answer, latencyMs}`. Latency is milliseconds from question shown to Next (`:284-289`); placement sends `latencyMs: null` (`PlacementPage.tsx:177-181`).
- Exactly one answer per question, keyed by id with replace-on-re-answer (`QuizPage.tsx:59`).
- Wire shapes are in `src/types/contract.ts`: `WireQuestion {id "q1".."q10", type, prompt, options?[{id,text}], isTransfer}`, `GradedAnswer {questionId, userAnswer, isCorrect, score 0-1, errorPatternDetected, correctAnswer, feedback}`, `QuizOutcome {perQuestion, finalScore, allCorrect, recorded, ...}`.
- Score display: `round(finalScore*100)`% and a count of `isCorrect` (`QuizPage.tsx:594-595`).

**Session navigation**
- Start Learning target: `interleavedSet[0] ?? conceptsNew[0] ?? conceptsReview[0]` (`DashboardPage.tsx:93-101`).
- Continue target: the `in_progress` concept with the largest `lastAttemptAt` (`:106-114`).
- Next up after a quiz: rebuild the session; the queue is `interleavedSet`, or new + review if that is empty; take the first id that is not the current concept, else `queue[0]` (`QuizPage.tsx:579-586`).

**Concept list** (`src/components/ConceptList.tsx`)
- States: completed "✓ Completed", in_progress "• In progress", unlocked "○ Available", locked "🔒 Locked" (`:15-23`). Locked rows have no Start.
- Domain order and display names: `DOMAIN_META`, 12 entries, algebra → trigonometry → precalculus → … → astrophysics (`:32-48`).
- Module label: `/_m0*(\d+)$/` → "Module N" (`src/lib/labels.ts:27-33`).

**Math and markdown** (`src/lib/math.ts`, `src/components/markdown.ts`)
- Delimiters are `$...$` and `$$...$$` only; `\$` is a literal dollar.
- Currency guard for inline math (`math.ts:27-38`, `:74-84`): the character after the opening `$` is non-space, the close is the next unescaped `$` on the same line, the character before the close is non-space, and the close is not followed by a digit.
- KaTeX runs with `htmlAndMathml`; on failure it shows "Math display error" and never the raw LaTeX (`math.ts:16`, `:122-134`).
- Markdown subset: `##` and `###` only (no `#`), `- ` and `1.` flat lists, fenced code, GFM pipe tables, `---`, `**bold**`, `*italic*`, `` `code` `` (`markdown.ts:3-8`, `:141`). No links, images, blockquotes or nesting.
- Pipes inside `$...$` are not table separators (`markdown.ts:221-251`).

**Chart spec**: a fenced block with language tag `etta-chart` whose body is one JSON object (`src/components/RichText.tsx:127`, `src/lib/chartSpec.ts`, `src-tauri/src/ai/system_prompt.txt:156-189`).
- Function plot, chosen when `funcs` is present (it wins over `data`, `chartSpec.ts:202`):
  `{"title","xlabel","ylabel","domain":[xmin,xmax],"range":[ymin,ymax],"funcs":[{"expr":"x^2","label":"parent"}]}`
  - `domain` defaults to `[-10,10]`; `range` is auto-fitted when absent.
  - Pairs must be finite with lo < hi, otherwise they are ignored.
  - Functions that fail to compile are dropped; if all fail the spec is null.
- Data chart: `{"kind":"line"|"scatter"|"bar","data":[{"label","points":[[x,y],...]}],"categories":[...],"title","xlabel","ylabel"}`.
  - Non-finite points are skipped and empty series dropped.
  - `categories` is for bar labels.
- No colour or style fields. The body cap is 8192 UTF-8 bytes (`chartSpec.ts:14`). An invalid spec falls back to a raw code block.
- `expr` grammar (`src/lib/plotExpr.ts:17-27`, `:48-77`):
  - the variable is `x`;
  - operators are `+ - * / ^`; `^` is right-associative, and `-x^2` means `-(x^2)`;
  - functions: sin cos tan asin acos atan sinh cosh tanh exp ln log (base 10) log10 log2 sqrt abs floor ceil round;
  - constants: `pi`, `e`;
  - implicit multiplication only after a number or `)`;
  - limits: source 256 characters, 512 tokens, depth 32.
- Renderer constants (`src/components/Chart.tsx:22-41`, `:177-195`, `:544`, `:607-617`):
  - 640×400 viewBox, margins 28/20/44/56;
  - 240 samples per function;
  - a sample that is non-finite or more than 4× the y-span outside the window starts a new subpath, so asymptotes get no false vertical line;
  - auto y-range uses the 2nd to 98th percentile plus 5% padding; data charts pad y by 8%;
  - bars have a zero baseline, are grouped, and take 70% of the group width;
  - about 5 "nice" ticks (steps of 1, 2, 5, 10);
  - series are told apart by colour plus dash, marker shape or hatch;
  - alt text is derived from labels and ranges, never from the raw `expr`.

**Study time** (`src/lib/useStudyTimer.ts`)
- Counts visible seconds on the lesson and quiz screens only.
- Flushes whole minutes every 60 s; the remainder carries across screens.
- On hide, a remainder of 30 s or more rounds up to 1 minute (`:92-95`).
- Hidden time is never counted. The carry is capped at 240 minutes (`:38`).
- Ring ratio: `min(1, minutesToday/goalMinutes)` (`src/components/ProgressIndicators.tsx:26-29`).

## Safe to drop in a skill (and why)

- API-key step, model picker, connection test, theme, `ApiKeyHint`: Claude is the model and the host owns the appearance.
- `AppLayout` sidebar, drawer and skip link, `OnboardingGate`, skeletons, toasts, `InlineError` with Retry: app chrome.
- Offline notices and the cached-lesson probe: no meaning in chat.
- Leave guards: a chat can simply be resumed.
- Stream cancel and supersede tokens, single-flight refs, `quizId` nonce, `retryToken` and the "Save results" banner, StrictMode guards: these are IPC race defences. The skill needs only "write state once after grading".
- Hand-rolled markdown parser, DOMPurify, error boundary: the host renders markdown.
- `plotExpr` as a no-`eval` CSP workaround: only needed if charts are rendered by a bundled script that takes model-authored expressions.
- Curriculum map overlay geometry (998×762, 402 positions): decorative. The app itself says the list is the real navigation (`DashboardPage.tsx:20-22`).

## Gotchas / invariants the port must keep

1. **No per-question correctness before the whole quiz is finished.** The button is "Next" or "Finish quiz", deliberately not "Check Answer" (`labels.ts:7-9`). The answer key, `isCorrect`, accepted blanks, rubric and explanation never reach the UI before grading (`contract.ts:10-13`, `:68-71`). In a skill Claude holds the key itself, so this becomes a behavioural rule: no hints, no "correct!" between questions, grade as a batch.
2. **What the review reveals, and only after grading** (`QuizPage.tsx:626-668`):
   - the verdict as text ("Correct" / "Incorrect");
   - the prompt and the learner's answer (multiple-choice id mapped to option text; empty shown as "(blank)");
   - the correct answer only when the learner was wrong, and never for free response (`correctAnswer` is null there);
   - "Pattern to watch: {errorPatternDetected}";
   - feedback.
3. `isTransfer` is on the wire but never shown to the learner. Do not label transfer questions.
4. Placement is one-shot and is never regenerated on re-entry (`PlacementPage.tsx:75-83`). Both finishing and skipping complete onboarding.
5. The score is shown even if saving fails, but "Next up" appears only once the result is recorded (`QuizPage.tsx:569`, `:605-623`).
6. A failed or truncated lesson must not lead into a quiz (`LessonPage.tsx:237-246`).
7. The explanation card is labelled with the strategy that produced it, not the next rung (`LessonPage.tsx:44-47`).
8. Status is never conveyed by colour alone: always text or a glyph. Keep this in any generated HTML or markdown.
9. Quiz output must not contain `etta-chart`; charts are for lesson and explain modes only (`system_prompt.txt:158`).
10. The prompt tells the model to avoid bare `log` and to write `*` explicitly (`system_prompt.txt:183-184`), although the parser accepts both.

## Lightest chat equivalent per screen

| Screen | Equivalent | Worth reproducing? |
|---|---|---|
| Onboarding | One multiple-choice widget for the goal (4 options) and one for minutes (15/30/45/60), or a single chat turn. Drop key and theme. | Minimal |
| Placement | Five sequential questions: the widget for multiple choice, a plain chat turn for fill-in and free response. Offer "skip, let me pick". Close with the result sentence. | Yes |
| Dashboard | A short markdown "Today's session" block (counts, estimate, first 6 titles, streak, XP, minutes against goal) plus "Start {first}?" or "Continue {x}?". | Yes, as text |
| Curriculum map / concept list | A markdown list by domain with ✓ • ○ 🔒 labels on request; an optional generated HTML file for the full map. | List yes, map optional |
| Lesson | A chat turn in markdown with LaTeX. Charts as a generated self-contained HTML/SVG file, or via a bundled script that renders the `etta-chart` JSON. "I don't get it" becomes a natural-language trigger that advances the ladder. | Yes, core |
| Quiz | One question per turn with no feedback between them; the widget for multiple choice, free text otherwise. | Yes, core |
| Quiz review | One markdown report: score line, then a per-question block following the reveal rules above, then "Next up: {title}". | Yes |
| Progress | A markdown progress report generated from the state file (new design; nothing exists to port). | New |
| Settings | Chat commands such as "change my daily goal". Export is the state file itself. | Minimal |

## Open questions

- Does Cowork chat render `$...$` LaTeX reliably? If not, lessons need an HTML artifact, and whether a KaTeX CDN is allowed there is unverified.
- Does Cowork expose a multiple-choice question widget to skills, and can it show math in its options? Many options here contain LaTeX.
- Should the `etta-chart` JSON spec be kept with a bundled renderer script (deterministic and accessible), or should Claude write SVG or matplotlib directly? The spec is the smaller thing to carry in the prompt.
- Study minutes: a chat has no visibility signal. Use timestamps between turns with an idle cap, or the session's `estimatedMinutes`?
- `latencyMs` cannot be measured faithfully in chat. Does any adaptive logic in the backend slice depend on it?
- The Progress screen is a stub here. Check whether `/home/user/etta_app` (the older checkout, outside this slice) has a real one to mine.
- Should the onboarding goal id be persisted this time? It is currently discarded.