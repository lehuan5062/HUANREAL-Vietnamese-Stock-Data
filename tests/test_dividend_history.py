"""Dividend-history cache: the cache-schema adapter and VCI event parsing.

1. **The adapter.** ``read_dividend_history`` used to reject any cache file whose
   columns didn't match one exact set, returning an empty frame. 148 of 150 real
   cache files were in an older shape, so only TWO symbols had any dividend
   history — VCB, GAS, SAB and every other major payer read as "no dividend
   history". The normalizer must accept all known shapes.

2. **Event parsing.** ``DIV`` and ``ISS`` events are both kept, and ``ISS`` rows
   are classified (stock / rights / placement) from the event title.
"""
import pandas as pd
import pytest

from stockdata.data import dividends as div_data


# ---------------------------------------------------------------------------
# 1. The cache-schema adapter
# ---------------------------------------------------------------------------

def _write(tmp_path, monkeypatch, symbol, frame):
    monkeypatch.setattr(div_data, "dividends_cache_dir", lambda: tmp_path)
    frame.to_parquet(tmp_path / f"{symbol}.parquet", index=False)


def test_reads_canonical_shape(tmp_path, monkeypatch):
    frame = pd.DataFrame([{
        "kind": "cash", "ex_date": pd.Timestamp("2026-03-01"),
        "record_date": pd.Timestamp("2026-03-02"), "pay_date": pd.Timestamp("2026-03-20"),
        "announce_date": pd.Timestamp("2026-02-10"), "cash_per_share_vnd": 1000.0,
        "ratio": float("nan"), "subscription_vnd": float("nan"),
        "title": "Cash Dividend", "source": "VCI", "parsed_from": "DIV/x",
        "ex_date_estimated": False,
    }])
    _write(tmp_path, monkeypatch, "AAA", frame)
    out = div_data.read_dividend_history("AAA")
    assert list(out.columns) == div_data.CANONICAL_COLUMNS
    assert len(out) == 1 and out.iloc[0]["kind"] == "cash"


def test_reads_legacy_wide_shape(tmp_path, monkeypatch):
    """THE regression: the 2026-06-30 on-disk shape (148 of 150 real files).
    Before the adapter this returned empty and the symbol looked dividend-less."""
    frame = pd.DataFrame([
        {"symbol": "BBB", "cutoff_date": pd.Timestamp("2026-02-26"),
         "record_date": pd.Timestamp("2026-02-27"), "pay_date": pd.Timestamp("2026-04-03"),
         "kind": "cash", "cash_vnd": 1000.0, "ratio": float("nan"),
         "subscription_vnd": float("nan"), "source": "VCI",
         "parsed_from": "DIV/value_per_share[vnd]",
         "public_date": pd.Timestamp("2026-02-06"), "fetched_at": pd.Timestamp("2026-06-30")},
        {"symbol": "BBB", "cutoff_date": pd.Timestamp("2026-05-18"),
         "record_date": pd.Timestamp("2026-05-19"), "pay_date": pd.NaT,
         "kind": "stock", "cash_vnd": float("nan"), "ratio": 0.15,
         "subscription_vnd": float("nan"), "source": "VCI",
         "parsed_from": "ISS/stock/exercise_ratio",
         "public_date": pd.Timestamp("2026-05-08"), "fetched_at": pd.Timestamp("2026-06-30")},
    ])
    _write(tmp_path, monkeypatch, "BBB", frame)

    out = div_data.read_dividend_history("BBB")
    assert len(out) == 2, "legacy-wide rows must not be silently discarded"
    assert list(out.columns) == div_data.CANONICAL_COLUMNS
    assert out["kind"].tolist() == ["cash", "stock"]
    # cutoff_date -> ex_date, cash_vnd -> cash_per_share_vnd, public_date -> announce_date
    assert out.iloc[0]["ex_date"] == pd.Timestamp("2026-02-26")
    assert out.iloc[0]["cash_per_share_vnd"] == 1000.0
    assert out.iloc[0]["announce_date"] == pd.Timestamp("2026-02-06")


def test_reads_div_only_shape(tmp_path, monkeypatch):
    """The immediately-previous schema. Every row was a DIV event, so every row
    is a cash dividend."""
    frame = pd.DataFrame([{
        "ex_date": pd.Timestamp("2026-05-28"), "record_date": pd.Timestamp("2026-05-29"),
        "payout_date": pd.Timestamp("2026-06-10"), "cash_per_share_vnd": 1000.0,
        "exercise_ratio": 0.1, "title": "Cash Dividend - Interim 2 2025",
    }])
    _write(tmp_path, monkeypatch, "CCC", frame)
    out = div_data.read_dividend_history("CCC")
    assert len(out) == 1
    assert out.iloc[0]["kind"] == "cash"
    assert out.iloc[0]["pay_date"] == pd.Timestamp("2026-06-10")
    assert out.iloc[0]["ratio"] == 0.1


def test_unknown_shape_reads_empty_not_raises(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch, "DDD",
           pd.DataFrame([{"something": 1, "else": 2}]))
    out = div_data.read_dividend_history("DDD")
    assert out.empty
    assert list(out.columns) == div_data.CANONICAL_COLUMNS


