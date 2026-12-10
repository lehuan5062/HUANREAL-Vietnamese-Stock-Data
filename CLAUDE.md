# Rules for Claude in this repo

## Git
- **NEVER run `git commit` unless the user's latest message explicitly says to commit.**
  Implementing a change, verifying it works, or the user approving the *result* is NOT
  permission to commit. Finish the work, then ask "Ready to commit?" and wait for an
  explicit yes. This rule has been violated repeatedly — treat it as a hard stop.
- Commit on the currently checked-out branch (e.g. `master`); do not auto-create
  feature branches.
- Never `git restore` / discard uncommitted changes without asking first.

## Data
- Never run a bare `update-data` or `fetch` (full-universe refetch). Use
  `update-data -s <SYM>` for specific symbols.
- Same rule for dividends: never run a bare `update-dividends`. Use
  `update-dividends -s <SYM>` for specific symbols.
- `reports/` is gitignored output-only — never put scripts there; one-off analysis
  scripts go in `scripts/`.

## Architecture (data-only, 2026-12-10)
- HUANREAL Vietnamese Stock Data (package `stockdata`, formerly `stockpredict`) only
  fetches and caches market data: OHLCV (KBS + VCI via vnstock), dividend/issuance
  history (VCI), and listings. There is no model, agent, ranking or prediction code;
  the old LLM-agent layer (momentum / rebound / dividend modes, plan markdown,
  pricing, ledger) was removed and lives in git history only.
- CLI (`cli.py`): `update-data`, `fetch`, `update-dividends`, `status`. `fetch` is the
  scoped/audited fetch (`--hose-only`, `--etfs/--no-etfs`, `--exclude`, `--warm-only`);
  `update-data` is the explicit-symbols / whole-universe refresh used by `update_data.bat`.
- The on-disk cache layout (`cache/ohlcv`, `cache/dividends`, `cache/watermarks`,
  `cache/universe.parquet`, `cache/corp_action_events.csv`) predates the rebrand and is
  shared with older checkouts — keep it stable so existing caches stay valid. A leftover
  `cache/predictions.parquet` is orphaned and unused.
- The dividend cache has outlived two schema rewrites.
  `data.dividends.read_dividend_history` normalizes ALL known on-disk shapes to
  `CANONICAL_COLUMNS`; never re-add a strict schema guard that returns empty on an
  unrecognised file, that silently hid ~148 of 150 symbols. Both `DIV` and `ISS` events
  are kept (`kind` = cash/stock/rights/placement, classified from `event_title_en` —
  VCI's ISS payload has no price field). Anything summing income must use
  `kind == "cash"` rows ONLY, and never sum `stock` with `placement`: shares handed to
  holders and shares sold to third parties are different facts.
- The corporate-action write guard lives in `data/cache.py` (`merge_ohlcv` /
  `_corp_action_threshold`; bands from `data.price_band_limits`). It rejects an
  incremental bar that moves beyond the exchange band + margin and heals with a full
  re-fetch; `full=True` skips the boundary check on purpose (see its docstring).
- `data/trading_calendar.py::latest_expected_bar_date` decides "current vs stale" for the
  fetcher. The fetcher imports it lazily inside functions so tests can patch the source
  module — keep it that way.
- Fetch rates and cooldowns (`data.api_per_min*`, `data.cooldown_seconds*`, or the
  `STOCKDATA_API_PER_MIN` env override) are fixed by hand; never auto-adjust them at runtime.
