#!/usr/bin/env python3
"""
Run the plugin test suite inside a NetBox installation.

Usage (from NetBox's ``netbox/`` directory, with the plugin installed and enabled):

    DJANGO_SETTINGS_MODULE=netbox.settings PYTHONPATH=. python /path/to/tools/run_tests.py /path/to/tests

Uses Django's test runner, so a throwaway test database is created and destroyed: tests
never touch the configured NetBox database.

Exit status: 0 only if at least one test ran and none failed or errored; 1 on failures or errors; 5 if the labels
matched no tests (a typo in a label must not pass as green). ``tools/lab_test.sh`` and the acceptance gates use
``run()`` too.
"""

import sys
from pathlib import Path

import django
from django.conf import settings
from django.test.utils import get_runner

NO_TESTS = 5


class NoTestsRan(Exception):
    pass


def run(labels, top_level, *, verbosity=1, keepdb=False):
    """Run ``labels`` and return the process exit status (see the module docstring)."""
    base = get_runner(settings)

    class Runner(base):
        def build_suite(self, *args, **kwargs):
            suite = super().build_suite(*args, **kwargs)
            if suite.countTestCases() == 0:
                raise NoTestsRan
            return suite

    try:
        failures = Runner(verbosity=verbosity, interactive=False, keepdb=keepdb).run_tests(
            list(labels), top_level=top_level
        )
    except NoTestsRan:
        print(f"run_tests: no tests matched {' '.join(labels)}", file=sys.stderr)
        return NO_TESTS
    return 1 if failures else 0


if __name__ == "__main__":
    django.setup()
    args = [a for a in sys.argv[1:] if a != "--keepdb"]
    tests = Path(args[0] if args else Path(__file__).parent.parent / "tests").resolve()
    sys.path.insert(0, str(tests.parent))
    sys.exit(run([tests.name], str(tests.parent), verbosity=2, keepdb="--keepdb" in sys.argv))
