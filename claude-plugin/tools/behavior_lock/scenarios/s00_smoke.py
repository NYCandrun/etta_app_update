"""A first lesson, start to finish: the smallest complete scenario."""

from lockkit.play import scenario
from lockkit.quizkit import wrong


@scenario("first lesson", also_tz=("Pacific/Auckland",))
def first_lesson(t):
    """Open, init, placement skipped, one lesson and quiz with two misses, the retry, the views."""
    root = t.make_folder("Documents")
    t.use(t.box.path("Documents", "Etta"))
    t.ok("open", "--root", root, home=False)
    t.ok("init", "--goal-minutes", 30, "--profile-file", t.write({"name": "Ada", "target": "trigonometry"}))
    t.ok("placement", "skip")
    t.ok("status")
    t.ok("session")
    record = t.learn("alg_001", marks=wrong(3, 10))
    if (record.get("retry") or {}).get("available"):
        t.retry("alg_001")
    t.ok("progress")
    t.ok("dashboard")
    t.refused("E_UNKNOWN_CONCEPT", "concept", "no_such_concept")
