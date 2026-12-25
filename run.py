#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "scipy>=1.10", "pillow>=9.2"]
# ///
"""Run the tool from a copy of this repo, without installing it: `uv run run.py analyze VIDEO`
(uv fetches the dependencies), or `python run.py ...` if numpy, scipy and pillow are installed."""
from badminton_rallies.cli import main

if __name__ == "__main__":
    main()
