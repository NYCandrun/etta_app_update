"""The parts of the behavior lock (see ../behavior_lock.py and ../README.md).

sandbox     one scenario's own folder: runs the engine in it and lists every file after
textdelta   keeps the text of a file that changes a little at a time without storing it whole
recording   the recording's file format, and the comparison of two recordings
play        what a scenario is written with: the clock, the tutor's files, the commands
quizkit     the quiz files, answers and judgments a tutor writes
syncplay    the tutor's side of the shared record, played against the simulated store
sim_store   the simulated store (a copy of the test suite's stand-in for the artifact database)
coverage    which commands, options and error codes a recording reaches
"""
