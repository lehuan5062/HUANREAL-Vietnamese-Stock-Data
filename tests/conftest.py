"""Make the src/ layout importable without installing the package, and keep
every test away from the real ``cache/`` directory."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def _isolate_cache_dir(tmp_path_factory, monkeypatch):
    """Point every ``cache_dir`` binding at a throwaway temp dir for EVERY test.

    Several tests drive ``update_symbol`` / ``update_many`` / the corp-action
    guard, which write watermarks (``watermarks/GHOST.txt``) and event-log rows
    (``corp_action_events.csv``) under ``cache_dir()``. Without this they landed
    in the real ``cache/`` and polluted it with fixture data. The data modules
    bind the name at import (``from ..config import cache_dir``), so each
    binding is patched. Tests that patch a narrower path (``ohlcv_dir``,
    ``dividends_cache_dir``, ...) still override this."""
    import stockdata.config as config
    from stockdata.data import cache, dividends, universe

    d = tmp_path_factory.mktemp("cache")
    for mod in (config, cache, dividends, universe):
        monkeypatch.setattr(mod, "cache_dir", lambda d=d: d)
    # Per-process memo of the universe parquet lookup; don't let it leak a
    # real/other test's answer across the redirect.
    if hasattr(universe, "invalidate_type_cache"):
        universe.invalidate_type_cache()
    yield
