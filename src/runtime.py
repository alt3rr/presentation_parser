"""Locate the project's optional dependency environment."""

from pathlib import Path
import sys


PROJECT = Path(__file__).resolve().parents[1]


def project_python():
    executable = PROJECT / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if executable.is_file() and executable.absolute() != Path(sys.executable).absolute():
        return executable
    return None
