"""Every tunable number in the Etta engine, in one place.

Two engine profiles exist:
  "exact"  - reproduces the desktop app's Rust backend (used by the tests that
             carry the Rust fixtures, and available as a setting).
  "etta2"  - the default for the skill: same mastery/SM-2 core, with the fixes
             that matter in a chat tutor (see references/engine.md).

references/engine.md documents these values; tests check the two agree.
"""

SKILL_VERSION = "1.0.0"
SCHEMA_VERSION = 1
CURRICULUM_ID = "etta-unified"
CURRICULUM_VERSION = 4
PROFILES = ("etta2", "exact")
DEFAULT_PROFILE = "etta2"

# --- mastery (both profiles) -------------------------------------------------
WINDOW = 20                 # answers kept per concept
W_ACCURACY = 0.50
W_CONSISTENCY = 0.25
W_TRANSFER = 0.25
GATE = 0.8                  # unlock gate and "completed" bar
REENTRY = 0.6               # exact profile: effective mastery below this is due
BAND_LOW = 0.3              # mastery < 0.3 -> "low"
BAND_MID = 0.6              # mastery <= 0.6 -> "mid", else "high"
DECAY_TAU_DAYS = 14.0       # effective = mastery * exp(-days / (14 * max(ease, 1)))

# --- mastery (etta2 only) ----------------------------------------------------
MIN_EVIDENCE_ROWS = 6       # fewer answers than this caps mastery ...
MIN_EVIDENCE_CAP = 0.79     # ... just under the gate
MIN_TRANSFER_ROWS = 2       # transfer term needs this many transfer answers
# etta2 drops the app's "consistency" term (1 - 4p(1-p) is a function of accuracy alone):
W_ACCURACY_ETTA2 = 0.75
W_TRANSFER_ETTA2 = 0.25
MASTERY_DECIMALS = 4        # round before comparing with GATE
RECENT_QUIZZES_KEPT = 3     # per concept: {"date","kind","percent"}, newest first

# --- SM-2 (both profiles) ----------------------------------------------------
EASE_DEFAULT = 2.5
EASE_MIN = 1.3
EASE_MAX = 3.5
EASE_DOWN = 0.2
EASE_UP = 0.1
INTERVAL_MIN = 1
INTERVAL_MAX = 180
FIRST_GROWTH_DAYS = 6       # interval 1 -> 6, then interval * ease
EASY_STREAK = 3
FORCE_REVIEW_DAYS = 60      # days since last_correct that force a review
LATENCY_BASE_MS = 20000     # exact profile only
LATENCY_PER_TIER_MS = 10000

# --- SM-2 (etta2 only) -------------------------------------------------------
PASS_FRACTION = 0.8         # quiz fraction correct that counts as a pass
FAIL_FRACTION = 0.6         # below this the quiz is "failed"
EASY_FRACTION = 0.9
OVERDUE_GRACE_DAYS = 7      # a completed prerequisite still unlocks this long after its due date
AGED_REVIEW_DAYS = 2        # a review overdue this long is served before anything else
EXPERT_MASTERY = 0.95       # passed review at or above this mastery ...
EXPERT_MIN_INTERVAL_DAYS = 30   # ... is pushed out at least this far
RETRIES_PER_DAY = 1         # retry quizzes per concept per local day

# --- grading -----------------------------------------------------------------
FREE_RESPONSE_PASS = 0.7
MATH_TOLERANCE = 1e-9
TOLERANCE_MAX = 0.05        # largest relative tolerance a numeric blank may ask for
ERROR_PATTERN_MAX_CHARS = 120
ANSWER_MAX_CHARS = 4000

# --- quizzes -----------------------------------------------------------------
MIN_QUESTIONS = 3           # hard floor (app's quiz_schema.rs)
QUIZ_KINDS = {
    # kind: (target, minimum, maximum)
    "standard": (10, 8, 12),
    "review": (5, 4, 6),
    "retry": (4, 3, 5),
    "testout": (8, 6, 10),
    "placement": (6, 6, 6),
    "mixed": (9, 6, 12),        # interleaved review of several due concepts
    "milestone": (20, 6, 20),   # monthly look back across everything completed
    "check": (6, 6, 6),         # first real test of a placed (unverified) concept
}
CHECK_TRANSFER_MAX = 1      # a check asks at most this many transfer questions
CHECKS_PER_SESSION = 1      # placed prerequisites checked per sitting, just before what builds on them
MIXED_MIN_DUE = 3
MIXED_MAX_CONCEPTS = 4
MIXED_QUESTIONS_PER_CONCEPT = 3
MIXED_MINUTES_PER_CONCEPT = 4
MILESTONE_EVERY_DAYS = 30
MILESTONE_MIN_COMPLETED = 10
MILESTONE_MAX_CONCEPTS = 10
MILESTONE_QUESTIONS_PER_CONCEPT = 2
MILESTONE_EASE_UP = 0.05
MILESTONE_EASE_DOWN = 0.1
MILESTONE_XP = 30
PENDING_QUIZ_TTL_HOURS = 48

