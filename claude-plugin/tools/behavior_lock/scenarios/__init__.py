"""The scenarios: every Python file in this folder, imported in name order. See lockkit/play.py."""

import importlib
import os

for _name in sorted(os.listdir(os.path.dirname(os.path.abspath(__file__)))):
    if _name.endswith(".py") and not _name.startswith("_"):
        importlib.import_module("scenarios." + _name[:-3])
