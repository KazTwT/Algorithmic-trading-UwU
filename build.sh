#!/usr/bin/env bash
set -e
echo "Executing Render build script..."
if [ -d "Project-1" ] && [ ! -e "project-1" ]; then
    ln -s Project-1 project-1
    echo "Created case-insensitive symlink: project-1 -> Project-1"
fi
pip install -r requirements.txt
