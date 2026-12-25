"""Etta is in American English, not British English: everything written down, everything the
engine says while it runs, and the standing instruction that makes the tutor write that way.

Four things are checked:

  1. No file of the plugin, the tools, the tests or the design documents holds British
     spelling, British wording or a day-first date ("21 December").
  2. The engine, run the way the tutor runs it through a learner's first day, prints and
     writes nothing British: every reply, every refusal and every file in the learner's folder.
  3. Every date the engine puts into words is month first ("Tuesday, January 5").
  4. The skill and both helper agents tell the tutor, with no exception, to write American
     English. Lessons, quiz questions and feedback are written fresh by the tutor, so this
     fixed instruction is what holds them to it.

What counts as British is defined once, in the engine (ettalib/american.py). The engine also
refuses a quiz the tutor wrote with British wording in it, which is checked here too.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date

import _paths

sys.path.insert(0, _paths.TOOLS_DIR)
import american_english  # noqa: E402

import test_cli  # noqa: E402
from test_cli import at  # noqa: E402
from test_quizflow_support import answers_for, mc, standard_quiz  # noqa: E402
from ettalib import american, brief, dashboard, quizflow, quizschema, session, synccmds, syncjoin, syncload, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_MD = os.path.join(_paths.SKILL_DIR, "SKILL.md")
AGENTS_DIR = os.path.join(_paths.PLUGIN_DIR, "agents")
MARKETPLACE = os.path.join(os.path.dirname(os.path.dirname(_paths.PLUGIN_DIR)), ".claude-plugin", "marketplace.json")
PUBLIC_DIR = os.path.join(os.path.dirname(_paths.PLUGIN_DIR), "public")
# The pages the public repository has of its own, as they are named in public/.
PUBLIC_PAGES = ("CLAUDE-page.md", "README.md", "gitignore", "index.md", "marketplace.json")


# Correct American mathematics, physics and word problems that the engine once refused in a
# quiz (an outside review found most of them). The names below are spelled as their owners
# spell them. tests/test_review_grading.py puts every one through the quiz check as well.
ORDINARY_AMERICAN = (
    # words that hold a British-looking run of letters
    "The field points radially outward from the charge. What is its magnitude at 2 m?",
    "The disk is radially symmetric. What is its moment of inertia coefficient?",
    "Water flows axially through the pipe and radially through the filter.",
    "The wire is wound spirally around a cylinder of radius 2 cm. What is one turn's length in cm?",
    "The gas was primordially hydrogen and helium, about 75% and 25% by mass.",
    "The two charges are equally spaced, and the collision is totally inelastic.",
    "The cancellation of the two waves is called destructive interference.",
    "A labellum is the lip of an orchid; this one is 2 cm long.",
    "The polymaths of the Renaissance studied optics. How many sides has a hexagon?",
    "The aftermaths of the two collisions differ. Which cart moves faster?",
    "A copper cent has a mass of 3.11 g. What is the mass of 100 of them in g?",
    "The upper cent sign is misprinted on 3 of 50 coupons. What percent is that?",
    "A greyhound runs at 18 m/s. How far does it run in 5 s?",
    "The greylag goose migrates 3,000 km in 20 days. How far is that per day?",
    "The Chancellor of the Exchequer announced a 2% cut. A $50 item now costs how much?",
    "Chequamegon Bay is 19 km long and 3 km wide. Estimate its area.",
    "The paralyses of the two limbs were studied separately; the analyses agree.",
    "Typeset the root with $\\surd 2$ or with $\\sqrt{2}$. Which is larger, it or 1.4?",
    # names
    "The Square Kilometre Array has a collecting area of one square kilometer. Give it in square meters.",
    "The Cubic Kilometre Neutrino Telescope sits 3.5 km under the sea. Give that depth in meters.",
    "The Giant Metrewave Radio Telescope has 30 dishes of 45 m diameter. What is one dish's area?",
    "The Encyclopaedia Britannica has 32 volumes of 1,000 pages each. How many pages in all?",
    "The Messier Catalogue lists 110 objects and the Henry Draper Catalogue many more.",
    "Aubrey de Grey showed the chromatic number of the plane is at least what number?",
    "Earl Grey tea cools from 90 to 60 degrees in 5 minutes. What is the average rate?",
    "Lady Jane Grey reigned for nine days. Express that in seconds.",
    "The Space Shuttle Endeavour orbited at 400 km. What was its period in minutes?",
    "The Sydney Harbour Bridge is 1,149 m long. How long does a car at 20 m/s take to cross?",
    "Under Armour sells a shirt for $25 after a 20% discount. What was the price before?",
    "The International Centre for Theoretical Physics hosts 6,000 visitors a year.",
    "The Rogers Centre seats 39,150. If 80% of the seats are sold, how many are empty?",
    "Ford's Theatre has 665 seats; the Fox Theatre has 4,665. Find the ratio.",
    "The Labour Party won 411 of 650 seats. What percent is that?",
    "The World Food Programme delivered 4.2 million tons of food in 12 months. How much per month?",
    "Sulphur Springs is 80 miles from Dallas. How long is the drive at 60 mph?",
    "The Cincinnati Enquirer prints 50,000 copies a day. How many in a week?",
    "Marinus of Tyre estimated the size of the inhabited world.",
    "The Big Dipper is known in Britain as the Plough. How many stars does it have?",
    "Goethe's Theory of Colours appeared in 1810, a century after Newton's Opticks.",
    "Andrew Marvell wrote 400 lines in 8 days and William Jewell 300. How many per day each?",
    "Zed has 12 marbles and gives 5 to Ana. How many are left?",
    # C329: the name was refused, since "defence" counted in any letter case.
    "The Ministry of Defence ordered 12 radar sets at $40,000 each. What did they cost in all?",
    # marks, levels and tests that are not about grading
    "Which part marks the boundary of the region x > 2?",
    "A flag at the top marks the summit, 300 m above the base. What is the climb in km?",
    "Each pass marks one complete revolution. How many degrees is 3 passes?",
    "Half marks the midpoint of the scale; full marks the top of the gauge.",
    "The top marks on the ruler show centimeters; the half marks are shorter.",
    "Curve A levels off sooner than curve B. Which has the larger rate constant, 1 or 2?",
    "Graph A levels out as x grows, and team A levels the score.",
    "Vitamin A levels in the sample were 40 micrograms per deciliter.",
    "An A-level answer shows every step and states the units.",
    "Use an open circle to mark the test point x = 3. Is 3 in the solution set of x > 3?",
    "Draw an arrow to mark the test charge's position. What is the force on it in N?",
    "To mark a test tube at 10 mL, use the bottom of the meniscus.",
    "Use a No. 2 pencil to mark your answers on the answer sheet.",
    "To mark the quiz as complete, press the green button.",
    "We mark the answer on the number line with a closed dot.",
    "The answer is marked on the number line with a dot at 4. What is twice that?",
    "The answers are marked A through D, and the test is marked by a flag at x = 3.",
    "The quiz is marked with a star when every unit is right.",
    "The points are ready to be marked on the graph.",
    # working, universities and having a go
    "With her working for 6 hours at $15 an hour, how much does she earn?",
    "His working and resting heart rates are 150 and 60 beats per minute.",
    "With her working out 3 days a week, how many days is that in 8 weeks?",
    "Check the working and reference electrodes before measuring.",
    "Their working together finishes the job in 4 hours. How long would each take alone?",
    # the teaching check on 1.14: "working" for a learner's written steps is British, and these are not that
    "The gauges show working pressures of 2 atm and 3 atm. What is their mean?",
    "The diagrams show working, idle and broken pumps. What fraction is working?",
    "He prefers working on paper to working on a screen. How many sheets is 3 reams?",
    "The right working pressure is 2 atm, and a full working day is 8 hours.",
    "The line of working people is 40 m long. How long is half of it?",
    "Which units and working fluids suit the cycle?",
    "With no working pump shown in the diagram, which valve is open?",
    "Their own working hours are 9 to 5. How many hours is that?",
    "A student at University of Michigan measures g as 9.80. Give it to two figures.",
    "Researchers at University College London measured the wavelength as 532 nm.",
    "A study at university hospitals enrolled 1,200 patients.",
    "Two friends have a go-kart race around a 400 m track. How many laps make 2 km?",
    "You have a go/no-go decision to make, and we have a go for launch.",
    # queues
    "Jobs queued up at the server at 3 per second. How many after 10 s?",
    "Three jobs are queued; two more queue up every second. How many after 5 s?",
    # a number before the name of a month that is not a date
    "A 4th of July fireworks shell is launched at 60 m/s. How high does it rise, in m?",
    "In week 3 April sold 12 cars and June sold 9. How many more did April sell?",
    "After round 2 May has 5 points and June has 7. Who leads, and by how much?",
    "Of the 12 May customers, 5 returned in June. What fraction returned?",
    "The source at 10 Dec +41 is circumpolar from latitude 50. True or false?",
    "On December 21 the Sun is lowest; from March 5 to April 2 is how many days?",
)
# Correct American too, so a quiz is never refused for them; Etta's own files keep the house
# style ("backward", "spelled", "garbage"), so the scan of the repository still reports them.
HOUSE_STYLE_ONLY = (
    "A recipe uses 3 cups of spelt flour per loaf. How many cups for 4 loaves?",
    "A baker mixes 2 kg of spelt with 3 kg of wheat. What fraction is spelt?",
    "The city hauls 40 tons of rubbish a day. How much in a week?",
    "Do it backwards: start from 14 and undo each step. What is x?",
    "Upwards of 50 students took the test and 10 failed. At least how many passed?",
    "The ball rolls towards the wall at 3 m/s, and afterwards it rolls back at 2 m/s.",
    "The force points upwards and the acceleration points downwards.",
    "From then onwards the speed is constant; the spiral winds inwards, then outwards.",
    "The two forwards scored 12 and 15 points. What is their mean?",
    # C329: the noun is spelled this way in American physics too, so a quiz keeps it.
    "Newton's law of gravitation is the analogue of Coulomb's law. Which constant plays the part of k?",
)
# British wording that a quiz is still refused for, with a form the reply must offer.
BRITISH_IN_A_QUIZ = (
    ("What colour is the centre of the target? Give the number of rings.", "color"),
    ("Show your working. What is 3 + 4?", "show your work"),
    ("Show your working out below. What is 3 + 4?", "show your work"),
    ("Check your working, then give x.", "show your work"),
    # the teaching check on 1.14 (finding 3): the same noun without "your", and its relatives
    ("Show all working. What is 3 + 4?", "show your work"),
    ("Show working for each step: what is 12 * 12?", "show your work"),
    ("Show all of your working, then give x.", "show your work"),
    ("Give x. One line of working is enough.", "line of work"),
    ("Give the speed in m/s, units and working included.", "units and work"),
    ("Find x, with working shown.", "with the work shown"),
    ("Find x. Full working is needed for full credit.", "work"),
    ("Send a photo of your handwritten working.", "work"),
    ("Find x and check it against your own working.", "my work, your work"),
    ("The pass mark is 80%. What is 80% of 50?", "passing score"),
    ("On 21 December the Sun is lowest. How many days are left in the year?", "December 21"),
    ("Full marks for a correct derivation; half marks if the units are missing.", "full credit"),
    ("Have a go at this one: what is 7 squared?", "try"),
    ("She studied physics at university. How many years is 6 semesters?", "in college"),
    ("She is taking A levels in physics and has three A levels already. How many in all?", "an American exam"),
    ("Your quiz is ready to be marked. How many questions is 10 less 2?", "ready to be graded"),
    ("Each quiz is marked out of 10. What percent is 7?", "graded"),
    ("I'll mark the quiz now. What is 2 + 2?", "grade"),
    ("A 5 per cent rise on $200 is how many dollars?", "percent"),
    ("The signal travelled 3 km and was then cancelled. Give the distance in metres.", "traveled"),
    ("The lorry's tyres are 1 metre across. Find the circumference.", "tire"),
    ("From 3 March to 5 April is how many days?", "December 21"),
    ("The 3rd of March is how many days after the 1st of February?", "December 21"),
)


def british(text):
    """What the checker finds in `text`, as plain strings."""
    return ["line %d: %s -> %s" % problem for problem in american_english.problems_in(text)]


class TheCheckerTest(unittest.TestCase):
    """The checker must catch British English and leave American English alone, or the
    other tests here would prove nothing."""

    def test_british_spelling_is_caught(self):
        for word in ("colour", "centre", "judgement", "behaviour", "normalise", "recognised", "labelled",
                     "learnt", "towards", "practise", "analyse", "grey", "metres", "defence", "modelling",
                     "organisation", "favourite", "neighbouring", "travelled", "enrol", "maths", "whilst"):
            with self.subTest(word=word):
                self.assertTrue(british("Here is the word %s in a sentence." % word), word)

    def test_british_spelling_is_caught_inside_names(self):
        for name in ("E_BAD_JUDGEMENT", "judgements_for", "apply_judgement", "NormaliseTests", "bg_colour"):
            with self.subTest(name=name):
                self.assertTrue(british("x = %s(1)" % name), name)

    def test_a_british_spelling_that_starts_a_sentence_is_caught_but_a_name_is_not(self):
        # These words count in lower case only, because capitalized they are parts of names.
        # At the start of a sentence or a heading the capital proves nothing, so there the
        # spelling counts when a lower-case word follows.
        for text, american_form in (("Centre of mass: find it for the rod.", "Center"),
                                    ("## Centre of mass", "Center"),
                                    ("Find x. Centre the circle at the origin.", "Center"),
                                    ("Sulphur burns with a blue flame.", "Sulfur"),
                                    ("Labour costs rise by 4% a year.", "Labor"),
                                    ("Programmes of study differ.", "Programs"),
                                    ("Defence spending rose by 3%. What is it now?", "Defense"),   # C329
                                    ("**Theatre seats** are arranged in rows.", "Theater")):
            with self.subTest(text=text):
                self.assertEqual([better for _n, _found, better in american.problems_in(text, False)],
                                 [american_form])
        for text in ("Centre Pompidou has 7 floors.", "Labour Party polls rose 3 points.",
                     "Sulphur Springs is 80 miles away.", "The Rogers Centre seats 49,000.",
                     "Center of mass: find it for the rod."):
            with self.subTest(text=text):
                self.assertEqual(american.problems_in(text, False), [])

    def test_british_wording_is_caught(self):
        for phrase in ("The pass mark is 80%.", "You earned part marks on question 3.",
                       "Show your working.", "Put it in round brackets.", "Is this for your GCSE?",
                       "Is this for your A-levels?", "Half marks on question 10.",
                       "I'll match my working to it.", "Simplify the surd.",
                       "How quizzes are marked", "I mark a written answer against a rubric.",
                       "Please show any working.", "Units and working included.", "No working shown.",
                       "Add the right working.", "A line of working is fine."):
            with self.subTest(phrase=phrase):
                self.assertTrue(british(phrase), phrase)

    def test_day_first_dates_are_caught(self):
        for text in ("back on 21 December", "Tuesday 5 January 2027", "the 3rd of March", "since 12 Dec"):
            with self.subTest(text=text):
                self.assertTrue(british(text), text)

    def test_american_english_passes(self):
        text = ("The color at the center is gray. Your judgment was recognized and the answer normalized. "
                "We learned to factor, practiced the factorization and analyzed the behavior of the model. "
                "The passing score is 80%. You earned partial credit; show your work in parentheses. "
                "Back on Tuesday, January 5, 2027, or December 21. From December 10 to 12. Math is fun. "
                "The analyses agree, the organism is optimistic, and the cancellation of terms is exercise 3. "
                "Otherwise, advise the enrolled student to fulfill the promise and raise the question.")
        self.assertEqual(british(text), [])

    def test_correct_mathematics_and_physics_is_never_called_british(self):
        """The engine refuses a quiz on these rules without reading the sentence, so a rule that
        fires on correct American mathematics or physics would make the tutor change the subject
        matter. Each of these was once refused."""
        for sentence in (
                "Why are the endpoints of a closed interval written in brackets?",
                "An ordered pair is written in parentheses; a matrix is often written in brackets.",
                "A level curve of f(x, y) is a set where f is constant.",
                "A level surface of the potential is called an equipotential.",
                "Trace the working fluid: see the working fluid enter the turbine.",
                "Compare the engine with the working substance of a Carnot cycle.",
                "The car comes to a full stop after 40 m.",
                "The ball moves straight away from the wall.",
                "Find the charge carried on each plate.",
                "Show that cos(x+y) = cosx cosy - sinx siny.",
                "NGC stands for New General Catalogue.",
                "The Trapezium cluster lies in the Orion Nebula.",
                "In American usage a trapezium has no parallel sides.",
                "On the autumn equinox the Sun crosses the celestial equator.",
                "A train timetable gives departure times.",
                "Convert furlongs per fortnight to meters per second.",
                "You will use this in future lessons.",
                "Analysis paralysis is common here.",
                "The force looks different to an observer on the train.",
                "Use a dot to mark the point, then draw a line to mark it clearly.",
                "During the holidays the pendulum clock ran slow.",
                "Shall I differentiate first, or substitute?",
                "The organist plays a note of 440 Hz.",
                "The sixth form of the equation is the easiest to integrate.",
                "The point is marked P on the diagram, and the work is marked W.",
        ) + ORDINARY_AMERICAN:
            with self.subTest(sentence=sentence):
                self.assertEqual(british(sentence), [])
                self.assertEqual(american.american_forms([sentence]), [])

    def test_the_house_style_is_asked_of_ettas_own_files_and_not_of_a_quiz(self):
        """"Backwards", "towards" and the like are standard American, so the engine's check of a
        quiz leaves them alone. The scan of Etta's own files still reports them."""
        for sentence in HOUSE_STYLE_ONLY:
            with self.subTest(sentence=sentence):
                self.assertEqual(american.american_forms([sentence]), [], "never refused in a quiz")
                self.assertEqual(american.problems_in(sentence, house_style=False), [])
                self.assertTrue(british(sentence), "still reported in Etta's own files")
        for word, use in (("backwards", "backward"), ("Towards", "Toward"), ("afterwards", "afterward"),
                          ("upwards", "upward"), ("downwards", "downward"), ("onwards", "onward"),
                          ("inwards", "inward"), ("outwards", "outward"), ("forwards", "forward"),
                          ("spelt", "spelled"), ("rubbish", "garbage or nonsense")):
            with self.subTest(word=word):
                self.assertEqual([better for _line, _found, better in american.problems_in("It is %s." % word)],
                                 [use])

    def test_a_wording_of_the_house_style_is_asked_of_ettas_own_files_only(self):
        """The teaching check on 1.14 (finding 3): the engine's own words to the learner said
        that [the British noun] on paper was welcome. A person may also be working on paper,
        so a quiz is never refused for it; Etta's own files say "work on paper"."""
        sentence = "Working on paper is welcome, and a photo of it is fine."
        self.assertEqual(american.american_forms([sentence]), [])
        self.assertEqual(american.problems_in(sentence, house_style=False), [])
        self.assertEqual([better for _line, _found, better in american.problems_in(sentence)], ["work on paper"])
        self.assertEqual(british("Work on paper is welcome. She was working on paper all day."), [])

    def test_the_checker_quotes_the_words_it_objects_to(self):
        self.assertEqual(british("Copy it out.\nPlease show any working."),
                         ["line 2: show any working -> show your work"])

    def test_british_wording_is_still_refused_in_a_quiz(self):
        for sentence, use in BRITISH_IN_A_QUIZ:
            with self.subTest(sentence=sentence):
                self.assertIn(use, " ".join(american.american_forms([sentence], limit=9)))

    def test_the_advice_is_always_a_real_american_spelling(self):
        """The reply tells the tutor what to write by swapping the British letters inside the
        word that was found. A swap inside a longer word that only looks British once produced
        "radialy", "coppercent", "grayhound", "jewelery" and "checkred"."""
        for word, use in (
                ("colour", "color"), ("Colourful", "Colorful"), ("NEIGHBOURING", "NEIGHBORING"),
                ("favourite", "favorite"), ("behaviour", "behavior"), ("labourer", "laborer"),
                ("harbour", "harbor"), ("armoured", "armored"), ("endeavour", "endeavor"),
                ("cancelled", "canceled"), ("labelling", "labeling"), ("modelled", "modeled"),
                ("traveller", "traveler"), ("tunnelling", "tunneling"), ("spiralled", "spiraled"),
                ("signalling", "signaling"), ("levelled", "leveled"), ("channelled", "channeled"),
                ("totalled", "totaled"), ("refuelling", "refueling"), ("dialled", "dialed"),
                ("dialling", "dialing"), ("counsellor", "counselor"), ("counselling", "counseling"),
                ("marvellous", "marvelous"), ("marvelled", "marveled"), ("jewellery", "jewelry"),
                ("jeweller", "jeweler"), ("equalled", "equaled"), ("unequalled", "unequaled"),
                ("centimetres", "centimeters"), ("kilometre", "kilometer"), ("metres", "meters"),
                ("litre", "liter"), ("centre", "center"), ("centres", "centers"), ("centred", "centered"),
                ("centring", "centering"), ("theatre", "theater"), ("fibres", "fibers"),
                ("calibre", "caliber"), ("defence", "defense"), ("licence", "license"),
                ("enrolment", "enrollment"), ("fulfil", "fulfill"), ("skilful", "skillful"),
                ("grey", "gray"), ("greyish", "grayish"), ("darkgrey", "darkgray"),
                ("judgement", "judgment"), ("learnt", "learned"), ("misspelt", "misspelled"),
                ("maths", "math"), ("practise", "practice"), ("organisation", "organization"),
                ("optimise", "optimize"), ("normalised", "normalized"), ("factorise", "factorize"),
                ("analyse", "analyze"), ("analysed", "analyzed"), ("paralysed", "paralyzed"),
                ("catalysed", "catalyzed"), ("catalogue", "catalog"), ("analogue", "analog"),
                ("ageing", "aging"), ("sceptical", "skeptical"), ("artefact", "artifact"),
                ("aluminium", "aluminum"), ("sulphur", "sulfur"), ("programmes", "programs"),
                ("mould", "mold"), ("anticlockwise", "counterclockwise"), ("aeroplane", "airplane"),
                ("manoeuvre", "maneuver"), ("manoeuvred", "maneuvered"), ("manoeuvring", "maneuvering"),
                ("tyres", "tires"), ("cheque", "check"), ("cheques", "checks"), ("chequered", "checkered"),
                ("plough", "plow"), ("storey", "story"), ("storeys", "stories"), ("enquiry", "inquiry"),
                ("encyclopaedia", "encyclopedia"), ("paediatric", "pediatric"),
                # C329: the advice was "vaporise", itself British.
                ("vapour", "vapor"), ("vapourise", "vaporize"), ("vapourised", "vaporized"),
                ("vapourisation", "vaporization"),
                ("E_BAD_JUDGEMENT", "E_BAD_JUDGMENT"), ("bg_colour", "bg_color")):
            with self.subTest(word=word):
                found = american.problems_in("Here is %s in a sentence." % word)
                self.assertEqual([better for _line, _found, better in found], [use])

    def test_american_words_and_names_that_hold_a_british_looking_part_pass(self):
        for word in ("radially", "axially", "cordially", "primordially", "spirally", "equally", "totally",
                     "signally", "levelly", "cancellation", "cancellous", "labellum", "Marvell", "Jewell",
                     "Counsell", "Modell", "Tunnell", "LaBelle", "polymaths", "aftermaths", "greyhound",
                     "Greyhound", "greylag", "Greylock", "Alegreya", "exchequer", "Chequamegon",
                     "analyses", "paralyses", "catalyses", "organism", "organist", "optimist",
                     "emphasis", "synthesis", "realist", "finalist", "specialist", "centrist",
                     "Polaris", "premise", "otherwise", "exercise", "piecewise", "programmer",
                     "programmed", "enrolled", "fulfilled", "paramour", "glamour", "contour",
                     "Metrewave", "kilometer", "perimeter", "theater", "centered", "checkered"):
            with self.subTest(word=word):
                self.assertEqual(british("The word %s is in this sentence." % word), [])

    def test_names_that_only_look_british_pass(self):
        self.assertEqual(british('<svg aria-labelledby="t"> \\mathsf{x} the Ising model'), [])
        self.assertEqual(british("Freedman, Mould and Kennicutt measured the Hubble constant."), [])


