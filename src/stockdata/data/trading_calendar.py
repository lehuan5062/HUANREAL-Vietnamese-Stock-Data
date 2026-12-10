"""Vietnamese trading-day calendar, derived from the OHLCV cache.

The fetcher uses :func:`latest_expected_bar_date` to decide whether a cached
symbol is already current (no API call) or stale (fetch the new bar). Named
``trading_calendar`` rather than ``calendar`` so it can never shadow the stdlib
module.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

import pandas as pd


@lru_cache(maxsize=1)
def _trading_calendar_cached() -> pd.DatetimeIndex:
    """Union of cached OHLCV indices = the actual Vietnamese trading-day
    calendar. Excludes weekends AND every Vietnamese holiday the market
    historically closed for (Tết, April 30, May 1, Sept 2, ad-hoc closures).
    Returns empty if the cache hasn't been populated yet."""
    from .cache import cached_symbols, read_ohlcv
    syms = cached_symbols()
    if not syms:
        return pd.DatetimeIndex([])
    # Cap the union to a sample of liquid tickers for speed; if a date is a
    # trading day at all, at least one of these will have traded.
    union: set = set()
    for s in syms[:50]:
        try:
            df = read_ohlcv(s)
        except Exception:
            continue
        if not df.empty:
            union.update(pd.DatetimeIndex(df.index).normalize())
    return pd.DatetimeIndex(sorted(union))


def _invalidate_trading_calendar_cache() -> None:
    """Drop the cached trading-day calendar so the next call rebuilds it.
    Call after ingesting new OHLCV data within the same Python process."""
    _trading_calendar_cached.cache_clear()


# Vietnamese fixed-date public holidays (the market is closed). Tết and the
# Hung Kings Festival are lunar so their solar dates change each year — the
# real calendar in the OHLCV cache covers historical instances; for the
# couple of weeks we ever project forward we accept that those two might
# leak through (small, recoverable error: a wasted fetch returning nothing).
VN_FIXED_HOLIDAYS: frozenset[tuple[int, int]] = frozenset({
    (1, 1),    # New Year's Day
    (4, 30),   # Reunification Day
    (5, 1),    # Labor Day
    (9, 2),    # National Day
})


def _is_vn_fixed_holiday(d: pd.Timestamp) -> bool:
    return (d.month, d.day) in VN_FIXED_HOLIDAYS


def _extended_calendar(through: pd.Timestamp,
                       calendar: pd.DatetimeIndex | None = None
                       ) -> pd.DatetimeIndex:
    """Cached trading calendar + projected future weekdays (Mon-Fri, minus
    Vietnamese fixed-date holidays) up to ``through``. We don't know
    floating-date holidays (Tết, Hung Kings) in advance, so the projection
    may include those rare weekdays — worst case is one wasted fetch that
    returns nothing, and the next run catches up."""
    cal = calendar if calendar is not None else _trading_calendar_cached()
    through = pd.Timestamp(through).normalize()
    if len(cal) == 0:
        start = pd.Timestamp.today().normalize()
        future = pd.bdate_range(start=start, end=through)
        future = pd.DatetimeIndex(d for d in future if not _is_vn_fixed_holiday(d))
        return future
    if through <= cal[-1]:
        return cal
    future_start = cal[-1] + pd.Timedelta(days=1)
    future = pd.bdate_range(start=future_start, end=through)
    future = pd.DatetimeIndex(d for d in future if not _is_vn_fixed_holiday(d))
    return cal.append(future).sort_values()


def latest_expected_bar_date(now: dt.datetime | None = None,
                              post_close_buffer_minutes: int = 15,
                              calendar: pd.DatetimeIndex | None = None
                              ) -> pd.Timestamp | None:
    """Date of the most recent end-of-day bar that the broker should already
    have published.

    The OHLCV cache should be considered current iff
    ``cache.index.max() >= latest_expected_bar_date()``. Re-fetching beyond
    that date is wasted budget — the data either doesn't exist yet (mid-
    trading) or never will (weekends / holidays).

    Decision tree:
      * If today is in the trading calendar AND we're past 14:45 + buffer
        (default 15 min, so 15:00) → today's close has been published.
      * If today is in the trading calendar but we're earlier in the day
        → today's close is not yet final; the latest finalized bar is the
        previous trading day.
      * If today is NOT in the trading calendar (weekend, holiday) →
        the latest finalized bar is the most recent trading day before
        today.

    Returns ``None`` only when the trading calendar is empty (first run on
    a brand-new install)."""
    now = now or dt.datetime.now()
    today = pd.Timestamp(now.date()).normalize()

    cal = _extended_calendar(today, calendar=calendar)
    if len(cal) == 0:
        return None

    # Latest calendar entry at-or-before today.
    pos = int(cal.searchsorted(today, side="right")) - 1
    if pos < 0:
        return None
    latest = cal[pos].normalize()

    if latest != today:
        # Today is a non-trading day — latest finalized bar is whatever
        # the most recent trading day was.
        return latest

    # Today is a trading day. Decide whether today's close has published yet.
    cutoff = dt.time(14, 45)
    cutoff_min = cutoff.hour * 60 + cutoff.minute + int(post_close_buffer_minutes)
    now_min = now.time().hour * 60 + now.time().minute
    if now_min < cutoff_min:
        # Pre-close: today's close not yet final. Step back one trading day.
        if pos >= 1:
            return cal[pos - 1].normalize()
        return None
    return latest
