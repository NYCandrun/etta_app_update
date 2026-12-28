"""Every teaching, scheduling and XP number in the Etta engine.

references/engine.md explains these values to the tutor and must agree with them.
"""

# Must match .claude-plugin/plugin.json.
SKILL_VERSION = "1.23.0"
# The format of the state, the history and the quiz records. Raise it when an engine that does not know a change
# would misread a record or lose something by saving it, and add the step to store.UPGRADES.
SCHEMA_VERSION = 2
# A record in an older format is refused whole (E_OLDER_SCHEMA).
SCHEMA_OLDEST_READ = 2
CURRICULUM_ID = "etta-unified"
# Raise it in every release whose course changed. The data's index.json must say the same.
CURRICULUM_VERSION = 7

# --- mastery -------------------------------------------------------------------
WINDOW = 20                 # newest answers kept per concept; mastery is worked out from these
GATE = 0.8                  # unlock gate and "completed" bar
BAND_LOW = 0.3              # mastery below this is the "low" band
BAND_MID = 0.6              # mastery up to this is "mid"; above it, "high"
DECAY_TAU_DAYS = 14.0       # effective = mastery * exp(-days overdue / (14 * max(ease, 1)))
MIN_EVIDENCE_ROWS = 6       # with fewer answers, mastery is at most MIN_EVIDENCE_CAP
MIN_EVIDENCE_CAP = 0.79
MIN_TRANSFER_ROWS = 2       # with fewer transfer answers, plain accuracy stands in for the transfer term
W_ACCURACY_ETTA2 = 0.75
W_TRANSFER_ETTA2 = 0.25
MASTERY_DECIMALS = 4        # round before comparing with GATE
RECENT_QUIZZES_KEPT = 3     # per concept

# --- SM-2 ----------------------------------------------------------------------
EASE_DEFAULT = 2.5
EASE_MIN = 1.3
EASE_MAX = 3.5
EASE_DOWN = 0.2
EASE_UP = 0.1
INTERVAL_MIN = 1
INTERVAL_MAX = 365
FIRST_GROWTH_DAYS = 6       # what an interval of 1 day grows to
EASY_STREAK = 3
FORCE_REVIEW_DAYS = 60      # a quizzed concept with no review date is served first after this long
PASS_FRACTION = 0.8         # quiz fraction correct that counts as a pass
FAIL_FRACTION = 0.6         # below this the quiz is "failed"
EASY_FRACTION = 0.9
OVERDUE_GRACE_DAYS = 7      # a completed prerequisite still unlocks this long after its due date
AGED_REVIEW_DAYS = 2        # a review overdue this long is served before anything else
EXPERT_MASTERY = 0.95       # a review passed at this mastery waits at least EXPERT_MIN_INTERVAL_DAYS
EXPERT_MIN_INTERVAL_DAYS = 30
RETRIES_OFFERED_PER_DAY = 1 # per concept; an offer, not a limit
TESTOUTS_PER_DAY = 1        # per concept
TESTOUT_SLIPS = 1           # wrong answers with which a passed test-out still completes its concept
TESTOUT_WAIT_DAYS = (1, 3, 7)   # after a concept's first, second and every later failed test-out

# --- grading -----------------------------------------------------------------
FREE_RESPONSE_PASS = 0.7
MATH_TOLERANCE = 1e-9
TOLERANCE_MAX = 0.05        # largest relative tolerance a numeric blank may ask for
ERROR_PATTERN_MAX_CHARS = 120
ANSWER_MAX_CHARS = 4000
TUTOR_FILE_MAX_BYTES = 512000       # any file given to a command

