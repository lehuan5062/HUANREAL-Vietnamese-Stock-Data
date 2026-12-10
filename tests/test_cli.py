"""CLI surface: the prediction commands are gone, the data commands remain.

``fetch`` is the former ``run`` with the plan/prediction half removed, so its
wiring (scope flags -> selector, ``--warm-only`` -> ``update_many(full=...)``) is
pinned here. Nothing touches the network or the real ``cache/`` directory: every
collaborator is patched on its source module (the CLI imports them lazily, at
call time, so the patched attributes are the ones it sees).
"""
import pandas as pd
import pytest
from click.testing import CliRunner

from stockdata.cli import cli


def test_cli_lists_only_the_data_commands():
    assert sorted(cli.commands) == ["fetch", "status", "update-data", "update-dividends"]


@pytest.fixture
def wired(monkeypatch):
    """Patch every collaborator of ``fetch``. Returns a dict the tests inspect:
    ``select_kwargs`` (what the selector was asked for) and ``update_calls``."""
    import stockdata.selector as selector
    from stockdata.data import cache, fetcher, trading_calendar

    state = {"select_kwargs": {}, "update_calls": []}

    def fake_select(**kw):
        state["select_kwargs"].update(kw)
        return ["AAA", "BBB", "CCC"]

    def fake_update_many(syms, full=False, **kw):
        state["update_calls"].append((list(syms), full))
        return {s: 1 for s in syms}

    monkeypatch.setattr(selector, "select", fake_select)
    monkeypatch.setattr(cache, "cached_symbols", lambda: ["AAA", "BBB"])
    monkeypatch.setattr(trading_calendar, "latest_expected_bar_date",
                        lambda *a, **kw: pd.Timestamp("2026-04-29"))
    monkeypatch.setattr(fetcher, "quiet_vnstock_logger", lambda: None)
    # AAA current, BBB stale, CCC cold (no parquet).
    monkeypatch.setattr(fetcher, "audit_cache",
                        lambda syms, expected_bar=None: (["AAA"], ["BBB"], ["CCC"]))
    monkeypatch.setattr(fetcher, "update_many", fake_update_many)
    return state


def test_fetch_warm_only_always_makes_no_api_calls(wired):
    """``--warm-only=always`` is a pure cache audit: zero fetch calls, and the
    cold ticker (no parquet) is dropped from the run."""
    result = CliRunner().invoke(cli, ["fetch", "--warm-only", "always"])
    assert result.exit_code == 0, result.output
    assert wired["update_calls"] == []
    assert "skipping data refresh" in result.output
    assert "dropping 1 cold" in result.output
    assert "done. 2 symbol(s) cached" in result.output


@pytest.mark.parametrize("flag,expected_full", [("yes", False), ("no", True)])
def test_fetch_passes_full_flag_through(wired, flag, expected_full):
    """``yes`` = lazy incremental (update_many does its own warm/stale split);
    ``no`` = force a full re-fetch of everything selected."""
    result = CliRunner().invoke(cli, ["fetch", "--warm-only", flag])
    assert result.exit_code == 0, result.output
    assert wired["update_calls"] == [(["AAA", "BBB", "CCC"], expected_full)]
    assert "fetched: ok=3 err=0 no-data=0" in result.output


def test_fetch_passes_scope_flags_to_the_selector(wired):
    result = CliRunner().invoke(cli, [
        "fetch", "--warm-only", "always", "--hose-only", "--no-etfs",
        "--exclude", "acb,hpg", "--exclude", "VNM",
    ])
    assert result.exit_code == 0, result.output
    kw = wired["select_kwargs"]
    assert kw["hose_only"] is True
    assert kw["include_etfs"] is False
    assert kw["exclude"] == ["ACB", "HPG", "VNM"]
    assert "[HOSE-only, stocks-only, excl=3]" in result.output


def test_fetch_fails_when_nothing_ends_up_cached(wired, monkeypatch):
    from stockdata.data import cache
    monkeypatch.setattr(cache, "cached_symbols", lambda: [])
    result = CliRunner().invoke(cli, ["fetch", "--warm-only", "yes"])
    assert result.exit_code == 1
    assert "no cached data for any selected symbol" in result.output


def test_status_reports_cache_counts(monkeypatch, tmp_path):
    from stockdata.data import cache, dividends
    (tmp_path / "VNM.parquet").write_bytes(b"")
    monkeypatch.setattr(cache, "cached_symbols", lambda: ["FPT", "VNM"])
    monkeypatch.setattr(dividends, "dividends_cache_dir", lambda: tmp_path)
    result = CliRunner().invoke(cli, ["status"])
    assert result.exit_code == 0, result.output
    assert "cached OHLCV symbols: 2" in result.output
    assert "cached dividend-history symbols: 1" in result.output
