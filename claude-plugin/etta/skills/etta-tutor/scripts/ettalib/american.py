"""What counts as British English, and where a piece of text has any.

Etta is written in American English throughout. This module is the one definition of what is
British: spelling, wording and day-first dates. The engine uses it to refuse a quiz the tutor
wrote with British wording in it; the development tools use it to check every file, and they
also hold Etta's own files to a house style (HOUSE_STYLE, HOUSE_WORDING) that a quiz is not
held to.

A rule belongs here only if it can never fire on correct American mathematics or physics, because
the engine acts on it without reading the sentence. "In brackets" is not British when the sentence
is about a closed interval or a matrix, and "a full stop" is not punctuation when a car comes to
one, so neither is listed. Wording that depends on its context is left to the tutor, who is told
to write in American English and can read the sentence. `tests/test_american_english.py` holds
ordinary sentences that must stay accepted.

Spelling is matched inside names too, so `E_BAD_JUDGEMENT` and `judgements_for` are caught.
"""

import re

# Words that look British to the patterns below and are not: an HTML attribute, LaTeX commands,
# and names that are spelled this way in American writing too.
ALLOWED = ("labelledby", "mathsf", "mathscr", "square kilometre array",
           "cubic kilometre neutrino telescope", "encyclopaedia britannica", "fibre channel",
           "theory of colours")

# (British pattern, the American form). Matched without regard to case, anywhere in a word, and
# the tutor is told to write the word with the pattern swapped for the American form. So a
# pattern must be one that no American word holds: "diall" is inside "radially" and "maths"
# inside "polymaths", which is why a doubled letter counts only before an ending ("dialled",
# "dialling") and a whole word only when it stands alone.
# Lower case only (?-i:...) where the word is also part of a name: the "New General Catalogue",
# "Sydney Harbour", the shuttle "Endeavour", "Earl Grey", the "Rogers Centre", "Ford's Theatre",
# the "Labour Party", the "World Food Programme", "Sulphur Springs", "The Cincinnati Enquirer",
# the "Ministry of Defence".
SPELLING = [
    (r"(?-i:catalogue)", "catalog"),
    # Not before "s": "analyses", "paralyses" and "catalyses" are American plurals.
    (r"analyse(?!s)", "analyze"), (r"analysing", "analyzing"), (r"paralys(?=e(?!s)|ing)", "paralyz"),
    (r"catalys(?=e(?!s)|ing)", "catalyz"),
    (r"behaviour", "behavior"), (r"neighbour", "neighbor"), (r"colour", "color"),
    (r"favour", "favor"), (r"honour", "honor"), (r"(?-i:labour)", "labor"), (r"humour", "humor"),
    # "vapourise" is British twice over: the advice is "vaporize", not "vaporise".
    (r"vapouris(?=e|ed|es|ing|ation|ations|er|ers)", "vaporiz"), (r"vapour(?!is)", "vapor"),
    (r"rigour", "rigor"), (r"flavour", "flavor"), (r"rumour", "rumor"),
    (r"(?-i:harbour)", "harbor"), (r"(?-i:armour)", "armor"), (r"odour", "odor"),
    (r"(?-i:endeavour)", "endeavor"),
    # "labelled", "modelling", "traveller". Without the ending these are American words and
    # names: "radially", "equally", "totally", "cancellation", "labellum", "Marvell", "Jewell".
    (r"(cancel|label|model|travel|tunnel|spiral|signal|level|channel|total|fuel|dial|counsel"
     r"|marvel|jewel|equal)l(?=ed|ing|er(?!y))", r"\1"),
    (r"counsellor", "counselor"), (r"marvellous", "marvelous"), (r"jewellery", "jewelry"),
    (r"centimetre", "centimeter"), (r"kilometre", "kilometer"), (r"millimetre", "millimeter"),
    (r"nanometre", "nanometer"), (r"(?<![a-z])metre(?=s?(?![a-z]))", "meter"),
    (r"(?<![a-z])litre(?=s?(?![a-z]))", "liter"),
    (r"centred", "centered"), (r"centring", "centering"), (r"(?-i:centre)(?!d)", "center"),
    (r"(?-i:theatre)", "theater"), (r"(?<![a-z])fibre(?=s?(?![a-z]))", "fiber"), (r"calibre", "caliber"),
    (r"(?-i:defence)", "defense"), (r"offence", "offense"), (r"licence", "license"),
    (r"enrol(?!l)", "enroll"), (r"fulfil(?!l)", "fulfill"), (r"skilful", "skillful"),
    # At the start of a word or after a shade ("darkgrey"), and not "greyhound" or the "greylag"
    # goose, which are spelled this way in American English.
    (r"(?<![a-z])(?-i:((?:dark|light|slate|dim)*)grey)(?!hound|lag)", r"\1gray"),
    (r"judgement", "judgment"), (r"acknowledgement", "acknowledgment"),
    (r"learnt", "learned"), (r"misspelt", "misspelled"), (r"dreamt", "dreamed"),
    (r"(?<![a-z])maths(?![a-z])", "math"),
    (r"practis(?=e|ed|es|ing)", "practic"),
    (r"organis(?=e|ing|ation|able)", "organiz"), (r"optimis(?=e|ing|ation)", "optimiz"),
    (r"synthesis(?=e[ds]|ing)", "synthesiz"), (r"emphasis(?=e[ds]|ing)", "emphasiz"),
    (r"(normal|recogn|sanit|serial|summar|initial|capital|general|priorit|rational|token"
     r"|parameter|personal|notar|apolog|special|minim|maxim|categor|util|real|final|standard"
     r"|visual|memor|custom|local|central|stabil|character|critic|formal|symbol|author|random"
     r"|quant|polar|linear|digit|ion|magnet|crystall|diagonal|factor|familiar|synchron|harmon"
     r"|penal|vector|discret|regular|equal|neutral|external|internal|theor|hypothes|ideal"
     r"|material|modern|popular|subsid|vapor|energ|econom|privat|public|civil|fertil"
     r"|mobil|steril|social|commercial|legal|moral|natural|orthogonal|renormal"
     r"|global|centr|trivial|contextual|conceptual|actual|individual|italic|alphabet"
     r"|anonym|homogen|prior|secular|sensit|sympath|terror|union|urban|verbal|vocal)"
     r"is(?=e|ed|es|ing|ation|ations|er|ers|able)", r"\1iz"),
    (r"ageing", "aging"), (r"sceptic", "skeptic"), (r"artefact", "artifact"),
    (r"aluminium", "aluminum"), (r"(?-i:sulphur)", "sulfur"), (r"(?-i:programme)(?!r|d)", "program"),
    (r"whilst", "while"), (r"amongst", "among"), (r"focuss", "focus"), (r"mould", "mold"),
    # A word of its own: "a copper cent" is a coin.
    (r"(?<![a-z])per cent(?![a-z])", "percent"), (r"anticlockwise", "counterclockwise"),
    (r"aeroplane", "airplane"), (r"manoeuvre(?!d)", "maneuver"),
    (r"manoeuvr(?=ed|ing|ab)", "maneuver"),
    # Lower case: Tyre is a city, and the Plough is what the Big Dipper is called in Britain.
    (r"(?<![a-z])(?-i:tyre)(?=s?(?![a-z]))", "tire"), (r"(?<![a-z])(?-i:plough)", "plow"),
    # At the start of a word: the "exchequer" and "Chequamegon Bay" are American spellings.
    (r"(?<![a-z])cheque(?=s?(?![a-z])|book)", "check"), (r"(?<![a-z])(?-i:chequer)", "checker"),
    (r"(?-i:storeys)", "stories"), (r"(?-i:storey)(?!s)", "story"),
    (r"(?-i:enquir)", "inquir"), (r"encyclopaedia", "encyclopedia"),
    (r"mediaeval", "medieval"), (r"anaemi", "anemi"), (r"paediatric", "pediatric"),
]

