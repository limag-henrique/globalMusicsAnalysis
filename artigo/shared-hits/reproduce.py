"""Run from the project environment. No database writes or inference."""

import os
from pathlib import Path
import subprocess
import sys

os.chdir(Path(__file__).resolve().parent)
for script in ("analysis.py", "figures.py", "build.py", "review.py"):
    subprocess.run([sys.executable, "-B", "-X", "utf8", script], check=True)
