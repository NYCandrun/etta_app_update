"""The shared record: a learner's record kept in a page of their Claude account and used from
several devices, driven through the engine's own steps against the simulated store."""

import copy
import json
import os

from lockkit.play import scenario
from lockkit import quizkit
from lockkit.quizkit import wrong
from lockkit.syncplay import Page

from ._common import PROJECT_DRAFT, steady, study_day, test_out_of
from .s50_views import PARABOLA

PAGE_LINK = "https://claude.ai/public/artifacts/11111111-2222-3333-4444-555555555555"


def linked(t, name="Desk", learner="Ada", **store_options):
    """A learner's folder linked to a new shared record. Returns (page, the computer's device)."""
    t.begin(name, profile={"name": learner})
    page = Page(t, **store_options)
    desk = page.device("computer", home=t.home)
    t.use(name, device=desk)
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--new", "--page-link", PAGE_LINK, "--surface", "code",
                    carry=False))
    return page, desk


def record_id(t):
    status = t.ok("sync", "status")
    return (status.get("record") or {}).get("id") or "none"


def phone_for(t, page, name="phone", choose=None, start=True):
    """A phone chat that loads the record into a working copy. Returns its device."""
    phone = page.device(name, kind="chat", choose=choose)
    if start:
        phone.start(slug=page.slug, root=t.make_folder(name + "-files"))
    return phone


def note(t, words):
    return t.run("note", "--file", t.write({"text": words}))


@scenario("shared record: every command on a folder kept on its own, then linked")
def every_sync_command(t):
    """The sync commands on a folder that is not linked (nothing changes), command lines that
    are refused, the record page, a new shared record, a save after each kind of recorded
    change, and the status, verify, sitting-file and unlink commands."""
    t.begin("Desk", profile={"name": "Ada"})
    t.learn("alg_001")
    t.ok("sync", "status")
    for words in (("next",), ("next", "--check"), ("next", "--closing"), ("sitting-file",), ("verify",),
                  ("adopt", "--file", t.box.path("work", "missing.zip"))):
        t.refused("E_SYNC_NOT_LINKED", "sync", *words)
    t.ok("sync", "unlink")
    t.ok("sync", "unlink", "--keep", "shared")
    for words in ((), ("frobnicate",), ("next", "--surface", "phone"), ("next", "--wrote"), ("next", "--cursor", "--check"),
                  ("link", "--slug", "S", "--choose", "maybe"), ("unlink", "--keep", "both"),
                  ("adopt", "--choose", "merge"), ("status", "--everything"), ("link",), ("page", "--name-file")):
        t.refused("E_USAGE", "sync", *words)
    t.ok("sync", "page")
    t.ok("sync", "page", "--name-file", t.write("Ada L.", "name.txt"))
    t.refused("E_BAD_FILE", "sync", "page", "--name-file", "-", stdin="Ada from standard input\n")
    t.run("sync", "page", "--name-file", t.write("", "noname.txt"))
    t.run("sync", "page", "--name-file", t.box.path("work", "nowhere.txt"))
    t.ok("status")                                                          # still a folder on its own
    t.ok("doctor")

    page = Page(t)
    desk = page.device("computer", home=t.home)
    t.use("Desk", device=desk)
    t.run("sync", "link", "--slug", "not a slug!", "--new", carry=False)
    t.run("sync", "link", "--slug", page.slug, carry=False)
    t.run("sync", "link", "--slug", page.slug, "--new", "--record", "abc", carry=False)
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--new", "--page-link", PAGE_LINK, carry=False))
    t.run("sync", "link", "--slug", page.slug, "--new", carry=False)        # already linked
    t.ok("sync", "status")
    t.ok("status")
    t.ok("open", "--root", os.path.dirname(t.home), home=False)
    t.ok("doctor")
    t.ok("selfcheck")

    # Each kind of change, saved as its reply says.
    t.ok("lesson", "start", "alg_002")
    t.ok("lesson", "done", "alg_002", "--notes-file", t.write("# Notes\n\nKept with the record.\n", "notes.md"))
    t.sit("alg_002", "standard", marks=wrong(1, 2, 3, 4))
    t.retry("alg_002")
    note(t, "Likes vectors.")
    t.ok("note", "--file", t.write("Short answers, please.", "pref.txt"), "--preference")
    t.ok("set", "daily_goal_minutes", 45)
    t.ok("next", "alg_003")
    t.ok("next", "--clear")
    t.ok("chart", "--file", t.write(PARABOLA), "--name", "parabola")
    t.ok("dashboard")
    t.ok("export")
    t.ok("rebuild")
    t.ok("quiz", "new", "alg_001", "--kind", "review", "--file", t.write(quizkit.choices(t.new_sheet(), 5, transfers=1)))
    t.ok("quiz", "save", "--file", t.write({"answers": {"q1": "a"}}))
    t.ok("quiz", "discard")
    t.ok("sync", "status")
    desk.closing()
    t.ok("sync", "status")
    desk.begin(t.ok("sync", "verify", carry=False))
    t.ok("sync", "sitting-file")
    desk.next()
    desk.check()
    t.day(1)
    desk.start()
    t.ok("status")
    t.review("alg_001")
    desk.closing()

    # Unlinked, keeping the folder; linked again to the same record; unlinked, keeping the shared record.
    rec = record_id(t)
    desk.begin(t.ok("sync", "unlink", "--keep", "folder", carry=False))
    t.use("Desk")
    t.ok("sync", "status")
    t.ok("status")
    note(t, "Written while the folder was on its own.")
    t.use("Desk", device=desk)
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--record", rec, carry=False))
    t.ok("sync", "status")
    note(t, "Written after linking again.")
    desk.begin(t.ok("sync", "unlink", "--keep", "shared", carry=False))
    t.use("Desk")
    t.ok("sync", "status")
    t.ok("status")
    t.ok("doctor")


