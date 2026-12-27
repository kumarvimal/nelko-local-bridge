from pathlib import Path
import subprocess

import invoke

ROOT = Path(__file__).resolve().parents[1]


def run(args):
    try:
        return subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True)
    except FileNotFoundError as error:
        raise invoke.Exit(f"Command not found: {args[0]}", code=1) from error
    except subprocess.CalledProcessError as error:
        raise invoke.Exit(code=error.returncode) from error


def python():
    executable = ROOT / ".venv/bin/python"
    if not executable.exists():
        raise invoke.Exit("Install dependencies first: uv sync --frozen", code=1)
    return executable