class NoBritishEnglishInTheFilesTest(unittest.TestCase):

    def check(self, *roots):
        for root in roots:
            self.assertTrue(os.path.exists(root), root)
        report = american_english.scan(roots)
        self.assertEqual(report, [], "British English found:\n" + "\n".join(report[:60]))

    def test_the_plugin(self):
        """The skill, its references, the engine, the curriculum, the commands and the agents:
        everything a learner's copy of Etta holds."""
        self.check(_paths.PLUGIN_DIR)
        self.assertGreater(len(american_english.text_files(_paths.PLUGIN_DIR)), 60)

    def test_the_curriculum_sources_and_the_tools(self):
        self.check(_paths.TOOLS_DIR)

    def test_the_tests(self):
        self.check(TESTS_DIR)

    def test_the_design_documents_and_the_marketplace_file(self):
        self.check(_paths.DESIGN_DIR, MARKETPLACE)

    def test_the_guides_beside_the_design_documents(self):
        """docs/ARCHITECTURE.md and docs/CURRICULUM-AUTHORING.md (C316: a guide placed there was
        read by no check). The audit folder beside them quotes the wording it reports, so it is
        left out."""
        docs = os.path.dirname(_paths.DESIGN_DIR)
        guides = sorted(os.path.join(docs, name) for name in os.listdir(docs) if name.endswith(".md"))
        self.assertIn(os.path.join(docs, "CURRICULUM-AUTHORING.md"), guides)
        self.assertIn(os.path.join(docs, "ARCHITECTURE.md"), guides)
        self.check(*guides)

    def test_the_pages_of_the_public_repository(self):
        """C323: the public repository's own pages (its README, the page that starts the tutor
        there, its index, its ignore rules and its marketplace file) were kept in that
        repository alone, where no check read them. They are in public/ now, and each one
        is read, the ignore rules too, though their name has no ending."""
        self.assertEqual(sorted(os.listdir(PUBLIC_DIR)), sorted(PUBLIC_PAGES),
                         "a page was added to public/ or taken from it: bring PUBLIC_PAGES in step")
        self.check(PUBLIC_DIR)
        scanned = american_english.text_files(PUBLIC_DIR)
        self.assertEqual(sorted(os.path.basename(path) for path in scanned), sorted(PUBLIC_PAGES))
        # The check does read these pages: a British word put into a copy of each is found.
        folder = tempfile.mkdtemp(prefix="etta-public-")
        self.addCleanup(shutil.rmtree, folder, True)
        for name in PUBLIC_PAGES:
            with open(os.path.join(PUBLIC_DIR, name), encoding="utf-8") as handle:
                text = handle.read()
            with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                handle.write(text + "\n# the colour of the page\n")
        report = american_english.scan([folder])
        self.assertEqual(len(report), len(PUBLIC_PAGES), report)
        for name in PUBLIC_PAGES:
            self.assertTrue(any(line.startswith(os.path.join(folder, name) + ":") and "colour -> color" in line
                                for line in report), (name, report))

    def test_file_and_folder_names_are_checked_too(self):
        """A name is read like any other text, so a British word in one counts."""
        folder = tempfile.mkdtemp(prefix="etta-names-")
        self.addCleanup(shutil.rmtree, folder, True)
        os.makedirs(os.path.join(folder, "colour-notes"))
        for name in ("judgements.json", "plain.md", os.path.join("colour-notes", "picture.png")):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                handle.write("{}")
        report = american_english.scan([folder])
        self.assertEqual(len(report), 2, report)
        self.assertTrue(any("judgements.json: name: judgements -> judgments" in line for line in report), report)
        self.assertTrue(any("colour-notes: name: colour -> color" in line for line in report), report)
        self.assertGreater(len(american_english.names_under(_paths.PLUGIN_DIR)), 80)


