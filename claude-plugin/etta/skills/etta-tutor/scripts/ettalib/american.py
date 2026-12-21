"""What counts as British English, and where a piece of text has any.

Etta is written in American English throughout. This module is the one definition of what is
British: spelling, wording and day-first dates. The engine uses it to refuse a quiz the tutor
wrote with British wording in it; the development tools use it to check every file.

Spelling is matched inside names too, so `E_BAD_JUDGEMENT` and `judgements_for` are caught.
"""

import re

# Words that look British to the patterns below and are not: an HTML attribute and LaTeX commands.
ALLOWED = ("labelledby", "mathsf", "mathscr")

# (British pattern, the American form). Matched without regard to case, anywhere in a word.
SPELLING = [
    (r"afterwards", "afterward"), (r"backwards", "backward"), (r"towards", "toward"),
    (r"upwards", "upward"), (r"downwards", "downward"), (r"onwards", "onward"),
    (r"inwards", "inward"), (r"outwards", "outward"), (r"forwards(?![a-z])", "forward"),
    (r"analogue", "analog"), (r"catalogue", "catalog"),
    (r"analyse(?!s)", "analyze"), (r"analysing", "analyzing"), (r"paralys", "paralyz"),
    (r"catalys(?=e|ing)", "catalyz"),
    (r"behaviour", "behavior"), (r"neighbour", "neighbor"), (r"colour", "color"),
    (r"favour", "favor"), (r"honour", "honor"), (r"labour", "labor"), (r"humour", "humor"),
    (r"vapour", "vapor"), (r"rigour", "rigor"), (r"flavour", "flavor"), (r"rumour", "rumor"),
    (r"harbour", "harbor"), (r"armour", "armor"), (r"odour", "odor"), (r"endeavour", "endeavor"),
    (r"cancell(?=ed|ing)", "cancel"), (r"labell", "label"), (r"modell", "model"),
    (r"travell", "travel"), (r"tunnell", "tunnel"), (r"spirall", "spiral"), (r"signall", "signal"),
    (r"levell", "level"), (r"channell", "channel"), (r"totall(?=ed|ing)", "total"),
    (r"fuell", "fuel"), (r"diall", "dial"), (r"counsell", "counsel"), (r"marvell", "marvel"),
    (r"jewell", "jewel"), (r"equall(?=ed|ing)", "equal"),
    (r"centimetre", "centimeter"), (r"kilometre", "kilometer"), (r"millimetre", "millimeter"),
    (r"nanometre", "nanometer"), (r"(?<![a-z])metres?(?![a-z])", "meter"),
    (r"(?<![a-z])litres?(?![a-z])", "liter"),
    (r"centred", "centered"), (r"centring", "centering"), (r"centre", "center"),
    (r"theatre", "theater"), (r"(?<![a-z])fibres?(?![a-z])", "fiber"), (r"calibre", "caliber"),
    (r"defence", "defense"), (r"offence", "offense"), (r"licence", "license"),
    (r"enrol(?!l)", "enroll"), (r"fulfil(?!l)", "fulfill"), (r"skilful", "skillful"),
    (r"grey", "gray"), (r"judgement", "judgment"), (r"acknowledgement", "acknowledgment"),
    (r"learnt", "learned"), (r"misspelt", "misspelled"), (r"(?<![a-z])spelt(?![a-z])", "spelled"),
    (r"dreamt", "dreamed"),
    (r"maths(?![a-z])", "math"),
    (r"practis(?=e|ed|es|ing)", "practic"),
    (r"organis(?!m)", "organiz"), (r"optimis(?=e|ing|ation)", "optimiz"),
    (r"synthesis(?=e[ds]|ing)", "synthesiz"), (r"emphasis(?=e[ds]|ing)", "emphasiz"),
    (r"(normal|recogn|sanit|serial|summar|initial|capital|general|priorit|rational|token"
     r"|parameter|personal|notar|apolog|special|minim|maxim|categor|util|real|final|standard"
     r"|visual|memor|custom|local|central|stabil|character|critic|formal|symbol|author|random"
     r"|quant|polar|linear|digit|ion|magnet|crystall|diagonal|factor|familiar|synchron|harmon"
     r"|penal|vector|discret|regular|equal|neutral|external|internal|theor|hypothes|ideal"
     r"|material|modern|popular|subsid|vapor|energ|econom|privat|public|memor|civil|fertil"
     r"|mobil|steril|social|commercial|legal|moral|natural|neutral|orthogonal|renormal"
     r"|linear|global|centr|trivial|contextual|conceptual|actual|individual|italic|alphabet"
     r"|anonym|homogen|prior|secular|sensit|sympath|terror|union|urban|verbal|vocal)"
     r"is(?=e|ed|es|ing|ation|ations|er|ers|able)", r"\1iz"),
    (r"ageing", "aging"), (r"sceptic", "skeptic"), (r"artefact", "artifact"),
    (r"aluminium", "aluminum"), (r"sulphur", "sulfur"), (r"programme(?!r|d)", "program"),
    (r"whilst", "while"), (r"amongst", "among"), (r"focuss", "focus"), (r"mould", "mold"),
    (r"per cent(?![a-z])", "percent"), (r"anticlockwise", "counterclockwise"),
    (r"aeroplane", "airplane"), (r"manoeuvre", "maneuver"), (r"(?<![a-z])tyres?(?![a-z])", "tire"),
    (r"cheque", "check"), (r"(?<![a-z])plough", "plow"), (r"(?<![a-z])cosy", "cozy"),
    (r"storey", "story"), (r"enquir", "inquir"), (r"encyclopaedia", "encyclopedia"),
    (r"mediaeval", "medieval"), (r"anaemi", "anemi"), (r"paediatric", "pediatric"),
]

