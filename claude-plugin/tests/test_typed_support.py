"""Holding a value to a class of ettalib/typed.py (no tests of its own).

The classes of typed.py are annotations: the engine never checks a value against them. The
tests do, with `problems`, so that a field the engine starts to write, stops writing or
writes as another kind of value fails a test until typed.py says the same.

    problems(record, typed.QuizRecord)      [] when the value fits, else plain sentences
    quiz_problems(home)                     the same for every quiz record, the quiz in
                                            progress and every quiz event of a learner's folder

What is checked: a field the class does not name; a value of the wrong kind (true and
false are not numbers; a whole number passes where a number is asked for); and a field
that is always there and is missing. That last check needs Python 3.9 or later: on 3.8 a
class does not keep which of its fields may be missing, so there it is left out and the
other two are made.
"""

import json
import os
import sys
import typing

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import store, typed  # noqa: E402

# The quiz events whose payload typed.py declares, by the event's type.
PAYLOADS = {
    "quiz_new": typed.QuizNewPayload,
    "quiz_submit": typed.QuizSubmitPayload,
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
        fields = typing.get_type_hints(kind)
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
    return found
