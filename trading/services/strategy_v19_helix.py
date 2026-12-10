"""V19 HELIX -- as-filed corporate net share-retirement (buyback) state machine.

Primary engine family: a *contractual, price-insensitive corporate bid*.  Entry
is triggered by an as-filed SEC fact -- trailing-twelve-month
``PaymentsForRepurchaseOfCommonStock`` relative to market value -- gated by a
falling as-filed share count (``CommonStockSharesOutstanding``).  This is not a
price trend, not cross-sectional momentum, not a carry yield on a bond, and not
a reversal; the conditioning event is a balance-sheet action plus a cash-flow
filing, both stamped with the filer's ``accepted`` datetime.

Point-in-time discipline
------------------------
* Tabulations use ``prevrpt == 0`` only (never a later restatement).
* A fact is usable only from its ``accepted`` timestamp forward.
* The net-share gate uses ``CommonStockSharesOutstanding`` (balance-sheet
  instant, ``qtrs == 0``), not ``EntityCommonStockSharesOutstanding`` (cover
  page, extremely sparse in the FSDS panel).

The module is a pure research engine: it imports no broker, V10.1, execution,
live-risk, or settings code.  It is intentionally honest about data blockers --
``audit_panel`` reports exactly what the restored panel can and cannot support.
"""

from __future__ import annotations

import csv
import gzip
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

BUYBACK_TAG = "PaymentsForRepurchaseOfCommonStock"
SHARES_TAG = "CommonStockSharesOutstanding"
COVER_SHARES_TAG = "EntityCommonStockSharesOutstanding"
DILUTED_SHARES_TAG = "WeightedAverageNumberOfDilutedSharesOutstanding"

WANTED_TAGS = {BUYBACK_TAG, SHARES_TAG, COVER_SHARES_TAG, DILUTED_SHARES_TAG}


@dataclass(frozen=True)
class HelixConfig:
    """Frozen single configuration.  One config only; no grid on the holdout."""

    max_names: int = 20
    stock_gross: float = 0.80
    total_gross: float = 0.90
    post_entry_weight_cap: float = 0.12
    buyback_quintile: float = 0.20
    inv_vol_days: int = 63
    stop_atr_mult: float = 2.5
    stop_clamp_lo: float = 0.08
    stop_clamp_hi: float = 0.12
    breakeven_ratchet: float = 0.15
    max_hold_months: int = 12
    base_cost_bps: float = 20.0
    overnight_extra_bps: float = 15.0
    cost_stress: float = 2.0
    borrow_bps: float = 25.0
    borrow_stress_bps: float = 300.0
    entry_delay_sessions: int = 1


@dataclass
class PanelAudit:
    path: str
    rows: int = 0
    filings: int = 0
    accepted_min: Optional[str] = None
    accepted_max: Optional[str] = None
    tag_rows: Dict[str, int] = field(default_factory=dict)
    tag_ciks: Dict[str, int] = field(default_factory=dict)
    buyback_ciks: int = 0
    shares_ciks: int = 0
    buyback_and_shares_ciks: int = 0
    holdout_rows: int = 0
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        return d


def _panel_path(path: str | Path) -> Path:
    p = Path(path)
    if p.is_dir():
        p = p / "panel.csv.gz"
    if not p.exists():
        raise FileNotFoundError(f"DATA BLOCKER: no panel at {p}")
    return p


def _parse_day(raw: str) -> Optional[date]:
    raw = (raw or "").strip().replace(".0", "")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).date()
    except ValueError:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None


