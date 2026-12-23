"""Every teaching, scheduling and XP number in the Etta engine, in one place.

Display limits (how many titles a reply lists, how long a label may be) and the numbers of
a file format stay beside the code that uses them.

The engine keeps the desktop apps' mastery and SM-2 core, with the fixes that
matter in a chat tutor (see references/engine.md, which documents these
values; a test checks the two agree).
"""

# The middle number is the number of the published revision: it goes up by one each time a
# new build is published, so two builds that behave differently never carry the same version.
# The plugin's manifest (.claude-plugin/plugin.json) must say the same; tools/package.py
# refuses to build when the two differ. A record's state names the version of the engine that
# created it, and each event in its history the version that wrote that event ("engine"), for
# a person to read: nothing compares either (SCHEMA_VERSION decides what can be opened).
SKILL_VERSION = "1.16.0"
# The number of the data format this engine writes: what the state, the history and the quiz
# records hold and how it is read. It goes up by one whenever an engine that does not know a
# change would read a record wrongly or lose something by saving it (a field that changes its
# meaning or its type, a field every record must now have, a file that moves). A field an
# earlier engine can ignore and keeps when it saves needs no new number. Raising it takes
# a step in store.UPGRADES from the number before, or SCHEMA_OLDEST_READ raised with it:
# `load` fails without one, and tests/test_store.py fails first.
SCHEMA_VERSION = 2
# The oldest data format this engine still opens, by running the steps of store.UPGRADES. A
# record of an older format is refused whole (E_OLDER_SCHEMA): never read in part, converted
# or repaired. Format 1 is what every version before 1.15 wrote.
SCHEMA_OLDEST_READ = 2
CURRICULUM_ID = "etta-unified"
# Goes up by one in every release whose course differs from the one last published (a
# concept reworded, a prerequisite added, a concept or project added), and only then. A
# record remembers the number it was last saved with; `open` on another number writes one
# "curriculum_upgrade" line into its history. The data's index.json says the same number.
CURRICULUM_VERSION = 5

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
TESTOUT_WAIT_DAYS = (1, 3, 7)   # days before a test-out on a concept opens again after its first, its
                                # second, and every later test-out that was not passed

# --- grading -----------------------------------------------------------------
FREE_RESPONSE_PASS = 0.7
MATH_TOLERANCE = 1e-9
TOLERANCE_MAX = 0.05        # largest relative tolerance a numeric blank may ask for
ERROR_PATTERN_MAX_CHARS = 120
ANSWER_MAX_CHARS = 4000
TUTOR_FILE_MAX_BYTES = 512000       # a file the tutor writes for a command (--file and the like) is refused above this (512 KB)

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
# How each kind of quiz is made up (the brief's plan). The counts add up to the kind's target
# length in QUIZ_KINDS (a test checks this). Mixed and milestone sheets are planned by
# `quiz plan`, not from here.
QUIZ_MIX = {
    "standard": {"at_level": 4, "below": 2, "above": 2, "transfer": 2},
    "review": {"at_level": 2, "below": 1, "above": 1, "transfer": 1},
    "retry": {"targeted": 4},
    "testout": {"at_level": 3, "above": 2, "below": 1, "transfer": 2},
    # a measurement of a placed concept: nothing above it, at most CHECK_TRANSFER_MAX transfer
    "check": {"at_level": 4, "below": 1, "transfer": CHECK_TRANSFER_MAX},
}
REVIEW_TRANSFER = 1         # a review asks one question in a new setting (the brief's plan)
PRACTICE_TRANSFER = 1       # a retry that cannot complete the concept asks one in a new setting
QUIZ_IDS_KEPT = 6           # per concept: the newest recorded quizzes on it, for the fresh-questions check
RECENT_TRANSFER_QUIZZES = 3     # recorded quizzes a brief reads for recent transfer settings, besides the
                                # last test-out
