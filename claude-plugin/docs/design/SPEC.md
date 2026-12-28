# Etta tutor skill: requirements and build spec

> **Read this first.** This document records decisions in the order they were made, so a
> rule stated here may have been changed by a later one. For what the engine does now, read
> `references/engine.md` (mastery, the review schedule, unlocking, the daily plan, XP), the
> description at the top of each module, and `docs/ARCHITECTURE.md`. Where this document and
> the tests differ, the tests are right.

> **Note (final integration).** The `exact` engine profile (the Rust port of the newer desktop app's
> rules) and the desktop-app imports (`import-astrolabe`, and part 2's `import-etta`) were removed
> because the desktop apps were prototypes with no users. The sections that described them are struck
> through (or, inside code blocks, marked "REMOVED"); `profile` parameters in the signatures below no
> longer exist, and `settings.engine_profile` is ignored when a record still carries it. `SPEC-2.md`
> supersedes this document where they differ.

## Owner requirements (as stated, in order given)

1. "Figure out how to refactor this into a lightweight claude skill that can run in cowork."
2. "It doesn't have to be super light weight and it can even require the use of a local storage on the users device for ongoing use."
3. "I don't want to feed giant enormous amounts of text in from the local folder if I can avoid it, token efficiency is a secondary goal."
4. "That might be too tight for pedagogical quality. Pedagogical quality is a primary goal."

Resulting priority order used throughout: (1) pedagogical quality, (2) an honest, durable learner record, (3) token efficiency.

Supporting material in this folder: `research/` holds the eight source-mapping reports (both app repos and the Cowork platform); `panel/` holds the three competing designs and the three judges' verdicts that this spec was merged from.

---

## Build spec (authoritative; where a research report disagrees, this wins)

Priority order: 1 pedagogical quality, 2 correctness/durability of learner data, 3 token efficiency.

## 0. Layout and ground rules

(Since packaging, the skill lives at `claude-plugin/etta/skills/etta-tutor` inside the plugin, and the tests, tools and docs at `claude-plugin/tests`, `claude-plugin/tools` and `claude-plugin/docs`. The block below is the layout part 1 was built in.)

```
/home/user/etta_app_update/skill/
  etta-tutor/                     THE SKILL (this folder is zipped and uploaded)
    SKILL.md                      (written by the lead, not by build agents)
    references/*.md               (lead)
    scripts/etta.py               CLI entry point (argparse)
    scripts/ettalib/              standard library-only package
      __init__.py errors.py constants.py clock.py      ALREADY WRITTEN - read them, do not change
      curriculum.py mastery.py sm2.py session.py
      mathq.py grading.py quizschema.py
      plotexpr.py chart.py
      store.py
      gamify.py lessons.py brief.py placement.py quizflow.py
      dashboard.py projects.py transfer.py
    data/curriculum/index.json    script-only graph index
    data/curriculum/<domain>.json 12 files, authored text, minified
    data/placement.json
  tests/test_*.py                 standard library unittest; run them all from claude-plugin/: python3 -B tools/check.py
  tools/build_curriculum.py       converts the older app's curriculum into data/
```

Rules for all code:
- Python 3.8-compatible, standard library only, no network, no pip. `from __future__ import annotations` is fine; no `match`, no `X | Y` at runtime, no walrus-heavy tricks. Readable and auditable beats clever: this is code a non-specialist owner may read. Short module docstring explaining what the module is for; comments only where the WHY is not obvious.
- All numbers come from `ettalib/constants.py` (import it; never re-declare a constant). All actionable failures raise `errors.EttaError(code, message, fix)`.
- Never write inside the skill directory at runtime. Scripts are run with `python3 -B`.
- Rounding: Rust `round` is half-away-from-zero: use `math.floor(x + 0.5)` for positive x. Never Python `round()` for engine values.
- Tests import the package by inserting `<skill>/etta-tutor/scripts` on `sys.path`. Tests must not depend on the real clock: set `os.environ["ETTA_NOW"]` or pass dates explicitly.
- Learner-typed text never travels in argv: it comes in JSON files (`--file PATH`, or `-` for stdin).
- A build agent only creates/edits the files it owns (listed in its brief) plus its own test files. If a contract below seems wrong or underspecified, implement the most sensible reading and report it in your final message; do not edit another owner's file.

Source repos (read-only): NEW = /home/user/etta_app_update (Rust engine: `src-tauri/src/adaptive/*.rs`, `grading/*.rs`, `ai/quiz_schema.rs`, `gamification.rs`, `commands_m3.rs`, `commands_placement.rs`; TS charts: `src/lib/plotExpr.ts`, `src/lib/chartSpec.ts`, `src/components/Chart.tsx`), OLD = /home/user/etta_app (curriculum: `src-tauri/resources/curriculum/*.json`; struggle/gamification/projects).
Research reports with constants: /tmp/claude-0/s/597588452013/scratchpad/slice_*.md

## 1. Curriculum (`curriculum.py`, `tools/build_curriculum.py`, `data/`)

Source: OLD `src-tauri/resources/curriculum/<domain>.json` (12 domain files; ignore `curriculum.json`). Ids are kept VERBATIM (`alg_001`, `precalc_001`, `calc1_010`, `mech_...`). Id pattern: `^[a-z][a-z0-9]{1,7}_[0-9]{3}$`. Project ids: `^[a-z][a-z0-9]{1,7}_proj_[0-9]{2}$`.

`tools/build_curriculum.py --src <OLD curriculum dir> --out <skill>/data/curriculum` writes:
- `<domain>.json` minified: `{"domain","display_name","phase","description","modules":[{"id","title","order","concepts":[{"id","title","prerequisites","learning_objectives","error_patterns","difficulty_tier"}]}],"projects":[{"id","title","description","required_concepts","learning_objectives"}]}`
- `index.json` minified: `{"curriculum_id","version","domains":[{"domain","display_name","phase","rank","n_concepts","modules":[{"id","title","order","n"}]}],"concepts":{"<id>":{"d":domain,"mod":module_id,"t":title,"tier":n,"pre":[ids]}},"projects":{"<pid>":{"d":domain,"t":title,"req":[ids]}}}`. Domains in `constants.DOMAIN_ORDER`; concepts in domain order then module order then file order.
- and validates (fail the build on): bad id pattern, duplicate id, empty objectives or error_patterns, tier outside 1..5, dangling prerequisite, cycle (Kahn), project requiring an unknown concept. (Later: also a project with an empty title, description or objectives, and an index whose concepts or projects are listed in another order than the domain files.)
- also writes `<skill>/data/placement.json` (section 7) after checking every id in it exists.

`curriculum.py` API (module-level cache; data dir = `<this file>/../../data/curriculum`, overridable with `Curriculum(data_dir)`):
```python
class Curriculum:
    def __init__(self, data_dir=None)
    def ids(self) -> list[str]                    # all concept ids in canonical order
    def has(self, cid) -> bool
    def meta(self, cid) -> dict                   # {"id","title","domain","module","module_title","tier","prerequisites":[...]}; raises EttaError("E_UNKNOWN_CONCEPT")
    def concept(self, cid) -> dict                # meta + "learning_objectives","error_patterns" (loads only that domain file)
    def prereqs(self, cid) -> list[str]
    def dependents(self, cid) -> list[str]        # direct
    def ancestors(self, cid) -> list[str]         # transitive prerequisites, canonical order, excluding cid
    def domain(self, cid) -> str
    def domain_rank(self, cid_or_domain) -> int   # 1-based index in DOMAIN_ORDER, 0 if unknown
    def domains(self) -> list[dict]               # index["domains"]
    def module_concepts(self, module_id) -> list[str]
    def domain_concepts(self, domain) -> list[str]
    def closure(self, domain) -> set[str]         # every concept in the domain plus all their ancestors
    def outline(self, domain, module=None) -> list[dict]   # [{"module","title","concepts":[{"id","title","tier"}]}]
    def search(self, text, domain=None, limit=8) -> list[dict]  # case-insensitive match on title, then objectives; [{"id","title","domain"}]
    def resolve(self, text) -> str                # exact id, else unique title match (case-insensitive, optionally "domain: title"); EttaError E_UNKNOWN_CONCEPT / E_AMBIGUOUS_CONCEPT (message lists candidates)
    def projects(self) -> dict                    # index["projects"]
    def project(self, pid) -> dict                # full project record including description, objectives, domain
    def validate(self) -> list[str]               # problems found (empty = ok)
def default() -> Curriculum                       # cached singleton
```

## 2. Learner data folder (`store.py`)

The learner connects a local folder. Etta's data home is `<folder>/Etta/` (or the folder itself if it already contains `etta.json`). NOTHING in it is read by Claude directly except files Claude wrote itself; the scripts are the only reader/writer of state and history.

```
Etta/
  etta.json                       marker {"app":"Etta","kind":"learner-home","schema_version":1,"curriculum":{"id","version"},"created_at"}
  state.json                      current snapshot (schema below) - pretty-printed with sort_keys, plus "checksum"
  state.json.bak                  previous good snapshot
  history/YYYY-MM/YYYY-MM-DD.jsonl   append-only events, one JSON object per line
  pending/quiz.json               the one in-flight quiz (sealed key)
  quizzes/YYYY-MM/<quiz_id>.json  recorded quizzes (questions with key, answers, verdicts, `before` concept snapshot) - for review/amend
  quizzes/YYYY-MM/<quiz_id>.md    learner-readable report of the same quiz
  lessons/<domain>/<id>-<slug>.md lesson notes (text supplied by Claude, header added by script)
  charts/<name>.svg
  projects/<pid>/BRIEF.md, feedback-<date>.md   (+ whatever the learner drops in)
  backups/state-YYYY-MM-DD.json   one per day on first write of the day, newest 7 kept
  exports/etta-export-YYYY-MM-DD.zip  (a one-file .json until the export became a zip; since 1.15 only a zip is read)
  dashboard.html, PROGRESS.md
```

(1.15) The data format is now number 2 (`constants.SCHEMA_VERSION`), in the marker and in the state, and a record of format 1, which is everything written before 1.15, is refused whole (`E_OLDER_SCHEMA`). The example below is the first version's and is kept as written: it lacks the fields added since and shows a setting that is no longer stored. The listing that is kept true is the table in `ettalib/shape.py`, which names every section, setting and field with the kind of value it holds; the end-to-end tests fail when the engine stores a field the table does not name. A save refuses a wrong kind of value in a declared field (`E_WRITE_FAILED`, a bug), `doctor` reports one that a loaded record already holds, and nothing is repaired at load. (1.15) The state also holds `folder`: "f" and the time the folder's record was started there, by `init` or by an import (`store.new_folder_id`), as `f20261220T150000Z`. It names the folder in the origin of each event saved while the folder is not linked to a shared record (section on `commit` below; `docs/design/SYNC.md`, section 7.1); an import gives the new folder its own, and `transfer._HOME_OWN` lists it among the fields that belong to the home.

### state.json (schema_version 1)
```json
{"schema_version":1,"skill_version":"1.0.0","curriculum":{"id":"astrolabe-421","version":3},
 "created_at":"2026-12-20T15:00:00Z","updated_at":"...","seq":17,
 "settings":{"engine_profile":"etta2","daily_goal_minutes":30,"new_concepts_per_session":3,"days_per_week":4,
             "tz":"America/New_York","utc_offset_minutes":-300,"quiz_style":"sheet","math_style":"latex"},
 "learner":{"name":null,"goal":"physics","target":"astrophysics","interests":[],"notes":[{"date":"2026-12-20","text":"..."}]},
 "onboarding":{"complete":true,"placement":{"date":"2026-12-20","correct":4,"total":6,"passed":["alg_010","alg_025"],"rung":2,"seeded":24,"skipped":false}},
 "concepts":{"alg_026":{"mastery":0.86,"ease":2.5,"interval":6,"due":"2026-12-26","last_correct":"2026-12-20","last_attempt":"2026-12-20",
                        "attempts":1,"streak":1,"seeded":false,"window":[1,1,3,0],
                        "mistakes":[{"date":"2026-12-20","q":"...","a":"...","correct":"...","pattern":"...","note":"...",
                                     "source":{"quiz":"q-20261220-153000-alg_026","q":"q4"}}],
                        "awards":"lqm","lesson_started":"2026-12-20","lesson_done":"2026-12-20","explain":{"rungs":2,"worked":"analogy"},
                        "review_xp_date":null,"last_quiz":"q-20261220-153000-alg_026"}},
 "xp":{"total":130,"modules":[],"domains":[],"projects":[]},
 "streak":{"current":3,"longest":5,"last_active":"2026-12-20"},
 "activity":{"seconds":{"2026-12-20":1620},"last_event_at":"2026-12-20T15:27:00Z","last_event_kind":"quiz_record"},
 "projects":{"alg_proj_01":{"status":"passed","score":82,"date":"2026-12-20","attempts":1}},
 "checksum":"sha256 of the canonical JSON of everything except this key"}
```
- `concepts` is SPARSE: a concept with no row has the defaults: mastery 0.0, ease 2.5, interval 1, due null, last_correct null, last_attempt null, attempts 0, streak 0, seeded false, window [], mistakes [], awards "". `store.row(state, cid)` returns a dict with all defaults filled (a copy); `store.set_row(state, cid, row)` stores it dropping keys equal to defaults.
- `window`: at most 20 ints, oldest first; bit 0 = correct, bit 1 = transfer question (0 wrong, 1 correct, 2 wrong transfer, 3 correct transfer).
- `mistakes`: newest first, at most `MISTAKES_KEPT`; `q` <= 300 chars, `a`/`correct` <= 160, `pattern` <= 120, `note` <= 200 (truncate with an ellipsis). One entry per pattern, with `count` when it was seen more than once. An entry names the quiz answers it counts: `source` (`{"quiz": quiz id, "q": question id}`) is the answer shown as its example, and `also` lists the others, newest first. Both are left out when there is nothing to name: a mistake a project review noted names no quiz. A correction or a relabel finds a quiz's mistakes on the row by these names (`docs/design/QUIZ-CORRECTIONS.md`, section 9).
- `awards`: string of flags: `l` lesson XP given, `q` first-quiz XP given, `m` mastered XP given.
- dates are local `YYYY-MM-DD`; `*_at` are UTC ISO with Z.

### store.py API
```python
def discover(roots: list[str]) -> list[dict]      # find Etta homes: root itself, root/Etta, and one level of subfolders; [{"home","learner","last_active","schema_version"}]; when none is found, the folders among them that hold the mark of an import cut short, each with "import_unfinished": true
def probe(home) -> dict                           # create-if-missing dir, write/rename/read-back a temp file; {"writable":bool,"atomic_rename":bool,"detail":str}
def init_home(home, settings, learner, now=None) -> dict   # creates marker + fresh state (seq 0) + "init" event; EttaError E_ALREADY_INITIALIZED if marker exists
def load(home) -> dict                            # (1.15) a state in a data format older than SCHEMA_OLDEST_READ is refused with E_OLDER_SCHEMA before anything is written (never read in part, converted or repaired); the steps of store.UPGRADES, none yet, bring a format this engine reads up to SCHEMA_VERSION in memory, and the next save writes the result. returns state. Order: state.json (parse + checksum ok) -> state.json.bak -> newest backups/ -> rebuild(history) ; sets state["_recovered_from"] when not from state.json (transient key, never saved). EttaError E_NO_HOME if no marker, E_NEWER_SCHEMA if schema_version > SCHEMA_VERSION (fix: update the skill), E_STATE_UNRECOVERABLE.
def new_state(settings, learner, now) -> dict
def row(state, cid) -> dict ; def set_row(state, cid, row) -> None
def commit(home, state, event_type, payload, now=None) -> dict
    # The ONLY way state changes reach disk. `state` is the already-mutated in-memory state.
    # 1 touch_activity(state, event_type, now)   2 seq += 1, updated_at   3 compute patch against the on-disk snapshot loaded by load() (kept in memory as state["_base"], transient)
    # 4 append event {"seq","at","date","type","payload","patch"} to history/<month>/<date>.jsonl (flush + fsync); (1.15) every event also carries "engine", the version of the engine that wrote it (constants.SKILL_VERSION), after "date", and then "origin", the id of the action it records: "<this device's id from .etta-sync/link.json, or the state's folder>-<seq>-<the event's time as 20261221T150000Z>"; inside replay_origin(original_time, origin, quiz_id) the event takes the origin given (the one of the event it repeats) and its payload also carries "replayed_quiz"
    # 5 daily backup if first write of the local day   6 write state.json atomically (tmp + os.replace; copy old to .bak first; if os.replace fails, fall back to plain overwrite)
    # 7 re-read and verify checksum; raise E_WRITE_FAILED if it does not match
    # returns {"seq":n,"dirty":[relative paths written, excluding backups]}
    # patch = {"concepts":{cid: full row or null if removed}, plus any of "settings","learner","onboarding","xp","streak","activity","projects" whose value changed (whole section)}
def rebuild(home) -> dict                         # fold all history patches in seq order onto new_state; tolerate and skip a torn last line; returns state (not saved)
def touch_activity(state, kind, now) -> None      # study-time estimate: if last_event_at is the same LOCAL day, add min(gap, cap) seconds to activity.seconds[today]; cap = GAP_CAP_LESSON_MIN after "lesson_start", GAP_CAP_QUIZ_MIN after "quiz_new", else GAP_CAP_DEFAULT_MIN; then set last_event_at/kind; prune seconds to ACTIVITY_DAYS_KEPT newest days
def minutes_on(state, date_str) -> int            # floor((seconds + 30) / 60)
def read_pending(home) -> dict|None ; def write_pending(home, obj) -> str ; def clear_pending(home) -> None
def seal(obj) -> str ; def unseal(text) -> obj    # base64(zlib(json)) - keeps the answer key opaque to a casual reader, not a security boundary
def save_quiz_record(home, record) -> list[str]   # writes quizzes/YYYY-MM/<quiz_id>.json ; returns relative paths
def load_quiz_record(home, quiz_id) -> dict       # EttaError E_UNKNOWN_QUIZ
def write_text(home, relpath, text) -> str        # atomic write of a learner-facing file inside home; returns relpath; refuses paths that escape home
def slug(text) -> str
```
Transient keys in state start with `_` and are stripped before writing. `commit` must work when `home` was freshly initialized and when history folders do not exist. No file locking in the first version. (Since the storage audit: a save holds the lock file `.etta-lock` in the home, made with exclusive create, from its check that no other command has saved until `state.json` is written; a second command waits up to 2 seconds and is then refused with `E_BUSY` before it writes anything; a lock older than 60 seconds is taken for abandoned and removed, and where the lock file cannot be made the save goes ahead without one. Since 1.15 a command that writes in the home holds that lock for its whole length, taken before it reads the record and released after its last write (`store.writer`, entered by `etta.run` for the commands of `etta.WRITERS` and by the join and the load of the shared record); its own saves go through the lock and bring its time up to date, and a second command is refused with `E_BUSY` before it has read or written anything. Every atomic write goes through a temporary file whose name is new each time. `init_home` and `load` share one rule for a home without its marker: `state.json`, `state.json.bak`, a daily backup, or a history holding a whole-state event; `init_home` refuses what `load` would open. `quiz_ids_on(home, day)` lists the quizzes recorded on that day, read from each record's own `date`, not from the day in its id.)

## 3. Engine (`mastery.py`, `sm2.py`, `session.py`) - ~~two profiles~~ one engine (final: `exact` removed)

~~Port the Rust exactly for profile "exact" (all Rust unit-test fixtures for these modules must be carried into tests and pass). The engine's own rules (settings value "etta2") are the default.~~

### mastery.py
```python
def composite(window: list[int], profile="etta2") -> float
def band(mastery) -> str                                  # "low" < BAND_LOW ; "mid" <= BAND_MID ; else "high"
def effective_exact(mastery, days, ease) -> float         # mastery*exp(-days/(DECAY_TAU_DAYS*max(ease,1))); days None or <=0 -> mastery   # REMOVED (final): exact profile
def push_window(window, correct: bool, transfer: bool) -> list[int]   # append, keep last WINDOW
```
- ~~exact: acc = correct/n; consistency = 1 - acc*(1-acc)/0.25; transfer = accuracy over transfer rows, or acc when there are none; mastery = clamp(.5*acc + .25*consistency + .25*transfer, 0, 1); an empty window gives 0.0.~~
- The engine's own rules differ from that port: consistency = 0 when acc < 0.5 (keeps mastery monotonic); the transfer term uses transfer accuracy only when the window holds >= MIN_TRANSFER_ROWS transfer rows, otherwise acc; if n < MIN_EVIDENCE_ROWS the result is capped at MIN_EVIDENCE_CAP.

### sm2.py
```python
def grow(interval, ease) -> int                           # FIRST_GROWTH_DAYS if interval <= 1 else floor(interval*ease + 0.5); clamp to INTERVAL_MIN..INTERVAL_MAX
def latency_threshold_ms(tier) -> int                     # exact only   # REMOVED (final): exact profile
def classify_exact(all_correct, new_streak, max_latency_ms, threshold_ms) -> str   # "failed"|"hard"|"good"|"easy" exactly as Rust   # REMOVED (final): exact profile
def apply(quality, ease, interval) -> tuple[float, int]   # Rust table: failed (max(e-.2,1.3), 1); hard (e'=max(e-.2,1.3), grow(i,e')); good (e, grow(i,e)); easy (e'=min(e+.1,3.5), grow(i,e'))
def update_exact(row, answers_correct: list[bool], max_latency_ms, tier, today) -> tuple[dict, str]   # returns (new schedule fields, quality) - one update per quiz, as commands_m3.rs   # REMOVED (final): exact profile
def update_etta2(row, n_correct, n_total, felt, today, mastery_after) -> tuple[dict, str]
```
`update_etta2` (one update per quiz):
- frac = n_correct/n_total; passed = frac >= PASS_FRACTION; new_streak = streak+1 if passed else 0.
- quality: "failed" if frac < FAIL_FRACTION; else "hard" if (not passed) or felt == "hard"; else "easy" if new_streak >= EASY_STREAK and frac >= EASY_FRACTION; else "good".
- (ease, interval): failed gives (max(e-.2,1.3), 1); hard and not passed gives (max(e-.2,1.3), max(1, interval // 2)); hard and passed, good and easy use `apply`.
- if mastery_after < GATE: interval = 1 (the concept is not yet held, so it comes back tomorrow for a short review).
- same-day guard: if row["last_attempt"] == today (a second quiz on the same local day): interval = min(interval, old interval), ease = min(ease, old ease).
- returns fields: ease, interval, due = today + interval, streak = new_streak, attempts+1, last_attempt = today, last_correct = today if passed else unchanged.
~~`update_exact` returns the same field names: all_correct = all(answers); new_streak; quality = classify_exact; (ease, interval) = apply; due; last_correct = today only if all_correct.~~

### session.py
All functions take `cur` (a Curriculum or any object with prereqs/dependents/domain/domain_rank/ids/closure/meta) and `today` (a date) so tests can inject a tiny fake curriculum.
```python
def held(state, cur, cid, today, profile) -> bool
def effective(state, cid, today, profile) -> float
def status(state, cur, cid, today, profile) -> dict     # {"status":"locked"|"available"|"in_progress"|"completed","review_due":bool,"unverified":bool,"blocked_by":[ids not held] }
def is_due(state, cid, today, profile) -> bool
def build(state, cur, today, profile=None, minutes=None) -> dict   # PURE READ. profile defaults to settings.engine_profile
def counts(state, cur, today, profile) -> dict           # {"completed","in_progress","available","locked","total","held","unverified"} over the whole curriculum
def next_up(state, cur, today, profile, exclude=None) -> dict|None   # first queue item not equal to `exclude`
def struggling(state, cur, cid, today, profile) -> dict  # {"flag":bool,"detour":[{"id","title","reason":"unverified"|"weak"}]} ; flag = attempts >= STRUGGLE_MIN_ATTEMPTS and mastery < STRUGGLE_MAX_MASTERY and streak == 0 ; detour = direct prerequisites that are seeded-and-unattempted first, then those with mastery < GATE, max 3
def forecast(state, cur, today, days=14, profile=None) -> list[dict]   # [{"date","due":n,"ids":[first 5]}] for each of the next `days` days; overdue items count on day 0
```
~~exact profile = the Rust `session.rs` semantics (effective mastery with decay from max(last_correct, last_attempt); seeded-and-unattempted rows do not decay; locked if any prerequisite effective < GATE; cap = clamp(goal//8, 3, 12); budget; frontier-domain-first ordering; review rules including REENTRY and FORCE_REVIEW_DAYS; interleave; fallback; est = 8*len). Carry the Rust session tests.~~

The engine's own rules (the profile then named "etta2"):
- overdue_days(c) = max(0, today - due) (0 when due is null).
- effective = mastery * exp(-overdue_days / (DECAY_TAU_DAYS*max(ease,1))) - decay starts only once a review is overdue; used for ordering and display only.
- held(c): (seeded and attempts == 0) or (attempts > 0 and mastery >= GATE and overdue_days <= OVERDUE_GRACE_DAYS).
- status: with attempts > 0 it is "completed" if mastery >= GATE, else "in_progress" (started concepts never lock); with attempts == 0 and seeded it is "completed" with unverified true; otherwise (attempts == 0) it is "locked" if any prerequisite is not held, else "in_progress" if lesson_started/lesson_done is set, else "available". review_due = is_due.
- is_due: attempts > 0 and (due is null or due <= today). (As first written this also said "or days since last_correct >= FORCE_REVIEW_DAYS"; `SPEC-2.md` section 2.2 took that out: `FORCE_REVIEW_DAYS` now counts only for a quizzed concept with no review date, `session._View.unscheduled_too_long`.)
- build():
  - goal = minutes or settings.daily_goal_minutes. due list sorted by (not blocking, effective ascending, id) where blocking = the concept has a direct dependent with attempts == 0.
  - days_away = today - streak.last_active (0 if none). base = max(1, (goal // 2) // REVIEW_MINUTES).
  - catch_up = n_due > 0 and (days_away >= CATCHUP_AWAY_DAYS or n_due > 2*base + 2). If catch_up: review_slots = min(n_due, max(base, goal // REVIEW_MINUTES)), new_slots = 0. Else: review_slots = min(n_due, base); new_slots = min(settings.new_concepts_per_session, max(1, (goal - review_slots*REVIEW_MINUTES) // NEW_MINUTES)).
  - new candidates: attempts == 0, not seeded, not locked. Order: concepts with lesson_started/lesson_done set first ("continue"), then (0 if learner.target is a domain and cid in cur.closure(target) else 1, domain_rank, id).
  - queue = reviews first, then new. Each item: {"id","title","domain","kind":"review"|"continue"|"new","est_minutes","why"} where why is a short reason ("due today", "5 days overdue", "blocks Slope-Intercept Form", "next in Algebra").
  - returns {"date","mode":"first_run"|"normal"|"catch_up"|"all_caught_up"|"finished","queue":[...],"n_review","n_new","n_due_total","estimated_minutes","days_away"}. mode "first_run" when onboarding is not complete and no lesson or quiz is on record (empty queue); "all_caught_up" when queue is empty but concepts remain locked behind future-dated reviews (include "next_due": date); "finished" when every concept is completed.

## 4. Grading and quiz validation (`mathq.py`, `grading.py`, `quizschema.py`)

### mathq.py - began as a port of grading/math_eq.rs, plus an explicit uncertainty signal
```python
def evaluate(text) -> float|None          # the parser (strip leading "x=" / "x =", then tokens + - * / ^ ( ) numbers pi e sqrt; the minus, multiplication and division signs that are not ASCII and the Greek letter pi are read as those; one + that opens the expression is dropped; a $ is dropped, white space only separates tokens, a comma is read only as a thousands separator inside a number; a power is worked out before a leading minus, so -2^2 == -4; reject leftovers / non-finite)
def normalize(text) -> str                # Rust text normalization
def equivalent(a, b) -> bool              # Rust `equivalent`
def compare(answer, accepted: list[str]) -> str   # "correct" | "incorrect" | "uncertain"
```
`compare`: "correct" if `equivalent(answer, any accepted)`. Otherwise "incorrect" only when the answer AND at least one accepted value both evaluate numerically (a real numeric mismatch) or when the answer is empty. Otherwise "uncertain" (the parser could not understand one side, e.g. `2pi`, `x=4 or x=-4`, `(1,2)`, `2x+1`) - the tutor adjudicates those before any verdict is shown. Carry every Rust test case.

Later corrections (the grading audits). The app was a prototype with no users, so `evaluate` and `equivalent` are no longer held to its behavior: the tokenizer decides what white space, a `$` and a comma mean, `numeric_value` is `evaluate` with every step held to the real numbers and is the one way in for `compare` and the other modules, and `equivalent` is kept only for the tests. Each correction dropped a quirk of the app that credited a wrong answer or refused a right one:
- An empty answer is "incorrect" before anything is compared, so a blank matches no key (it used to match the key `=`).
- The text form keeps a trailing `=` that is the whole answer or the end of a relation sign (`=`, `<=`, `>=`, `!=`), so `<` and `<=` differ; `4 =` is still `4`. It keeps one space between two numbers, so `1 1/2 m` is not `11/2 m`, and one between two letters, so `10 m s` is not `10 ms`; a text match that needs a space between two letters ignored is "uncertain", like one that needs the letter case ignored.
- `numeric_value` (what `compare` reads numbers with) reads a whole number, white space and a proper fraction as a mixed number, in an answer and in a key (`1 1/2` is 1.5, `-2 1/4` is -2.25). Any other text with white space between two digits (`3 4`, `1 000`, `1 3/2`) is not a number, and neither is one whose value passes through infinity or an undefined step (`1/(1/0)`, `sqrt(-1)^0`, a number too long for a float). Two numbers with only a `$` between them (`1 $2`) are not a number either, and white space does not join the letters of a name (`p i` is not pi).
- Two different whole numbers below 2^53 are never equal within the tolerance (`1000000008` is not `1000000007`), unless their gap is no more than float rounding makes at their size (four units in the last place): `8.2*10^15` evaluates to 8199999999999999 and still matches `82*10^14`. The exact values decide instead of the floats (`_exact_match`) when both sides can be worked out exactly (in fractions: `+ - * /`, parentheses, whole-number powers and mixed numbers; not pi, e or a root), by the rule the floats were held to: within the question's tolerance when it has one, else within MATH_TOLERANCE of each other, and then two whole numbers that differ are never equal, whatever their size. So `(10^16 + 2.5) - 10^16`, which is 2.0 as a float and exactly 5/2, is not 2, with a tolerance of 5% or without; `9007199254740992.0` and `4503599627370496*2` are not 9007199254740993; and `1000000000.5` still matches `1000000001`. Against a key of exactly 0 a relative tolerance allows nothing, so an answer that is 0 only as a float (`(10^16 + 0.5) - 10^16` is 1/2) stands as the number it is would: "incorrect", or "uncertain" when that number is within MATH_TOLERANCE of 0 (the next point). It works both ways: an answer whose exact value is the key's and whose float is not is "correct" (`(10^16 + 2.5) - 10^16` for 2.5, and `0.1+0.2-0.3` for 0), which until C450 was left to the tutor.
- A nonzero answer within MATH_TOLERANCE of a key of exactly 0 is "uncertain", not "correct": float residue (`sqrt(2)^2-2`) and a wrong small number (`1.6*10^(-19)`) look the same. This holds with a tolerance too, since a relative tolerance allows nothing around 0 (with one, such an answer used to be "incorrect").

### quizschema.py - port of ai/quiz_schema.rs plus authoring lints
```python
def validate(raw, kind, expect_concepts=None) -> tuple[list[dict], list[str]]   # (canonical questions, warnings); raises EttaError("E_BAD_QUIZ", message listing every problem, fix="Fix these, write the whole quiz to a new file, and call quiz new again")
def redact(questions) -> list[dict]       # learner-safe view: id, type, prompt, options [{id,text}] ; nothing else
def content_hash(questions) -> str        # sha256 over the prompts, order-independent
```
Input `raw`: a JSON array (or {"questions":[...]}) of
```json
{"id":"q1","type":"multiple_choice","prompt":"...","options":[{"id":"a","text":"...","isCorrect":false,"misconception":"optional_snake_case"}],
 "explanation":"...","difficulty":2,"is_transfer":false}
{"type":"fill_in_blank","prompt":"...","blanks":["4","4.0"],"common_wrong":[{"answer":"-4","misconception":"sign_error"}], ...}
{"type":"free_response","prompt":"...","rubric":"...", ...}
```
plus `"concept_id"` on each question when kind == "placement".
Rules (Rust): must be a list; the types `short_answer`, `open_ended` and `essay` are repaired to `free_response`; unknown type rejects; `prompt` required non-empty; `explanation` default ""; `difficulty` default 1 clamped 1..5; accept `is_transfer`/`isTransfer`, `isCorrect`/`is_correct`; multiple choice needs >= 2 options, unique option ids (auto-assign a,b,c,... when missing) and exactly one correct; fill-in needs >= 1 non-empty string blank; a missing rubric becomes "Grade for correctness and completeness."; ids renumbered q1..qN in order; fewer than MIN_QUESTIONS rejects.
Additions: count must be within QUIZ_KINDS[kind] min..max (error); kind standard, review or testout with no `is_transfer` question is an error ("mastery needs transfer evidence"); standard with only one question type gives a warning; multiple choice with other than 4 options gives a warning; a fill-in blank for which `mathq.evaluate` is None and which contains characters other than letters, digits and spaces gives a warning naming it ("the checker will compare this as text; consider free_response or add equivalent forms"); a prompt containing a fenced `etta-chart` block is an error; placement: every question needs a `concept_id` and the multiset must equal `expect_concepts`. Added after 1.14: a key that is not known, in a question, an option or a `common_wrong` entry, is an error naming it, and so is an `is_transfer` that is not true or false (both only a warning for a recorded quiz that a replay brings in again); two accepted answers of a fill-in that are different values draw a warning, and with two or more gaps in the prompt they are an error (a warning in a replay); a new standard quiz or test-out with fewer transfer questions than the plan's mix asks for, and a new quiz whose four or more multiple-choice questions all have the right option in one place, draw a warning.

### grading.py
```python
def grade_objective(question, answer) -> dict   # multiple choice: {"verdict":"correct"|"incorrect","score":1.0|0.0,"correct_answer": text of the correct option,"learner_answer": option text or raw,"misconception": option's misconception or None}
                                                # fill-in: verdict from mathq.compare ("uncertain" possible, score None then); "correct_answer": " or ".join(blanks); misconception from common_wrong when the answer is equivalent to one of them
                                                # after 1.14: an answer equal to the key that only writes back an expression the prompt shows ("3/8" for "Write 3/8 as a decimal") is "uncertain" too (`restates_prompt`), and its to_judge item carries a "note"
                                                # since 1.17: wherever its parentheses stand ("3/(8)", "3*4+(2^3)") and whether the prompt writes it in LaTeX or not: restate.py reads both and compares their shapes; an answer written as the key writes it is still credited, and so are the same numbers and signs in another order. The "note" says that the answer equals the key only when the checker could tell
                                                # since 1.20: so is a decimal within MATH_TOLERANCE of an exact key and not its value ("0.8660254038" for sqrt(3)/2), unless the question has a tolerance (`_long_decimal`), with a "note" of its own
                                                # a blank or missing answer is "incorrect", learner_answer "(blank)"
def apply_judgment(question, objective, judgment) -> dict   # merge the tutor's judgment into a final {"verdict","score","feedback","pattern","note","overridden":bool}
def sanitize_pattern(text) -> str|None          # Rust: drop < > and backticks, collapse whitespace, cap ERROR_PATTERN_MAX_CHARS; empty -> None
```
multiple choice answer matching: trim, case-insensitive match on option id; also accept "(b)", "b)", "B.", the letter followed by that same option's text ("b) 12"), and an exact match on the option text (runs of white space made one space; letter case must match, since mW is not MW: a typed answer that matches no option this way is kept as typed, marked incorrect and listed in to_verify). quizschema's check for two options with the same text uses the same text rule (a warning until 1.14; after it a new quiz is refused, and a wrong option equal in value to the right one, as `mathq.compare` reads them, draws a warning).
`apply_judgment` rules: free_response requires judgment {"score":0..1}; a number outside 0 to 1 is refused like a missing one (E_MISSING_JUDGMENT; E_BAD_AMEND in `quiz amend`), never clamped, so a percentage or a point count cannot become full credit; the verdict is correct exactly when score >= FREE_RESPONSE_PASS. "uncertain" fill-in requires judgment {"verdict":"correct"|"incorrect"}. An "incorrect" objective item may carry {"override":"correct","basis":"key_error"|"equivalent_answer"}, which makes the verdict correct, the score 1 and overridden true. A "correct" objective item cannot be overridden to incorrect. Since 1.15 two marks change what an answer counts for without changing its verdict: "set_aside": "repeat" (a right answer only: the question repeated an earlier one) | "invalid" (any answer since 1.20: the answer key or the question itself was wrong) leaves the question out of the score, the pass, the window, the schedule and the mistakes, so it counts neither for nor against the learner; "not_transfer": true counts a transfer question as an ordinary one, whatever the answer was. Any wrong final verdict may carry "error_pattern" (sanitized) and "note"; if absent, pattern falls back to the objective `misconception`. After 1.14 `quiz record` refuses (E_BAD_JUDGMENT) a judgment that holds a key `apply_judgment` does not read, or that is not an object; a replay takes judgments as they were first sent.

## 5. Quiz flow (`quizflow.py`) - sealed key, two-phase grading, one atomic record

Only one pending quiz exists at a time. The tutor writes the quiz itself (it sees the key while authoring); the protocol's job is to make "no verdicts before the whole quiz is in" structural and to make the record step deterministic.

```python
def new(home, state, cur, concept, kind, raw, now) -> dict
def status(home, state, now) -> dict        # {"pending":false} or {"pending":true,"quiz_id","kind","concept","age_hours","phase":"awaiting_answers"|"awaiting_judgment","questions":[redacted],"answered":[ids]}
def submit(home, state, cur, answers, now, blank_rest=False) -> dict
def record(home, state, cur, judgments, felt, now) -> dict
def discard(home, state, now) -> dict
def amend(home, state, cur, quiz_id, changes, now) -> dict
def review(home, quiz_id) -> dict           # the stored learner-facing review of a recorded quiz
```
- `new`: kind in QUIZ_KINDS. `concept` is a concept id (resolved by the CLI); for placement it is None. EttaError E_QUIZ_PENDING if a pending quiz exists and is younger than PENDING_QUIZ_TTL_HOURS (fix: finish it with `quiz status` or `quiz discard`); an older one is discarded silently (event "quiz_expired"). kind "standard"/"review"/"retry" require the concept not locked (E_LOCKED with blocked_by titles; fix mentions test-out); "review"/"retry" require attempts > 0; "testout" allowed on any concept with attempts == 0. Retake check: reject (E_STALE_QUIZ) if content_hash equals the concept's last recorded quiz's hash. Writes pending/quiz.json {"quiz_id":"q-YYYYMMDD-HHMMSS-<concept or placement>","kind","concept","created_at","date","public":[redacted],"sealed":seal(canonical),"hash","answers":null,"objective":null}; commits event "quiz_new" (payload: quiz_id, kind, concept, n). Returns {"quiz_id","kind","concept","n","questions":[redacted],"warnings":[...],"dirty":[...]}.
- `submit`: answers = {"q1":"b",...}. Every question id must be present (E_INCOMPLETE listing missing ids; with blank_rest missing ones become blank) and no unknown ids (E_UNKNOWN_QUESTION). A file (answers, judgments or amend changes) that names one question twice under two spellings ("q1" and "1") is refused (E_BAD_FILE), and after 1.14 so is any file read as JSON in which an object gives one key twice (`json.loads` would keep the last value and drop the first unseen); a later file may still replace an answer kept by `quiz save`. An answer longer than ANSWER_MAX_CHARS is refused, never cut (E_BAD_ANSWERS naming the question, its length and the limit; nothing is written), by `submit` and by `save` alike. Runs grade_objective for multiple choice/fill-in, stores answers + objective results in the pending file (phase awaiting_judgment), commits event "quiz_submit" (no answers in payload). Returns for the TUTOR'S EYES ONLY: {"quiz_id","auto_correct":[ids],"to_verify":[{"id","type","prompt","learner_answer","key":correct_answer,"explanation","misconception"}] (objective items marked incorrect),"to_judge":[{"id","type","prompt","learner_answer","rubric" or "accepted":[blanks],"explanation"}] (free response + uncertain fill-in),"instructions": a fixed sentence: "Do not reveal anything yet. Re-derive each to_verify item yourself; if the key is wrong or the learner's answer is equivalent, override it. Score each to_judge item. Diagnose the misconception behind every wrong answer. Then call quiz record."}. Calling submit twice replaces the answers (allowed until record).
- `record`: judgments = {"q3":{"score":0.8,"feedback":"...","error_pattern":null},"q5":{"override":"correct","basis":"key_error","feedback":"..."},"q6":{"error_pattern":"sign_error","note":"dropped the negative when dividing"}}; felt in (None,"ok","hard"). E_NOT_SUBMITTED if phase is awaiting_answers; E_MISSING_JUDGMENT if any to_judge id lacks a usable judgment. The objective verdicts are worked out again from the sealed questions and the stored answers, never read from the verdicts `submit` sealed (those are kept only to compare): a submitted quiz never expires, so it may have been submitted before the checker was corrected. The lists `quiz submit` with no file shows again are worked out the same way. An answer the sealed verdicts credited and the checker now marks incorrect was never shown to the tutor, so it also needs a judgment that carries an error_pattern or an override (E_MISSING_JUDGMENT otherwise; a blank needs none). Then, as ONE commit:
  1. final per-question results via grading.apply_judgment; n_correct = count of verdict correct; total = number of canonical questions; percent = floor(100*sum(score)/total + 0.5).
  2. kind placement: call placement.apply_result (section 7) and stop (no per-concept quiz bookkeeping).
  3. kind testout: passed = n_correct/total >= PASS_FRACTION. If not passed: change nothing on the concept; event "testout_failed"; return with "passed": false. If passed: seed every ancestor that has attempts == 0 and is not seeded (seeded true, mastery SEED_MASTERY, due today+SEED_REVIEW_DAYS, last_correct today), then continue as a standard quiz.
  4. before = copy of the concept row. window = push each answer (correct, is_transfer) in question order. mastery = composite(window, profile). Schedule via update_etta2(row, n_correct, total, felt, today, mastery) or update_exact(row, [verdict==correct...], None, tier, today). Mistakes: for each wrong answer, newest first, prepend {"date","q":prompt,"a":learner_answer,"correct":correct_answer or "(see rubric)","pattern","note"}; keep MISTAKES_KEPT. row["last_quiz"] = quiz_id.
  5. XP via gamify (section 6): the first recorded quiz on the concept earns QUIZ_XP (flag q); a review earns REVIEW_XP once per concept per local day (review_xp_date); the first time mastery >= GATE with attempts > 0 earns MASTERED_XP (flag m), followed by the module and subject completion checks. Then gamify.touch_streak.
  6. save quiz record json (questions with key, answers, results, before row, after row, kind, hash, xp events) and the .md report; clear pending; commit event "quiz_record" (payload: quiz_id, kind, concept, n_correct, total, percent, quality, per-question {id, verdict, pattern}).
  Returns {"quiz_id","kind","concept":{"id","title"},"score":{"correct","total","percent"},"passed":bool (n_correct/total >= PASS_FRACTION),
           "review":[{"id","prompt","verdict":"correct"|"incorrect","your_answer","correct_answer"(only when wrong and not free_response),"feedback","pattern"}],
           "mastery":{"before","after","status_before","status_after"},"schedule":{"quality","interval_days","next_review"},
           "xp":[{"amount","reason"}],"level":{...} only if it changed,"unlocked":[{"id","title"}] (concepts whose status went from locked to available because of this quiz),
           "struggle":{...} when flagged,"next_up":{...},"say": one or two honest sentences in the learner's terms (e.g. "8 of 10 - a pass, but one more short review tomorrow before the next topic unlocks."),"dirty":[...]}.
- `amend(quiz_id, changes)`: changes = {"q4":{"verdict":"correct","basis":"key_error"|"equivalent_answer"|"regrade","score":optional,"feedback":optional}}; only for the concept's most recent recorded quiz (row.last_quiz == quiz_id) else E_AMEND_TOO_LATE; each question amended at most once; a verdict can only move to "correct" (or a free-response score up). Three more bases change neither verdict nor score and need no "verdict": "repeat" and "invalid" set a right answer aside (as "set_aside" does at `record`), and "not_transfer" counts a transfer question as an ordinary one whatever its answer was; "feedback" sent with one replaces the result's feedback. A change that turns a wrong answer into a right one replaces the result's feedback with its own, or with none when it carries none (the first feedback stays in the record's log). Restores the stored `before` row, re-runs step 4-5 arithmetic with the corrected results (XP is never taken back; newly earned XP is granted), updates the quiz record + report, commits "quiz_amend". Returns the same shape as record. (A passed test-out corrected into a fail also gives back what it placed: SPEC-2 3.5. After the outside audit: the report is written before the record, a repeated amend whose event is already in the history only writes the files, and the quiz's own mistakes are taken off a row pattern by pattern: SPEC-2 3.7.)
- `discard`: clears pending without penalty, event "quiz_discard".
- The .md report: title, date, score line, then per question: prompt, "Your answer", verdict word (Correct / Incorrect; "Not counted" for a question set aside as "invalid", whose explanation is left out as for key_error below), correct answer when wrong, explanation, feedback, "Pattern to watch". For an answer credited with basis key_error (at first grading, by an override or by the tutor's verdict on an answer the checker could not read, whose basis the record's log keeps; or by an amendment) the explanation, written with that key, is left out and an "Answer key" line says the key was wrong or unclear. Status is always a word, never color alone.

## 6. Gamification (`gamify.py`) and lessons (`lessons.py`)
```python
def award(state, amount, reason) -> dict|None     # adds to xp.total; returns {"amount","reason"}; callers guard exactly-once with the flags below
def award_once_concept(state, cid, flag, amount, reason) -> dict|None   # flag in "lqm"
def check_completions(state, cur, cid, today, profile) -> list[dict]    # module:<id> MODULE_XP and domain:<d> DOMAIN_XP once each, when every concept in it is completed (seeded-unverified counts)
def level(total_xp) -> dict                       # {"level","title","xp_into_level","xp_for_next"} ; level n -> n+1 costs n*LEVEL_STEP ; titles from LEVEL_TITLES, capped at the last
def touch_streak(state, today) -> None            # exact port of gamification.rs touch_streak without freezes: same day no-op; gap 1 -> +1; negative gap no-op; anything else (including first ever) -> 1; longest = max
def week_summary(state, today) -> dict            # {"active_days_this_week","days_per_week","minutes_this_week","week_streak"} ; weeks start Monday; week_streak = consecutive past weeks (plus the current one if already met) with active days >= days_per_week; a day is active when activity.seconds > 0
def summary(state, today) -> dict                 # {"xp","level":{...},"streak":{"current","longest"},"week":{...},"minutes_today","goal_minutes"}
```
lessons.py:
```python
def start(home, state, cur, cid, now, skip_prerequisites=False) -> dict     # E_LOCKED if locked, unless skip_prerequisites (from 1.22: the learner wants the topic now; the reply and the event name what was skipped under "skipped_prerequisites"); sets lesson_started (first time only); event "lesson_start"; returns {"concept":{"id","title"},"dirty"}
def done(home, state, cur, cid, now, rungs=0, worked=None, notes_text=None) -> dict
    # sets lesson_done; stores explain {"rungs","worked"} when rungs > 0; LESSON_XP once (flag l); touch_streak; if notes_text: writes lessons/<domain>/<id>-<slug>.md with a small header (title, date, objectives) followed by the text, less a title of its own; event "lesson_done"; returns {"xp":[...],"notes_path","dirty"}
def add_note(home, state, text, now) -> dict      # learner.notes newest first, NOTES_KEPT, NOTE_MAX_CHARS; event "note"
```

## 7. Placement (`placement.py`, `data/placement.json`)
```json
{"ladder":[{"probe":"alg_010","seed_modules":["alg_m01","alg_m02"]},
           {"probe":"alg_025","seed_modules":["alg_m03","alg_m04","alg_m05"]},
           {"probe":"alg_042","seed_modules":["alg_m06","alg_m07","alg_m08","alg_m09"]},
           {"probe":"alg_051","seed_modules":["alg_m10","alg_m11"]}],
 "side":[{"probe":"precalc_001","min_rung":3},{"probe":"trig_007","min_rung":2}]}
```
```python
def probes(cur) -> list[dict]                     # the 6 probe concepts in order with their briefs (id, title, tier, objectives) for the tutor to write one question each
def apply_result(home, state, cur, results, now) -> dict   # results: [{"concept_id","correct":bool}] from quizflow.record
def skip(home, state, cur, now) -> dict           # no seeds; onboarding complete
```
apply_result: rung = length of the longest prefix of the ladder whose probes were all answered correctly (the whole ladder after a single missed rung with harder answers right; SPEC-2 3.5). Seeds = for each passed ladder step: its seed_modules' concepts + ancestors(probe) + the probe itself; for each side probe answered correctly with rung >= min_rung: ancestors(probe) + the probe. Each seed with attempts == 0: seeded true, mastery max(current, SEED_MASTERY), last_correct today, due today + SEED_REVIEW_DAYS. Sets onboarding {"complete":true,"placement":{...}}; event "placement". Returns {"correct","total","rung","seeded":n,"start":session.next_up(...),"say":"You answered X of Y ... We'll start you at <title> in <domain>."}. Seeded concepts are never queued and never decay until really attempted; they show as "✓ Placed (unverified)". E_ALREADY_PLACED if onboarding is complete.

## 8. Tutoring brief (`brief.py`) - what Claude reads before teaching
```python
def build(state, cur, cid, purpose, today, profile=None) -> dict   # purpose in ("lesson","quiz","review","retry","explain","testout")
```
Returns (omit empty fields):
```json
{"concept":{"id","title","domain","module","tier","objectives":[...],"error_patterns":[...],
            "prerequisites":[{"id","title","status","mastery"}],"unlocks":["titles of direct dependents"]},
 "learner":{"status","mastery","band":"low|mid|high","attempts","streak","ease","days_since_last","next_review","last_quiz":{"date","percent"}},
 "mistakes":[up to MISTAKES_IN_BRIEF newest {"date","q","a","correct","pattern","note"}],
 "recurring_patterns":["patterns seen >= 2 times across this concept and its direct prerequisites"],   # (the 1.14 audit) a mistake is "settled" once its concept has MISTAKE_SETTLED_AFTER passed quizzes on later days (a milestone share answered all right is one; session.mistake_settled, read from the row's `recent`): the brief marks it "settled": true, leaves it out of recurring_patterns, the re-test note and `reinforce`, and the dashboard leaves it out of patterns_to_watch
 "shaky_prerequisites":[{"id","title","reason":"unverified placement"|"mastery 0.55"|"review overdue 9 days"}],
 "what_worked":{"this_concept":"analogy","recent":["analogy","scaffold"]},
 "profile":{"goal","target","interests":[...],"notes":[newest 5 texts]},
 "struggle":{"flag":true,"detour":[...]},
 "plan":{"kind":"standard","n_questions":10,"mix":{"at_level":4,"below":2,"above":2,"transfer":2},"difficulty":[1,2],"notes":["..."]}}
```
`plan` by purpose: a lesson gets {"depth": band guidance key, "reinforce": true when mistakes exist}; a quiz is a standard quiz of 10 (4 at level, 2 below, 2 above, 2 transfer); a review has 5 (2 at level, 1 below, 1 above, 1 transfer); a retry has 4 aimed at the listed mistakes, with no transfer question required; a test-out has 8 (3 at level, 2 above, 1 below, 2 transfer). difficulty range by band: low [1,2], mid [2,3], high [3,5]. `last_quiz` is read from the quiz record of row.last_quiz when it exists.

## 9. Charts (`plotexpr.py`, `chart.py`) - port of plotExpr.ts, chartSpec.ts, Chart.tsx
```python
plotexpr.compile(expr) -> callable(x) -> float     # grammar and limits of plotExpr.ts (variable x; + - * / ^ right-assoc with -x^2 == -(x^2); functions sin cos tan asin acos atan sinh cosh tanh exp ln log log10 log2 sqrt abs floor ceil round; constants pi e; implicit multiplication after a number or ')'; limits 256 chars, 512 tokens, depth 32); raises ValueError. Not in the app: sin, cos and tan are exactly 0 at their zeros and tan is infinite at its poles, where a float gives 1e-16 or 1e16; a power that is a whole number of thirds or fifths is the real root of a negative number
chart.parse_spec(obj) -> dict|None                 # chartSpec.ts rules (function plot when `funcs` present; data chart kinds line|scatter|bar; defaults; drops bad series)
chart.render_svg(spec) -> str                      # static, self-contained SVG, no script, with <title> and <desc>; 640x400 viewBox; 240 samples, and any top or bottom of the curve between two of them (not in the app); break the path at non-finite values or more than 4 times the y-span outside the window, and at a pole or a jump found between two samples (not in the app); a curve is drawn on into the step beside a gap, to its pole or its true end (not in the app); auto y-range from 2nd-98th percentile + 5% padding, widened to the true top and bottom of each curve (a start, an end, a peak: not a pole or a jump, nor the wall at an end of the domain that would leave the rest under a third of the height; not in the app), except that a curve which is one value up to rounding noise (sin(x)^2+cos(x)^2) gets the window of that constant (not in the app); data charts pad 8%; about 5 nice ticks; the left margin grows with long y tick labels, so they stay clear of the y-axis name (not in the app); series told apart by color AND dash/marker; legend when > 1 series
chart.value_table(spec, rows=7) -> str             # small markdown table of sample values, for chat and for surfaces that cannot show the file; a function plot's values get as many digits (4 to 10) as tell its rows apart, a data chart's numbers are printed in full; a quiz figure that is a data chart lists up to 40 rows
chart.make(home, spec_obj, name=None) -> dict      # writes charts/<slug>.svg in the learner home; returns {"path","table","dirty"}; EttaError E_BAD_CHART with a fix when the spec is invalid; "warnings" names an axis whose neighboring ticks got the same label (chart.repeated_tick_labels; a quiz figure gets the same warning from quiz new)
chart.drawn_faults(spec, figure=False) -> (problems, warnings)   # what only drawing shows (not in the app). problems: a function with no stroke inside the frame, a one-point series of a line chart, bar names that do not fit at all or are cut to the same text; a quiz figure with any is refused (quizschema, and parse_spec with strict=True), a lesson chart is drawn and they join its "warnings". warnings: a curve that changes too fast for its 241 samples, a title, axis name or legend label cut short, a legend that lists only its first 18 series, bar names cut but still different, and for a quiz figure a data chart with more rows than its table lists
```
This parser is completely separate from `mathq` on purpose. (As first written this said the two had opposite unary-minus rules; they have the same one now: both read `-x^2` as `-(x^2)`.)

## 10. Dashboard, projects, import/export (`dashboard.py`, `projects.py`, `transfer.py`)
```python
dashboard.generate(home, state, cur, today, profile=None) -> dict   # writes dashboard.html (self-contained: inline CSS + inline SVG, no script, no network, light/dark via prefers-color-scheme) and PROGRESS.md; returns {"paths":[...],"dirty":[...]}
dashboard.progress_summary(state, cur, today, profile=None) -> dict # compact numbers for chat: counts, per-domain {"domain","display_name","completed","total"}, target {"domain","held","total","projected_finish"}, gamification summary, forecast (7 days), patterns_to_watch (top 5 patterns by frequency across mistakes)
```
Dashboard content: header (learner name/goal, level + XP, day streak, week progress, minutes today against goal - labeled "estimated"); today's plan (session.build queue); path to target with a progress bar and an honest projected finish date (from concepts newly completed in the last 84 days; "not enough data yet" under 14 days of history); per-domain cards with progress and, per module, the concepts with status glyph AND word (✓ Completed, ✓ Placed (unverified), • In progress, ○ Available, 🔒 Locked, plus "review due"); 14-day review forecast as an inline SVG bar chart; patterns to watch; projects. All learner/model-supplied text is HTML-escaped.

```python
projects.available(state, cur, today, profile=None) -> list[dict]   # projects whose required concepts are all completed (status completed, seeded counts) and not yet passed
projects.listing(state, cur, today, home=None) -> list[dict]        # every project: {"id","title","domain","status":"locked"|"available"|"submitted"|"passed","missing":[titles, max 3]}; with `home`, a project whose BRIEF.md is there stays "available" when a required concept slips
projects.brief(home, state, cur, pid, now) -> dict                  # writes projects/<pid>/BRIEF.md (title, description, objectives, required concepts, how to submit: put files in this folder or attach them in chat); returns project details + "folder","dirty"
projects.record(home, state, cur, pid, result, now) -> dict         # result {"score":0-100,"summary","strengths":[...],"improvements":[...],"patterns":[{"concept_id","pattern","note"}],"files":["names only"]}; writes feedback-<date>.md; pass at PROJECT_PASS_SCORE -> PROJECT_XP once (xp.projects); patterns are appended to the named concepts' mistakes (q = "Project: <title>"); NEVER touches mastery, windows or schedules; event "project_record"
transfer.export_bundle(home, state, now) -> dict                    # as first built: writes exports/etta-export-<date>.json = {"app":"Etta","kind":"skill-export","export_version":2,"exported_at","state": full state without transient keys}; returns {"path","dirty"}. Now the export is a zip of the whole record (`docs/design/SYNC.md`, section 8.1), and since 1.15 the one-file form is not read at all
transfer.import_bundle(home, path, apply=False) -> dict             # skill-export only; dry run reports what would change (counts); apply requires a fresh home (seq 0, onboarding incomplete) or raises E_HOME_NOT_EMPTY; event "import"
transfer.import_astrolabe(home, state, cur, db_path, now, apply=False) -> dict   # older desktop app SQLite (table `concepts`: id, mastery_score, ease_factor, interval_days, next_review, last_correct, attempt_count, streak_correct - inspect OLD src-tauri/src/db/init.rs for the real schema). Open a COPY read-only (sqlite3 file: URI, mode=ro; if the sqlite3 module is missing raise E_NO_SQLITE with a fix). For each row whose id exists in the curriculum and attempt_count > 0: carry mastery (clamped), ease, interval, due, last_correct, attempts, streak; window synthesized as nothing (empty) so mastery is kept as imported until the next quiz... NOTE: because composite() recomputes mastery from the window, store imported mastery by synthesizing a window of 10 rows with round(10*mastery) correct, non-transfer. Dry run returns counts + unknown ids.   # REMOVED (final): desktop-app import / exact profile
```

## 11. CLI (`scripts/etta.py`)
`python3 -B etta.py [--home DIR] [--now ISO] <command> ...`. Prints exactly one JSON object to stdout (`ensure_ascii=False`, compact separators) and exits 0, or the EttaError object and exit 2; unexpected exceptions print {"ok":false,"code":"E_INTERNAL","message":...} exit 1. Every success object has "ok": true. `--home` is required for everything except `open`, `curriculum`, `selfcheck`. `--now` sets ETTA_NOW. Every mutating command includes "dirty": [paths relative to home that were written] so a tutor working on a sandbox copy knows what to copy back.

```
open --root DIR [--root DIR ...]         discover homes; none found gives {"found":0,"suggest_home": "<first root>/Etta","probe":{...}}; one found gives the status payload; more than one gives {"found":n,"homes":[...]} (tutor asks which)
open --home DIR                          status payload for a known home
init --home DIR --goal-minutes N [--tz ZONE] [--utc-offset MIN] [--days-per-week N] [--profile-file F]   F = {"name","goal","target","interests":[...]}; target must be a domain or null
status                                   the status payload (same as open): {"home","first_run":bool,"learner":{name,goal,target},"today","gamification":summary,"session":session.build(...),"pending_quiz":quizflow.status(...) or null,"projects_available":[{id,title}],"recovered_from":...,"placement_probes" only when first_run}
session [--minutes N]                    session.build
brief CONCEPT --for lesson|quiz|review|retry|explain|testout     CONCEPT = id or title (cur.resolve)
concept CONCEPT                          curriculum record (objectives, error patterns, prereq + dependent titles) with no learner data
outline DOMAIN [--module N]              module/concept listing with status glyphs for this learner (when --home given)
search TEXT [--domain D]
lesson start CONCEPT | lesson done CONCEPT [--rungs N] [--worked STRATEGY] [--notes-file F]
lesson notes CONCEPT --notes-file F   (a finished lesson's page corrected; saved as one lesson_notes event from 1.16, which records no lesson and gives no credit)
note --file F                            add a tutor observation about the learner
placement probes | placement skip
quiz new CONCEPT --kind standard|review|retry|testout --file Q.json      (placement: quiz new --kind placement --file Q.json, no CONCEPT)
quiz status | quiz submit --file A.json [--blank-rest] | quiz record --file J.json [--felt hard|ok] | quiz discard
quiz review QUIZ_ID | quiz amend QUIZ_ID --file C.json
chart --file SPEC.json [--name NAME]
progress                                 dashboard.progress_summary
dashboard                                dashboard.generate
forecast [--days N]
project list | project brief PID | project record PID --file R.json
set KEY VALUE                            keys: daily_goal_minutes (15|30|45|60), new_concepts_per_session (1..10), days_per_week (1..7), quiz_style (sheet|one), math_style (latex|plain), engine_profile (etta2|exact), tz, utc_offset_minutes, name, goal, target, interests (name, goal and interests from --file; the interests as a whole list of at most 8) ; event "setting"   # REMOVED (final): desktop-app import / exact profile
export | import FILE [--apply] | import-astrolabe DB [--apply]   # REMOVED (final): desktop-app import / exact profile
rebuild [--apply]                        rebuild state from history; reports differences against the current snapshot; with --apply, a log that skips changes between entries it holds, or holds an entry without its patch, is mended instead: the state is kept and saved as one whole-state `rebuild` event, and the reply's `history_mended` names the lost changes
doctor                                   environment + data health: python version, zoneinfo/sqlite3/zlib availability, home writable, state checksum, curriculum validate, the history's events with its missing changes and holes, quiz records missing or unreadable (the export's own rule, transfer.record_check), pending quiz age (a damaged one is not healthy), quiz record files behind the history (SPEC-2 3.7)
curriculum validate
```
A.json for submit and for save is {"answers":{"q1":"b",...}} (a bare {"q1":"b"} object is accepted too; a file in both forms at once, or whose "answers" is not an object, is refused with E_BAD_FILE and nothing is changed: `quizflow._answers_given`, which both commands ask). J.json for record is {"judgments":{...},"felt":"hard"} (felt may also come from the flag).
