"""One temporary directory per unit-test run, for every root cognee writes to.

cognee's default system, data and cache roots sit inside the package
(cognee/.cognee_system and its siblings), and a number of tests pointed it at
fixed directories under cognee/tests (".cognee_system/test_<name>"). Both
outlived the run: whatever a run left there, a killed run's half-written graph
included, became the next run's input. An interrupted Ladybug checkpoint, for
one, left a WAL whose replay loads the JSON extension from the home directory,
and every later test that opened that graph failed.

The unit conftest sets the run's roots from ``RUN_ROOT`` and removes it when
the run ends. A test that wants roots of its own takes them from
``scratch_path``, so they are fresh every run and go with the rest.
"""

import os
import shutil
import tempfile

RUN_ROOT = tempfile.mkdtemp(prefix="cognee-unit-")

# The environment variables cognee's base config reads, and their directory here.
ROOT_DIRECTORIES = {
    "SYSTEM_ROOT_DIRECTORY": "system",
    "DATA_ROOT_DIRECTORY": "data",
    "CACHE_ROOT_DIRECTORY": "cache",
}


def scratch_path(*parts: str) -> str:
    """A path inside this run's directory, e.g. ``scratch_path(".cognee_system", "test_x")``."""
    return os.path.join(RUN_ROOT, *parts)


def remove_run_root() -> None:
    shutil.rmtree(RUN_ROOT, ignore_errors=True)
