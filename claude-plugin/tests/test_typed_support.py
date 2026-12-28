"""Checks a value against a class of ettalib/typed.py, which the engine itself never does.

On Python 3.8 a missing field is not found: there a class does not keep which of its fields may be missing.
"""

import functools
import inspect
import json
import os
import sys
import typing

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import grading, quizflow, quizlog, quizschema, replay, store, typed  # noqa: E402

ANNOTATED = (quizflow, quizlog, quizschema, grading, store, replay)

# The quiz events typed.py does not declare, with where each is declared instead.
DECLARED_ELSEWHERE = {
    "placement": "the placement module's event, with no quiz id: its payload is the placement the state "
                 "holds (PLACEMENT in shape.py)",
}

PAYLOADS = {
    "quiz_new": typed.QuizNewPayload,
    "quiz_save": typed.QuizSavePayload,
    "quiz_submit": typed.QuizSubmitPayload,
    "quiz_discard": typed.QuizDroppedPayload,
    "quiz_expired": typed.QuizDroppedPayload,
    "quiz_record": typed.GradedPayload,
    "testout_failed": typed.GradedPayload,
    "quiz_amend": typed.GradedPayload,
    "quiz_relabel": typed.RelabelPayload,
}


def is_typed_dict(kind):
    return isinstance(kind, type) and issubclass(kind, dict) and hasattr(kind, "__total__")


def always(kind):
    """The fields of a TypedDict class that are always there, or None on Python 3.8, which cannot say."""
    return getattr(kind, "__required_keys__", None)


def problems(value, kind, where="it"):
    """One sentence for each way `value` does not fit `kind` (a class of typed.py or an annotation built from
    them): [] when it fits."""
    found = []
    _check(value, kind, where, found)
    return found


def _check(value, kind, where, found):
    if kind is typing.Any:
        return
    origin = typing.get_origin(kind)
    if origin is typing.Union:
        fits = [arm for arm in typing.get_args(kind) if not problems(value, arm, where)]
        if not fits:
            found.append("%s is %s, which fits none of %s" % (where, _shown(value), _named(kind)))
        return
    if origin is list:
        if not isinstance(value, list):
            found.append("%s is %s, not a list" % (where, _shown(value)))
            return
        (entry,) = typing.get_args(kind)
        for position, item in enumerate(value):
            _check(item, entry, "%s[%d]" % (where, position), found)
        return
    if origin is tuple:
        held = typing.get_args(kind)
        if not isinstance(value, tuple) or len(value) != len(held):
            found.append("%s is %s, not a tuple of %d" % (where, _shown(value), len(held)))
            return
        for position, (item, entry) in enumerate(zip(value, held)):
            _check(item, entry, "%s[%d]" % (where, position), found)
        return
    if origin is dict:
        if not isinstance(value, dict):
            found.append("%s is %s, not a table" % (where, _shown(value)))
            return
        _name, held = typing.get_args(kind)
        for name, item in value.items():
            if not isinstance(name, str):
                found.append("%s has a name that is not text: %r" % (where, name))
            _check(item, held, "%s.%s" % (where, name), found)
        return
    if is_typed_dict(kind):
        if not isinstance(value, dict):
            found.append("%s is %s, not a %s" % (where, _shown(value), kind.__name__))
            return
        fields = _fields(kind)
        for name in value:
            if name not in fields:
                found.append("%s.%s is a field %s does not declare" % (where, name, kind.__name__))
        for name in sorted(always(kind) or ()):
            if name not in value:
                found.append("%s.%s is missing, and a %s always has it" % (where, name, kind.__name__))
        for name, held in fields.items():
            if name in value:
                _check(value[name], held, "%s.%s" % (where, name), found)
        return
    if kind is type(None):
        fits = value is None
    elif kind is bool:
        fits = isinstance(value, bool)
    elif kind is int:
        fits = isinstance(value, int) and not isinstance(value, bool)
    elif kind is float:
        fits = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif kind is str:
        fits = isinstance(value, str)
    else:
        raise ValueError("problems() does not read the kind %r (at %s)" % (kind, where))
    if not fits:
        found.append("%s is %s, not %s" % (where, _shown(value), _named(kind)))


def _fields(kind, _kept={}):
    if kind not in _kept:
        _kept[kind] = typing.get_type_hints(kind)
    return _kept[kind]