# A capstone's test-out draws a warning when its questions sit in fewer than this share of
# the modules they could reach (the subject's modules, or one a question if those are fewer).
CAPSTONE_TESTOUT_MODULE_SHARE = 0.5
# A failed test-out with at least this share of answers right shows the learner is past the
# beginner stage: the concept starts at the middle band, with a warm start.
WARM_START_TESTOUT_SHARE = 0.6
HARD_EASE = 2.0             # an ease under this means the concept has proved hard: reviews pitch one band down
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
# How many days before the day it is recorded a quiz's record file is looked for by its name
# alone (store.quiz_ids_on). An unanswered quiz waits PENDING_QUIZ_TTL_HOURS (two days); one
# more day is allowed for answers that were submitted and judged later. Answers judged later
# still (submitted answers never expire) are found through the day's own history instead.
QUIZ_LOOKBACK_DAYS = 3

# --- settings ----------------------------------------------------------------
# The one list of what `set` changes: the settings (stored under "settings") and the learner's
# own fields (under "learner"). etta.py's `set` and the replay of a setting made on another
# device (replay.py) both read it, and the record's shape declares each (shape.SETTINGS,
# shape.LEARNER).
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
UTC_OFFSET_RANGE = (-720, 840)      # settings.utc_offset_minutes, minutes east of UTC: UTC-12 to UTC+14
# honest chat-time costs
REVIEW_MINUTES = 6
REFRESH_MINUTES = 10        # a review whose last quiz was not a pass: re-teach briefly first
RELEARN_MINUTES = 15        # mastery below BAND_LOW: re-teach from the recorded mistakes, then quiz
NEW_MINUTES = 20            # a new concept; also the most a plan may run over the goal
QUIZ_MINUTES = 10           # "continue": the lesson is done, only the quiz remains
TESTOUT_MINUTES = {"capstone": 15, "concept": 10}   # a requested test-out in the plan: a capstone, or one concept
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
PLATEAU_MIN_QUIZZES = 6     # quizzes on a concept never completed before the flag reports a plateau
PLATEAU_MIN_ANSWERS = 10    # answers in the window before a plateau can show
RECURRING_MISTAKE_MIN = 2   # a mistake pattern seen this often in a concept's record is "recurring"
MISTAKE_SETTLED_AFTER = 2   # passed quizzes on a concept after a mistake was last seen that settle it

# --- learner memory kept in state --------------------------------------------
MISTAKES_KEPT = 5
MISTAKES_IN_BRIEF = 3
# One kept mistake is short, since it is read again in every later brief: the question, the
# learner's answer and the right one, and the note are cut to these lengths by whoever keeps
# one, the quiz flow or a project's result (grading.sanitize_pattern caps the pattern).
MISTAKE_Q_MAX_CHARS = 300
MISTAKE_ANSWER_MAX_CHARS = 160
MISTAKE_NOTE_MAX_CHARS = 200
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
SUBMISSIONS_KEPT = 10       # per project: {"date","score","status","feedback","headline","digest"}, newest first
DEFAULT_HOME_ENV = "ETTA_HOME"

DOMAIN_ORDER = (
    "algebra", "trigonometry", "precalculus", "single_variable_calculus",
    "multivariable_calculus", "linear_algebra", "differential_equations",
    "classical_mechanics", "electromagnetism", "thermodynamics",
    "quantum_mechanics", "astrophysics",
)

# --- the shared learner record and the export (docs/design/SYNC.md) ------------
# Sizes follow the design's units: KB and MB are thousands and millions of bytes (as the
# store's own usage report counts them); KiB is 1,024 bytes.
SYNC_FORMAT = 1                     # format number of every head and slot the engine writes; a reader
                                    # refuses a record whose format is higher than this
SLICE_MAX_BYTES = 250000            # a slot document, measured exactly as it is sent, holds at most this many
                                    # bytes, safely under the store's limit for one document
