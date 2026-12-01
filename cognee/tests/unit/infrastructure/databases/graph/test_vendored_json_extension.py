"""The fork's vendored Ladybug JSON extension (FORK.md).

Ladybug 0.22.3's macOS wheel no longer has the JSON extension built in: the
first graph query in a fresh home downloaded it from extension.ladybugdb.com,
so unit tests reached the network and failed without it. The fork commits the
one binary its unit suite and mini's server load, at the path the loader's
probe resolves, so ``load_json_extension`` reads it from disk instead.

These tests keep that file honest: the bytes are the official artifact, and
the installed ladybug still asks for exactly this version and platform. A
ladybug bump that asks for another directory fails here instead of quietly
going back to downloading.
"""

import hashlib
import os
import platform
import sys
from pathlib import Path

import pytest

from cognee_db_workers._kuzu_helpers import bundled_json_extension_path, load_json_extension

VENDORED = (
    Path(__file__).resolve().parents[6]
    / "cognee_db_workers"
    / "ladybug_extensions"
    / "v0.22.0"
    / "osx_arm64"
    / "libjson.lbug_extension"
)
# sha256 of https://extension.ladybugdb.com/v0.22.0/osx_arm64/json/libjson.lbug_extension
# as fetched on 2026-12-01; the same bytes ladybug's own INSTALL JSON wrote.
VENDORED_SHA256 = "b19a96a0e64bbb38d718173ef057e42517fdb7c23f4e8f3f12c0adad7907f205"

on_macos_arm64 = pytest.mark.skipif(
    not (sys.platform == "darwin" and platform.machine() == "arm64"),
    reason="the vendored extension is the macOS arm64 build",
)


def test_vendored_binary_is_the_official_artifact():
    assert VENDORED.is_file(), f"missing vendored extension at {VENDORED}"
    assert hashlib.sha256(VENDORED.read_bytes()).hexdigest() == VENDORED_SHA256


@pytest.fixture
def fresh_ladybug(tmp_path, monkeypatch):
    """A connection whose home holds no installed extensions."""
    ladybug = pytest.importorskip("ladybug")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    database = ladybug.Database(str(tmp_path / "graph.lbug"))
    connection = ladybug.Connection(database)
    yield connection, home
    connection.close()
    database.close()


@on_macos_arm64
def test_installed_ladybug_asks_for_the_vendored_binary(fresh_ladybug):
    connection, _home = fresh_ladybug
    announced = bundled_json_extension_path(connection.execute)
    assert announced is not None, "ladybug asks for a JSON extension the fork does not vendor"
    assert Path(announced).resolve() == VENDORED


@on_macos_arm64
def test_json_loads_from_the_vendored_binary_without_installing(fresh_ladybug):
    connection, home = fresh_ladybug
    load_json_extension(connection.execute)

    result = connection.execute("RETURN json_extract('{\"a\": 7}', 'a') AS value")
    assert result.get_next() == ["7"]
    installed = [name for _root, _dirs, files in os.walk(home) for name in files]
    assert installed == [], f"the extension was installed into the home: {installed}"
