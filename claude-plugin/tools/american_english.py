#!/usr/bin/env python3
"""Find British English in text: spelling, wording and day-first dates.

    python3 tools/american_english.py <file or folder> ...

prints each problem as "path:line: found -> use instead" and exits 1 when there is any.
Reading from standard input checks one piece of text:

    python3 tools/american_english.py - < reply.txt
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("ETTA_SCRIPTS_DIR")
                or os.path.join(os.path.dirname(_HERE), "etta", "skills", "etta-tutor", "scripts"))
from ettalib.american import problems_in  # noqa: E402

TEXT_ENDINGS = (".md", ".py", ".json", ".html", ".txt", ".css", ".js", ".toml", ".yml", ".yaml", "")
SKIPPED_FOLDERS = (".git", "__pycache__", "dist", "downloads", "node_modules")
# Files that must name British words to do their job.
SKIPPED_FILES = ("american.py", "american_english.py", "test_american_english.py", "british_learner.json")


def text_files(root):
    """Every text file under `root` (or `root` itself), in a fixed order."""
    if os.path.isfile(root):
        return [root]
    paths = []
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name not in SKIPPED_FOLDERS)
        for name in sorted(names):
            if name not in SKIPPED_FILES and os.path.splitext(name)[1] in TEXT_ENDINGS:
                paths.append(os.path.join(folder, name))
    return paths


def names_under(root):
    """The path of every file and folder under `root`, and of `root` itself, whatever kind of file it is."""
    paths = [root]
    if os.path.isdir(root):
        for folder, folders, names in os.walk(root):
            folders[:] = sorted(name for name in folders if name not in SKIPPED_FOLDERS)
            paths += [os.path.join(folder, name) for name in folders + sorted(names)]
    return paths


def scan(roots):
    """["path:line: found -> use instead"] for every problem in the text files under `roots`,
    and "path: name: found -> use instead" for every file or folder whose name has one."""
    report = []
    for root in roots:
        for path in names_under(root):
            for _number, found, better in problems_in(os.path.basename(path)):
                report.append("%s: name: %s -> %s" % (path, found, better))
        for path in text_files(root):
            try:
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
            except (OSError, UnicodeDecodeError):
                continue
            for number, found, better in problems_in(text):
                report.append("%s:%d: %s -> %s" % (path, number, found, better))
    return report


def main(arguments):
    if not arguments:
        print(__doc__.strip())
        return 2
    if arguments == ["-"]:
        report = ["line %d: %s -> %s" % problem for problem in problems_in(sys.stdin.read())]
    else:
        report = scan(arguments)
    for line in report:
        print(line)
    print("%d problem%s found" % (len(report), "" if len(report) == 1 else "s"))
    return 1 if report else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
