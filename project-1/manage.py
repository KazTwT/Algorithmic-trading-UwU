#!/usr/bin/env python
"""
Compatibility bridge for Render configurations configured with 'project-1/manage.py'.
Delegates directly to the root manage.py so all codebase logic is centralized in the root.
"""
import os
import sys
from pathlib import Path

# Ensure root repository directory is at the top of sys.path
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

# Switch working directory to root
os.chdir(str(root_dir))

# Delegate to root manage.py
import manage

if __name__ == "__main__":
    manage.main()