# --- quizzes -----------------------------------------------------------------
MIN_QUESTIONS = 3           # hard floor for any quiz
QUIZ_KINDS = {
    # kind: (target, minimum, maximum)
    "standard": (10, 8, 12),
    "review": (5, 4, 6),
    "retry": (4, 3, 5),
    "testout": (10, 6, 10),
    "placement": (6, 6, 6),
    "mixed": (9, 6, 12),        # interleaved review of several due concepts
    "milestone": (20, 6, 20),   # monthly look back across everything completed
    "check": (6, 6, 6),         # first real test of a placed (unverified) concept
}
CHECK_TRANSFER_MAX = 1
# Questions of each sort. The counts must add up to the kind's target in QUIZ_KINDS.
QUIZ_MIX = {
    "standard": {"at_level": 4, "below": 2, "above": 2, "transfer": 2},
    "review": {"at_level": 2, "below": 1, "above": 1, "transfer": 1},
    "retry": {"targeted": 4},
    "testout": {"at_level": 4, "above": 3, "below": 1, "transfer": 2},
    "check": {"at_level": 4, "below": 1, "transfer": CHECK_TRANSFER_MAX},
}
REVIEW_TRANSFER = 1         # transfer questions (a new setting) in a review
PRACTICE_TRANSFER = 1       # the same, in a retry that cannot complete the concept (the most where any pass does)
QUIZ_IDS_KEPT = 6           # per concept, for the fresh-questions check
RECENT_TRANSFER_QUIZZES = 3     # quizzes a brief reads for recent transfer settings, besides the last test-out
CAPSTONE_TESTOUT_MODULE_SHARE = 0.5     # below this share of the modules in reach, a capstone's test-out warns
WARM_START_TESTOUT_SHARE = 0.6  # a failed test-out with this share right starts the concept at the middle band
HARD_EASE = 2.0             # under this ease, review and retry questions are one band easier
CHECKS_PER_SESSION = 1      # placed prerequisites checked per local day
MIXED_MIN_DUE = 3
MIXED_MAX_CONCEPTS = 4
MIXED_QUESTIONS_PER_CONCEPT = 3
MIXED_MINUTES_PER_CONCEPT = 4
MIXED_SHARE_MIN_QUESTIONS = 3   # a concept's share this long passes with MIXED_SHARE_SLIPS wrong answers
MIXED_SHARE_SLIPS = 1
MILESTONE_EVERY_DAYS = 30
MILESTONE_MIN_COMPLETED = 10
MILESTONE_MAX_CONCEPTS = 10
MILESTONE_QUESTIONS_PER_CONCEPT = 2
MILESTONE_EASE_UP = 0.05
MILESTONE_EASE_DOWN = 0.1
MILESTONE_SLIP_INTERVAL_FACTOR = 0.5   # a wrong answer multiplies the concept's review interval by this
MILESTONE_XP = 30
MILESTONE_MINUTES_PER_CONCEPT = 2
PENDING_QUIZ_TTL_HOURS = 240    # ten days, as CATCHUP_AWAY_DAYS
QUIZ_LOOKBACK_DAYS = 3      # store.quiz_ids_on reads the quizzes opened up to this many days before

# --- settings ----------------------------------------------------------------
# What `set` changes. shape.SETTINGS and shape.LEARNER must declare each.
SETTING_KEYS = ("daily_goal_minutes", "new_concepts_per_session", "days_per_week", "quiz_style",
                "math_style", "route", "tz", "utc_offset_minutes")
LEARNER_SETTINGS = ("name", "goal", "target", "interests")

# --- session -----------------------------------------------------------------
GOAL_CHOICES = (15, 30, 45, 60)
GOAL_DEFAULT = 30
NEW_PER_SESSION_DEFAULT = 3
NEW_PER_SESSION_RANGE = (1, 10)
DAYS_PER_WEEK_DEFAULT = 4
DAYS_PER_WEEK_RANGE = (1, 7)
UTC_OFFSET_RANGE = (-720, 840)      # minutes east of UTC
# minutes the plan counts for each kind of item
REVIEW_MINUTES = 6
REFRESH_MINUTES = 10        # a review whose last quiz was not a pass
RELEARN_MINUTES = 15        # mastery below BAND_LOW
NEW_MINUTES = 20
QUIZ_MINUTES = 10           # the lesson is done, only the quiz remains
TESTOUT_MINUTES = {"capstone": 15, "concept": 10}
CATCHUP_AWAY_DAYS = 10      # over a week, so that a weekly learner a day or two late is not in catch-up
THROTTLE_HELD_MASTERY = 0.75    # a concept last passed at this mastery does not hold back new material
# Weak concepts hold new material back. One new concept is still offered when no lesson was started or finished in
# the last WEEKLY_NEW_AFTER_DAYS days and enough of the quizzes taken in those days were passed.
WEEKLY_NEW_AFTER_DAYS = 7
WEEKLY_NEW_PASS_SHARE = 0.65
WEEKLY_NEW_MIN_QUIZZES = 3
# full: the whole curriculum; direct: only what the target needs; jump: the target's own topics, ready or not
ROUTES = ("full", "direct", "jump")
ROUTE_DEFAULT = "full"
BREAK_AFTER_MINUTES = 60    # study in one day
FORECAST_DEFAULT_DAYS = 14
FORECAST_MAX_DAYS = 90
FORECAST_SUMMARY_DAYS = 7   # how far ahead `progress` looks
FORECAST_PAGE_DAYS = 14     # how far ahead the dashboard looks
PACE_WINDOW_DAYS = 84       # a projected finish date goes by the concepts completed in this many recent days
PACE_MIN_HISTORY_DAYS = 14  # no projected finish before this much history exists

# --- placement ---------------------------------------------------------------
SEED_MASTERY = 0.85
SEED_REVIEW_DAYS = 60

# --- struggle detection --------------------------------------------------------
STRUGGLE_MIN_ANSWERS = 6
STRUGGLE_MAX_MASTERY = 0.3
DETOUR_MAX = 3              # prerequisites a struggle flag suggests revisiting first
PLATEAU_MIN_QUIZZES = 6     # for a concept never completed
PLATEAU_MIN_ANSWERS = 10
PLATEAU_MISSED_DAYS = 2     # for a concept completed before: recent days with a missed quiz
RECURRING_MISTAKE_MIN = 2
MISTAKE_SETTLED_AFTER = 2   # quizzes passed since the mistake was last seen