def test_missing_ex_date_falls_back_to_announce_date(tmp_path, monkeypatch):
    """172 real rows have no ex-date and 164 of them are issuance events — the
    dilution signal. They must be anchored to the announcement date and
    flagged, not dropped."""
    frame = pd.DataFrame([{
        "symbol": "EEE", "cutoff_date": pd.NaT, "record_date": pd.NaT,
        "pay_date": pd.NaT, "kind": "stock", "cash_vnd": float("nan"),
        "ratio": 0.5, "subscription_vnd": float("nan"), "source": "VCI",
        "parsed_from": "ISS/stock/exercise_ratio",
        "public_date": pd.Timestamp("2026-06-09"), "fetched_at": pd.NaT,
    }])
    _write(tmp_path, monkeypatch, "EEE", frame)
    out = div_data.read_dividend_history("EEE")
    assert len(out) == 1, "an issuance with only an announce date must survive"
    assert out.iloc[0]["ex_date"] == pd.Timestamp("2026-06-09")
    assert bool(out.iloc[0]["ex_date_estimated"]) is True


def test_legacy_rights_label_is_downgraded_to_placement(tmp_path, monkeypatch):
    """The old writer's `rights` label was its GUESS bucket — every such row
    carries `ISS/rights/par-fallback` and it swept ESOP grants in too. We must
    not restate it as a rights offering we can't evidence."""
    frame = pd.DataFrame([{
        "symbol": "GGG", "cutoff_date": pd.Timestamp("2026-06-09"),
        "record_date": pd.NaT, "pay_date": pd.NaT, "kind": "rights",
        "cash_vnd": float("nan"), "ratio": 0.0008, "subscription_vnd": 10000.0,
        "source": "VCI", "parsed_from": "ISS/rights/par-fallback",
        "public_date": pd.Timestamp("2026-06-01"), "fetched_at": pd.NaT,
    }])
    _write(tmp_path, monkeypatch, "GGG", frame)
    out = div_data.read_dividend_history("GGG")
    assert out.iloc[0]["kind"] == "placement"


def test_row_with_no_usable_date_is_dropped(tmp_path, monkeypatch):
    frame = pd.DataFrame([{
        "symbol": "FFF", "cutoff_date": pd.NaT, "kind": "stock",
        "cash_vnd": float("nan"), "ratio": 0.1, "public_date": pd.NaT,
        "record_date": pd.NaT, "pay_date": pd.NaT, "subscription_vnd": float("nan"),
        "source": "VCI", "parsed_from": "x", "fetched_at": pd.NaT,
    }])
    _write(tmp_path, monkeypatch, "FFF", frame)
    assert div_data.read_dividend_history("FFF").empty


# ---------------------------------------------------------------------------
# 2. ISS classification against the real VCI payload shape
#
# Captured from the live endpoint (VCB / REE, 2026-08-10). The payload carries
# NO subscription/issue-price field for ISS events, so the event title is the
# only discriminator — an earlier version of this code looked for a price field
# and therefore never classified anything correctly.
# ---------------------------------------------------------------------------

def _iss(title_en, ratio):
    return {"event_code": "ISS", "event_title_en": title_en,
            "event_title_vi": "", "exright_date": "2026-04-28",
            "public_date": "2026-04-01", "record_date": None,
            "issue_date": None, "exercise_ratio": ratio,
            "value_per_share": None}


@pytest.mark.parametrize("title,ratio,expected_kind", [
    ("Share Issue - Stock dividend ratio 49.5%", 0.495, "stock"),
    ("Share Issue - Bonus Issue ratio 12.8%", 0.1279, "stock"),
    ("Share Issue - Private Placements ratio 6.5%", 0.065, "placement"),
    ("Share Issue - ESOP ratio 0.1%", 0.0008, "placement"),
    ("Share Issue - Rights Issue ratio 50.0%", 0.5, "rights"),
    ("Share Issue - Something Novel", 0.1, "placement"),
])
def test_iss_subtypes_from_real_titles(title, ratio, expected_kind):
    out = div_data._parse_events(pd.DataFrame([_iss(title, ratio)]))
    assert len(out) == 1
    assert out.iloc[0]["kind"] == expected_kind
    assert out.iloc[0]["ratio"] == pytest.approx(ratio)


def test_div_and_iss_both_parsed():
    """An earlier version kept only DIV, discarding every stock dividend and
    rights issue — i.e. the whole dilution picture."""
    raw = pd.DataFrame([
        {"event_code": "DIV", "event_title_en": "Cash Dividend - 450 VND",
         "event_title_vi": "", "exright_date": "2026-07-23",
         "public_date": "2026-07-01", "record_date": "2026-07-24",
         "payout_date": "2026-08-10", "exercise_ratio": 0.045,
         "value_per_share": 450.0, "issue_date": None},
        _iss("Share Issue - Stock dividend ratio 49.5%", 0.495),
        # Non-payout event types must be ignored entirely.
        {"event_code": "AGME", "event_title_en": "AGM", "event_title_vi": "",
         "exright_date": "2026-03-01", "public_date": "2026-02-01",
         "record_date": None, "issue_date": None, "exercise_ratio": None,
         "value_per_share": None},
    ])
    out = div_data._parse_events(raw)
    assert out["kind"].tolist() == ["stock", "cash"]  # sorted by ex_date
    cash = out[out.kind == "cash"].iloc[0]
    assert cash["cash_per_share_vnd"] == 450.0
    assert cash["pay_date"] == pd.Timestamp("2026-08-10")
