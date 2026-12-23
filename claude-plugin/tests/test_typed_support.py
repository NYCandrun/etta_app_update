"""Holding a value to a class of ettalib/typed.py (no tests of its own).

The classes of typed.py are annotations: the engine never checks a value against them. The
tests do, with `problems`, so that a field the engine starts to write, stops writing or
writes as another kind of value fails a test until typed.py says the same.

    problems(record, typed.QuizRecord)      [] when the value fits, else plain sentences
    quiz_problems(home)                     the same for every quiz record, the quiz in
                                            progress and every quiz event of a learner's folder;
                                            a quiz event of a type with no declared payload is
                                            a problem too
    ArgumentWatch()                         the same for every argument a function of the
                                            annotated modules declares with a class of typed.py,
                                            at each call made while the watch is on

What is checked: a field the class does not name; a value of the wrong kind (true and
false are not numbers; a whole number passes where a number is asked for); and a field
that is always there and is missing. That last check needs Python 3.9 or later: on 3.8 a
class does not keep which of its fields may be missing, so there it is left out and the
other two are made.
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

# The modules whose functions declare their arguments with the classes of typed.py. replay.py
# is the reader among them (C433): it declares what it reads of a quiz, and no more.
ANNOTATED = (quizflow, quizlog, quizschema, grading, store, replay)

# The events of a quiz that typed.py does not declare, each with where its payload is
# declared instead. Nothing else is left out: quiz_problems reports a quiz event that is
# neither in PAYLOADS nor here.
DECLARED_ELSEWHERE = {
    "placement": "the placement module's event, with no quiz id: its payload is the placement the state "
                 "holds (PLACEMENT in shape.py)",
}

# The quiz events whose payload typed.py declares, by the event's type.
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
    """The fields of a TypedDict class that are always there, or None where this Python
    cannot say (3.8)."""
    return getattr(kind, "__required_keys__", None)


def problems(value, kind, where="it"):
    """Plain sentences, one for each way `value` does not fit `kind` (a class of typed.py or
    any annotation built from the kinds that module uses): [] when it fits."""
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
    """{field: declaration} of a class of typed.py, worked out once for each class."""
    if kind not in _kept:
        _kept[kind] = typing.get_type_hints(kind)
    return _kept[kind]


def _named(kind):
    return kind.__name__ if isinstance(kind, type) else str(kind).replace("typing.", "")


def _shown(value):
    text = json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= 60 else text[:59] + "\u2026"


def quiz_problems(home):
    """Every way the quiz files and quiz events of a learner's folder do not fit typed.py:
    each quiz record, the quiz in progress when there is one (with the questions sealed in
    it), and the payload of every quiz event. [] when all of it fits."""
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
            # C427: such an event was passed over, so three real ones were never checked.
            found.append("event %s is a %s, a quiz event whose payload ettalib/typed.py does not declare: "
                         "declare it there and name the class in PAYLOADS (tests/test_typed_support.py)"
                         % (event.get("seq"), event.get("type")))
    return found


def is_quiz_event(event):
    """Whether a history event is a quiz's: its type says so ("quiz_...", "testout_..."), or
    its payload names a quiz ("quiz_id")."""
    kind, payload = event.get("type"), event.get("payload")
    return (isinstance(kind, str) and kind.startswith(("quiz_", "testout_"))
            or isinstance(payload, dict) and "quiz_id" in payload)


# --- the arguments of the annotated functions ----------------------------------------------

def declared_arguments():
    """[(module, the function's name, the function, {argument: declaration})] for every
    function of the ANNOTATED modules that declares an argument, or what it returns (under
    "return"), with a class of typed.py."""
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
    """While it is on, every call of a function of the ANNOTATED modules has each argument
    that is declared with a class of typed.py held to its declaration as the call is made,
    and what the function returns held to the declaration of that.

        with ArgumentWatch() as watch:
            ...                             commands, quizzes
        watch.found                         [] when everything fitted, else plain sentences,
                                            each said once however often it was seen
        watch.checked, watch.functions      how many values were held, of which functions

    The saved files and the events say nothing of this: a function may be handed a table
    that is not yet what its declaration promises (a quiz record before it has its score)
    and still write a file that fits.

    HOW: while the watch is on, each such function stands in its module behind a wrapper
    that looks at the values and passes them on untouched; `stop` puts the functions back.
    (A hook on every call of the process, sys.setprofile, sees the same calls and made a
    learner's six weeks take four times as long.)

    WHAT IT DOES NOT CHECK:

    - a table a function changes after it was called and before it returns;
    - a function no watched command reaches, a value no watched command gives it, and an
      argument left to its default;
    - a method of a class: only the functions of a module are put behind the wrapper. The
      five modules of the quiz have none that declares a class of typed.py; replay.py has
      most of its declarations on the methods of its _Replay class, so of the replay only
      `_quiz_payload` and `_same_questions` are watched;
    - a call made through a reference to the function that was taken before the watch began
      (a table of functions, a default argument, `from module import name`). The engine
      holds none to these functions today: they are called by name, through their module;
    - what an alias of typed.py that stands for "any table" admits (PartialRecord): by
      its nature everything fits it;
    - on Python 3.8, a field that is missing (`always` above): there only an undeclared
      field or a value of the wrong kind is found.
    """

    def __init__(self):
        self.found = []
        self.checked = 0
        self.functions = set()
        self._replaced = []         # (module, name, the function itself), in the order replaced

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
        """`function` behind a wrapper that holds its declared values and changes nothing."""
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