class TheTutorIsToldTest(unittest.TestCase):
    """The tutor writes every lesson and quiz itself, so no test can read them ahead of time.
    What can be fixed is the instruction, and it must be unconditional."""

    def read(self, path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_the_skill_says_always(self):
        text = self.read(SKILL_MD)
        voice = text[text.index("## Voice"):text.index("## When things go wrong")]
        rule = [paragraph for paragraph in voice.split("\n\n") if "American English" in paragraph]
        self.assertEqual(len(rule), 1, "one rule on American English in the Voice section")
        rule = rule[0]
        self.assertTrue(rule.startswith("Always write in American English yourself"), rule)
        for part in ("spelling", "terms", "dates"):
            self.assertIn(part, rule)
        for escape in ("unless", "except", "preference"):
            self.assertNotIn(escape, rule, "the rule has no exception for the tutor's own writing")
        # The learner's own writing is left alone: British English from them is fine.
        for part in ("A learner may write in British English, and that is fine", "do not correct it",
                     "count it as a mistake", "quote their words as they wrote them"):
            self.assertIn(part, rule)

    def test_both_helper_agents_are_told(self):
        names = sorted(name for name in os.listdir(AGENTS_DIR) if name.endswith(".md"))
        self.assertEqual(names, ["answer-checker.md", "project-reviewer.md"])
        for name in names:
            with self.subTest(agent=name):
                self.assertIn("Always write in American English", self.read(os.path.join(AGENTS_DIR, name)))

    def test_the_skill_describes_itself_in_american_english(self):
        head = self.read(SKILL_MD).split("---")[1]
        self.assertIn("math and physics tutor", head)
        self.assertEqual(british(head), [])
        with open(os.path.join(_paths.PLUGIN_DIR, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            self.assertEqual(british(json.dumps(json.load(handle), ensure_ascii=False)), [])


class QuizzesAreHeldToItTest(unittest.TestCase):
    """A quiz is the tutor's own writing, and it reaches the learner only through the engine,
    so here American English is enforced and not only asked for."""

    def refused(self, quiz):
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(quiz, "standard")
        self.assertEqual(caught.exception.code, "E_BAD_QUIZ")
        return caught.exception.message

    def test_an_american_quiz_is_accepted(self):
        questions, _warnings = quizschema.validate(standard_quiz("American"), "standard")
        self.assertEqual(len(questions), 10)

    def test_british_wording_anywhere_a_learner_reads_is_refused(self):
        for field, text, written, use in (
                ("prompt", "What colour is the sky? (set 1)", "colour", "color"),
                ("explanation", "Factorise the left side first.", "Factorise", "Factorize"),
                ("prompt", "Find the centre of the circle. (set 2)", "centre", "center"),
                ("prompt", "The pass mark is 80%. Is 7 of 10 a pass? (set 3)", "pass mark", "passing score"),
                ("prompt", "A train leaves on 21 December. When does it arrive? (set 4)", "21 December", "December 21")):
            with self.subTest(field=field, text=text):
                quiz = standard_quiz("British")
                quiz[0] = dict(quiz[0], **{field: text})
                said = self.refused(quiz)
                self.assertIn("q1: is not in American English; use: ", said)
                self.assertIn(use, said)
                self.assertNotIn(written, said, "the reply gives the American form and does not repeat the other")
                self.assertEqual(british(said), [], "the engine's own reply stays American")

    def test_a_british_option_is_refused(self):
        quiz = standard_quiz("Options")
        index = next(i for i, question in enumerate(quiz) if question.get("options"))
        options = [dict(option) for option in quiz[index]["options"]]
        options[-1]["text"] = "the grey one"
        quiz[index] = dict(quiz[index], options=options)
        said = self.refused(quiz)
        self.assertIn("gray", said)
        self.assertNotIn("grey", said)

    def test_an_accepted_answer_may_be_british(self):
        """A learner who types "colour" for a blank is still right, so accepted answers are not checked."""
        quiz = standard_quiz("Blanks")
        index = next(i for i, question in enumerate(quiz) if question.get("type") == "fill_in_blank")
        quiz[index] = dict(quiz[index], blanks=list(quiz[index]["blanks"]) + ["colour"])
        questions, _warnings = quizschema.validate(quiz, "standard")
        self.assertEqual(len(questions), 10)


class DatesInWordsTest(unittest.TestCase):
    """Each place the engine turns a date into words, called directly."""

    DAY = date(2027, 1, 5)          # a Tuesday

    def test_every_date_is_month_first(self):
        today = date(2026, 12, 21)
        written = {
            "brief, with the weekday": (brief._day("2027-01-05"), "Tuesday, January 5"),
            "brief, without": (brief._day("2027-01-05", weekday=False), "January 5"),
            "quiz results": (quizflow._when(self.DAY, today), "on Tuesday, January 5"),
            "quiz results, far off": (quizflow._when(date(2028, 1, 25), today), "on Tuesday, January 25, 2028"),
            "the plan": (session._day_text(date(2026, 12, 19), today), "Saturday, December 19"),
            "the plan, another year": (session._day_text(date(2025, 12, 27), today), "Saturday, December 27, 2025"),
            "dashboard, long": (dashboard._long_date(self.DAY), "January 5, 2027"),
            "dashboard, short": (dashboard._short_date("2027-01-05"), "Jan 5"),
            "dashboard, short with year": (dashboard._short_date("2027-01-05", True), "Jan 5, 2027"),
            "dashboard, a day's label": (dashboard._day_label("2027-01-05", 3), "Tue, Jan 5"),
            "shared record, this year": (synccmds._day_words(self.DAY, 2027), "January 5"),
            "shared record, another year": (synccmds._day_words(self.DAY, 2026), "January 5, 2027"),
            "joining a record": (syncjoin._day(self.DAY, True), "January 5, 2027"),
            "loading a record": (syncload._date_words("2026-12-14"), "December 14, 2026"),
            "an export": (transfer.describe_key("quiz-2026-12-3"), "the quiz records of December 15 to 21, 2026"),
        }
        for where, (got, expected) in written.items():
            with self.subTest(where=where):
                self.assertEqual(got, expected)
                self.assertEqual(british(got), [])


class TheEngineRunsInAmericanEnglishTest(test_cli.CliCase):
    """A learner's first day, run through the real command line. Every reply the engine
    prints and every file it writes is read for British English."""

    def setUp(self):
        super().setUp()
        self.said = []

    def etta(self, *args, **kwargs):
        reply = super().etta(*args, **kwargs)
        self.said.append((" ".join(str(arg) for arg in args), json.dumps(reply, ensure_ascii=False, indent=0)))
        return reply

    def refused(self, *args, **kwargs):
        return self.etta(*args, code=kwargs.pop("code", 3), **kwargs)

    def first_day(self):
        self.etta("open", "--root", self.root, home=False)
        profile = self.write("profile.json", {"name": "Sam", "goal": "physics", "target": "astrophysics",
                                              "interests": ["cycling"]})
        self.etta("init", "--goal-minutes", "30", "--utc-offset", "0", "--profile-file", profile)
        probes = self.etta("placement", "probes")["probes"]
        quiz = [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "--kind", "placement", "--file", self.write("placement.json", quiz), now=at(1))
        self.etta("status", now=at(2))
        answers = answers_for(quiz, wrong=("q3", "q4", "q5", "q6"))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers), now=at(9))
        placed = self.etta("quiz", "record", now=at(11))
        start = placed["start"]["id"]

        self.etta("session", now=at(12))
        self.etta("status", now=at(12))
        self.etta("brief", start, "--for", "lesson", now=at(13))
        self.etta("lesson", "start", start, now=at(14))
        notes = self.write("notes.md", "## Key idea\n\nWork inside the parentheses first.\n\n$3(x-2) = 3x - 6$\n")
        self.etta("lesson", "done", start, "--rungs", "2", "--worked", "analogy", "--notes-file", notes, now=at(30))
        self.etta("note", "--file", self.write("note.json", {"text": "Cycling examples land well."}), now=at(31))
        self.etta("brief", start, "--for", "quiz", now=at(32))

        quiz = standard_quiz("Day one")
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  start, "--kind", "standard", "--file", self.write("quiz.json", quiz), now=at(33))
        self.etta("quiz", "status", now=at(34))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q3", "q10"))), now=at(50))
        judgments = {"judgments": {"q8": {"score": 0.5, "feedback": "Half of the reasoning is there."},
                                   "q10": {"error_pattern": "misapplies_in_context", "note": "used the wrong unit"}},
                     "felt": "ok"}
        result = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments), now=at(55))
        self.etta("quiz", "review", result["quiz_id"], now=at(56))
        changes = self.write("changes.json", {"q10": {"verdict": "correct", "basis": "key_error"}})
        self.etta("quiz", "amend", result["quiz_id"], "--file", changes, now=at(57))

        self.etta("progress", now=at(58))
        self.etta("dashboard", now=at(59))
        self.etta("status", now=at(60))
        for purpose in ("lesson", "quiz", "review", "retry", "explain", "testout", "check"):
            self.etta("brief", start, "--for", purpose, now=at(61))
        self.etta("forecast", "--days", "7", now=at(62))
        self.etta("outline", "algebra", now=at(62))
        self.etta("rebuild", now=at(63))
        self.etta("doctor", now=at(64))
        # A later day: reviews are due and dates are put into words.
        self.etta("status", now="2026-12-29T15:00:00Z")
        self.etta("session", now="2026-12-29T15:00:00Z")
        return start

    def refusals(self, start):
        for arguments in (("init", "--goal-minutes", "30"), ("brief", "alg_999", "--for", "lesson"),
                          ("brief", start, "--for", "fun"), ("outline", "alchemy"),
                          ("quiz", "review", "q-20200101-000000-alg_001"), ("quiz", "discard"),
                          ("project", "brief", "alg_proj_99"), ("placement", "skip"),
                          ("note", "--file", self.write("empty.json", {"text": "  "}))):
            reply = self.fails(None, *arguments)
            self.assertTrue(reply["message"] and reply["fix"])

    def fails(self, code, *args, **kwargs):
        """One refused command, whatever its exit code; the reply is kept like any other."""
        last = None
        for exit_code in (3, 2, 1):
            try:
                return self.etta(*args, code=exit_code, **kwargs)
            except AssertionError as error:
                last = error
        raise last

    def test_a_first_day_from_start_to_finish(self):
        start = self.first_day()
        self.refusals(start)
        self.assertGreaterEqual(len(self.said), 45, "the whole day was run")

        problems = []
        for command, reply in self.said:
            problems += ["`%s` reply, %s" % (command, problem) for problem in british(reply)]
        files = american_english.text_files(self.home)
        self.assertGreater(len(files), 8)
        names = set(os.path.basename(path) for path in files)
        for expected in ("dashboard.html", "PROGRESS.md", "state.json"):
            self.assertIn(expected, names)
        problems += american_english.scan([self.home])
        self.assertEqual(problems, [], "the engine said or wrote British English:\n" + "\n".join(problems[:60]))

        # The words a learner actually sees, spot-checked: American terms are in use.
        everything = "\n".join(reply for _command, reply in self.said)
        self.assertIn("partial credit", everything)
        self.assertRegex(everything, r"(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, (December|January) \d")
        self.assertNotRegex(everything, re.compile(r"\bmaths\b", re.I))


if __name__ == "__main__":
    unittest.main()