# House style: each of these is correct American as well ("work backwards", "3 cups of spelt
# flour", "40 tons of rubbish", "the analogue of Coulomb's law"), so a quiz is never refused
# for one, but Etta's own files keep the other form. `problems_in` reports them unless told not to.
HOUSE_STYLE = [
    (r"analogue", "analog"),
    (r"afterwards", "afterward"), (r"backwards", "backward"), (r"towards", "toward"),
    (r"upwards", "upward"), (r"downwards", "downward"), (r"onwards", "onward"),
    (r"inwards", "inward"), (r"outwards", "outward"), (r"forwards(?![a-z])", "forward"),
    (r"(?<![a-z])spelt(?![a-z])", "spelled"), (r"(?<![a-z])rubbish(?![a-z])", "garbage or nonsense"),
]

# House style in wording, matched like WORDING. "She was working on paper all day" is correct
# American, so a quiz is never refused for it; Etta's own words to a learner say "work on paper".
HOUSE_WORDING = [
    (r"working on paper( is| was)? welcome", "work on paper"),
]

# The words above that count in lower case only are capitalized in names ("Rogers Centre",
# "Labour Party"), but also at the start of a sentence or a heading ("Centre of mass",
# "Sulphur burns with a blue flame"). There the British spelling still counts when a
# lower-case word follows, which a name's next word is not ("Centre Pompidou").
SENTENCE_START = {"Centre": "Center", "Theatre": "Theater", "Labour": "Labor",
                  "Programme": "Program", "Sulphur": "Sulfur", "Catalogue": "Catalog",
                  "Defence": "Defense"}

