"""The shared record: the smallest complete scenario."""

from lockkit.play import scenario
from lockkit.syncplay import Page


@scenario("shared record smoke")
def shared_record_smoke(t):
    """A folder linked to a new record, a lesson saved from it, and a phone chat that loads it."""
    t.begin("Desk", profile={"name": "Ada"})
    page = Page(t)
    desk = page.device("computer", home=t.home)
    t.use("Desk", device=desk)
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--new", "--surface", "code", carry=False))
    t.ok("sync", "status")
    t.learn("alg_001")
    t.ok("note", "--file", t.write({"text": "Likes vectors."}))
    desk.closing()
    t.ok("status")
    phone = page.device("phone", kind="chat", choose="Ada")
    t.day(1)
    phone.start(slug=page.slug, root=t.make_folder("phone-files"))
    t.use(phone.home, device=phone)
    t.ok("status")
    t.review("alg_001")
    phone.closing()
    t.day(2)
    t.use("Desk", device=desk)
    desk.start()
    t.ok("status")
    t.ok("sync", "status")
