"""Shared test setup.

The workflow store is a file. Without this, running the suite would write into
``outputs/nominations.sqlite`` and every run would inherit the previous run's
nominations - which makes a queue test pass or fail depending on what ran before
it. One temporary database per session, thrown away afterwards.
"""

from __future__ import annotations

import pytest

from src.workflow.store import Store, set_store


@pytest.fixture(autouse=True, scope="session")
def isolated_store(tmp_path_factory: pytest.TempPathFactory):
    """Point the process at a throwaway database for the whole session."""
    store = Store(tmp_path_factory.mktemp("workflow") / "nominations.sqlite")
    set_store(store)
    yield store
    store.close()
    set_store(None)
