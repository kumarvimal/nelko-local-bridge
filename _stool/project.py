import invoke

from ._common import ROOT, python, run


@invoke.task
def setup(ctx):
    """Install the locked project dependencies with uv."""
    run(["uv", "sync", "--frozen"])


@invoke.task
def test(ctx):
    """Run the application checks without printing."""
    run([python(), "-m", "unittest", "discover", "-s", ROOT / "tests", "-v"])
