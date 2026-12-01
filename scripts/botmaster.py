#!/usr/bin/env python3
"""Example launcher for a repository's own coordinator; no Bot Master runtime dependency."""
from pathlib import Path
import runpy
import subprocess
import sys

root = Path(subprocess.check_output(
    ["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--show-toplevel"],
    text=True).strip())
script = root / "coordination/botmaster.py"
sys.argv = [str(script), "--repo", str(root), *sys.argv[1:]]
runpy.run_path(str(script), run_name="__main__")
