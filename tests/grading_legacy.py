"""Run a test written for the v7.0.2 behaviour with every grading-upgrade flag off (engine/grading.py).

The upgrade changes these behaviours on purpose; tests/test_grading_upgrade.py covers the new behaviour."""
import functools

from engine import grading


def legacy(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        with grading.use_flags(grading.ALL_OFF):
            return fn(*a, **k)
    return run
