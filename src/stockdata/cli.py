"""Command-line entry point for HUANREAL Vietnamese Stock Data."""
from __future__ import annotations

import sys

import click

from .config import load_config

# Force UTF-8 on stdout/stderr so Vietnamese text in console messages doesn't
# crash the default Windows cp1252 console codec.
for _stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(_stream, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


@click.group()
def cli() -> None:
    """HUANREAL Vietnamese Stock Data — fetch and cache HOSE/HNX/UPCOM market
    data (OHLCV, dividend history, listings) from KBS/VCI via vnstock."""


# ---------------------------- data -----------------------------------------


@cli.command("update-data")
@click.option("--symbols", "-s", multiple=True, help="Specific tickers; default = full universe")
@click.option("--full", is_flag=True, help="Re-fetch full history instead of incremental")
@click.option("--limit", type=int, default=None, help="Cap symbol count (debug)")
@click.option("--interactive", "-i", is_flag=True,
              help="Prompt for symbol scope and full-refetch instead of reading flags.")
def update_data(symbols: tuple[str, ...], full: bool, limit: int | None,
                interactive: bool) -> None:
    """Refresh the OHLCV parquet cache from vnstock."""
    from .data.fetcher import update_many
    from .data.intro import introduce
    from .data.universe import filter_exchanges, load_universe

    if interactive:
        # Prompting lives here rather than in update_data.bat: batch's
        # `set /p` + delayed expansion + parenthesized blocks kill the whole
        # script (and its window) on a parse error, so an empty answer used to
        # close the terminal with no visible cause.
        raw = click.prompt("Symbols to fetch, comma-separated (empty = full universe)",
                           default="", show_default=False)
        symbols = tuple(s.strip().upper() for s in raw.split(",") if s.strip())
        full = click.confirm("Force full history re-fetch instead of incremental?",
                             default=False)

    introduce()

    if symbols:
        syms = [s.upper() for s in symbols]
    else:
        cfg = load_config()
        u = load_universe(refresh=True)
        u = filter_exchanges(u, cfg.data["exchanges"])
        syms = u["symbol"].tolist()
        from .selector import CURATED
        seen = {s.upper() for s in syms}
        for s in CURATED:
            if s.upper() not in seen:
                syms.append(s.upper())
                seen.add(s.upper())
    if limit:
        syms = syms[:limit]
    click.echo(f"Updating {len(syms)} symbols (full={full})...")
    results = update_many(syms, full=full)
    ok = sum(1 for v in results.values() if isinstance(v, int))
    err = len(results) - ok
    click.echo(f"done. ok={ok} err={err}")
    if err:
        bad = [(k, v) for k, v in results.items() if not isinstance(v, int)][:10]
        for k, v in bad:
            click.echo(f"  {k}: {v}")


@cli.command("update-dividends")
@click.option("--symbols", "-s", multiple=True, help="Specific tickers; default = cached universe")
def update_dividends_cmd(symbols: tuple[str, ...]) -> None:
    """Refresh the dividend-history parquet cache (separable from OHLCV — a
    dividend-only refresh doesn't require a full data re-fetch)."""
    from .data.cache import cached_symbols
    from .data.dividends import update_dividends

    syms = [s.upper() for s in symbols] if symbols else cached_symbols()
    click.echo(f"Updating dividend history for {len(syms)} symbols...")
    results = update_dividends(syms)
    ok = sum(1 for v in results.values() if isinstance(v, int))
    err = len(results) - ok
    click.echo(f"done. ok={ok} err={err}")
    if err:
        bad = [(k, v) for k, v in results.items() if not isinstance(v, int)][:10]
        for k, v in bad:
            click.echo(f"  {k}: {v}")


@cli.command("fetch")
@click.option("--hose-only/--no-hose-only", default=False, show_default=True,
              help="Restrict the universe to HOSE-listed tickers only.")
@click.option("--etfs/--no-etfs", "include_etfs", default=True, show_default=True,
              help="Include HOSE-listed ETFs in the universe.")
@click.option("--exclude", "exclude", multiple=True,
              help="Ticker(s) to exclude from this run. Repeatable "
                   "(--exclude ACB --exclude HPG) or comma-separated.")
@click.option("--warm-only", default="yes", show_default=True,
              type=click.Choice(["yes", "no", "always"], case_sensitive=False),
              help="Cache strategy. `yes` = smart lazy fetch (skip warm, fetch "
                   "only stale + cold). `always` = pure offline: audit the cache "
                   "and make zero API calls. `no` = force full re-fetch.")
def fetch_cmd(hose_only: bool, include_etfs: bool,
              exclude: tuple[str, ...], warm_only: str) -> None:
    """Fetch OHLCV for the whole (optionally filtered) universe.

    Audits the cache first, then fetches only what is stale or missing. Always
    runs on the full universe (no time cap); lazy caching keeps repeat runs fast.
    """
    import time as _time

    from .data.cache import cached_symbols
    from .data.fetcher import (_VALID_SOURCES, audit_cache,
                               quiet_vnstock_logger, update_many)
    from .data.trading_calendar import latest_expected_bar_date
    from .selector import select as select_symbols

    exclude_set: set[str] = set()
    for raw in exclude:
        for tok in str(raw).split(","):
            tok = tok.strip().upper()
            if tok:
                exclude_set.add(tok)
    exclude_list: list[str] = sorted(exclude_set)
    if exclude_list:
        click.echo(f"[note] excluding {len(exclude_list)} ticker(s): "
                  f"{', '.join(exclude_list)}")

    started = _time.time()
    click.echo("universe=entire (no cap)")
    click.echo("")

    syms = select_symbols(target=10_000, hose_only=hose_only,
                          include_etfs=include_etfs, exclude=exclude_list)
    cached = set(cached_symbols())
    n_warm = len(set(syms) & cached)
    n_cold = len(syms) - n_warm
    label = "HOSE-only" if hose_only else "all exchanges"
    if not include_etfs:
        label += ", stocks-only"
    if exclude_list:
        label += f", excl={len(exclude_list)}"
    click.echo(f"selected {len(syms)} tickers  (warm={n_warm}, cold={n_cold})  [{label}]")
    click.echo("")

    quiet_vnstock_logger()
    _expected_pre = latest_expected_bar_date()

    warm, stale, cold = audit_cache(syms, expected_bar=_expected_pre)
    expected_str = (str(_expected_pre.date()) if _expected_pre is not None
                   else "(unknown)")
    click.echo(f"cache audit (expected bar = {expected_str}):")
    click.echo(f"  {len(warm):>5} cached and current  ->  no API call")
    click.echo(f"  {len(stale):>5} cached but stale    ->  incremental fetch")
    click.echo(f"  {len(cold):>5} missing             ->  full-history fetch")

    warm_mode = warm_only.lower()
    if warm_mode == "always":
        available = warm + stale
        if cold:
            click.echo(f"  --warm-only=always: dropping {len(cold)} cold "
                      f"ticker(s) (no parquet); running on {len(available)} "
                      f"cached symbols ({len(warm)} current + "
                      f"{len(stale)} stale)")
        syms = available
        if not syms:
            click.echo("ERROR: --warm-only=always but no cached symbols; "
                      "populate the cache first with --warm-only=yes.", err=True)
            sys.exit(1)
    elif warm_mode == "yes":
        n_to_fetch = len(stale) + len(cold)
        if n_to_fetch == 0:
            click.echo(f"  --warm-only=yes: all {len(warm)} symbols current, "
                      "no API calls needed")
        else:
            click.echo(f"  --warm-only=yes: {len(warm)} current + "
                      f"{n_to_fetch} need fetch ({len(stale)} stale + "
                      f"{len(cold)} cold)")
    else:
        click.echo(f"  --warm-only=no: forcing full re-fetch of all "
                  f"{len(syms)} symbols (rate-limited)")
    click.echo("")

    if warm_mode == "always":
        click.echo("skipping data refresh (--warm-only=always)")
        results = {s: 0 for s in syms}
        ok, err, no_data = len(results), 0, 0
    else:
        click.echo(f"updating data ({len(_VALID_SOURCES)} sources: "
                  f"{', '.join(_VALID_SOURCES)})...")
        results = update_many(syms, full=(warm_mode == "no"))
        ok = sum(1 for v in results.values() if isinstance(v, int))
        no_data = sum(1 for v in results.values()
                     if isinstance(v, str) and v.startswith("NODATA:"))
        err = len(results) - ok - no_data
    click.echo(f"  fetched: ok={ok} err={err} no-data={no_data}")
    click.echo("")

    cached_now = set(cached_symbols())
    n_with_data = sum(1 for s in syms if s in cached_now)
    if n_with_data == 0:
        click.echo("ERROR: no cached data for any selected symbol.", err=True)
        sys.exit(1)
    if n_with_data < len(syms):
        click.echo(f"  {len(syms) - n_with_data} of {len(syms)} selected "
                  f"symbol(s) have no cached data")

    elapsed = (_time.time() - started) / 60.0
    click.echo(f"\ndone. {n_with_data} symbol(s) cached.  elapsed: {elapsed:.1f} min")


# ---------------------------- diagnostics ---------------------------------


@cli.command("status")
def status_cmd() -> None:
    """Show what's cached on disk."""
    from .data.cache import cached_symbols
    from .data.dividends import dividends_cache_dir

    syms = cached_symbols()
    click.echo(f"cached OHLCV symbols: {len(syms)}")
    if syms:
        click.echo(f"  example: {syms[:5]}")
    div_dir = dividends_cache_dir()
    n_div = len(list(div_dir.glob("*.parquet"))) if div_dir.exists() else 0
    click.echo(f"cached dividend-history symbols: {n_div}  ({div_dir})")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