def _named(kind):
    return kind.__name__ if isinstance(kind, type) else str(kind).replace("typing.", "")


def _shown(value):
    text = json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= 60 else text[:59] + "\u2026"


def quiz_problems(home):
    """`problems` for a learner's folder: each quiz record, the quiz in progress, and every quiz event's payload."""
    found = []
    quizzes = os.path.join(home, "quizzes")
    for base, _folders, names in sorted(os.walk(quizzes)):
        for name in sorted(names):
            if name.endswith(".json"):
                with open(os.path.join(base, name), encoding="utf-8") as handle:
                    found += problems(json.load(handle), typed.QuizRecord, name)
    pending = os.path.join(home, "pending", "quiz.json")
    if os.path.exists(pending):
        with open(pending, encoding="utf-8") as handle:
            held = json.load(handle)
        found += problems(held, typed.PendingQuiz, "pending/quiz.json")
        if isinstance(held.get("sealed"), str):
            found += problems(store.unseal(held["sealed"]), typing.List[typed.Question], "the sealed questions")
        if isinstance(held.get("objective"), str):
            found += problems(store.unseal(held["objective"]),
                              typing.Dict[str, typing.Optional[typed.KeyedResult]], "the sealed objective")
    for event in store.iter_events(home):
        kind = PAYLOADS.get(event.get("type"))
        if kind is not None:
            found += problems(event.get("payload"), kind, "the payload of event %s (%s)"
                              % (event.get("seq"), event.get("type")))
        elif is_quiz_event(event) and event.get("type") not in DECLARED_ELSEWHERE:
            found.append("event %s is a %s, a quiz event whose payload ettalib/typed.py does not declare: "
                         "declare it there and name the class in PAYLOADS (tests/test_typed_support.py)"
                         % (event.get("seq"), event.get("type")))
    return found


def is_quiz_event(event):
    kind, payload = event.get("type"), event.get("payload")
    return (isinstance(kind, str) and kind.startswith(("quiz_", "testout_"))
            or isinstance(payload, dict) and "quiz_id" in payload)


# --- the arguments of the annotated functions ----------------------------------------------

def declared_arguments():
    """[(module, function name, function, {argument: declaration})] for every function of the ANNOTATED modules
    that uses a class of typed.py. What it returns is declared under "return"."""
    found = []
    for module in ANNOTATED:
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if function.__module__ != module.__name__:
                continue
            declared = {argument: kind for argument, kind in typing.get_type_hints(function).items()
                        if typed.__name__ in str(kind)}
            if declared:
                found.append((module, name, function, declared))
    return found


class ArgumentWatch:
    """While it is on, checks each declared argument and return value of the ANNOTATED modules' functions at
    every call.

        with ArgumentWatch() as watch:
            ...                             commands, quizzes
        watch.found                         the faults, each said once ([]: everything fitted)
        watch.checked, watch.functions      how many values were checked, of which functions

    Not seen: methods of a class, an argument left to its default, and calls through a reference taken before
    the watch began.
    """

    def __init__(self):
        self.found = []
        self.checked = 0
        self.functions = set()
        self._replaced = []         # (module, name, the function itself)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.stop()

    def start(self):
        for module, name, function, declared in declared_arguments():
            setattr(module, name, self._watched(module, name, function, declared))
            self._replaced.append((module, name, function))

    def stop(self):
        while self._replaced:
            module, name, function = self._replaced.pop()
            setattr(module, name, function)

    def _watched(self, module, name, function, declared):
        known = "%s.%s" % (module.__name__.rsplit(".", 1)[-1], name)
        signature = inspect.signature(function)
        arguments = [(argument, kind) for argument, kind in declared.items() if argument != "return"]
        returns = None if inspect.isgeneratorfunction(function) else declared.get("return")

        @functools.wraps(function)
        def watched(*args, **kwargs):
            given = signature.bind(*args, **kwargs).arguments
            for argument, kind in arguments:
                if argument in given:
                    self._hold(known, given[argument], kind, "%s(%s)" % (known, argument))
            value = function(*args, **kwargs)
            if returns is not None:
                self._hold(known, value, returns, "what %s returns" % known)
            return value
        return watched

    def _hold(self, name, value, kind, where):
        self.functions.add(name)
        self.checked += 1
        for sentence in problems(value, kind, where):
            if sentence not in self.found:
                self.found.append(sentence)