def iter_panel_facts(
    path: str | Path,
    tags: Iterable[str] = WANTED_TAGS,
    period_end: Optional[date] = None,
) -> Iterator[dict]:
    """Yield ``prevrpt == 0`` rows for the wanted tags, streamed from gzip.

    A ``period_end`` filter is applied when supplied, but only on the filing's
    ``accepted`` date for point-in-time use is authoritative downstream.
    """
    wanted = set(tags)
    src = _panel_path(path)
    with src.open("rb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="rb") as gz:
            text = (line.decode("utf-8", "replace") for line in gz)
            reader = csv.DictReader(text)
            for row in reader:
                if row.get("prevrpt") not in ("0", None, ""):
                    continue
                if row.get("tag") not in wanted:
                    continue
                if period_end is not None:
                    accepted = _parse_day(row.get("accepted", ""))
                    if accepted is None or accepted > period_end:
                        continue
                yield row


def audit_panel(
    path: str | Path,
    holdout_start: date = date(2025, 1, 1),
    holdout_end: date = date(2026, 12, 31),
) -> PanelAudit:
    """Deterministic coverage audit.  This is the cheap first experiment."""
    src = _panel_path(path)
    audit = PanelAudit(path=str(src))
    seen_filings = set()
    tag_ciks: Dict[str, set] = {t: set() for t in WANTED_TAGS}
    for row in iter_panel_facts(src):
        audit.rows += 1
        adsh = row.get("adsh", "")
        if adsh and adsh not in seen_filings:
            seen_filings.add(adsh)
        accepted = _parse_day(row.get("accepted", ""))
        if accepted is not None:
            a = accepted.isoformat()
            if audit.accepted_min is None or a < audit.accepted_min:
                audit.accepted_min = a
            if audit.accepted_max is None or a > audit.accepted_max:
                audit.accepted_max = a
            if holdout_start <= accepted <= holdout_end:
                audit.holdout_rows += 1
        tag = row.get("tag")
        cik = row.get("cik", "")
        audit.tag_rows[tag] = audit.tag_rows.get(tag, 0) + 1
        if cik:
            tag_ciks[tag].add(cik)
    audit.filings = len(seen_filings)
    audit.tag_ciks = {t: len(s) for t, s in tag_ciks.items()}
    audit.buyback_ciks = audit.tag_ciks.get(BUYBACK_TAG, 0)
    audit.shares_ciks = audit.tag_ciks.get(SHARES_TAG, 0)
    audit.buyback_and_shares_ciks = len(
        tag_ciks[BUYBACK_TAG] & tag_ciks[SHARES_TAG]
    )
    if audit.accepted_max is not None and _parse_day(audit.accepted_max) < holdout_start:
        audit.notes.append(
            "BLOCKER: panel accepted_max < requested holdout_start; the frozen "
            "holdout has zero as-filed fundamentals and cannot be measured."
        )
    if audit.holdout_rows == 0:
        audit.notes.append(
            "BLOCKER: zero as-filed rows inside the requested holdout window."
        )
    if audit.tag_rows.get(BUYBACK_TAG, 0) == 0:
        audit.notes.append("BLOCKER: no buyback tag rows.")
    if audit.tag_rows.get(SHARES_TAG, 0) == 0:
        audit.notes.append("BLOCKER: no CommonStockSharesOutstanding rows.")
    audit.notes.append(
        "Gate uses CommonStockSharesOutstanding (balance-sheet instant), not "
        "EntityCommonStockSharesOutstanding (cover page, sparse)."
    )
    return audit


def load_crosswalk(path: str | Path) -> Dict[str, str]:
    """Load a free SEC ticker -> zero-padded CIK map (CSV: ticker,cik).

    The committed free bundle ships no crosswalk; this is a hard data blocker
    until it is committed.  The runner reports it explicitly.
    """
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(f"DATA BLOCKER: no ticker<->CIK crosswalk at {src}")
    out: Dict[str, str] = {}
    with src.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            ticker = (row.get("ticker") or "").strip().upper()
            cik = (row.get("cik") or row.get("cik_str") or "").strip()
            if ticker and cik:
                out[ticker] = cik.zfill(10)
    return out


def compute_buyback_signals(
    path: str | Path,
    crosswalk: Dict[str, str],
    asof: date,
) -> List[dict]:
    """As-filed signal snapshot at ``asof`` for CIKs present in ``crosswalk``.

    TTM buyback is the sum of the last four as-filed quarterly
    ``PaymentsForRepurchaseOfCommonStock`` facts accepted on or before ``asof``.
    Net share change compares the latest as-filed ``CommonStockSharesOutstanding``
    with the latest fact at least ~300 days older.
    """
    cik_to_ticker = {v: k for k, v in crosswalk.items()}
    buybacks: Dict[str, List[Tuple[date, float]]] = {}
    shares: Dict[str, List[Tuple[date, float]]] = {}
    for row in iter_panel_facts(path, period_end=asof):
        cik = row.get("cik", "")
        if cik not in cik_to_ticker:
            continue
        accepted = _parse_day(row.get("accepted", ""))
        if accepted is None:
            continue
        try:
            value = float(row.get("value") or "nan")
        except ValueError:
            continue
        if value != value:
            continue
        tag = row.get("tag")
        if tag == BUYBACK_TAG and str(row.get("qtrs")) in ("1", "4"):
            buybacks.setdefault(cik, []).append((accepted, value))
        elif tag == SHARES_TAG and str(row.get("qtrs")) in ("0", ""):
            shares.setdefault(cik, []).append((accepted, value))
    out: List[dict] = []
    for cik, ticker in cik_to_ticker.items():
        b = sorted(buybacks.get(cik, []))
        s = sorted(shares.get(cik, []))
        if not s:
            continue
        latest = s[-1]
        prior = next((x for x in reversed(s) if (latest[0] - x[0]).days >= 300), None)
        net_share_yoy = None
        if prior and prior[1] > 0:
            net_share_yoy = latest[1] / prior[1] - 1.0
        ttm = sum(v for _, v in b[-4:]) if b else 0.0
        out.append(
            {
                "ticker": ticker,
                "cik": cik,
                "buyback_ttm": ttm,
                "shares": latest[1],
                "net_share_yoy": net_share_yoy,
                "latest_share_accepted": latest[0].isoformat(),
            }
        )
    return out
