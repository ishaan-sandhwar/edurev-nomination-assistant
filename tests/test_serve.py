"""scripts/serve.py: what its switches put into the environment the app reads."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from src.workflow.accounts import DEMO_ALL, DEMO_OFF, demo_mode

SERVE = Path(__file__).resolve().parents[1] / "scripts" / "serve.py"


def load_serve():
    """The launcher as a module, without running it."""
    spec = importlib.util.spec_from_file_location("serve", SERVE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRedTeam:
    """--red-team: no published demo account signs in, whatever .env says."""

    def test_it_switches_every_demo_account_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The everyday .env turns all of them on, the Internal Team's included."""
        monkeypatch.setenv("PORTAL_DEMO_ACCOUNTS", "1")
        serve = load_serve()
        serve.configure(serve.parse_args(["--tls", "--red-team"]))
        assert demo_mode() == DEMO_OFF

    def test_without_it_the_setting_stands(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PORTAL_DEMO_ACCOUNTS", "1")
        serve = load_serve()
        serve.configure(serve.parse_args(["--tls"]))
        assert demo_mode() == DEMO_ALL
