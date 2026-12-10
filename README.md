# HUANREAL Vietnamese Stock Data

Fetches and caches Vietnamese stock-market data for HOSE / HNX / UPCOM into a
local parquet cache: daily OHLCV from KBS and VCI (via
[vnstock](https://pypi.org/project/vnstock/)), dividend and share-issuance
history from VCI, and the exchange listings. There are no models, signals or
predictions here — just the data, plus the guards that keep it correct
(rate-limit handling, cross-source failover, a corporate-action write guard,
a trading-day calendar for freshness).

> Earlier versions of this project (published as `stockpredict`) also contained
> an LLM-agent stock-picking layer. It was removed; the fetching core is what
> remains. The history is in git.

## Commands

```bash
# Refresh specific symbols (incremental)
.venv\Scripts\python -m stockdata.cli update-data -s VNM -s FPT

# Refresh the whole universe, with prompts for scope (what update_data.bat runs)
.venv\Scripts\python -m stockdata.cli update-data --interactive

# Refresh a filtered universe, with a cache audit up front
.venv\Scripts\python -m stockdata.cli fetch --hose-only --no-etfs --exclude ACB,HPG

# Dividend / issuance history for specific symbols
.venv\Scripts\python -m stockdata.cli update-dividends -s VNM -s FPT

# What's cached
.venv\Scripts\python -m stockdata.cli status
```

After `pip install -e .` the same commands are available as `stockdata <command>`.

| command | what it does |
| ------- | ------------ |
| `update-data` | Refresh the OHLCV cache. `-s SYM` (repeatable) for specific tickers, otherwise the full universe. `--full` re-fetches the whole history, `--limit N` caps the symbol count, `--interactive` prompts for scope. |
| `fetch` | Refresh the OHLCV cache for a **scoped** universe: orders it (curated liquid names first), audits the cache against the latest expected bar, then fetches only what is stale or missing. |
| `update-dividends` | Refresh the dividend-history cache for `-s SYM` (repeatable), or every cached OHLCV symbol if none given. Separate from `update-data` so a dividend-only refresh doesn't need an OHLCV re-fetch. |
| `status` | Count what's cached on disk. |

### `fetch` flags

| flag | meaning | default |
| ---- | ------- | ------- |
| `--hose-only` | restrict the universe to HOSE-listed tickers | `False` |
| `--etfs` / `--no-etfs` | include/exclude HOSE ETFs | included |
| `--exclude ACB,HPG` | skip these tickers (repeatable or comma-separated) | none |
| `--warm-only {yes,always,no}` | cache-fetch strategy (see below) | `yes` |

## Universe coverage, cache, and `--warm-only`

A full run covers the **entire universe** (all of HOSE + HNX + UPCOM, ~1,760
tickers) with no time cap. The **stock list is consolidated from both KBS and
VCI** — each source is fetched, then merged by symbol-completeness. ETF lists
come from KBS only (VCI doesn't support ETFs).

OHLCV comes from **KBS and VCI** via vnstock, with cross-source failover on
429s. The fetcher bypasses vnstock's 20/min guest quota and self-throttles to
`data.api_per_min` (default 60, per-source overrides in
`data.api_per_min_overrides`). Expect ~30 minutes the first time; subsequent
runs are near-instant because up-to-date tickers cost 0 API calls.

`fetch --warm-only` is tri-state, default `yes`:

| `--warm-only` | warm | stale | cold (no parquet) | use when |
| ------------- | ---- | ----- | ------------------ | -------- |
| **`yes`** (smart lazy) | skip | fetch new bar | fetch full history | every-day usage |
| **`always`** (offline) | keep | keep | drop | audit only — guaranteed zero API calls |
| **`no`** (force) | refetch | refetch | refetch | backfill / corrections |

Each fetch attempt stamps a per-symbol watermark (`cache/watermarks/<SYM>.txt`),
so delisted or halted tickers with nothing new aren't retried until the next
trading day closes.

### Corporate-action write guard

A write-time guard rejects any incrementally fetched bar whose move against
the last cached close exceeds the exchange price band + margin
(`data.price_band_limits`, +2%) — physically impossible for a normal trading
day — and heals the symbol with an automatic full re-fetch. Every trip is
logged to `cache/corp_action_events.csv`; summarize it with
[`scripts/corp_action_log.py`](scripts/corp_action_log.py). To scan an existing
cache for phantom-instrument spikes (a spike that reverts a few days later),
see [`scripts/repair_corporate_action_corruption.py`](scripts/repair_corporate_action_corruption.py).

### Trading-day calendar

Freshness is judged against the **latest expected bar**: the newest end-of-day
bar the broker should already have published. The calendar is built from the
actual cached OHLCV index, so weekends and Vietnamese holidays are skipped
([`data/trading_calendar.py`](src/stockdata/data/trading_calendar.py)). On a
trading day, today's close counts once it's past 14:45 plus a 15-minute buffer;
before that, or on a non-trading day, the latest expected bar is the previous
trading day. A cached symbol is current when its last bar is at or after it.

## Dividend data fetcher

[`data/dividends.py`](src/stockdata/data/dividends.py) uses the same
vnai-quota-bypass technique as OHLCV (`fetcher.py`), but the only source with
a real, populated dividend-events endpoint on the installed vnstock version
is **VCI's company-events feed** (`Company(symbol, source="VCI").events()`)
— KBS's analogous endpoint returned empty for every symbol tried during
implementation. Both `DIV` (cash dividend) and `ISS` (issuance) events are
kept, classified by who receives the new shares: `cash`, `stock` (free to
existing holders — stock dividend / bonus issue), `rights` (sold to existing
holders), `placement` (third parties or staff — private placement / ESOP).
Anything summing income from this cache must filter `kind == "cash"`; stock
and placement are different facts (shares handed to holders vs. shares sold to
third parties) and must never be summed together. The classifier reads
`event_title_en` because VCI's ISS payload carries no subscription-price
field. Legacy cache files predate the split and lump placements into `stock`,
so their stock-dividend ratio is an upper bound until refetched.

Cached to `cache/dividends/<SYM>.parquet`. `read_dividend_history` normalizes
every historical on-disk shape onto one canonical schema — the cache outlived
two rewrites, and an earlier reader rejected any file it didn't recognise,
which silently made ~148 of 150 cached symbols read as "no dividend history".
Rows with no ex-date fall back to the announcement date (flagged
`ex_date_estimated`) rather than being dropped, since most of them are the
stock/rights events that carry the dilution information.

## Setup (one-time)

Double-click [`setup.bat`](setup.bat): creates `.venv` (Python 3.13),
installs `stockdata` + all dependencies, and prints the installed
versions.

```bash
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -U pip
.venv\Scripts\python -m pip install -e ".[dev]"
```

Optional environment variables:

- `VNSTOCK_API_KEY` — registered with vnstock at startup; without it requests
  go out on the guest tier.
- `STOCKDATA_API_PER_MIN` — one fixed calls/min rate for every source,
  overriding `data.api_per_min` and `data.api_per_min_overrides`.

Then run [`update_data.bat`](update_data.bat) to pre-fill the cache.

## Tests

```bash
.venv\Scripts\python -m pytest -q
```

All synthetic — no network. Coverage spans cache freshness + watermarks, the
cache audit and `update_many` worker pool, the rate limiter and cooldowns, the
write-time corporate-action guard and the phantom-spike cache-repair detector,
universe consolidation and filtering, the dividend cache adapter and ISS
classification, the vnai guard, and the CLI wiring.

## Configuration

All knobs live under `data:` in [`config.yaml`](config.yaml): cache location,
history depth (`history_duration_years`), the exchanges to cover,
`bypass_vnai_quota`, per-source fetch rates (`api_per_min`,
`api_per_min_overrides`) and cooldowns (`cooldown_seconds`,
`cooldown_seconds_overrides`), and `price_band_limits` for the corporate-action
guard. Rates and cooldowns are fixed — never adjusted at runtime.

## Layout

```
<repo root>/
  setup.bat                double-click: create/update .venv + install dependencies
  update_data.bat          double-click: interactive OHLCV cache pre-fill (KBS/VCI), stays open on exit
  config.yaml              data-plumbing knobs: cache dir, history depth, rate limits, price bands

  src/stockdata/
    cli.py                 click entry point (fetch / update-data / update-dividends / status)
    selector.py            curated bluechip list + fetch ordering and scoping (HOSE-only, ETFs, exclude)
    data/
      fetcher.py           OHLCV download, rate limiter, cross-source failover, cache audit
      cache.py             parquet cache, atomic writes, corporate-action write guard, fetch watermarks
      universe.py          listing fetch + KBS/VCI consolidation, instrument classification
      dividends.py         VCI company events -> cash / stock / rights / placement history
      trading_calendar.py  trading-day calendar + latest expected bar
      intro.py             client-identification headers sent to the providers
    _vnai_guard.py         neutralizes vnai's AGENTS.md writer at import time

  scripts/                 cache-integrity diagnostics + repair, demo ticker list
  tests/                   pytest, synthetic data only
  cache/                   parquet cache (gitignored)
  reports/                 gitignored scratch output for one-off analyses
```

## License

- **This code** is **AGPL-3.0-or-later** ([`LICENSE`](LICENSE)). Forks stay
  open-source under the same terms; running a modified version as a network
  service obliges you to publish your modifications.
- **vnstock**, the runtime data dependency, is **non-commercial /
  personal-research only** under its own license — see [`NOTICE`](NOTICE).
  The AGPL here does not override that; commercial use requires a separate
  vnstock license.
- **Contributions** are accepted under AGPL-3.0 with a DCO sign-off; see
  [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Caveats

- The **20 req/min "guest" cap is vnstock's own client-side quota**, not the
  providers' server limit; `data.bypass_vnai_quota: true` calls the
  underlying endpoint directly, leaving only our own `data.api_per_min`
  throttle. A genuine 429 still triggers a pause; failed ticker fetches
  never abort the run.
- Data comes from third-party sources as-is and can contain gaps or errors
  (the corporate-action guard catches the impossible ones, not every bad row).
  **Not investment advice.**
