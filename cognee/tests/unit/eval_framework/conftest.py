"""Run each eval-framework test from a directory of its own.

Benchmark adapters write next to the working directory by default: the
logistics adapter builds its world under ``data/logistics_system_worlds``, so
the adapter and corpus-builder smoke tests left a ``data/`` tree in the
repository root on every run.
"""

import pytest


@pytest.fixture(autouse=True)
def _in_a_scratch_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