# --- session -----------------------------------------------------------------
GOAL_CHOICES = (15, 30, 45, 60)
GOAL_DEFAULT = 30
NEW_PER_SESSION_DEFAULT = 3
NEW_PER_SESSION_RANGE = (1, 10)
DAYS_PER_WEEK_DEFAULT = 4
# exact profile
MINUTES_PER_CONCEPT = 8
SESSION_CAP_RANGE = (3, 12)
# etta2 profile: honest chat-time costs
REVIEW_MINUTES = 6
REFRESH_MINUTES = 10        # a review whose last quiz was not a pass: re-teach briefly first
RELEARN_MINUTES = 15        # mastery below BAND_LOW: re-teach from the recorded mistakes, then quiz
NEW_MINUTES = 20
QUIZ_MINUTES = 10           # "continue": the lesson is done, only the quiz remains
CATCHUP_AWAY_DAYS = 7
ROUTES = ("full", "direct") # full: the whole curriculum in order; direct: the target's prerequisites first
ROUTE_DEFAULT = "full"
BREAK_AFTER_MINUTES = 60    # suggest a break after this much study in one day

# --- placement ---------------------------------------------------------------
SEED_MASTERY = 0.85
SEED_REVIEW_DAYS = 60

# --- struggle detection (older app) -------------------------------------------
STRUGGLE_MIN_ATTEMPTS = 3   # part 1 rule (quizzes); kept until nothing uses it
STRUGGLE_MIN_ANSWERS = 6    # etta2: answers in the window before a struggle flag can show
STRUGGLE_MIN_ANSWERS_EXACT = 3
STRUGGLE_MAX_MASTERY = 0.3

# --- learner memory kept in state --------------------------------------------
MISTAKES_KEPT = 5
MISTAKES_IN_BRIEF = 3
NOTES_KEPT = 12
NOTE_MAX_CHARS = 240

# --- XP, levels ----------------------------------------------------------------
LESSON_XP = 10
QUIZ_XP = 20
REVIEW_XP = 5               # once per concept per day
REVIEW_BONUS_7_XP = 5       # extra when the interval just survived was 7 days or more
REVIEW_BONUS_30_XP = 10     # extra when it was 30 days or more (instead of the 7-day bonus)
XP_DAYS_KEPT = 60           # days of xp.by_day kept
MASTERED_XP = 20            # once per concept, first time it is completed
MODULE_XP = 50
DOMAIN_XP = 100
PROJECT_XP = 50
LEVEL_STEP = 400            # level N -> N+1 costs N * 400 XP
LEVEL_TITLES = (
    "Curious Novice", "Eager Learner", "Knowledge Seeker", "Rising Scholar",
    "Diligent Student", "Sharp Mind", "Dedicated Thinker", "Skilled Analyst",
    "Expert Explorer", "Brilliant Sage", "Master Scientist", "Etta Virtuoso",
)

# --- study minutes (estimated from gaps between script calls) ----------------
GAP_CAP_DEFAULT_MIN = 5
GAP_CAP_LESSON_MIN = 12
GAP_CAP_QUIZ_MIN = 20
ACTIVITY_DAYS_KEPT = 400

# --- storage -------------------------------------------------------------------
BACKUPS_KEPT = 7
HOME_DIR_NAME = "Etta"
MARKER_FILE = "etta.json"
PROJECT_PASS_SCORE = 70
SUBMISSIONS_KEPT = 10       # per project: {"date","score","status","headline"}, newest first
DEFAULT_HOME_ENV = "ETTA_HOME"

DOMAIN_ORDER = (
    "algebra", "trigonometry", "precalculus", "single_variable_calculus",
    "multivariable_calculus", "linear_algebra", "differential_equations",
    "classical_mechanics", "electromagnetism", "thermodynamics",
    "quantum_mechanics", "astrophysics",
)
