"""Build the Windows executable with PyInstaller."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "can_studio" / "ui" / "assets"
ICON = ASSETS / "app.ico"
OUTPUT = ROOT / "dist" / "CAN_Studio.exe"


def main() -> int:
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "CAN_Studio",
        "--icon",
        str(ICON),
        "--add-data",
        f"{ASSETS}{os.pathsep}can_studio/ui/assets",
        str(ROOT / "main.py"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    print(f"built: {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
