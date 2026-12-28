"""The error for every failure the tutor can act on. The command line prints to_dict() and exits 2.

`fix` tells Claude what to do next; `say` is words the tutor can give the learner as they are.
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