# --- learner memory kept in state --------------------------------------------
MISTAKES_KEPT = 5
MISTAKES_IN_BRIEF = 3
MISTAKE_Q_MAX_CHARS = 300   # a kept mistake's texts are cut to these lengths
MISTAKE_ANSWER_MAX_CHARS = 160
MISTAKE_NOTE_MAX_CHARS = 200
NOTES_KEPT = 12
NOTE_MAX_CHARS = 400        # a longer note is refused, never cut
NOTES_IN_STATUS = 3
PREFERENCES_KEPT = 5
PREFERENCE_MAX_CHARS = 240  # a longer preference is refused, never cut
NAME_MAX_CHARS = 120        # the learner's name and each interest
GOAL_MAX_CHARS = 240
REQUESTS_KEPT = 12          # lessons and test-outs the learner asked to do next

# --- XP, levels ----------------------------------------------------------------
LESSON_XP = 10
QUIZ_XP = 20
REVIEW_XP = 5               # once per concept per day
REVIEW_BONUS_7_DAYS = 7     # a review passed after at least this many days earns REVIEW_BONUS_7_XP more
REVIEW_BONUS_7_XP = 5
REVIEW_BONUS_30_DAYS = 30   # ... or, instead, REVIEW_BONUS_30_XP
REVIEW_BONUS_30_XP = 10
XP_AVERAGE_DAYS = 7         # today not counted
XP_DAYS_KEPT = 60           # days of xp.by_day kept
MASTERED_XP = 20            # once per concept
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
ACTIVITY_DAYS_KEPT = 1200       # the week streak counts only the days kept here

# --- storage -------------------------------------------------------------------
BACKUPS_KEPT = 7
HOME_DIR_NAME = "Etta"
MARKER_FILE = "etta.json"
PROJECT_PASS_SCORE = 70
SUBMISSIONS_KEPT = 10       # per project
DEFAULT_HOME_ENV = "ETTA_HOME"

DOMAIN_ORDER = (
    "algebra", "trigonometry", "precalculus", "single_variable_calculus",
    "multivariable_calculus", "linear_algebra", "differential_equations",
    "classical_mechanics", "electromagnetism", "thermodynamics",
    "quantum_mechanics", "astrophysics",
)

# --- the shared learner record and the export ----------------------------------
SYNC_FORMAT = 1                     # format number of slots and unpacked heads; a reader refuses unknown numbers
PACKED_HEAD_FORMAT = 2              # that of a head too long for one document, stored with its "parts" packed
SLICE_MAX_BYTES = 250000            # one slot document, as it is sent
# the store's own limits, for one document, one write call and one artifact
STORE_DOCUMENT_MAX_BYTES = 262144
STORE_CALL_MAX_DOCUMENTS = 50
STORE_CALL_MAX_BYTES = 960 * 1024
STORE_MAX_BYTES = 100000000
STORE_MAX_DOCUMENTS = 25000
CALL_BUDGET_DOCUMENTS = 49          # the most the engine puts in one write call
CALL_BUDGET_BYTES = 900 * 1024
STORE_IN_FILTER_MAX_VALUES = 30     # the store's limit for one "in" filter
HEAD_CHAIN_LENGTH = 30              # earlier heads the head lists, so a device can find the newest one it shares
KEPT_CORES = 7                      # earlier study days whose core the head keeps; a whole load puts them in backups/
HEAD_WARN_BYTES = 160000            # `sync status` warns from these sizes on
STORE_WARN_BYTES = 80000000
STORE_WARN_DOCUMENTS = 20000
PRESENCE_WINDOW_MINUTES = 30        # another device's open sitting this recent prompts a question to the learner
LOAD_ROUNDS = 3                     # times a load re-reads what changed under it before it stops
RATE_WAIT_SECONDS = 30
LOST_REPLY_RESENDS = 1
STORE_LIST_LIMIT = 1000             # documents a listing asks for; the store still pages by size
REPLAY_GAP_SECONDS = 60             # least time from the record's newest event to a replayed one
PROJECT_FILE_MAX_BYTES = 512000     # a larger file is in neither the shared record nor the export
OTHER_FILE_MAX_BYTES = 512000       # the same for a file that is not Etta's own
OTHER_TOTAL_MAX_BYTES = 2000000     # such files are carried, in path order, up to this much in all
EXPORT_VERSION = 4                  # an import reads only this one
EXPORT_WARN_BYTES = 25000000        # above this the reply says the export may not fit in a chat
CHAT_ATTACHMENT_MAX_BYTES = 30000000
IMPORT_FILE_MAX_BYTES = 64000000
IMPORT_TOTAL_MAX_BYTES = 2000000000
SYNC_SAVE_ATTEMPTS = 3              # tries at a save on one base head; refusals for size do not count
ASIDE_CLOCK_ALLOWANCE_SECONDS = 600     # clock difference allowed between two devices when files are set aside
WHOLE_EXPORT_OFFER_DAYS = 30        # `sync status` offers a download of the whole record this often