@scenario("shared record: both devices studied before either saved")
def both_devices_studied(t):
    """A computer and a phone load the same record, and each records work before the other's
    reaches the store: the later save is refused, loads the newer record and replays its own
    work on top. Where both took a quiz on the same concept, one is set aside."""
    page, desk = linked(t)
    learner = steady("Ada")
    t.learn("alg_001")
    desk.closing()
    phone = phone_for(t, page)

    # Notes on both sides: nothing clashes.
    t.day(1)
    t.use("Desk", device=desk)
    desk.start()
    t.use(phone.home, device=phone)
    phone.start(slug=page.slug, root=t.box.path("phone-files"))
    t.use("Desk", device=desk)
    note(t, "From the computer.")
    t.use(phone.home, device=phone)
    note(t, "From the phone.")
    t.ok("status")
    t.use("Desk", device=desk)
    desk.start()
    t.ok("status")

    # A lesson and quiz on the computer, a review on the phone, saved the other way round.
    t.day(2)
    t.use(phone.home, device=None)
    t.review("alg_001")
    t.ok("sync", "status")
    t.use("Desk", device=desk)
    t.learn("alg_002")
    t.use(phone.home, device=phone)
    phone.next()
    t.ok("status")
    t.use("Desk", device=desk)
    desk.start()
    t.ok("status")

    # The same concept quizzed on both devices before either saw the other's quiz.
    t.day(3)
    t.use("Desk", device=None)
    t.learn("alg_003", marks=wrong(1, 2, 3, 4, 5))
    t.use(phone.home, device=None)
    t.learn("alg_003")
    t.ok("set", "daily_goal_minutes", 60)
    t.use("Desk", device=desk)
    desk.next()
    t.use(phone.home, device=phone)
    phone.next()
    t.ok("status")
    t.ok("sync", "status")
    t.ok("mistakes")
    t.run("sync", "sitting-file")
    phone.closing()
    t.use("Desk", device=desk)
    desk.start()
    t.ok("status")
    t.ok("sync", "status")
    t.ok("doctor")
    t.ok("rebuild")

    # Both in the middle of a quiz on the same concept.
    t.day(4)
    t.use(phone.home, device=phone)
    phone.start(slug=page.slug, root=t.box.path("phone-files"))
    quiz = quizkit.choices(t.new_sheet(), 5, transfers=1)
    t.use(phone.home, device=None)
    t.ok("quiz", "new", "alg_001", "--kind", "review", "--file", t.write(quiz))
    t.ok("quiz", "save", "--file", t.write({"answers": {"q1": "a"}}))
    t.use("Desk", device=desk)
    t.review("alg_001")
    t.use(phone.home, device=phone)
    phone.next()
    t.ok("quiz", "status")
    t.run("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    t.run("quiz", "record")
    t.ok("status")
    phone.closing()


@scenario("shared record: joining a record, and two learners in one page")
def joining(t):
    """Folders that join an existing record: an empty folder (a whole copy), a folder whose
    history the record continues, and folders that studied apart from it, joined with each
    of the three choices. A second learner's record in the same page, and a folder that tries
    to join the wrong learner's record."""
    page, desk = linked(t, "Desk", "Ada")
    t.learn("alg_001")
    desk.closing()
    rec = record_id(t)
    # Copies of the folder as it is now, without its link, to study apart from the record.
    apart = {}
    for name in ("Apart combine", "Apart keep shared", "Apart keep folder", "Behind"):
        t.copy(t.folder("Desk"), t.folder(name), "the scenario copied the folder to %s" % name)
        t.remove(os.path.join(t.folder(name), ".etta-sync"), "the scenario removed the copy's link")
        apart[name] = t.folder(name)
    t.day(1)
    t.use("Desk", device=desk)
    desk.start()
    t.learn("alg_002")
    note(t, "Saved to the shared record on day 1.")
    desk.closing()

    # An empty folder: the whole record is copied into it.
    laptop = page.device("laptop", home=t.box.path("Laptop", "Etta"))
    t.make_folder("Laptop", "Etta")
    t.use(laptop.home, device=laptop)
    laptop.begin(t.run("sync", "link", "--slug", page.slug, "--record", rec, carry=False))
    t.ok("status")
    t.ok("sync", "status")
    t.ok("doctor")

    # A folder the record has moved on from: it joins at once.
    behind = page.device("behind", home=apart["Behind"])
    t.use(apart["Behind"], device=behind)
    behind.begin(t.run("sync", "link", "--slug", page.slug, "--record", rec, carry=False))
    t.ok("status")

    # Folders that studied apart: the engine asks, and each choice is taken once.
    for name, choice in (("Apart combine", "combine"), ("Apart keep shared", "keep-shared"),
                         ("Apart keep folder", "keep-folder")):
        device = page.device(name, home=apart[name])
        t.use(apart[name], device=None)
        t.learn("alg_002", marks=wrong(1))
        note(t, "Studied apart in %s." % name)
        t.use(apart[name], device=device)
        device.begin(t.run("sync", "link", "--slug", page.slug, "--record", rec, carry=False))      # the engine asks
        t.ok("sync", "status")
        t.ok("status")                                                      # nothing has changed yet
        device.choice = choice
        device.begin(t.run("sync", "link", "--slug", page.slug, "--record", rec, carry=False))
        t.ok("status")
        t.ok("sync", "status")
        t.ok("mistakes")
        device.closing()
        t.use("Desk", device=desk)
        desk.start()
        t.ok("status")

    # A second learner in the same page.
    t.day(2)
    t.begin("Ben", profile={"name": "Ben"})
    ben = page.device("ben", home=t.home)
    t.use("Ben", device=ben)
    ben.begin(t.ok("sync", "link", "--slug", page.slug, "--new", carry=False))
    t.learn("alg_001", marks=wrong(2))
    ben.closing()
    ben_rec = record_id(t)
    t.run("sync", "link", "--slug", page.slug, "--record", rec, carry=False)          # already linked to his own
    # A chat that is not told whose record to load is asked; told the name, it loads that one.
    asking = phone_for(t, page, "shared-phone")
    asking.next()
    for who in ("Ada", "Ben"):
        chat = phone_for(t, page, "phone-of-" + who.lower(), choose=who)
        t.use(chat.home, device=chat)
        t.ok("status")
    named = page.device("phone-by-record", kind="chat")
    named.start(slug=page.slug, root=t.make_folder("by-record-files"), record=ben_rec)
    t.use(named.home, device=named)
    t.ok("status")
    # Ada's folder cannot join Ben's record, and a record that is not there cannot be joined.
    t.copy(t.folder("Desk"), t.folder("Mixed up"), "the scenario copied Ada's folder")
    t.remove(os.path.join(t.folder("Mixed up"), ".etta-sync"), "the scenario removed the copy's link")
    mixed = page.device("mixed", home=t.folder("Mixed up"))
    t.use("Mixed up", device=mixed)
    mixed.begin(t.run("sync", "link", "--slug", page.slug, "--record", ben_rec, carry=False))
    mixed.begin(t.run("sync", "link", "--slug", page.slug, "--record", "r-0000000000000000", carry=False))
    t.ok("sync", "status")
    stranger = Page(t, slug="99999999-8888-7777-6666-555555555555")
    lost = stranger.device("computer", home=t.folder("Mixed up"))
    t.use("Mixed up", device=lost)
    lost.begin(t.run("sync", "link", "--slug", stranger.slug, "--record", rec, carry=False))
    empty_chat = stranger.device("phone", kind="chat")
    empty_chat.start(slug=stranger.slug, root=t.make_folder("stranger-files"))


@scenario("shared record: lost replies, stopped sittings and refusals")
def things_go_wrong(t):
    """Saves and loads that meet trouble: a reply that is lost (with the write made, and not
    made), a sitting that stops in the middle of a save, each kind of refusal by the store,
    reads that show an older state, and a chat whose workspace is reset."""
    page, desk = linked(t)
    t.learn("alg_001")
    desk.closing()

    for applied in (True, False):
        desk.fault("lose_reply", on="write", applied=applied)
        note(t, "A note whose save lost its reply (%s)." % ("made" if applied else "not made"))
        t.ok("sync", "status")
    desk.fault("lose_reply", on="read")
    desk.start()
    desk.fault("clear_faults")
    desk.start()

    # The sitting stops before the save is made; later commands say a check is owed.
    desk.fault("stop_after", 0)
    note(t, "A note written just before the sitting stopped.")
    t.ok("status")
    t.ok("sync", "status")
    for words in (("verify",), ("sitting-file",), ("next",), ("next", "--closing"), ("next", "--wrote", 99),
                  ("adopt", "--file", t.box.path("work", "missing.zip"))):
        t.run("sync", *words, carry=False)
    desk.fault("resume")
    t.ok("lesson", "start", "alg_002")
    t.ok("sync", "status")

    # The sitting stops in the middle of a save of several calls.
    t.ok("lesson", "done", "alg_002", "--notes-file", t.write("# Notes\n" + "A line of notes.\n" * 50, "long.md"), carry=False)
    desk.fault("stop_after", 1)
    t.sit("alg_002", "standard")
    desk.fault("resume")
    desk.next()
    t.ok("sync", "status")

    # Each kind of refusal.
    for kind in ("rate", "quota", "too_large", "too_many_documents", "no_access", "unknown"):
        desk.fault("refuse", kind)
        note(t, "A note whose save was refused: %s." % kind)
        t.ok("sync", "status")
        desk.fault("clear_faults")
        desk.next()
    for kind in ("rate", "no_access", "unknown"):
        desk.fault("refuse", kind, on="read")
        desk.start()
        desk.fault("clear_faults")
        desk.start()
    desk.fault("refuse", "rate", times=3)
    note(t, "Refused three times for the rate.")
    desk.fault("clear_faults")
    desk.next()
    desk.fault("refuse", "unknown", times=6)
    note(t, "Refused again and again.")
    t.ok("sync", "status")
    desk.fault("clear_faults")
    desk.check()

    # A phone whose reads show the store as it was, and whose workspace is then reset.
    phone = phone_for(t, page)
    t.day(1)
    t.use("Desk", device=desk)
    desk.start()
    note(t, "Saved by the computer on day 1.")
    phone.fault("stale_reads", reads=2)
    phone.start(slug=page.slug, root=t.box.path("phone-files"))
    t.use(phone.home, device=phone)
    note(t, "Saved by the phone over a stale read.")
    t.ok("status")
    phone.fault("reset_sandbox", phone.home)
    t.run("status")
    t.run("note", "--file", t.write({"text": "Written into a workspace that is gone."}))
    t.run("sync", "next", carry=False)
    phone.start(slug=page.slug, root=t.box.path("phone-files"))
    t.use(phone.home, device=phone)
    t.ok("status")
    phone.closing()

    # The chat cannot reach the store at all: the work goes into a sitting file, which the
    # computer adopts.
    t.day(2)
    phone.start(slug=page.slug, root=t.box.path("phone-files"))
    phone.fault("stop_after", 0)
    t.review("alg_001")
    note(t, "Studied on the phone with no way to save.")
    made = t.run("sync", "sitting-file")
    t.ok("sync", "status")
    sitting = os.path.join(phone.home, *made.get("path", "exports/none.zip").split("/")) if made.exit == 0 else None
    t.use("Desk", device=desk)
    desk.start()
    if sitting and t.exists(sitting):
        carried = t.copy(sitting, t.box.path("carried", "etta-sitting.zip"), "the learner carried the sitting file over")
        desk.begin(t.run("sync", "adopt", "--file", carried, carry=False))
        t.ok("status")
        desk.begin(t.run("sync", "adopt", "--file", carried, carry=False))            # the same file again
    t.run("sync", "adopt", "--file", t.write("not a sitting file", "words.zip"), carry=False)
    t.run("sync", "adopt", "--file", t.box.path("carried", "nowhere.zip"), carry=False)
    t.run("sync", "adopt", carry=False)
    exported = t.ok("export")
    desk.begin(t.run("sync", "adopt", "--file", t.inside(*exported.get("path", "exports/none.zip").split("/")), carry=False))
    t.ok("sync", "status")
    t.ok("doctor")


def documents_of(page):
    """(the head's path, the paths of the parts the head names, every other part's path)."""
    paths = sorted(page.store.documents())
    head = [path for path in paths if path.endswith("/p/head")][0]
    named = json.dumps(page.store.document(head)["data"])
    parts = [path for path in paths if "/p/s" in path]
    return head, [path for path in parts if path.rsplit("/", 1)[1] in named], \
        [path for path in parts if path.rsplit("/", 1)[1] not in named]


def spoil(page, path):
    """Change four characters in the longest piece of text a document holds."""
    data = copy.deepcopy(page.store.document(path)["data"])

    def longest(value, best):
        if isinstance(value, dict):
            for key in sorted(value):
                if isinstance(value[key], str) and len(value[key]) > len(best[0][best[1]] if best[0] else ""):
                    best[0], best[1] = value, key
                else:
                    longest(value[key], best)
        elif isinstance(value, list):
            for item in value:
                longest(item, best)
    best = [None, None]
    longest(data, best)
    if best[0] is not None:
        text = best[0][best[1]]
        middle = len(text) // 2
        best[0][best[1]] = text[:middle] + ("AAAA" if text[middle:middle + 4] != "AAAA" else "BBBB") + text[middle + 4:]
    page.store.put_document(path, data)
    page.note({"damaged": path})


@scenario("shared record: a damaged record and a newer format")
def damaged_record(t):
    """Documents of the record changed or removed in the store: a part spoiled, a part gone,
    the head spoiled, a head from a newer version, a head that is not a head, the head gone,
    and everything gone. After each, the computer loads and saves, checks the record, and a
    new phone tries to load it."""
    page, desk = linked(t)
    t.learn("alg_001")
    note(t, "A note in the record.")
    desk.closing()
    head, parts, old_parts = documents_of(page)
    page.note({"head": head, "parts_in_use": parts, "parts_no_longer_named": old_parts})
    whole_part = copy.deepcopy(page.store.document(parts[0])["data"])

    # A part is damaged in the store: a phone loads what passes; the computer repairs it.
    spoil(page, parts[0])
    phone = phone_for(t, page)
    phone.next()
    if phone.home:
        t.use(phone.home, device=phone)
        t.run("status")
        t.run("sync", "status")
        note(t, "Written on the phone while a part is damaged.")
    t.use("Desk", device=desk)
    desk.start()
    t.ok("sync", "status")
    desk.begin(t.run("sync", "verify", carry=False))
    t.ok("sync", "status")
    second = phone_for(t, page, "second-phone")
    if second.home:
        t.use(second.home, device=second)
        t.run("status")
    # A chat cannot repair a part it does not hold.
    head, parts, old_parts = documents_of(page)
    spoil(page, parts[-1])
    third = phone_for(t, page, "third-phone")
    third.next()
    if third.home:
        t.use(third.home, device=third)
        third.begin(t.run("sync", "verify", carry=False))
    # A part is missing altogether, and a stray document lies beside the record.
    t.use("Desk", device=desk)
    desk.start()
    desk.begin(t.run("sync", "verify", carry=False))
    head, parts, old_parts = documents_of(page)
    page.store.remove_document(parts[0])
    page.note({"removed": parts[0]})
    page.store.put_document(head.rsplit("/", 1)[0] + "/sstraydoc001", {"left": "behind"})
    page.note({"added_a_stray_document": True})
    fourth = phone_for(t, page, "fourth-phone")
    desk.start()
    desk.begin(t.run("sync", "verify", carry=False))
    note(t, "Saved after the repair.")
    t.ok("sync", "status")

    # The head is from a newer version of Etta, then damaged, then not a head, then gone.
    good = copy.deepcopy(page.store.document(head)["data"])
    newer = copy.deepcopy(good)
    newer["etta"] = newer.get("etta", 1) + 5
    page.store.put_document(head, newer)
    page.note({"head_from_a_newer_version": head})
    desk.start()
    note(t, "Written while the head is from a newer version.")
    t.ok("sync", "status")
    t.ok("status")
    fifth = phone_for(t, page, "fifth-phone")
    page.store.put_document(head, good)
    spoil(page, head)
    desk.start()
    sixth = phone_for(t, page, "sixth-phone")
    page.store.put_document(head, {"something": "else"})
    page.note({"head_is_not_a_head": head})
    desk.start()
    seventh = phone_for(t, page, "seventh-phone")
    page.store.put_document(head, good)
    page.note({"head_put_back": head})
    desk.start()
    desk.check()
    t.ok("sync", "status")
    page.store.remove_document(head)
    page.note({"head_removed": head})
    desk.start()
    note(t, "Written while the head is gone from the store.")
    t.ok("sync", "status")
    eighth = phone_for(t, page, "eighth-phone")
    for path in sorted(page.store.documents()):
        page.store.remove_document(path)
    page.note({"every_document_removed": True})
    desk.start()
    note(t, "Written while the record is gone from the store.")
    desk.check()
    t.ok("sync", "status")
    ninth = phone_for(t, page, "ninth-phone")
    t.ok("doctor")


@scenario("shared record: a store with tight limits")
def tight_limits(t):
    """Study days against a store that takes few documents a call and small files: saves of
    several calls, a listing in pages, a listing that leaves a document out, a device whose
    calls are too small for the record's head, and a store that is full for two days and
    then has room again."""
    t.begin("Desk", profile={"name": "Ada"})
    learner = steady("Ada")
    test_out_of(t, "algebra")
    for n in range(0, 2):
        study_day(t, learner, n, hour=16, views=False)
    page = Page(t, store_bytes=400000, page_bytes=30000, call_documents=4, call_bytes=120000, file_bytes=100000)
    desk = page.device("computer", home=t.home)
    t.use("Desk", device=desk)
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--new", carry=False))
    t.ok("sync", "status")
    phone = page.device("phone", kind="chat", call_documents=3, call_bytes=60000, file_bytes=50000)
    phone.start(slug=page.slug, root=t.make_folder("phone-files"))
    if phone.home:
        t.use(phone.home, device=phone)
        t.ok("status")
        note(t, "From the phone, in small calls.")
        phone.closing()
    t.use("Desk", device=desk)
    t.day(2, hour=16)
    desk.start()
    for path in sorted(page.store.documents()):
        if "/p/s" in path:
            page.store.mark_too_large(path)
            page.note({"left_out_of_listings": path})
            break
    desk.start()
    desk.begin(t.run("sync", "verify", carry=False))
    late = page.device("late-phone", kind="chat")
    late.start(slug=page.slug, root=t.make_folder("late-files"))
    for path in sorted(page.store.documents()):
        page.store.mark_too_large(path, False)
    # A device whose calls take very little: even the record's head does not fit in one call.
    tiny = page.device("tiny-phone", kind="chat", call_documents=1, call_bytes=1500, file_bytes=1500)
    tiny.start(slug=page.slug, root=t.make_folder("tiny-files"))
    if tiny.home:
        t.use(tiny.home, device=tiny)
        t.run("status")
        note(t, "From a device whose calls take very little.")
        tiny.closing()
        t.run("sync", "status")
        t.run("sync", "sitting-file")
    t.use("Desk", device=desk)
    desk.start()
    # The store fills up: the folder goes on, and says what the record lacks.
    room = page.store.store_bytes
    page.store.store_bytes = page.store.usage()["bytes"] + 3000
    page.note({"store_now_takes_bytes": page.store.store_bytes})
    for n in range(2, 4):
        study_day(t, learner, n, hour=17, views=False)
        t.ok("sync", "status")
    desk.closing()
    t.run("sync", "sitting-file")
    desk.begin(t.run("sync", "verify", carry=False))
    page.store.store_bytes = room
    page.note({"store_now_takes_bytes": room})
    for n in range(4, 6):
        study_day(t, learner, n, hour=17, views=False)
        t.ok("sync", "status")
    t.ok("lesson", "done", "trig_001", "--notes-file", t.write("# Long notes\n" + "0123456789 abcdefghij\n" * 9000, "big.md"))
    t.ok("sync", "status")
    t.run("sync", "sitting-file")
    desk.closing()
    t.ok("status")
    t.ok("doctor")


@scenario("shared record: a device without lzma, and a record that keeps changing")
def no_lzma_and_kept_changing(t):
    """A device whose Python has no lzma module cannot read a record another device
    compressed with xz, but it can keep a record of its own (compressed with zlib), which
    every device reads. Then a load during which another device saves again and again."""
    page, desk = linked(t)
    t.learn("alg_001")
    desk.closing()
    small = page.device("small-phone", kind="chat")
    small.env = {"ETTA_LOCK_NO_LZMA": "1"}
    small.start(slug=page.slug, root=t.make_folder("small-phone-files"))
    if small.home:
        t.use(small.home, device=small)
        t.run("status", env=small.env)

    # A record made on the device without lzma.
    t.begin("Small", profile={"name": "Cy"})
    made = Page(t, slug="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
    maker = made.device("computer", home=t.home)
    maker.env = {"ETTA_LOCK_NO_LZMA": "1"}
    t.use("Small", device=None)
    maker.begin(t.ok("sync", "link", "--slug", made.slug, "--new", env=maker.env))
    t.ok("lesson", "start", "alg_001", env=maker.env)
    maker.carry(t.ok("lesson", "done", "alg_001", env=maker.env))
    maker.carry(t.ok("note", "--file", t.write({"text": "Saved with zlib."}), env=maker.env))
    maker.closing()
    reader = made.device("phone", kind="chat")
    reader.start(slug=made.slug, root=t.make_folder("reader-files"))
    if reader.home:
        t.use(reader.home, device=reader)
        t.ok("status")
        note(t, "Read and saved by a device that has lzma.")
        reader.closing()
    maker.start()
    t.use("Small", device=None)
    t.ok("status", env=maker.env)

    # A load during which the other device keeps saving: the computer reads the record's head,
    # and before each of its next reads the phone saves again, so what the computer reads never
    # agrees with the head it holds.
    busy = page.device("busy-phone", kind="chat")
    busy.start(slug=page.slug, root=t.make_folder("busy-files"))
    saves = [0]

    def another_save(step):
        if step.get("step") != "read" or saves[0] >= 12 or not busy.home:
            return
        saves[0] += 1
        desk.before_call = None
        t.use(busy.home, device=busy)
        note(t, "Saved by the phone while the computer was loading (%d)." % saves[0])
        t.use("Desk", device=desk)
        desk.before_call = another_save

    t.use("Desk", device=desk)
    desk.before_call = another_save
    desk.start()
    desk.before_call = None
    t.ok("status")
    t.ok("sync", "status")
    desk.start()
    t.ok("status")
    t.ok("doctor")


@scenario("shared record: begun in a chat, and exports brought onto it")
def begun_in_a_chat(t):
    """A new learner whose record starts in a chat with no folder: the working copy, the page,
    the link and the saves all use the chat's tools. Exports of the same learner that hold
    work the record lacks are then adopted with each of the three choices, and the chat's
    copy is unlinked both ways."""
    root = t.make_folder("chat-files")
    home = os.path.join(root, "etta-records", "new")
    page = Page(t)
    chat = page.device("chat", kind="chat", home=home)
    t.use(home, device=None)
    t.ok("init", "--utc-offset", 0, "--profile-file", t.write({"name": "Dee"}))
    t.ok("placement", "skip")
    t.ok("sync", "page")
    t.use(home, device=chat)
    chat.begin(t.ok("sync", "link", "--slug", page.slug, "--new", "--page-link", PAGE_LINK, "--surface", "chat",
                    carry=False))
    t.learn("alg_001")
    chat.closing()
    t.ok("sync", "status")
    rec = record_id(t)
    chat.begin(t.run("sync", "verify", "--surface", "chat", carry=False))
    # Copies of the working copy, without its link, that go on to study apart from the record.
    apart = {}
    for choice in ("combine", "keep-shared", "keep-folder"):
        apart[choice] = t.copy(t.home, t.box.path("apart-" + choice, "Etta"), "the scenario copied the working copy")
        t.remove(os.path.join(apart[choice], ".etta-sync"), "the scenario removed the copy's link")
    t.day(1)
    chat.start(slug=page.slug, root=root)
    t.use(chat.home, device=chat)
    t.learn("alg_002")
    for choice in ("combine", "keep-shared", "keep-folder"):
        t.use(apart[choice], device=None)
        t.learn("alg_002", marks=wrong(2))
        note(t, "Studied apart, to be adopted with %s." % choice)
        made = t.ok("export")
        carried = t.copy(os.path.join(apart[choice], *made.get("path", "exports/none.zip").split("/")),
                         t.box.path("carried", "export-%s.zip" % choice), "the learner carried the export over")
        t.use(chat.home, device=chat)
        chat.choice = None
        chat.begin(t.run("sync", "adopt", "--file", carried, "--surface", "chat", carry=False))      # the engine asks
        t.ok("status")
        t.run("sync", "adopt", "--file", carried, "--choose", "maybe", carry=False)
        chat.follow(t.run("sync", "adopt", "--file", carried, "--choose", choice, "--surface", "chat", carry=False))
        t.ok("status")
        t.ok("sync", "status")
        t.ok("mistakes")
    chat.closing()
    # Another learner's export is refused, and so is a file that is not an export.
    t.begin("Stranger", profile={"name": "Eve"})
    t.learn("alg_001")
    other = t.ok("export")
    other_path = t.inside(*other.get("path", "exports/none.zip").split("/"))
    t.use(chat.home, device=chat)
    t.run("sync", "adopt", "--file", other_path, carry=False)
    t.run("sync", "adopt", "--file", t.write({"not": "an export"}, "plain.json"), carry=False)
    # The chat's copy is unlinked, keeping the shared record; a second chat unlinks keeping its copy.
    note(t, "The last note before unlinking.")
    chat.begin(t.run("sync", "unlink", "--keep", "shared", "--surface", "chat", carry=False))
    t.use(chat.home, device=None)
    t.run("status")
    t.run("sync", "status")
    second = page.device("second-chat", kind="chat")
    second.start(slug=page.slug, root=t.make_folder("second-chat-files"), record=rec)
    if second.home:
        t.use(second.home, device=second)
        note(t, "Written in the second chat.")
        second.begin(t.run("sync", "unlink", "--keep", "folder", "--surface", "chat", carry=False))
        t.use(second.home, device=None)
        t.run("status")
        t.run("sync", "status")
        t.run("export")