# (British wording, the American wording). Matched as whole words, without regard to case.
WORDING = [
    (r"pass marks?", "passing score"), (r"part marks?", "partial credit"),
    (r"half marks", "half credit"), (r"full marks", "full credit"), (r"top marks", "a top score"),
    (r"mark(ing)? schemes?", "rubric"), (r"straight away", "right away"), (r"full stops?", "period"),
    (r"carr(y|ies|ying|ied) on", "continue"), (r"at the weekend", "on the weekend"),
    (r"at weekends", "on weekends"), (r"in future", "in the future"), (r"one-off", "one-time"),
    (r"different to", "different from"), (r"shall I", "should I"), (r"shan't", "won't"),
    (r"fortnight(ly)?", "two weeks"), (r"autumn", "fall"), (r"GCSEs?", "an American exam"),
    (r"(?-i:A[- ]levels?)", "an American exam"), (r"sixth form", "high school"),
    (r"(show|shows|showing|showed|check|checks|checking|see) (your|their|the|my|his|her) working",
     "show your work"),
    (r"with the working", "with the work shown"),
    (r"revis(e|ing) for", "study for"), (r"have a go", "try"), (r"timetables?", "schedule"),
    (r"at university", "in college"), (r"round brackets", "parentheses"),
    (r"in brackets", "in parentheses"), (r"surds?", "radical"), (r"trapeziums?", "trapezoid"),
    (r"noughts?", "zero"), (r"zed", "zee"), (r"rubbish", "garbage or nonsense"),
    (r"whilst", "while"), (r"queue(d|s|ing)? up", "line up"), (r"holidays", "vacation"),
    (r"to mark (it|them|the quiz|the answers?|your)", "to grade"),
    (r"quiz to mark", "quiz to grade"), (r"ready to be marked", "ready to be graded"),
    (r"(my|your|their|his|her) working(?= (to|for|is|was|and|shows?|out|here|below|above|so|if)\b|[.,;:!?)])",
     "my work, your work"),
    (r"(quiz|quizzes|answers?|work|tests?) (get|gets|is|are|was|were|will be|be) marked(?! (wrong|right|as|correct|incorrect|with|in_|`))",
     "graded"),
    (r"(I|we|I'll|we'll|to) mark (a|an|the|your|each|every) (written |free[- ]response )?(answers?|quiz|quizzes|work|tests?|questions?)(?! (wrong|right|as|correct|incorrect))",
     "grade"),
]

MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December"
          "|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")
# "21 December" and "21st of December": the American order is "December 21".
DAY_FIRST = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)? (?:of )?(?:%s)\b(?! \d{1,2}\b(?!:))" % MONTHS)

_SPELLING = [(re.compile(pattern, re.I), better) for pattern, better in SPELLING]
_WORDING = [(re.compile(r"(?<![A-Za-z])(?:%s)(?![A-Za-z])" % pattern, re.I), better) for pattern, better in WORDING]
_ALLOWED = re.compile("|".join(ALLOWED), re.I)


def problems_in(text):
    """[(line number, what was found, what to use instead)] for one piece of text."""
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        line = _ALLOWED.sub(" ", line)
        for pattern, better in _SPELLING:
            for match in pattern.finditer(line):
                word = _word_around(line, match)
                found.append((number, word, _american(word, pattern, better)))
        for pattern, better in _WORDING:
            for match in pattern.finditer(line):
                found.append((number, match.group(0), better))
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
    """What to write instead, for up to `limit` distinct problems in several pieces of text.
    Only the American forms are given: the words to change are the writer's own, and a reply
    that repeated them would put them in front of the tutor a second time."""
    use = []
    for text in texts:
        if not isinstance(text, str):
            continue
        for _line, _found, better in problems_in(text):
            if better not in use:
                use.append(better)
    return use[:limit]
