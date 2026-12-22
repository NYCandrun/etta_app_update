"""The scenarios: every Python file in this folder, imported in name order.

Each file holds a few stories that belong together and registers them with
`lockkit.play.scenario`. See lockkit/play.py for what a scenario is written with.
"""

import importlib
import os

for _name in sorted(os.listdir(os.path.dirname(os.path.abspath(__file__)))):
    if _name.endswith(".py") and not _name.startswith("_"):
        importlib.import_module("scenarios." + _name[:-3])
