"""Run from the repository root. No external inference or network requests."""

from pathlib import Path
import subprocess
import sys

for script in (
    "global_analysis.py",
    "supplement.py",
    "explore.py",
    "models.py",
    "figures.py",
    "sensitivity.py",
):
    subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(__file__).with_name(script))], check=True
    )
