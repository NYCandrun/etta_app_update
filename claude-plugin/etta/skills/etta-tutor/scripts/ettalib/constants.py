"""Every tunable number in the Etta engine, in one place.

The engine keeps the desktop apps' mastery and SM-2 core, with the fixes that
matter in a chat tutor (see references/engine.md, which documents these
values; a test checks the two agree).
"""

SKILL_VERSION = "1.0.0"
SCHEMA_VERSION = 1
CURRICULUM_ID = "etta-unified"
CURRICULUM_VERSION = 4

# --- mastery -------------------------------------------------------------------
WINDOW = 20                 # answers kept per concept
GATE = 0.8                  # unlock gate and "completed" bar
BAND_LOW = 0.3              # mastery below this is the "low" band
BAND_MID = 0.6              # mastery up to this is "mid"; above it, "high"
DECAY_TAU_DAYS = 14.0       # effective = mastery * exp(-days overdue / (14 * max(ease, 1)))
MIN_EVIDENCE_ROWS = 6       # fewer answers than this caps mastery ...
MIN_EVIDENCE_CAP = 0.79     # ... just under the gate
MIN_TRANSFER_ROWS = 2       # transfer term needs this many transfer answers
# The desktop apps' "consistency" term (1 - 4p(1-p)) is a function of accuracy alone,
# so it is left out. Mastery weighs accuracy and transfer accuracy as below. (The names keep
# the suffix of the engine's old profile name; nothing stored depends on them.)
W_ACCURACY_ETTA2 = 0.75
W_TRANSFER_ETTA2 = 0.25
MASTERY_DECIMALS = 4        # round before comparing with GATE
RECENT_QUIZZES_KEPT = 3     # per concept: {"date","kind","percent"}, newest first

# --- SM-2 ----------------------------------------------------------------------
EASE_DEFAULT = 2.5
EASE_MIN = 1.3
EASE_MAX = 3.5
EASE_DOWN = 0.2
EASE_UP = 0.1
INTERVAL_MIN = 1
INTERVAL_MAX = 180
FIRST_GROWTH_DAYS = 6       # an interval of 1 day grows to this; after that, interval times ease
EASY_STREAK = 3
FORCE_REVIEW_DAYS = 60      # a quizzed concept with no review date is served first after this long
PASS_FRACTION = 0.8         # quiz fraction correct that counts as a pass
FAIL_FRACTION = 0.6         # below this the quiz is "failed"
EASY_FRACTION = 0.9
OVERDUE_GRACE_DAYS = 7      # a completed prerequisite still unlocks this long after its due date
AGED_REVIEW_DAYS = 2        # a review overdue this long is served before anything else; such urgent
                            # reviews are served longest-waiting first
EXPERT_MASTERY = 0.95       # passed review at or above this mastery (not felt hard) ...
EXPERT_MIN_INTERVAL_DAYS = 30   # ... is pushed out at least this far
RETRIES_OFFERED_PER_DAY = 1 # short retries the plan offers per concept per local day; an offer, not
                            # a limit: a learner who wants to keep going may always quiz again
TESTOUTS_PER_DAY = 1        # test-outs per concept per local day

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
MIXED_SHARE_MIN_QUESTIONS = 3   # on a concept's share of a mixed sheet this long or longer ...
MIXED_SHARE_SLIPS = 1           # ... this many wrong answers still pass (a "good", never "easy")
MILESTONE_EVERY_DAYS = 30
MILESTONE_MIN_COMPLETED = 10
MILESTONE_MAX_CONCEPTS = 10
MILESTONE_QUESTIONS_PER_CONCEPT = 2
MILESTONE_EASE_UP = 0.05
MILESTONE_EASE_DOWN = 0.1
MILESTONE_SLIP_INTERVAL_FACTOR = 0.5   # a wrong answer on a concept's milestone share multiplies its
                                       # review interval by this (never below INTERVAL_MIN): one wrong
                                       # answer in two is weak evidence, so it is not a reset
MILESTONE_XP = 30
MILESTONE_MINUTES_PER_CONCEPT = 2   # the plan prices the milestone sheet at about a minute a question
PENDING_QUIZ_TTL_HOURS = 48

