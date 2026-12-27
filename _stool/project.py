import invoke

from ._common import ROOT, python, run


@invoke.task
def setup(ctx, installer="pip"):
    """Install development dependencies into .venv with pip or uv."""
    if installer not in ("pip", "uv"):
        raise invoke.Exit("Choose --installer pip or --installer uv.", code=1)
    executable = python()
    if installer == "uv":
        run(["uv", "pip", "install", "--python", executable, "-e", ".[dev]"])
    else:
        run([executable, "-m", "pip", "install", "-e", ".[dev]"])


@invoke.task
def test(ctx):
    """Run the application checks without printing."""
    run([python(), "-m", "unittest", "discover", "-s", ROOT / "tests", "-v"])
