import invoke

from ._common import ROOT, python, run


@invoke.task
def setup(ctx):
    """Install the locked project dependencies with uv."""
    run(["uv", "sync", "--frozen"])


@invoke.task
def test(ctx):
    """Run the bridge and helper-command checks without printing."""
    run([python(), "-m", "unittest", "discover", "-s", ROOT / "tests", "-v"])
