"""Error type shared by every Etta module.

Every failure the tutor can act on is raised as EttaError with a stable code,
a plain message and a `fix` line telling Claude what to do next. The CLI prints
it as {"ok": false, "code": ..., "message": ..., "fix": ...} and exits 2.
"""


class EttaError(Exception):
    def __init__(self, code, message, fix=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix

    def to_dict(self):
        out = {"ok": False, "code": self.code, "message": self.message}
        if self.fix:
            out["fix"] = self.fix
        return out