# --- session -----------------------------------------------------------------
GOAL_CHOICES = (15, 30, 45, 60)
GOAL_DEFAULT = 30
NEW_PER_SESSION_DEFAULT = 3
NEW_PER_SESSION_RANGE = (1, 10)
DAYS_PER_WEEK_DEFAULT = 4
DAYS_PER_WEEK_RANGE = (1, 7)
# honest chat-time costs
REVIEW_MINUTES = 6
REFRESH_MINUTES = 10        # a review whose last quiz was not a pass: re-teach briefly first
RELEARN_MINUTES = 15        # mastery below BAND_LOW: re-teach from the recorded mistakes, then quiz
NEW_MINUTES = 20            # a new concept; also the most a plan may run over the goal
QUIZ_MINUTES = 10           # "continue": the lesson is done, only the quiz remains
CATCHUP_AWAY_DAYS = 7
THROTTLE_HELD_MASTERY = 0.75    # a concept whose last quiz passed at this mastery or more no longer
                                # holds back new material (consolidate); EXPERT_MASTERY and up never did
WEEKLY_NEW_AFTER_DAYS = 7   # the weekly new-topic rule: while weak concepts hold new material back
                            # (never in catch-up), one new concept is offered anyway when no lesson
                            # was started or finished in this many days ...
WEEKLY_NEW_PASS_SHARE = 0.65    # ... and at least this share of the recent quizzes passed (the newest
                                # RECENT_QUIZZES_KEPT per concept, taken in those days) ...
WEEKLY_NEW_MIN_QUIZZES = 3  # ... out of at least this many, and every urgent review still fits
ROUTES = ("full", "direct") # full: the whole curriculum in order; direct: the target's prerequisites first
ROUTE_DEFAULT = "full"
BREAK_AFTER_MINUTES = 60    # suggest a break after this much study in one day
FORECAST_DEFAULT_DAYS = 14  # `forecast` with no --days
FORECAST_MAX_DAYS = 90      # the furthest `forecast` looks ahead
FORECAST_SUMMARY_DAYS = 7   # reviews coming up, in `progress`
FORECAST_PAGE_DAYS = 14     # reviews coming up, on the dashboard
PACE_WINDOW_DAYS = 28       # projected finish: pace = concepts completed in this many recent days
PACE_MIN_HISTORY_DAYS = 14  # no projected finish before this much history exists

# --- placement ---------------------------------------------------------------
SEED_MASTERY = 0.85
SEED_REVIEW_DAYS = 60

# --- struggle detection (older app) -------------------------------------------
STRUGGLE_MIN_ANSWERS = 6    # answers in the window before a struggle flag can show
STRUGGLE_MAX_MASTERY = 0.3
DETOUR_MAX = 3              # prerequisites a struggle flag suggests revisiting first
RECURRING_MISTAKE_MIN = 2   # a mistake pattern seen this often in a concept's record is "recurring"

# --- learner memory kept in state --------------------------------------------
MISTAKES_KEPT = 5
MISTAKES_IN_BRIEF = 3
NOTES_KEPT = 12
NOTE_MAX_CHARS = 400        # a longer note is refused, never cut
NOTES_IN_STATUS = 3         # the newest notes the status payload carries
PREFERENCES_KEPT = 5        # stated preferences kept apart from notes, newest first
PREFERENCE_MAX_CHARS = 240  # a longer preference is refused, never cut
NAME_MAX_CHARS = 120        # the learner's name and each interest; longer is refused
GOAL_MAX_CHARS = 240        # the learner's goal; longer is refused
REQUESTS_KEPT = 5           # lessons and test-outs the learner asked to do next, in order

# --- XP, levels ----------------------------------------------------------------
LESSON_XP = 10
QUIZ_XP = 20
REVIEW_XP = 5               # once per concept per day
REVIEW_BONUS_7_DAYS = 7     # a passed review after at least this many days held ...
REVIEW_BONUS_7_XP = 5       # ... earns this extra
REVIEW_BONUS_30_DAYS = 30   # after at least this many days held ...
REVIEW_BONUS_30_XP = 10     # ... this extra instead
XP_AVERAGE_DAYS = 7         # "xp_7day_average": the days before today it averages over
XP_DAYS_KEPT = 60           # days of xp.by_day kept
MASTERED_XP = 20            # once per concept, first time it is completed
MODULE_XP = 50
DOMAIN_XP = 100
PROJECT_XP = 50
LEVEL_STEP = 400            # going from level N to level N+1 costs N times this much XP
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
SUBMISSIONS_KEPT = 10       # per project: {"date","score","status","feedback","headline"}, newest first
DEFAULT_HOME_ENV = "ETTA_HOME"

DOMAIN_ORDER = (
    "algebra", "trigonometry", "precalculus", "single_variable_calculus",
    "multivariable_calculus", "linear_algebra", "differential_equations",
    "classical_mechanics", "electromagnetism", "thermodynamics",
    "quantum_mechanics", "astrophysics",
)