STORE_DOCUMENT_MAX_BYTES = 262144   # the store's limit for one document (256 KiB)
STORE_CALL_MAX_DOCUMENTS = 50       # the store's limit of documents written in one call ...
STORE_CALL_MAX_BYTES = 960 * 1024   # ... and of bytes written in one call (960 KiB)
STORE_MAX_BYTES = 100000000         # the store's limit for one artifact, shared by every learner kept in it (100 MB) ...
STORE_MAX_DOCUMENTS = 25000         # ... and its limit of documents
CALL_BUDGET_DOCUMENTS = 49          # this engine puts at most this many documents in one write call ...
CALL_BUDGET_BYTES = 900 * 1024      # ... and at most this many bytes (900 KiB), a margin below the store's limits
STORE_IN_FILTER_MAX_VALUES = 30     # the store's "in" filter takes at most this many values, so reads by
                                    # part id go in groups of at most this many
HEAD_CHAIN_LENGTH = 30              # the head remembers this many heads, newest first, so any device can find the
                                    # newest point its own history shares with the store
KEPT_CORES = 7                      # the head keeps the core of each of this many most recent study days, which
                                    # a fresh copy gets back as its backups/ (on a computer, BACKUPS_KEPT)
HEAD_WARN_BYTES = 160000            # `sync status` warns when the head grows past this (160 KB)
STORE_WARN_BYTES = 80000000         # `sync status` warns when the artifact holds this much (80 MB) ...
STORE_WARN_DOCUMENTS = 20000        # ... or this many documents
PRESENCE_WINDOW_MINUTES = 30        # another device's sitting that is not closed and saved this recently prompts
                                    # the question "are you still in the middle of a session there?"
LOAD_ROUNDS = 3                     # a load re-reads what changed under it at most this many times, then stops
                                    # and says so
RATE_WAIT_SECONDS = 30              # after the store refuses for too many calls, wait this long, then plan afresh
LOST_REPLY_RESENDS = 1              # a write whose reply was lost is sent again this many times, with the same
                                    # retry key; if that reply is lost too, the engine reads the head to decide
STORE_LIST_LIMIT = 1000             # the document limit a listing asks for; the store still pages by size
REPLAY_GAP_SECONDS = 60             # a replayed event is stamped no earlier than this long after the newest event
                                    # of the record it is replayed onto, except where that would date it after
                                    # today: then at that event's time or later, without the gap (replay._stamp)
PROJECT_FILE_MAX_BYTES = 512000     # a project file larger than this (512 KB) stays on its own device: neither the
                                    # shared record nor the export carries it
OTHER_FILE_MAX_BYTES = 512000       # the same for any other file, one that is not Etta's own (512 KB) ...
OTHER_TOTAL_MAX_BYTES = 2000000     # ... and such files are carried, in path order, up to this much in all (2 MB)
EXPORT_VERSION = 4                  # version of the export zip (2 and 3 were one-file JSON exports, no longer read)
EXPORT_WARN_BYTES = 25000000        # an export larger than this (25 MB) is too large to attach to a chat, and the
                                    # reply says so
CHAT_ATTACHMENT_MAX_BYTES = 30000000    # the largest file a chat accepts as an attachment (30 MB), named in that warning
IMPORT_FILE_MAX_BYTES = 64000000    # an export zip whose files include one larger than this (64 MB) is refused ...
IMPORT_TOTAL_MAX_BYTES = 2000000000     # ... and so is one whose files come to more than this in all (2 GB)
SYNC_SAVE_ATTEMPTS = 3              # a save planned or resumed this many times on the same base head without landing
                                    # stops, and the learner is told it did not work just now; refusals for size
                                    # do not count, because each one learns a smaller limit
ASIDE_CLOCK_ALLOWANCE_SECONDS = 600     # files changed up to this many seconds before the common point are set aside
                                        # too, in case the two devices' clocks disagree a little
WHOLE_EXPORT_OFFER_DAYS = 30        # `sync status` offers a download of the whole record once this many days have
                                    # passed since the last complete export in the folder; where the folder holds
                                    # none, once in each period of this many days since the record began
