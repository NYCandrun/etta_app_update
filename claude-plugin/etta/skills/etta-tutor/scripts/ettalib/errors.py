"""Error type shared by every Etta module.

Every failure the tutor can act on is raised as EttaError with a stable code,
a plain message and a `fix` line telling Claude what to do next. The CLI prints
it as {"ok": false, "code": ..., "message": ..., "fix": ...} and exits 2. A few
errors also carry `say`: words the tutor can give the learner as they are.

An EttaError is for what the tutor can act on, and only for that. A wrong argument handed
from one part of the engine to another raises a plain ValueError, which the command line
reports as E_INTERNAL: a bug. What a tutor writes is checked where it enters, so that it is
refused here and never gets that far.

The codes are written as text where they are raised. docs/design/REPLIES.md (section 6)
lists every one by what it is about and says what a fix line must be;
tests/test_instructions.py checks that list, and every code a table or a comparison in the
engine names, against the codes that are raised.
"""


class EttaError(Exception):
    def __init__(self, code, message, fix="", say=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix
        self.say = say

    def to_dict(self):
        out = {"ok": False, "code": self.code, "message": self.message}
        if self.fix:
            out["fix"] = self.fix
        if self.say:
            out["say"] = self.say
        return out
