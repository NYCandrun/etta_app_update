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
CURRICULUM_ID = "astrolabe-421"
CURRICULUM_VERSION = 3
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

# --- grading -----------------------------------------------------------------
FREE_RESPONSE_PASS = 0.7
MATH_TOLERANCE = 1e-9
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
}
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
NEW_MINUTES = 20
CATCHUP_AWAY_DAYS = 7

# --- placement ---------------------------------------------------------------
SEED_MASTERY = 0.85
SEED_REVIEW_DAYS = 60

# --- struggle detection (older app) -------------------------------------------
STRUGGLE_MIN_ATTEMPTS = 3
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

DOMAIN_ORDER = (
    "algebra", "trigonometry", "precalculus", "single_variable_calculus",
    "multivariable_calculus", "linear_algebra", "differential_equations",
    "classical_mechanics", "electromagnetism", "thermodynamics",
    "quantum_mechanics", "astrophysics",
)
