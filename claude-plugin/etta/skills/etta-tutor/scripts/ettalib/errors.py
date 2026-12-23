"""The error type shared by every Etta module.

Every failure the tutor can act on is raised as EttaError. The command line prints it (to_dict) and
exits 2: `fix` tells Claude what to do next, and `say`, on a few errors, is words the tutor can give
the learner as they are.

A wrong argument handed from one part of the engine to another is a bug: it raises a plain
ValueError, which the command line reports as E_INTERNAL.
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
