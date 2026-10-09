#!/usr/bin/env python
"""Root manage.py proxy."""
import os
import sys

# Ensure Project-1 / project-1 is on sys.path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for folder in ["Project-1", "project-1"]:
    target = os.path.join(BASE_DIR, folder)
    if os.path.isdir(target) and target not in sys.path:
        sys.path.insert(0, target)

from manage import main

if __name__ == "__main__":
    main()