# (British wording, the American wording). Matched as whole words, without regard to case.
# Left out on purpose, because each is also correct American mathematics, physics or plain usage:
# "in brackets" (square brackets), "trapezium" (a different shape in American usage, and a star
# cluster), "a full stop", "straight away from", "carried on", "A level curve", "the working
# fluid", "autumn", "timetable", "fortnight", "holidays", "in future lessons", "different to an
# observer", "shall I", "one-off", "revise for", "queue up" (jobs and packets do), and "work" or
# a "question" being "marked" (work is a quantity that a diagram marks W, and a question can be
# marked with a star).
#
# Several phrases are British only in some sentences, so each counts only with what follows it.
# "Show your working." is British; "her working for 6 hours", "his working out 3 days a week"
# and "the working and reference electrodes" are not.
_AFTER_WORKING = r"(?= (to|is|was|shows?|here|below|above|so|if)\b|[.,;:!?)]|$)"
# The same noun without "your": "show all working", "a line of working", "units and working
# included", "full working". Each counts only where a clause ends or one of a few plain words
# follows: "show working pressures", "the line of working people", "units and working fluids"
# and "a full working day" have a noun after them.
_WORK_SHOWN = r"(?= (included|shown)\b|[.,;:!?)]|$)"
_CLAUSE_END = r"(?=[.,;:!?)]|$)"
# "Full marks for a correct setup" and "half marks on question 10" give credit. "The top marks
# the highest point" has a verb, and "the half marks on the ruler" are marks.
_AFTER_MARKS = r"(?= (for|if|when|on (questions?|problems?|parts?))\b|[.,;:!?)]|$)"
# "Answers are marked against the rubric" is grading. "The answer is marked on the number line",
# "the answers are marked A through D" and "the test is marked by a flag" are not.
_HOW_MARKED = r"against|out of|automatically|by hand"
_BE = r"(get|gets|is|are|was|were|will be|be)"
WORDING = [
    (r"pass mark", "passing score"), (r"pass marks" + _AFTER_MARKS, "passing score"),
    (r"part marks" + _AFTER_MARKS, "partial credit"), (r"half marks" + _AFTER_MARKS, "half credit"),
    (r"full marks" + _AFTER_MARKS, "full credit"), (r"top marks" + _AFTER_MARKS, "a top score"),
    (r"mark(ing)? schemes?", "rubric"), (r"at the weekend", "on the weekend"),
    (r"at weekends", "on weekends"), (r"in future(?=[.,;:!?]|$)", "in the future"),
    (r"shan't", "won't"), (r"GCSEs?", "an American exam"),
    # The exams, not "an A-level answer", "vitamin A levels" or "curve A levels off".
    (r"(?-i:A-levels)", "an American exam"),
    (r"(?-i:A-level)(?= (exams?|papers?|syllabus|physics|chemistry|maths?|mathematics)\b)", "an American exam"),
    (r"(your|their|my|his|her|do|doing|take|taking|sit|sitting|two|three|four) (?-i:A levels)"
     r"(?! (off|out|up)\b)", "an American exam"),
    (r"sixth form(er|ers| college)", "high school"),
    (r"(show|shows|showing|showed|check|checks|checking|see) ((all|any|some) (of )?)?(your|their|the|my|his|her) "
     r"working( out)?" + _AFTER_WORKING, "show your work"),
    (r"(show|shows|showing|showed) ((all|any|some|no|full|more|clear) )?working( out)?"
     + r"(?= (to|is|was|here|below|above|so|if|for|in)\b|[.;:!?)]|$)", "show your work"),
    (r"lines? of working" + _AFTER_WORKING, "a line of work"),
    (r"(units?|steps|answers?) and working" + _WORK_SHOWN, "units and work"),
    (r"(with|without|no) working (shown|included)", "with the work shown"),
    (r"(right|correct|full|handwritten|rough) working" + _AFTER_WORKING, "work, or the steps"),
    (r"with the working" + _AFTER_WORKING, "with the work shown"),
    # Not "have a go-kart race", "have a go/no-go decision" or "at University of Michigan".
    (r"have a go(?= at\b|[.,;!?)]|$)", "try"),
    (r"(?-i:[Aa]t university)(?= (is|was|are|were|in|she|he|they|I|we|you|who)\b|[.,;:!?)]|$)", "in college"),
    (r"round brackets", "parentheses"),
    (r"(?<!\\)surds?", "radical"), (r"noughts?", "zero"), (r"(?-i:zed)", "zee"),
    (r"quiz to mark", "quiz to grade"), (r"ready to be marked" + _CLAUSE_END, "ready to be graded"),
    (r"(my|your|their|his|her) (own )?working" + _AFTER_WORKING, "my work, your work"),
    (r"(quiz|quizzes) %s marked(?= (%s|when|once|after|before)\b|[.,;:!?)]|$)" % (_BE, _HOW_MARKED), "graded"),
    (r"(answers?|tests?) %s marked(?= (%s)\b)" % (_BE, _HOW_MARKED), "graded"),
    # Grading is what is done to a quiz or to a written answer. "To mark the test point", "to
    # mark your answers on the answer sheet" and "we mark the answer on the number line" are not.
    (r"(I|we|I'll|we'll|to) mark (a|an|the|your|each|every) "
     r"((written |free[- ]response )(answers?|quiz|quizzes|tests?)|quiz|quizzes)"
     r"(?! (wrong|right|as|correct|incorrect|with|done|complete)\b)", "grade"),
]

MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December"
          "|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")
# "21 December" and "21st of December": the American order is "December 21". "The 4th of July"
# is the holiday. A plain number before a month is a date only when the clause ends there, or a
# year, a time or one of a few plain words follows: "In week 3 April sold 12 cars" has a count
# and a name, and "Dec +41" is a declination.
DAY_FIRST = re.compile(
    r"\b(?!4th of July\b)\d{1,2}(?:st|nd|rd|th) (?:of )?(?:%(months)s)\b"
    r"|\b\d{1,2} (?:%(months)s)\b"
    r"(?= \d{4}\b| \d{1,2}:\d| (the|a|an|to|until|through|we|you|it|there)\b|[.,;:!?)]|$)"
    % {"months": MONTHS})

_SPELLING = [(re.compile(pattern, re.I), better) for pattern, better in SPELLING]
_HOUSE_STYLE = [(re.compile(pattern, re.I), better) for pattern, better in HOUSE_STYLE]
_WORDING = [(re.compile(r"(?<![A-Za-z])(?:%s)(?![A-Za-z])" % pattern, re.I), better) for pattern, better in WORDING]
_HOUSE_WORDING = [(re.compile(r"(?<![A-Za-z])(?:%s)(?![A-Za-z])" % pattern, re.I), better)
                  for pattern, better in HOUSE_WORDING]
_ALLOWED = re.compile("|".join(ALLOWED), re.I)
_SENTENCE_START = re.compile(r"(?:^|[.!?:]\s)[^A-Za-z]{0,4}(%s)(s?)(?= [a-z])" % "|".join(SENTENCE_START))


def problems_in(text, house_style=True):
    """[(line number, what was found, what to use instead)] for one piece of text.

    `house_style` adds the HOUSE_STYLE and HOUSE_WORDING forms, for Etta's own files. The
    engine leaves them out when it reads a quiz the tutor wrote."""
    spelling = _SPELLING + _HOUSE_STYLE if house_style else _SPELLING
    wording = _WORDING + _HOUSE_WORDING if house_style else _WORDING
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        line = _ALLOWED.sub(" ", line)
        for pattern, better in spelling:
            for match in pattern.finditer(line):
                word = _word_around(line, match)
                found.append((number, word, _american(word, pattern, better)))
        for pattern, better in wording:
            for match in pattern.finditer(line):
                found.append((number, match.group(0), better))
        for match in _SENTENCE_START.finditer(line):
            found.append((number, match.group(1) + match.group(2),
                          SENTENCE_START[match.group(1)] + match.group(2)))
        for match in DAY_FIRST.finditer(line):
            found.append((number, match.group(0), "the month first, as in \"December 21\""))
    return found


def _american(word, pattern, better):
    """The American spelling of `word`, in the same letter case."""
    def swap(match):
        new, old = match.expand(better), match.group(0)
        if old.isupper():
            return new.upper()
        return new[:1].upper() + new[1:] if old[:1].isupper() else new
    return pattern.sub(swap, word)


def _word_around(line, match):
    start, end = match.start(), match.end()
    while start > 0 and (line[start - 1].isalpha() or line[start - 1] == "_"):
        start -= 1
    while end < len(line) and (line[end].isalpha() or line[end] == "_"):
        end += 1
    return line[start:end]


def american_forms(texts, limit=4):
    """What to write instead, for up to `limit` distinct problems in several pieces of text
    the tutor wrote (a quiz, so the house style is not asked of it).
    Only the American forms are given: the words to change are the writer's own, and a reply
    that repeated them would put them in front of the tutor a second time."""
    use = []
    for text in texts:
        if not isinstance(text, str):
            continue
        for _line, _found, better in problems_in(text, house_style=False):
            if better not in use:
                use.append(better)
    return use[:limit]
