"""Odd-lot / small-lot priority sleeve in SEC issuer self-tender offers (2011-2025).

Builds a point-in-time catalog from SEC EDGAR SC TO-I and SC TO-I/A filings,
restricts to exchange-listed common stock cash tenders, classifies odd-lot
priority vs explicit denial, records filing date, original expiration (never
overwritten by extension look-ahead), offer price range, final clearing price,
proration factor, and explicit terminations, then runs a causal backtest and
combined US Treasury ladder + tuition funding evaluation.

Offline tests & repeatable runs use the local JSON/CSV cache under --cache-dir;
--refresh builds or updates that cache from free SEC EDGAR, Yahoo Chart, and
US Treasury (home.treasury.gov) endpoints.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import gzip
import html
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

SEC_USER_AGENT = (
    os.environ.get("SEC_USER_AGENT") or ""
).strip() or "QuantTrader V19 research ops@quanttrader.local"
WEB_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

EFTS_QUERY = (
    '"odd lot" OR "odd-lot" OR "odd lots" OR "odd-lots" OR '
    '"small lot" OR "small-lot" OR "fewer than 100" OR "less than 100" OR '
    '"fewer than one hundred" OR "less than one hundred"'
)

ALLOWED_EXCHANGES = {
    "NASDAQ",
    "NYSE",
    "NYSE AMERICAN",
    "NYSE MKT",
    "AMEX",
    "CBOE",
    "BATS",
    "NYSE ARCA",
}
YAHOO_LISTED_EXCH = {"NMS", "NGM", "NCM", "NYQ", "ASE", "BTS", "PCX", "CBO"}
BAD_TICKERS = {
    "THE", "AND", "FOR", "INC", "CORP", "LTD", "LLC", "PER", "USD", "SEC",
    "USA", "NYSE", "AMEX", "OTC", "NOT", "ALL", "CASH", "NONE", "FORM", "OFFER",
    "CLASS", "STOCK", "SHARE", "SHARES", "COMMON", "TENDER", "ITEM", "RULE",
    "NASDA", "NASD", "OTCQX", "OTCQB", "OTCBB", "PINK", "EDGAR", "GLOBE",
}

MONTH_MAP = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}

# Exact operator funding schedule (matching tools/v19_score.py)
FUND_START = date(2027, 3, 1)
FUND_END = date(2034, 6, 1)
FUND_PAYMENTS = (
    date(2030, 9, 1),
    date(2031, 9, 1),
    date(2032, 9, 1),
    date(2033, 9, 1),
)
FUND_PAYMENT_AMOUNT = 100_000.0
FUND_START_EQUITY = 100_000.0
FUND_TARGET_TERMINAL = 100_000.0
ST_TAX_RATE = 0.37


class _RateLimiter:
    """Thread-safe polite token pacing for SEC EDGAR (<= 8.5 req/s)."""

    def __init__(self, rate_per_sec: float = 8.0) -> None:
        self._interval = 1.0 / max(rate_per_sec, 0.5)
        self._lock = threading.Lock()
        self._next = time.monotonic()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                time.sleep(self._next - now)
            self._next = max(now, self._next) + self._interval


_SEC_LIMITER = _RateLimiter(9.0)


def _http_get(
    url: str,
    *,
    headers: dict[str, str],
    timeout: int = 30,
    max_bytes: int | None = None,
    sec_limit: bool = False,
    retries: int = 3,
) -> bytes:
    last_exc: Exception | None = None
    for attempt in range(retries):
        if sec_limit:
            _SEC_LIMITER.wait()
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(max_bytes) if max_bytes else resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (404, 400):
                raise
            time.sleep(0.5 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(0.5 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def strip_html(raw: str) -> str:
    """Convert SEC HTML/SGML bytes into normalized plain text."""
    no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    no_tags = re.sub(r"<[^>]+>", " ", no_script)
    text = html.unescape(no_tags)
    return re.sub(r"\s+", " ", text).strip()


def _parse_us_date(text: str) -> str | None:
    """Parse 'June 27, 2012' or 'Jun. 5, 2024' into ISO YYYY-MM-DD."""
    m = re.search(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
        r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\.?\s+(\d{1,2}),?\s+(20\d{2})\b",
        text,
        flags=re.I,
    )
    if not m:
        return None
    mon = MONTH_MAP.get(m.group(1).lower().rstrip("."))
    day = int(m.group(2))
    year = int(m.group(3))
    if not mon or not (1 <= day <= 31):
        return None
    try:
        return date(year, mon, day).isoformat()
    except ValueError:
        return None


def _to_float(num_str: str) -> float | None:
    try:
        val = float(num_str.replace(",", "").strip())
        return val if math.isfinite(val) and val > 0 else None
    except ValueError:
        return None


def _detect_currency(text: str, match_start: int | None = None) -> str:
    """Detect non-USD tender currency near purchase-price clauses (e.g. Canadian C$/CAD)."""
    if match_start is not None:
        prefix = text[max(0, match_start - 10) : match_start]
        if re.search(r"(?:^|[\s(>/])(?:C|CAD|CDN|CA|A|HK|NZ|S)\s*$", prefix, flags=re.I):
            return "NON_USD"
    head_cover = text[:4500]
    if re.search(
        r"(?:offer\s+to\s+purchase\s+for\s+cash\s+up\s+to|purchase\s+price\s+(?:of\s+)?not\s+(?:less|greater)\s+than)"
        r".{0,160}?(?:C\s*\$|CAD\s*\$?|CDN\s*\$)",
        head_cover,
        flags=re.I | re.S,
    ) and not re.search(r"(?:US\s*\$|U\.S\.\s*\$)", head_cover[:2500], flags=re.I):
        return "NON_USD"
    return "USD"


def parse_offer_prices(text: str) -> dict[str, Any]:
    """Extract tender pricing structure (fixed vs Dutch auction min/max) and currency from Offer text."""
    head = text[:20_000]
    # 1. Dutch auction: "Not Less Than $X Per Share Nor Greater Than $Y Per Share"
    dutch_pats = (
        r"(?:not\s+(?:less|lower)\s+than|at\s+least)\s*(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})"
        r"[^$\n]{0,50}?(?:nor|and\s+not|or\s+not)\s+(?:greater|more|higher)\s+than\s*"
        r"(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})",
        r"(?:not\s+(?:greater|more|higher)\s+than)\s*(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})"
        r"[^$\n]{0,50}?(?:nor|and\s+not|or\s+not)\s+(?:less|lower)\s+than\s*"
        r"(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})",
        r"(?:price\s+(?:per\s+share\s+)?(?:between|ranging\s+from|of\s+between))\s*"
        r"(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s*(?:and|to|-)\s*(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s*per",
    )
    for pat in dutch_pats:
        m = re.search(pat, head, flags=re.I)
        if m:
            p1, p2 = _to_float(m.group(1)), _to_float(m.group(2))
            if p1 and p2 and 0.25 <= min(p1, p2) <= max(p1, p2) <= 2500.0:
                curr = _detect_currency(head, m.start(1))
                return {
                    "offer_type": "dutch_auction",
                    "offer_price_min": min(p1, p2),
                    "offer_price_max": max(p1, p2),
                    "currency": curr,
                }

    # 2. Fixed price patterns (prefer header/title before summary tables)
    fixed_pats = (
        r"(?:purchase\s+price|tender\s+price|offer\s+price)\s+(?:of|equal\s+to)\s*"
        r"(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s*(?:net\s+)?(?:in\s+cash\s+)?per\s+(?:common\s+|ordinary\s+)?share",
        r"at\s+(?:a\s+)?(?:price\s+of\s+)?(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s*(?:net\s+)?(?:in\s+cash\s+)?per\s+(?:common\s+|ordinary\s+)?share",
        r"(?:for|at)\s+(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s+per\s+share\s+in\s+cash",
        r"(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s+net\s+per\s+share",
        r"(?:US\s*|C\s*)?\$\s*(\d[\d,]*\.?\d{0,4})\s+per\s+(?:common\s+|ordinary\s+)?share",
    )
    for pat in fixed_pats:
        for m in re.finditer(pat, head, flags=re.I):
            p = _to_float(m.group(1))
            # Skip par value like $0.001 or $0.01 near "par value"
            ctx_before = head[max(0, m.start() - 35) : m.start()].lower()
            if "par value" in ctx_before:
                continue
            if p and 0.25 <= p <= 2500.0:
                curr = _detect_currency(head, m.start(1))
                return {
                    "offer_type": "fixed_price",
                    "offer_price_min": p,
                    "offer_price_max": p,
                    "currency": curr,
                }
    return {"offer_type": "unknown", "offer_price_min": None, "offer_price_max": None, "currency": "USD"}


def parse_original_expiration(text: str, filing_date_iso: str) -> str | None:
    """Parse initial expiration date from the initial SC TO-I / Offer to Purchase."""
    fdate = date.fromisoformat(filing_date_iso)
    head = text[:65_000]
    pats = (
        r"(?:will\s+expire|expires?|expiration\s+(?:date|time))\s*(?:at|on|is)?.{0,170}?(?:\bon|\bat\s+the\s+end\s+of(?:\s+the\s+day\s+on)?)\s+"
        r"(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+)?"
        r"([A-Za-z]+\.?\s+\d{1,2},?\s+20\d{2})",
        r"proration\s+period\s+and\s+withdrawal\s+rights\s+will\s+expire.{0,160}?(?:\bon|\bat\s+the\s+end\s+of(?:\s+the\s+day\s+on)?)\s+"
        r"(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+)?"
        r"([A-Za-z]+\.?\s+\d{1,2},?\s+20\d{2})",
        r"initially\s+scheduled\s+to\s+expire.{0,120}?\bon\s+"
        r"([A-Za-z]+\.?\s+\d{1,2},?\s+20\d{2})",
    )
    for pat in pats:
        for m in re.finditer(pat, head, flags=re.I):
            parsed = _parse_us_date(m.group(1))
            if parsed:
                dt = date.fromisoformat(parsed)
                if fdate < dt <= fdate + timedelta(days=150):
                    return parsed
    return None


def classify_security_and_listing(
    text: str,
    *,
    company_name: str,
    sic: str,
    sub_tickers: list[str],
    sub_exchanges: list[str],
    ticker_exchange_map: dict[str, tuple[str, str]],
) -> dict[str, Any]:
    """Classify asset type, fund/REIT exclusion, and exchange-listed common stock proof."""
    head = text[:16_000]
    lower_head = head.lower()
    lower_name = company_name.lower()

    # Check non-common securities before common-stock detection
    if any(
        k in lower_head[:3500]
        for k in (
            "options to purchase",
            "option exchange",
            "exchange certain outstanding stock options",
            "restricted stock units",
            "underwater options",
            "eligible options",
        )
    ):
        return {"security_class": "option_exchange", "is_listed_common": False, "ticker": None, "exchange": None}

    if (
        re.search(
            r"\b(?:convertible\s+(?:senior\s+)?(?:notes?|debentures?)|senior\s+notes?|subordinated\s+notes?)\b",
            lower_head[:2500],
        )
        and "common stock" not in lower_head[:1500]
        and "common shares" not in lower_head[:1500]
        and "ordinary shares" not in lower_head[:1500]
    ):
        return {"security_class": "debt_tender", "is_listed_common": False, "ticker": None, "exchange": None}

    if (
        re.search(r"\b(?:warrants?\s+to\s+purchase|offer\s+to\s+(?:purchase|exchange)[^.]{0,60}warrants?)\b", lower_head[:2500])
        and "of its common stock" not in lower_head[:2000]
        and "shares of common stock" not in lower_head[:2000]
    ):
        return {"security_class": "warrant_tender", "is_listed_common": False, "ticker": None, "exchange": None}

    if (
        re.search(
            r"offer\s+to\s+purchase[^.\n]{0,120}\b(?:preferred\s+stock|preferred\s+shares|depositary\s+shares)\b",
            lower_head[:3000],
        )
        and not re.search(
            r"offer\s+to\s+purchase[^.\n]{0,120}\b(?:common\s+stock|common\s+shares|ordinary\s+shares)\b",
            lower_head[:2000],
        )
    ):
        return {"security_class": "preferred_tender", "is_listed_common": False, "ticker": None, "exchange": None}

    if (
        "offer to exchange" in lower_head[:2000]
        and "offer to purchase for cash" not in lower_head[:2500]
        and "for cash" not in lower_head[:1800]
    ):
        return {"security_class": "exchange_split_off", "is_listed_common": False, "ticker": None, "exchange": None}

    # Unlisted / closed-end interval funds / non-listed REITs
    is_fund_text = any(
        k in lower_head[:10_000] or k in lower_name
        for k in (
            "closed-end management investment company",
            "closed-end investment company",
            "non-diversified, closed-end",
            "diversified, closed-end",
            "interval fund",
            "rule 23c-3",
            "investment company act of 1940",
            "no established trading market",
            "not listed on any national securities exchange",
            "shares are not traded on any securities exchange",
            "periodic repurchase offer",
            "tender offer by a non-traded",
        )
    )
    if str(sic).strip() == "6726" or is_fund_text or (
        str(sic).strip() == "" and any(w in lower_name for w in ("fund", "income", "reit", "trust"))
    ):
        return {"security_class": "unlisted_or_closed_end_fund", "is_listed_common": False, "ticker": None, "exchange": None}

    if not re.search(
        r"\b(?:common\s+stock|common\s+shares|ordinary\s+shares|class\s+[ab]\s+(?:common\s+)?(?:stock|shares)|american\s+depositary\s+shares|adss?)\b",
        lower_head[:4000],
    ):
        return {"security_class": "non_common_other", "is_listed_common": False, "ticker": None, "exchange": None}

    # SPAC trust-account redemption tenders are not corporate self-tender buybacks
    if (
        str(sic).strip() == "6770"
        or ("initial business combination" in lower_head[:8000] and "trust account" in lower_head[:8000])
        or ("extension amendment" in lower_head[:6000] and "trust account" in lower_head[:6000])
    ):
        return {"security_class": "spac_redemption", "is_listed_common": False, "ticker": None, "exchange": None}

    # Exchange + ticker extraction (point-in-time filing text first, then SEC metadata)
    ticker: str | None = None
    exchange: str | None = None
    body_scan = text[:80_000]
    low_scan = body_scan.lower()

    # Reject pre-listing non-traded REITs / Trusts even if ticker listed years later
    if any(
        k in low_scan
        for k in (
            "no public trading market",
            "no active trading market",
            "shares are not currently listed",
            "prior to our listing",
        )
    ) and not any(k in low_scan[:15_000] for k in ("has listed its", "were listed on the", "commencing on")):
        return {"security_class": "unlisted_or_closed_end_fund", "is_listed_common": False, "ticker": None, "exchange": None}

    ex_pats = (
        r"\b(NASDAQ|NYSE\s+American|NYSE\s+MKT|NYSE|AMEX)\b[^.\n]{0,20}?[:“\"']+\s*([A-Z]{1,5}(?:\.[A-Z])?)(?![a-z])",
        r"(New York Stock Exchange|Nasdaq\s+(?:Global|Capital|Select|Stock)?\s*Market|NYSE\s+American|NYSE\s+MKT)\b.{0,120}?\bsymbol\s*(?:is|of)?\s*[:“\"']?\s*([A-Z]{1,5}(?:\.[A-Z])?)(?![a-z])",
        r"traded\s+on\s+(?:the\s+)?(NYSE|Nasdaq|New York Stock Exchange|NYSE\s+American|AMEX)\b.{0,120}?\bunder\s+(?:the\s+)?(?:ticker\s+|trading\s+)?symbol\s*(?:is|of)?\s*[:“\"']?\s*([A-Z]{1,5}(?:\.[A-Z])?)(?![a-z])",
        r"(?:ticker|trading)\s+symbol\s*[:“\"']\s*([A-Z]{1,5}(?:\.[A-Z])?)(?![a-z])[^.\n]{0,80}\b(NYSE|Nasdaq|New York Stock Exchange)\b",
    )
    for pat_idx, pat in enumerate(ex_pats):
        for m in re.finditer(pat, body_scan):
            raw_ex, cand = (m.group(2), m.group(1)) if pat_idx == 3 else (m.group(1), m.group(2))
            cand_u = cand.strip().upper()
            if cand_u not in BAD_TICKERS and len(cand_u) >= 1:
                raw_ex_u = raw_ex.strip().upper()
                if "NEW YORK STOCK EXCHANGE" in raw_ex_u or raw_ex_u == "NYSE":
                    exchange = "NYSE"
                elif "NASDAQ" in raw_ex_u:
                    exchange = "NASDAQ"
                else:
                    exchange = raw_ex_u
                ticker = cand_u
                break
        if ticker:
            break

    # Determine if text itself asserts a major US exchange (preventing pre-listing REIT fallback)
    text_mentions_exchange = any(
        k in low_scan
        for k in (
            "new york stock exchange",
            "nyse",
            "nasdaq stock market",
            "nasdaq global",
            "nasdaq capital",
            "nyse american",
            "nyse mkt",
            "under the symbol",
            "ticker symbol",
        )
    )

    # Fall back to SEC submissions or company_tickers_exchange.json only for non-REITs OR exchange-confirmed filings
    allow_meta_fallback = (str(sic).strip() != "6798") or text_mentions_exchange
    if not ticker and allow_meta_fallback:
        for t, ex in zip(sub_tickers, sub_exchanges):
            tu = str(t).strip().upper()
            exu = str(ex or "").strip().upper()
            if tu and exu in ALLOWED_EXCHANGES:
                ticker, exchange = tu, exu
                break
    if not ticker and sub_tickers and allow_meta_fallback:
        for t in sub_tickers:
            tu = str(t).strip().upper()
            if tu in ticker_exchange_map:
                _, exu = ticker_exchange_map[tu]
                if exu.upper() in ALLOWED_EXCHANGES:
                    ticker, exchange = tu, exu.upper()
                    break
    # EFTS display_name sometimes embeds historical ticker like "HESKA CORP (HSKA) (CIK ...)"
    if not ticker and text_mentions_exchange:
        m_disp = re.search(r"\(([A-Z]{1,5})\)\s*\(CIK", company_name)
        if m_disp and m_disp.group(1) not in BAD_TICKERS:
            ticker = m_disp.group(1)
            exchange = "NASDAQ" if "nasdaq" in low_scan else "NYSE"

    # Reject explicit OTC-only quotes without major US exchange listing
    if not exchange:
        if any(k in text[:45_000].lower() for k in ("otcqb", "otcqx", "pink sheets", "otcbb", "over-the-counter")):
            return {"security_class": "otc_unlisted", "is_listed_common": False, "ticker": ticker, "exchange": "OTC"}
        return {"security_class": "unverified_exchange", "is_listed_common": False, "ticker": ticker, "exchange": None}

    if exchange.upper() not in ALLOWED_EXCHANGES:
        return {"security_class": f"non_us_or_otc_{exchange}", "is_listed_common": False, "ticker": ticker, "exchange": exchange}

    if not ticker:
        return {"security_class": "missing_ticker", "is_listed_common": False, "ticker": None, "exchange": exchange}

    # Exclude 5-letter mutual-fund / interval-fund tickers ending in X (e.g., CPRDX)
    if len(ticker) == 5 and ticker.endswith("X") and not text_mentions_exchange:
        return {"security_class": "unlisted_or_closed_end_fund", "is_listed_common": False, "ticker": ticker, "exchange": exchange}

    return {
        "security_class": "exchange_listed_common",
        "is_listed_common": True,
        "ticker": ticker,
        "exchange": exchange.upper(),
    }


def classify_odd_lot_clause(
    initial_text: str,
    amendment_texts: list[str] | None = None,
) -> dict[str, Any]:
    """Read actual small-lot/odd-lot paragraphs and classify grant vs explicit denial."""
    odd_pat = re.compile(
        r"(odd[- ]?lots?|small[- ]?lots?|(?:fewer|less)\s+than\s+(?:100|one\s+hundred)\s+shares?)",
        flags=re.I,
    )
    denial_pats = (
        r"\bno\s+(?:“|\"|')?odd[- ]?lot(?:”|\"|')?\s+priority\b",
        r"\bnot\s+(?:be\s+)?(?:given|granted|accorded|afforded|entitled\s+to)\s+(?:any\s+)?(?:odd[- ]?lot\s+)?priority\b",
        r"\bdoes\s+not\s+(?:provide|include|offer|grant|contain)[^.]{0,90}?\bodd[- ]?lot\s+priority\b",
        r"\bwill\s+not\s+give\s+(?:any\s+)?priority\b",
        r"\bwithout\s+(?:any\s+)?(?:odd[- ]?lot\s+)?priority\b",
        r"\bno\s+preferential\s+treatment\b",
        r"\beven\s+if\s+(?:you|they|such\s+holder)\s+own[s]?\s+(?:fewer|less)\s+than\s+100\b",
        r"\b(?:odd[- ]?lot(?:s|\s+holders?)?)[^.]{0,90}?\bwill\s+(?:also\s+)?be\s+(?:subject\s+to\s+proration|prorated)\b",
    )
    grant_pats = (
        r"\bodd[- ]?lot(?:”|\"|')?\s+priority\b",
        r"\bfirst,?\s+(?:we\s+will\s+)?(?:purchase|accept)\s+(?:all\s+)?(?:shares\s+)?[^.]{0,100}?\bodd[- ]?lots?\b",
        r"\baccepted\s+in\s+full\b",
        r"\bwithout\s+(?:subjecting\s+them\s+to\s+|being\s+subject\s+to\s+)?proration\b",
        r"\bnot\s+(?:be\s+)?subject\s+to\s+proration\b",
        r"\bprior\s+to\s+(?:any\s+)?proration\b",
        r"\bbefore\s+(?:prorating|any\s+other\s+(?:shares|tenders))\b",
        r"\bpriority\s+(?:will\s+be\s+given|over\s+other)\b",
        r"\bunless\s+you\s+(?:hold|own)[^.]{0,60}?(?:fewer|less)\s+than\s+100\b",
    )

    # First check amendments for explicit priority removal (e.g. BLBD 2018-04)
    remove_pat = re.compile(
        r"(?:remov|eliminat)(?:e|ed|ing|es)\s+(?:the\s+)?(?:“|\"|')?odd[- ]?lot(?:”|\"|')?\s+priority",
        flags=re.I,
    )
    for atxt in amendment_texts or []:
        m_rem = remove_pat.search(atxt)
        if m_rem:
            s = max(0, m_rem.start() - 80)
            e = min(len(atxt), m_rem.end() + 120)
            return {
                "priority_status": "priority_removed_in_amendment",
                "priority_granted": False,
                "lot_max_shares": 99,
                "clause_snippet": atxt[s:e],
            }

    matches = list(odd_pat.finditer(initial_text))
    if not matches:
        return {
            "priority_status": "no_odd_lot_clause",
            "priority_granted": False,
            "lot_max_shares": 99,
            "clause_snippet": "",
        }

    denial_hit = ""
    grant_hit = ""
    any_snippet = ""
    for m in matches[:40]:
        s = max(0, m.start() - 180)
        e = min(len(initial_text), m.end() + 260)
        para = initial_text[s:e]
        if not any_snippet:
            any_snippet = para
        low_p = para.lower()
        # Check sentence-level denials before checking grants
        if any(re.search(dp, low_p) for dp in denial_pats):
            denial_hit = para
        elif any(re.search(gp, low_p) for gp in grant_pats):
            grant_hit = para

    # Threshold check (usually "fewer than 100" -> 99; support "fewer than 50" -> 49 etc.)
    lot_max = 99
    m_thr = re.search(r"(?:fewer|less)\s+than\s+(100|50|500|1,?000)\s+shares", initial_text[:150_000], flags=re.I)
    if m_thr:
        lot_max = int(m_thr.group(1).replace(",", "")) - 1

    # Explicit denial overrides generic table-of-contents mention if present without affirmative section grant
    if denial_hit and not grant_hit:
        return {
            "priority_status": "priority_denied",
            "priority_granted": False,
            "lot_max_shares": lot_max,
            "clause_snippet": denial_hit,
        }
    if denial_hit and grant_hit:
        # Inspect whether an explicit "no odd lot priority" statement applies globally
        if re.search(
            r"\bno\s+odd[- ]?lot\s+priority\b|\bnot\s+be\s+given\s+priority\b|\bodd[- ]?lots?\s+will\s+not\b",
            denial_hit.lower(),
        ):
            return {
                "priority_status": "priority_denied",
                "priority_granted": False,
                "lot_max_shares": lot_max,
                "clause_snippet": denial_hit,
            }
    if grant_hit:
        return {
            "priority_status": "priority_granted",
            "priority_granted": True,
            "lot_max_shares": lot_max,
            "clause_snippet": grant_hit,
        }
    return {
        "priority_status": "odd_lot_mentioned_unclear",
        "priority_granted": False,
        "lot_max_shares": lot_max,
        "clause_snippet": any_snippet,
    }


def has_proration_cap(text: str) -> bool:
    """True when offer has a share/dollar cap or proration risk rather than 'any and all'."""
    head = text[:12_000].lower()
    if re.search(r"any\s+and\s+all\s+(?:outstanding\s+)?shares", head) and "proration" not in head[:6000]:
        return False
    return bool(
        re.search(
            r"\bup\s+to\s+(?:\$?\s*\d[\d,]*|all\s+of\s+the)\b|\bmaximum\s+(?:aggregate|number|purchase)\b|\bproration\b",
            head,
        )
    )


def parse_amendment_outcomes(
    initial_filing_date: str,
    original_expiration: str,
    initial_offer_type: str,
    offer_price_min: float,
    priority_granted: bool,
    amendments: list[dict[str, str]],
) -> dict[str, Any]:
    """Parse termination, final expiration, clearing price, and proration from SC TO-I/A chain."""
    terminated = False
    terminated_date: str | None = None
    termination_snippet = ""
    final_exp = original_expiration
    final_clearing = offer_price_min if initial_offer_type == "fixed_price" else None
    ordinary_proration_pct: float | None = None
    final_result_date: str | None = None

    term_pats = (
        r"(?:company|issuer|[a-z]+\s+(?:inc\.|corp\.|corporation))\s+(?:has\s+|hereby\s+)?terminated\s+(?:the|its)\s+(?:previously\s+announced\s+)?(?:tender\s+)?offer",
        r"announces?\s+(?:the\s+)?termination\s+of\s+(?:its\s+)?(?:previously\s+announced\s+)?(?:tender\s+)?offer",
        r"notice\s+of\s+termination\s+of\s+(?:tender\s+)?offer",
        r"(?:decided|determined|elected)\s+to\s+(?:terminate|withdraw)\s+(?:the|its)\s+(?:tender\s+)?offer",
        r"hereby\s+(?:terminates|withdraws)\s+(?:the|its)\s+(?:tender\s+)?offer",
        r"no\s+shares\s+(?:were|will\s+be)\s+(?:accepted\s+for\s+)?(?:purchase[d]?|acquired)\s+(?:pursuant\s+to|in)\s+the\s+(?:tender\s+)?offer",
    )

    for amd in sorted(amendments, key=lambda x: x["file_date"]):
        fdate = amd["file_date"]
        txt = amd.get("text", "")
        lead = txt[:20_000]
        low_lead = lead.lower()

        is_final_ann = any(
            k in low_lead[:6000]
            for k in (
                "final results",
                "final count",
                "preliminary results",
                "proration factor",
                "accepted for purchase",
                "accepted for payment",
                "has expired",
                "expired at",
            )
        )
        if is_final_ann:
            final_result_date = fdate

        if (
            not is_final_ann
            and any(re.search(tp, low_lead) for tp in term_pats)
            and "unless the offer is extended or terminated" not in low_lead[:800]
        ):
            if not terminated:
                terminated = True
                terminated_date = fdate
                for tp in term_pats:
                    mt = re.search(tp, low_lead)
                    if mt:
                        s = max(0, mt.start() - 60)
                        e = min(len(lead), mt.end() + 100)
                        termination_snippet = lead[s:e]
                        break

        # Parse final/extended expiration date
        for exp_pat in (
            r"(?:offer|tender offer)[^.\n]{0,60}?(?:expired|extended[^.\n]{0,40}?to)[^.\n]{0,60}?\bon\s+([A-Za-z]+\.?\s+\d{1,2},?\s+20\d{2})",
            r"expiration\s+(?:date|time)[^.\n]{0,80}?(?:extended|is\s+now)\s+to[^.\n]{0,40}?\b([A-Za-z]+\.?\s+\d{1,2},?\s+20\d{2})",
        ):
            me = re.search(exp_pat, lead, flags=re.I)
            if me:
                cand_dt = _parse_us_date(me.group(1))
                if cand_dt and cand_dt >= original_expiration:
                    final_exp = cand_dt

        # Parse final clearing price in completed amendments
        for px_pat in (
            r"(?:final\s+)?purchase\s+price\s+(?:of|equal\s+to)\s*\$\s*(\d[\d,]*\.?\d{0,4})\s+per\s+(?:common\s+)?share",
            r"accepted\s+(?:for\s+(?:purchase|payment)\s+)?[^.\n]{0,80}?\bat\s+(?:a\s+(?:final\s+)?(?:purchase\s+)?price\s+of\s+)?\$\s*(\d[\d,]*\.?\d{0,4})\s+per\s+share",
        ):
            mp = re.search(px_pat, lead, flags=re.I)
            if mp:
                px = _to_float(mp.group(1))
                if px and offer_price_min * 0.5 <= px <= max(offer_price_min * 3.0, 2500.0):
                    final_clearing = px
                    break

        # Parse final proration / acceptance ratio
        for pr_pat in (
            r"(?:final|preliminary)\s+proration\s+(?:factor|percentage|rate)[^.\n]{0,90}?(?:is|was|of|at|approximately|approx\.?|about)?\s*(\d{1,3}(?:\.\d{1,4})?)\s*%",
            r"accepted\s+(?:for\s+(?:payment|purchase)\s+)?(?:approximately|approx\.?|about)?\s*(\d{1,3}(?:\.\d{1,4})?)\s*%\s+of\s+(?:the\s+|all\s+)?(?:shares|properly\s+tendered)",
            r"pro\s+rata\s+basis[^.\n]{0,90}?(\d{1,3}(?:\.\d{1,4})?)\s*%",
        ):
            mpr = re.search(pr_pat, lead, flags=re.I)
            if mpr:
                pct = _to_float(mpr.group(1))
                if pct and 0.0 < pct <= 100.0:
                    ordinary_proration_pct = pct
                    break
        if ordinary_proration_pct is None and is_final_ann and any(
            k in low_lead for k in ("not oversubscribed", "without proration", "no proration", "all shares validly tendered")
        ):
            ordinary_proration_pct = 100.0

    # Settlement date: for completed offer, final press release date (or final_exp + 4 BDs)
    if terminated and terminated_date:
        settle_dt = pd.Timestamp(terminated_date) + pd.offsets.BDay(1)
        odd_ratio = 0.0
    else:
        odd_ratio = 1.0 if priority_granted else (
            (ordinary_proration_pct / 100.0) if ordinary_proration_pct is not None else 1.0
        )
        base_settle = pd.Timestamp(final_exp) + pd.offsets.BDay(4)
        if final_result_date:
            res_ts = pd.Timestamp(final_result_date)
            # Final SC TO-I/A is usually filed on the final payment/settlement date (T+3..T+5)
            settle_dt = max(res_ts, pd.Timestamp(final_exp) + pd.offsets.BDay(2))
            if (settle_dt - pd.Timestamp(final_exp)).days > 21:
                settle_dt = base_settle
        else:
            settle_dt = base_settle

    if final_clearing is None:
        final_clearing = offer_price_min

    return {
        "terminated": terminated,
        "terminated_date": terminated_date,
        "termination_snippet": termination_snippet,
        "final_expiration": final_exp,
        "settlement_date": settle_dt.strftime("%Y-%m-%d"),
        "final_clearing_price": float(final_clearing),
        "ordinary_proration_pct": ordinary_proration_pct,
        "odd_lot_acceptance_ratio": float(odd_ratio),
    }


def fetch_master_and_efts(
    cache_dir: Path, *, offline: bool = False
) -> tuple[list[dict[str, str]], list[dict[str, Any]], dict[str, tuple[str, str]]]:
    """Download/load cached SEC 2011-2025 SC TO-I & SC TO-I/A master index + EFTS odd-lot hits."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    master_path = cache_dir / "master_sc_to.json.gz"
    efts_path = cache_dir / "efts_odd_lot_hits.json"
    exch_path = cache_dir / "company_tickers_exchange.json"

    if not exch_path.is_file():
        if offline:
            raise FileNotFoundError(f"Offline mode requested but {exch_path} not found")
        data = _http_get(
            "https://www.sec.gov/files/company_tickers_exchange.json",
            headers={"User-Agent": SEC_USER_AGENT},
            sec_limit=True,
        )
        exch_path.write_bytes(data)
    ex_raw = json.loads(exch_path.read_text(encoding="utf-8"))
    ticker_ex_map = {
        str(row[2]).strip().upper(): (str(row[0]).lstrip("0"), str(row[3] or ""))
        for row in ex_raw.get("data", [])
        if row[2]
    }

    if not master_path.is_file():
        if offline:
            raise FileNotFoundError(f"Offline mode requested but {master_path} not found")
        print("[sec] Fetching 2011-2025 SEC master.gz quarterly indexes...", flush=True)
        rows: list[dict[str, str]] = []
        reqs = [(yr, q) for yr in range(2011, 2026) for q in (1, 2, 3, 4)]

        def _dl_qtr(yr_q: tuple[int, int]) -> list[dict[str, str]]:
            yr, q = yr_q
            url = f"https://www.sec.gov/Archives/edgar/full-index/{yr}/QTR{q}/master.gz"
            try:
                blob = _http_get(url, headers={"User-Agent": SEC_USER_AGENT}, timeout=30, sec_limit=True)
                text = gzip.decompress(blob).decode("latin-1", errors="ignore")
            except Exception:  # noqa: BLE001
                return []
            out: list[dict[str, str]] = []
            for line in text.splitlines():
                parts = line.split("|")
                if len(parts) != 5:
                    continue
                form = parts[2].strip()
                if form in ("SC TO-I", "SC TO-I/A"):
                    fn = parts[4].strip()
                    adsh = Path(fn).stem
                    out.append(
                        {
                            "cik": parts[0].strip().lstrip("0"),
                            "company": parts[1].strip(),
                            "form": form,
                            "file_date": parts[3].strip(),
                            "filename": fn,
                            "adsh": adsh,
                        }
                    )
            return out

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for chunk in pool.map(_dl_qtr, reqs):
                rows.extend(chunk)
        with gzip.open(master_path, "wt", encoding="utf-8") as fh:
            json.dump(rows, fh)
    with gzip.open(master_path, "rt", encoding="utf-8") as fh:
        master_rows: list[dict[str, str]] = json.load(fh)

    if not efts_path.is_file():
        if offline:
            raise FileNotFoundError(f"Offline mode requested but {efts_path} not found")
        print("[sec] Querying EFTS odd-lot/small-lot hits (2011-2025)...", flush=True)
        by_adsh: dict[str, dict[str, Any]] = {}
        for yr in range(2011, 2026):
            start = 0
            while True:
                params = {
                    "q": EFTS_QUERY,
                    "forms": "SC TO-I",
                    "dateRange": "custom",
                    "startdt": f"{yr}-01-01",
                    "enddt": f"{yr}-12-31",
                    "from": start,
                    "size": 100,
                }
                raw = _http_get(
                    "https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode(params),
                    headers={"User-Agent": SEC_USER_AGENT},
                    timeout=30,
                    sec_limit=True,
                )
                d = json.loads(raw)
                hits = d.get("hits", {}).get("hits", [])
                if not hits:
                    break
                for h in hits:
                    s = h.get("_source", {})
                    if s.get("form") != "SC TO-I":
                        continue
                    adsh = str(s.get("adsh") or "")
                    if not adsh:
                        continue
                    doc_id = str(h.get("_id") or "")
                    doc_name = doc_id.split(":", 1)[1] if ":" in doc_id else ""
                    if adsh not in by_adsh:
                        by_adsh[adsh] = {
                            "adsh": adsh,
                            "cik": str((s.get("ciks") or [""])[0]).lstrip("0"),
                            "file_date": str(s.get("file_date") or ""),
                            "display_name": str((s.get("display_names") or [""])[0]),
                            "docs": [doc_name] if doc_name else [],
                        }
                    elif doc_name and doc_name not in by_adsh[adsh]["docs"]:
                        by_adsh[adsh]["docs"].append(doc_name)
                tot = int(d.get("hits", {}).get("total", {}).get("value", 0))
                start += len(hits)
                if start >= tot or start >= 9900:
                    break
        efts_list = sorted(by_adsh.values(), key=lambda r: (r["file_date"], r["adsh"]))
        efts_path.write_text(json.dumps(efts_list, indent=2), encoding="utf-8")
    efts_hits: list[dict[str, Any]] = json.loads(efts_path.read_text(encoding="utf-8"))
    return master_rows, efts_hits, ticker_ex_map


def _fetch_cik_meta(cik: str, ciks_dir: Path, *, offline: bool = False) -> dict[str, Any]:
    ciks_dir.mkdir(parents=True, exist_ok=True)
    p = ciks_dir / f"CIK{int(cik):010d}.json"
    if not p.is_file():
        if offline:
            return {}
        try:
            blob = _http_get(
                f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json",
                headers={"User-Agent": SEC_USER_AGENT},
                timeout=25,
                sec_limit=True,
            )
            p.write_bytes(blob)
        except Exception:  # noqa: BLE001
            p.write_text("{}", encoding="utf-8")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _is_offer_to_purchase_name(name: str) -> bool:
    ln = name.lower()
    if any(bad in ln for bad in ("a1ii", "a1iii", "a1iv", "a1v", "a1b", "a1c", "a1d", "a1e", "a1f", "transmittal", "guaranteed")):
        return False
    return bool(re.search(r"(?:a1a|a1i(?:[^i]|$)|a11|offertopurchase|ex99[-_]?a1(?:\.|$))", ln))


def _fetch_best_filing_text(
    cik: str,
    adsh: str,
    docs_dir: Path,
    hint_docs: list[str] | None = None,
    *,
    is_amendment: bool = False,
    fast_single_doc: bool = False,
    upgrade_shell: bool = False,
    offline: bool = False,
) -> str:
    """Download/cache plain stripped text of the key documents for one SEC accession."""
    docs_dir.mkdir(parents=True, exist_ok=True)
    cache_p = docs_dir / f"{adsh}.txt.gz"
    if cache_p.is_file():
        with gzip.open(cache_p, "rt", encoding="utf-8") as fh:
            existing = fh.read()
        if offline:
            return existing
        has_otp_hint = any(_is_offer_to_purchase_name(d) for d in (hint_docs or []))
        is_bad_shell = (
            existing[:120].lstrip().startswith("SC TO-I")
            or "LETTER OF TRANSMITTAL" in existing[:300].upper()
        )
        if not (upgrade_shell and is_bad_shell and (has_otp_hint or not is_amendment)):
            if not (upgrade_shell and existing[:120].lstrip().startswith("SC TO-I") and not fast_single_doc):
                return existing
    elif offline:
        return ""

    adsh_clean = adsh.replace("-", "")
    hints = [h for h in (hint_docs or []) if h and h.lower().endswith((".htm", ".html"))]
    # Fast path: prefer explicit Offer to Purchase BEFORE sctoi shell or transmittal
    if not is_amendment and hints:
        best_hints = [h for h in hints if _is_offer_to_purchase_name(h)]
        if not best_hints and fast_single_doc:
            best_hints = [hints[0]]
        target_hint = best_hints[0] if best_hints else None
        if target_hint:
            u = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh_clean}/{target_hint}"
            try:
                raw = _http_get(
                    u,
                    headers={"User-Agent": SEC_USER_AGENT},
                    timeout=15,
                    max_bytes=450_000 if not fast_single_doc else 140_000,
                    sec_limit=True,
                    retries=2,
                ).decode("latin-1", errors="ignore")
                text_hint = strip_html(raw)
                # Keep direct hit if fund OR contains substantive offer terms
                if fast_single_doc or (len(text_hint) >= 8_000 and ("$" in text_hint[:10_000] or "expire" in text_hint[:12_000].lower())):
                    tmp_p = docs_dir / f"{adsh}.tmp.gz"
                    with gzip.open(tmp_p, "wt", encoding="utf-8") as fh:
                        fh.write(text_hint)
                    tmp_p.replace(cache_p)
                    return text_hint
            except Exception:  # noqa: BLE001
                pass

    idx_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh_clean}/index.json"
    try:
        idx = json.loads(
            _http_get(idx_url, headers={"User-Agent": SEC_USER_AGENT}, timeout=15, sec_limit=True, retries=2)
        )
    except Exception:  # noqa: BLE001
        tmp_p = docs_dir / f"{adsh}.tmp.gz"
        with gzip.open(tmp_p, "wt", encoding="utf-8") as fh:
            fh.write("")
        tmp_p.replace(cache_p)
        return ""

    items = [
        (str(it.get("name") or ""), int(it.get("size") or 0) if str(it.get("size") or "").isdigit() else 0)
        for it in idx.get("directory", {}).get("item", [])
        if str(it.get("name") or "").lower().endswith((".htm", ".html"))
        and "-index" not in str(it.get("name") or "").lower()
    ]

    chosen: list[str] = []
    if is_amendment:
        for name, _ in items:
            ln = name.lower()
            if any(k in ln for k in ("scto", "sc-to", "toia", "to-ia", "a5", "ex99a5", "ex-a5", "pr")):
                chosen.append(name)
        if not chosen and items:
            chosen = [items[0][0]]
    else:
        for h in hints:
            if h in [n for n, _ in items] and h not in chosen:
                chosen.append(h)
        otp = [(n, sz) for n, sz in items if _is_offer_to_purchase_name(n)]
        if not otp:
            otp = [
                (n, sz)
                for n, sz in items
                if any(k in n.lower() for k in ("offer", "sctoi", "sc-to"))
                and "ex-a1b" not in n.lower()
                and "exa1b" not in n.lower()
            ]
        otp.sort(key=lambda x: x[1], reverse=True)
        for n, _ in otp[:2]:
            if n not in chosen:
                chosen.insert(0, n)
        if not chosen and items:
            items.sort(key=lambda x: x[1], reverse=True)
            chosen.append(items[0][0])

    parts: list[str] = []
    for fname in chosen[:2]:
        u = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh_clean}/{fname}"
        try:
            raw = _http_get(
                u,
                headers={"User-Agent": SEC_USER_AGENT},
                timeout=15,
                max_bytes=600_000,
                sec_limit=True,
                retries=2,
            ).decode("latin-1", errors="ignore")
            parts.append(strip_html(raw))
        except Exception:  # noqa: BLE001
            continue
    combined = "\n".join(parts)
    tmp_p = docs_dir / f"{adsh}.tmp.gz"
    with gzip.open(tmp_p, "wt", encoding="utf-8") as fh:
        fh.write(combined)
    tmp_p.replace(cache_p)
    return combined


def build_or_load_tender_catalog(
    cache_dir: Path, *, offline: bool, rebuild_catalog: bool = False
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build or reload the parsed 2011-2025 SEC issuer tender offer catalog."""
    catalog_path = cache_dir / "catalog.json.gz"
    if offline and not rebuild_catalog and catalog_path.is_file():
        with gzip.open(catalog_path, "rt", encoding="utf-8") as fh:
            d = json.load(fh)
        return d["funnel"], d["deals"]
    if offline and not (cache_dir / "efts_odd_lot_hits.json").is_file():
        raise FileNotFoundError(f"Offline mode requested but {catalog_path} and raw SEC cache not found")

    master_rows, efts_hits, ticker_ex_map = fetch_master_and_efts(cache_dir, offline=offline)

    # Deduplicate raw initial SC TO-I counts
    all_init = [r for r in master_rows if r["form"] == "SC TO-I"]
    all_init.sort(key=lambda r: (r["cik"], r["file_date"], r["adsh"]))
    dedup_all_init: list[dict[str, str]] = []
    seen_all_keys: set[str] = set()
    prev_by_cik: dict[str, str] = {}
    for r in all_init:
        if r["adsh"] in seen_all_keys:
            continue
        seen_all_keys.add(r["adsh"])
        prev_dt = prev_by_cik.get(r["cik"])
        if prev_dt and (date.fromisoformat(r["file_date"]) - date.fromisoformat(prev_dt)).days <= 14:
            continue
        prev_by_cik[r["cik"]] = r["file_date"]
        dedup_all_init.append(r)

    # Map amendments by CIK for pairing initial SC TO-I -> subsequent SC TO-I/A
    init_dates_by_cik: dict[str, list[str]] = {}
    for r in all_init:
        init_dates_by_cik.setdefault(r["cik"], []).append(r["file_date"])
    for cik_k in init_dates_by_cik:
        init_dates_by_cik[cik_k].sort()

    amds_by_cik: dict[str, list[dict[str, str]]] = {}
    for r in master_rows:
        if r["form"] == "SC TO-I/A":
            amds_by_cik.setdefault(r["cik"], []).append(r)
    for cik_k in amds_by_cik:
        amds_by_cik[cik_k].sort(key=lambda r: (r["file_date"], r["adsh"]))

    # Pre-fetch CIK metadata for all EFTS odd-lot hits
    ciks_dir = cache_dir / "ciks"
    docs_dir = cache_dir / "docs"
    unique_ciks = sorted({h["cik"] for h in efts_hits if h.get("cik")})
    print(f"[sec] Loading/fetching metadata for {len(unique_ciks)} candidate CIKs...", flush=True)
    cik_meta: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(_fetch_cik_meta, c, ciks_dir, offline=offline): c for c in unique_ciks}
        for fut in concurrent.futures.as_completed(futs):
            c = futs[fut]
            cik_meta[c] = fut.result()

    # Fetch initial filing texts for EFTS odd-lot hits
    print(f"[sec] Loading/fetching text for {len(efts_hits)} EFTS odd-lot hits...", flush=True)
    init_texts: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs_t = {
            pool.submit(
                _fetch_best_filing_text,
                h["cik"],
                h["adsh"],
                docs_dir,
                h.get("docs"),
                is_amendment=False,
                fast_single_doc=(str(cik_meta.get(h["cik"], {}).get("sic") or "") == "6726"),
                upgrade_shell=True,
                offline=offline,
            ): h["adsh"]
            for h in efts_hits
        }
        done_cnt = 0
        for fut_t in concurrent.futures.as_completed(futs_t):
            init_texts[futs_t[fut_t]] = fut_t.result()
            done_cnt += 1
            if done_cnt % 150 == 0 or done_cnt == len(efts_hits):
                print(f"[sec] initial texts fetched: {done_cnt}/{len(efts_hits)}", flush=True)

    # Sequential classification & duplicate removal on EFTS hits
    funnel = {
        "master_raw_sc_to_i_2011_2025": len(all_init),
        "master_dedup_sc_to_i_2011_2025": len(dedup_all_init),
        "efts_first_pass_odd_lot_hits": len(efts_hits),
        "dropped_duplicate_filing": 0,
        "dropped_unlisted_or_fund_or_reit": 0,
        "dropped_non_common_or_exchange_offer": 0,
        "dropped_unverified_or_otc_exchange": 0,
        "dropped_non_usd_currency": 0,
        "dropped_no_offer_price_or_orig_exp": 0,
        "dropped_no_proration_any_and_all": 0,
        "dropped_priority_denied_or_unclear": 0,
        "dropped_priority_removed_in_amendment": 0,
        "qualifying_priority_granting_listed_common": 0,
        "terminated_among_qualifying": 0,
        "march_2020_terminations_among_stock_sample": 0,
    }

    last_kept_by_cik: dict[str, str] = {}
    deals: list[dict[str, Any]] = []
    # Also retain priority-denied common stock offers as a control / audit count
    control_denied: list[dict[str, Any]] = []

    sorted_hits = sorted(efts_hits, key=lambda h: (h["cik"], h["file_date"], h["adsh"]))
    # First identify linked amendments for listed common stocks & fetch them
    pre_deals: list[dict[str, Any]] = []
    for h in sorted_hits:
        cik = h["cik"]
        fdate = h["file_date"]
        adsh = h["adsh"]
        prev_dt = last_kept_by_cik.get(cik)
        if prev_dt and (date.fromisoformat(fdate) - date.fromisoformat(prev_dt)).days <= 14:
            funnel["dropped_duplicate_filing"] += 1
            continue
        last_kept_by_cik[cik] = fdate

        meta = cik_meta.get(cik, {})
        sic = str(meta.get("sic") or "")
        cname = str(meta.get("name") or h.get("display_name") or "").strip()
        disp = str(h.get("display_name") or cname)
        txt = init_texts.get(adsh, "")
        sec_info = classify_security_and_listing(
            txt,
            company_name=disp,
            sic=sic,
            sub_tickers=list(meta.get("tickers") or []),
            sub_exchanges=list(meta.get("exchanges") or []),
            ticker_exchange_map=ticker_ex_map,
        )
        sclass = sec_info["security_class"]
        if sclass == "unlisted_or_closed_end_fund":
            funnel["dropped_unlisted_or_fund_or_reit"] += 1
            continue
        if sclass in ("option_exchange", "debt_tender", "warrant_tender", "preferred_tender", "exchange_split_off", "non_common_other", "spac_redemption"):
            funnel["dropped_non_common_or_exchange_offer"] += 1
            continue
        if not sec_info["is_listed_common"]:
            funnel["dropped_unverified_or_otc_exchange"] += 1
            continue

        px_info = parse_offer_prices(txt)
        if px_info.get("currency", "USD") != "USD":
            funnel["dropped_non_usd_currency"] += 1
            continue
        orig_exp = parse_original_expiration(txt, fdate)
        if px_info["offer_price_min"] is None or orig_exp is None:
            funnel["dropped_no_offer_price_or_orig_exp"] += 1
            continue

        # Linked subsequent SC TO-I/A filings up to next SC TO-I (or +180d)
        later_inits = [d for d in init_dates_by_cik.get(cik, []) if d > fdate]
        upper_bound = later_inits[0] if later_inits else (date.fromisoformat(fdate) + timedelta(days=180)).isoformat()
        amd_rows = [
            a
            for a in amds_by_cik.get(cik, [])
            if fdate < a["file_date"] < upper_bound
            and (date.fromisoformat(a["file_date"]) - date.fromisoformat(fdate)).days <= 180
        ]
        # Resolve collision-free Yahoo price ticker using current SEC CIK owner map
        raw_t = str(sec_info["ticker"]).upper()
        owner_now = ticker_ex_map.get(raw_t, (None, None))[0]
        price_ticker: str | None = raw_t
        if owner_now is not None and owner_now != cik:
            # Ticker was reassigned to a different company later (e.g. WTW -> Willis, COHR -> II-VI)
            sub_t = [
                str(t).strip().upper()
                for t in (meta.get("tickers") or [])
                if str(t).strip() and ticker_ex_map.get(str(t).strip().upper(), (cik, ""))[0] == cik
            ]
            price_ticker = sub_t[0] if sub_t else None

        pre_deals.append(
            {
                "cik": cik,
                "adsh": adsh,
                "company": cname,
                "sic": sic,
                "ticker": sec_info["ticker"],
                "price_ticker": price_ticker,
                "ticker_reassigned_collision": price_ticker != raw_t,
                "exchange": sec_info["exchange"],
                "filing_date": fdate,
                "original_expiration": orig_exp,
                **px_info,
                "capped_proratable": has_proration_cap(txt),
                "amd_rows": amd_rows,
                "init_text": txt,
            }
        )

    # Fetch all linked amendments for listed common-stock candidates
    all_amd_reqs = [
        (d["cik"], a["adsh"])
        for d in pre_deals
        for a in d["amd_rows"]
    ]
    print(f"[sec] Loading/fetching {len(all_amd_reqs)} SC TO-I/A amendments for {len(pre_deals)} listed common-stock offers...", flush=True)
    amd_texts: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs_a = {
            pool.submit(_fetch_best_filing_text, cik, adsh, docs_dir, None, is_amendment=True, offline=offline): adsh
            for cik, adsh in all_amd_reqs
        }
        for fut_a in concurrent.futures.as_completed(futs_a):
            amd_texts[futs_a[fut_a]] = fut_a.result()

    for d in pre_deals:
        amd_list = [{"file_date": a["file_date"], "adsh": a["adsh"], "text": amd_texts.get(a["adsh"], "")} for a in d["amd_rows"]]
        clause = classify_odd_lot_clause(d["init_text"], [x["text"] for x in amd_list])
        outcomes = parse_amendment_outcomes(
            d["filing_date"],
            d["original_expiration"],
            d["offer_type"],
            float(d["offer_price_min"]),
            bool(clause["priority_granted"]),
            amd_list,
        )
        if outcomes["terminated"] and str(outcomes["terminated_date"] or "").startswith("2020-03"):
            funnel["march_2020_terminations_among_stock_sample"] += 1

        record = {
            "cik": d["cik"],
            "adsh": d["adsh"],
            "ticker": d["ticker"],
            "price_ticker": d.get("price_ticker"),
            "ticker_reassigned_collision": d.get("ticker_reassigned_collision", False),
            "company": d["company"],
            "exchange": d["exchange"],
            "sic": d["sic"],
            "filing_date": d["filing_date"],
            "original_expiration": d["original_expiration"],
            "offer_type": d["offer_type"],
            "offer_price_min": d["offer_price_min"],
            "offer_price_max": d["offer_price_max"],
            "capped_proratable": d["capped_proratable"],
            "priority_status": clause["priority_status"],
            "priority_granted": clause["priority_granted"],
            "lot_max_shares": clause["lot_max_shares"],
            "clause_snippet": clause["clause_snippet"][:300],
            "amendment_count": len(amd_list),
            **outcomes,
        }
        if clause["priority_status"] == "priority_removed_in_amendment":
            funnel["dropped_priority_removed_in_amendment"] += 1
            control_denied.append(record)
            continue
        if not clause["priority_granted"]:
            funnel["dropped_priority_denied_or_unclear"] += 1
            control_denied.append(record)
            continue
        if not d["capped_proratable"]:
            funnel["dropped_no_proration_any_and_all"] += 1
            continue
        funnel["qualifying_priority_granting_listed_common"] += 1
        if outcomes["terminated"]:
            funnel["terminated_among_qualifying"] += 1
        deals.append(record)

    deals.sort(key=lambda r: (r["filing_date"], r["ticker"], r["adsh"]))
    funnel["priority_denied_or_removed_controls"] = len(control_denied)
    with gzip.open(catalog_path, "wt", encoding="utf-8") as fh:
        json.dump({"funnel": funnel, "deals": deals, "controls": control_denied}, fh)
    return funnel, deals


def fetch_yahoo_unsplit_ohlcv(
    ticker: str,
    prices_dir: Path,
    *,
    offline: bool,
) -> pd.DataFrame | None:
    """Load/fetch daily OHLCV converted to exact as-traded unsplit nominal dollars.

    Yahoo Chart API applies forward/reverse splits retrospectively to quote.{open,high,low,close}.
    Fetching splits through current timestamp allows undoing post-bar splits cleanly so bar prices
    match historical SEC Offer to Purchase nominal dollar amounts (e.g., JAKK $18.41 vs $20 in 2012,
    MNST $53.75 vs $53 in 2024).
    """
    prices_dir.mkdir(parents=True, exist_ok=True)
    csv_p = prices_dir / f"{ticker}.csv"
    if not csv_p.is_file():
        if offline:
            return None
        sym = ticker.replace(".", "-")
        now_ts = int(time.time())
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
            f"?period1=1262304000&period2={now_ts}&interval=1d&events=div%2Csplit"
        )
        try:
            raw = _http_get(url, headers={"User-Agent": WEB_USER_AGENT}, timeout=20, retries=2)
            payload = json.loads(raw)
        except Exception:  # noqa: BLE001
            csv_p.write_text("MISSING\n", encoding="utf-8")
            return None
        res = (payload.get("chart") or {}).get("result") or []
        if not res:
            csv_p.write_text("MISSING\n", encoding="utf-8")
            return None
        r = res[0]
        ts = r.get("timestamp") or []
        q = (r.get("indicators", {}).get("quote") or [{}])[0]
        splits_raw = (r.get("events") or {}).get("splits") or {}
        splits = sorted(
            [
                (
                    datetime.fromtimestamp(int(v["date"]), tz=timezone.utc).strftime("%Y-%m-%d"),
                    float(v["numerator"]) / float(v["denominator"]),
                )
                for v in splits_raw.values()
                if float(v.get("denominator") or 0) > 0 and float(v.get("numerator") or 0) > 0
            ],
            key=lambda x: x[0],
        )
        rows = []
        opens = q.get("open") or []
        highs = q.get("high") or []
        lows = q.get("low") or []
        closes = q.get("close") or []
        vols = q.get("volume") or []
        for i, stamp in enumerate(ts):
            o = opens[i] if i < len(opens) else None
            c = closes[i] if i < len(closes) else None
            if o is None or c is None:
                continue
            dt_str = datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%d")
            factor = 1.0
            for sp_dt, ratio in splits:
                if sp_dt > dt_str:
                    factor *= ratio
            h = highs[i] if i < len(highs) and highs[i] is not None else max(o, c)
            low_v = lows[i] if i < len(lows) and lows[i] is not None else min(o, c)
            v = vols[i] if i < len(vols) and vols[i] is not None else 0
            rows.append([dt_str, o * factor, h * factor, low_v * factor, c * factor, v])
        with csv_p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["date", "open", "high", "low", "close", "volume"])
            w.writerows(rows)

    try:
        head = csv_p.read_text(encoding="utf-8", errors="ignore")[:32]
        if head.startswith("MISSING"):
            return None
        df = pd.read_csv(csv_p)
    except (OSError, pd.errors.ParserError):
        return None
    if df.empty or "date" not in df.columns:
        return None
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date", "open", "close"]).set_index("date").sort_index()
    return df[(df["open"] > 0) & (df["close"] > 0)]


def load_or_fetch_treasury_rates(cache_dir: Path, *, offline: bool) -> pd.Series:
    """Return daily annualized 3-Month / 1-Year Treasury yield series (decimal, e.g., 0.043)."""
    p = cache_dir / "treasury_rates.csv"
    if not p.is_file():
        if offline:
            raise FileNotFoundError(f"Offline mode requested and {p} missing")
        print("[treasury] Fetching 2011-2025 US Treasury daily yield curve CSVs...", flush=True)
        recs: list[tuple[str, float, float]] = []
        for yr in range(2011, 2026):
            url = (
                f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                f"daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&_format=csv"
            )
            try:
                body = _http_get(url, headers={"User-Agent": WEB_USER_AGENT}, timeout=20).decode(
                    "utf-8", errors="ignore"
                )
            except Exception:  # noqa: BLE001
                continue
            reader = csv.DictReader(body.splitlines())
            for row in reader:
                dt_raw = row.get("Date")
                y3m = row.get("3 Mo")
                y1y = row.get("1 Yr")
                if not dt_raw:
                    continue
                try:
                    dt = pd.Timestamp(dt_raw).strftime("%Y-%m-%d")
                    v3 = float(y3m) / 100.0 if y3m else np.nan
                    v1 = float(y1y) / 100.0 if y1y else np.nan
                    recs.append((dt, v3, v1))
                except ValueError:
                    continue
        df_t = pd.DataFrame(recs, columns=["date", "y3m", "y1y"]).sort_values("date")
        df_t.to_csv(p, index=False)

    df_t = pd.read_csv(p)
    df_t["date"] = pd.to_datetime(df_t["date"], errors="coerce")
    df_t = df_t.dropna(subset=["date"]).set_index("date").sort_index()
    # 3-Month T-bill ladder yield (fall back to 1-Yr if 3M missing)
    s = df_t["y3m"].fillna(df_t["y1y"]).dropna()
    return s


def backtest_tender_sleeve(
    deals: list[dict[str, Any]],
    prices: dict[str, pd.DataFrame],
    treasury_yield: pd.Series,
    *,
    initial_capital: float = 100_000.0,
    min_net_spread: float = 0.015,
    slippage_bps: float = 15.0,
    orig_exp_cutoff_bdays: int = 2,
    max_bdays_before_orig_exp: int | None = None,
    st_tax_rate: float = ST_TAX_RATE,
    treasury_tax_rate: float = 0.25,
) -> dict[str, Any]:
    """Run causal daily mark-to-market odd-lot tender backtest + Treasury idle ladder."""
    cost_rate = slippage_bps / 10_000.0
    priced_deals = 0
    missing_price_deals: list[dict[str, Any]] = []
    skipped_spread_deals: list[dict[str, Any]] = []
    executed_trades: list[dict[str, Any]] = []

    # 1. Identify causal qualifying entry signal for each deal independently first (date ordering)
    candidates: list[dict[str, Any]] = []
    for d in deals:
        ticker = str(d["ticker"])
        pticker = d.get("price_ticker", ticker)
        px_df = prices.get(str(pticker)) if pticker else None
        if px_df is None or px_df.empty:
            missing_price_deals.append(
                {
                    "ticker": ticker,
                    "price_ticker": pticker,
                    "ticker_reassigned_collision": bool(d.get("ticker_reassigned_collision")),
                    "company": d["company"],
                    "filing_date": d["filing_date"],
                    "offer_price_min": d["offer_price_min"],
                    "terminated": d["terminated"],
                }
            )
            continue
        priced_deals += 1
        f_ts = pd.Timestamp(d["filing_date"])
        orig_exp_ts = pd.Timestamp(d["original_expiration"])
        cutoff_ts = orig_exp_ts - pd.offsets.BDay(orig_exp_cutoff_bdays)
        start_ts = f_ts
        if max_bdays_before_orig_exp is not None:
            start_ts = max(f_ts, orig_exp_ts - pd.offsets.BDay(max_bdays_before_orig_exp))
        # Strictly after filing_date (or late window start) and at least cutoff_bdays before original_expiration
        window = px_df[(px_df.index > start_ts) & (px_df.index <= cutoff_ts)]
        if window.empty:
            skipped_spread_deals.append(
                {
                    "ticker": ticker,
                    "filing_date": d["filing_date"],
                    "reason": "no_trading_bars_in_entry_window",
                }
            )
            continue

        offer_min = float(d["offer_price_min"])
        chosen_entry_dt: pd.Timestamp | None = None
        chosen_entry_px = 0.0
        for dt, row in window.iterrows():
            entry_open = float(row["open"])
            if entry_open <= 0:
                continue
            causal_gross = (offer_min - entry_open) / entry_open
            causal_net = causal_gross - cost_rate
            if causal_net >= min_net_spread:
                chosen_entry_dt = dt
                chosen_entry_px = entry_open
                break

        if chosen_entry_dt is None:
            best_open = float(window["open"].min())
            skipped_spread_deals.append(
                {
                    "ticker": ticker,
                    "filing_date": d["filing_date"],
                    "offer_price_min": offer_min,
                    "min_window_open": best_open,
                    "max_causal_gross_pct": ((offer_min - best_open) / best_open * 100.0) if best_open > 0 else None,
                    "reason": "spread_below_threshold",
                }
            )
            continue

        # Exit / settlement date & price
        settle_ts = pd.Timestamp(d["settlement_date"])
        if d["terminated"]:
            term_ts = pd.Timestamp(d["terminated_date"])
            after_term = px_df[px_df.index > term_ts]
            if not after_term.empty:
                exit_dt = after_term.index[0]
                exit_mkt_px = float(after_term.iloc[0]["open"])
            else:
                exit_dt = window.index[-1]
                exit_mkt_px = float(window.iloc[-1]["close"])
            settle_ts = max(exit_dt, settle_ts)
        else:
            on_or_after = px_df[px_df.index >= settle_ts]
            if not on_or_after.empty:
                exit_mkt_px = float(on_or_after.iloc[0]["open"])
            else:
                before = px_df[px_df.index <= settle_ts]
                exit_mkt_px = float(before.iloc[-1]["close"]) if not before.empty else chosen_entry_px

        candidates.append(
            {
                **d,
                "entry_date": chosen_entry_dt.strftime("%Y-%m-%d"),
                "entry_px": chosen_entry_px,
                "settle_dt_eff": settle_ts.strftime("%Y-%m-%d"),
                "exit_mkt_px": exit_mkt_px,
            }
        )

    candidates.sort(key=lambda x: (x["entry_date"], x["ticker"]))

    # 2. Event-driven daily portfolio simulation over 2011-01-03 .. 2025-12-31
    cal_days = pd.bdate_range("2011-01-03", "2025-12-31")
    cash = float(initial_capital)
    active_positions: list[dict[str, Any]] = []
    pending_entries = list(candidates)
    daily_nav_pretax: list[float] = []
    daily_nav_aftertax: list[float] = []
    daily_dates: list[pd.Timestamp] = []

    treas_only_pretax = float(initial_capital)
    treas_only_aftertax = float(initial_capital)
    cum_treas_interest = 0.0
    cum_tender_net_pnl = 0.0
    cum_realized_st = 0.0
    cum_st_tax_paid = 0.0
    aftertax_cash_adj = 0.0  # Cumulative taxes paid reducing compounding base

    by_year: dict[int, dict[str, Any]] = {
        yr: {"deals": 0, "terminated": 0, "pretax_dollars": 0.0, "after_tax_dollars": 0.0, "max_notional": 0.0}
        for yr in range(2011, 2026)
    }

    last_yield = 0.005
    prev_dt = cal_days[0]
    for cur_dt in cal_days:
        dt_frac = max((cur_dt - prev_dt).days / 365.25, 0.0)
        if not treasury_yield.empty:
            y_val = treasury_yield.asof(cur_dt)
            if pd.notna(y_val):
                last_yield = float(y_val)

        # Idle Treasury interest on cash & standalone Treasury ladder benchmark
        idle_gain = cash * last_yield * dt_frac
        cash += idle_gain
        cum_treas_interest += idle_gain
        treas_tax_step = idle_gain * treasury_tax_rate
        aftertax_cash_adj -= treas_tax_step

        treas_only_pretax *= 1.0 + last_yield * dt_frac
        treas_only_aftertax *= 1.0 + last_yield * (1.0 - treasury_tax_rate) * dt_frac

        # Settle matured positions first
        still_active = []
        for pos in active_positions:
            if cur_dt >= pd.Timestamp(pos["settle_dt_eff"]):
                proceeds = pos["settlement_proceeds"]
                cash += proceeds
                net_pnl = proceeds - pos["cost_basis"]
                cum_tender_net_pnl += net_pnl
                cum_realized_st += net_pnl
                new_st_tax_total = max(0.0, cum_realized_st) * st_tax_rate
                tax_step = new_st_tax_total - cum_st_tax_paid
                cum_st_tax_paid = new_st_tax_total
                aftertax_pnl = net_pnl - tax_step
                aftertax_cash_adj -= tax_step

                yr = pd.Timestamp(pos["entry_date"]).year
                if yr in by_year:
                    by_year[yr]["deals"] += 1
                    if pos["terminated"]:
                        by_year[yr]["terminated"] += 1
                    by_year[yr]["pretax_dollars"] += net_pnl
                    by_year[yr]["after_tax_dollars"] += aftertax_pnl
                    by_year[yr]["max_notional"] += pos["cost_basis"]

                executed_trades.append(
                    {
                        "ticker": pos["ticker"],
                        "company": pos["company"],
                        "exchange": pos["exchange"],
                        "filing_date": pos["filing_date"],
                        "original_expiration": pos["original_expiration"],
                        "final_expiration": pos["final_expiration"],
                        "entry_date": pos["entry_date"],
                        "settlement_date": pos["settle_dt_eff"],
                        "lockup_calendar_days": (pd.Timestamp(pos["settle_dt_eff"]) - pd.Timestamp(pos["entry_date"])).days,
                        "settlement_drag_days": max(0, (pd.Timestamp(pos["settle_dt_eff"]) - pd.Timestamp(pos["final_expiration"])).days),
                        "terminated": pos["terminated"],
                        "offer_type": pos["offer_type"],
                        "offer_price_min": pos["offer_price_min"],
                        "final_clearing_price": pos["final_clearing_price"],
                        "entry_px": pos["entry_px"],
                        "shares": pos["shares"],
                        "capital_deployed": pos["cost_basis"],
                        "ordinary_proration_pct": pos["ordinary_proration_pct"],
                        "odd_lot_acceptance_ratio": pos["odd_lot_acceptance_ratio"],
                        "gross_spread_pct": pos["gross_spread_pct"],
                        "net_spread_pct": pos["net_spread_pct"],
                        "pretax_dollar_profit": net_pnl,
                        "after_tax_dollar_profit": aftertax_pnl,
                    }
                )
            else:
                still_active.append(pos)
        active_positions = still_active

        # Enter new qualifying deals scheduled for cur_dt
        while pending_entries and pd.Timestamp(pending_entries[0]["entry_date"]) <= cur_dt:
            cand = pending_entries.pop(0)
            entry_px = float(cand["entry_px"])
            lot_cap = int(cand.get("lot_max_shares") or 99)
            unit_cost = entry_px * (1.0 + cost_rate)
            max_affordable = int(max(cash, 0.0) // unit_cost)
            shares = min(lot_cap, max_affordable)
            if shares <= 0:
                continue
            cost_basis = shares * unit_cost
            cash -= cost_basis

            ratio = float(cand["odd_lot_acceptance_ratio"])
            accepted_shares = round(shares * ratio)
            unaccepted_shares = shares - accepted_shares
            clear_px = float(cand["final_clearing_price"])
            exit_mkt_px = float(cand["exit_mkt_px"]) * (1.0 - cost_rate)
            settle_proceeds = accepted_shares * clear_px + unaccepted_shares * exit_mkt_px

            # Estimate settlement opportunity cost during lockup
            gross_sp = (clear_px - entry_px) / entry_px * 100.0
            net_sp = (settle_proceeds - cost_basis) / cost_basis * 100.0
            active_positions.append(
                {
                    **cand,
                    "shares": shares,
                    "cost_basis": cost_basis,
                    "settlement_proceeds": settle_proceeds,
                    "gross_spread_pct": gross_sp,
                    "net_spread_pct": net_sp,
                }
            )

        # Daily MTM NAV
        pos_mtm = 0.0
        for pos in active_positions:
            df_px = prices[str(pos.get("price_ticker") or pos["ticker"])]
            sub = df_px.loc[:cur_dt]
            px_now = float(sub.iloc[-1]["close"]) if not sub.empty else pos["entry_px"]
            pos_mtm += pos["shares"] * px_now
        nav_pre = cash + pos_mtm
        nav_after = max(1.0, nav_pre + aftertax_cash_adj)
        daily_nav_pretax.append(nav_pre)
        daily_nav_aftertax.append(nav_after)
        daily_dates.append(cur_dt)
        prev_dt = cur_dt

    s_pre = pd.Series(daily_nav_pretax, index=daily_dates)
    s_aft = pd.Series(daily_nav_aftertax, index=daily_dates)
    years = (cal_days[-1] - cal_days[0]).days / 365.25
    cagr_pre = float((s_pre.iloc[-1] / initial_capital) ** (1.0 / years) - 1.0)
    cagr_aft = float((s_aft.iloc[-1] / initial_capital) ** (1.0 / years) - 1.0)
    dd_aft = float((s_aft / s_aft.cummax() - 1.0).min())
    treas_cagr_aft = float((treas_only_aftertax / initial_capital) ** (1.0 / years) - 1.0)
    treas_cagr_pre = float((treas_only_pretax / initial_capital) ** (1.0 / years) - 1.0)

    n_exec = len(executed_trades)
    avg_gross = sum(t["gross_spread_pct"] for t in executed_trades) / max(n_exec, 1)
    avg_net = sum(t["net_spread_pct"] for t in executed_trades) / max(n_exec, 1)
    prorated_vals = [t["ordinary_proration_pct"] for t in executed_trades if t["ordinary_proration_pct"] is not None]
    avg_ord_pror = sum(prorated_vals) / len(prorated_vals) if prorated_vals else None
    avg_odd_ratio = sum(t["odd_lot_acceptance_ratio"] for t in executed_trades) / max(n_exec, 1)
    avg_profit_pre = sum(t["pretax_dollar_profit"] for t in executed_trades) / max(n_exec, 1)
    avg_profit_aft = sum(t["after_tax_dollar_profit"] for t in executed_trades) / max(n_exec, 1)
    avg_cap = sum(t["capital_deployed"] for t in executed_trades) / max(n_exec, 1)
    avg_lockup = sum(t["lockup_calendar_days"] for t in executed_trades) / max(n_exec, 1)
    avg_drag = sum(t["settlement_drag_days"] for t in executed_trades) / max(n_exec, 1)

    total_lockup_dollar_days = sum(t["capital_deployed"] * t["lockup_calendar_days"] for t in executed_trades)
    utilization_pct = (total_lockup_dollar_days / (initial_capital * (cal_days[-1] - cal_days[0]).days)) * 100.0
    ann_aft_dollars = sum(t["after_tax_dollar_profit"] for t in executed_trades) / years
    ann_pre_dollars = sum(t["pretax_dollar_profit"] for t in executed_trades) / years

    return {
        "pricing_coverage_audit": {
            "qualifying_catalog_deals": len(deals),
            "deals_with_daily_ohlcv": priced_deals,
            "deals_missing_delisted_yahoo_ohlcv": len(missing_price_deals),
            "sample_missing_delisted_deals": missing_price_deals[:20],
            "skipped_spread_or_window_deals": len(skipped_spread_deals),
            "sample_skipped_deals": skipped_spread_deals[:15],
        },
        "per_deal_summary_at_100k": {
            "executed_deals": n_exec,
            "terminated_deals_entered": sum(1 for t in executed_trades if t["terminated"]),
            "deals_per_year_capturable": n_exec / years,
            "avg_gross_spread_pct": avg_gross,
            "avg_net_spread_pct": avg_net,
            "avg_odd_lot_acceptance_ratio": avg_odd_ratio,
            "avg_ordinary_proration_pct": avg_ord_pror,
            "ordinary_proration_reported_deals": len(prorated_vals),
            "avg_capital_deployed_per_deal": avg_cap,
            "avg_pretax_dollar_profit_per_deal": avg_profit_pre,
            "avg_after_tax_dollar_profit_per_deal": avg_profit_aft,
            "avg_lockup_calendar_days": avg_lockup,
            "avg_settlement_drag_days": avg_drag,
        },
        "annual_aggregate_and_capacity": {
            "years_measured": years,
            "avg_capital_utilization_pct_of_100k": utilization_pct,
            "annual_pretax_tender_dollars": ann_pre_dollars,
            "annual_after_tax_tender_dollars": ann_aft_dollars,
            "explicit_capacity_ceiling_explanation": (
                "Odd-lot priority is legally capped at <=99 shares per beneficial owner per offer. "
                f"Across {n_exec / years:.1f} capturable deals/yr at ~${avg_cap:,.0f} max deployable per deal, "
                f"the ceiling is ~${ann_aft_dollars:,.0f}/yr after short-term tax regardless of account size above ~$25k."
            ),
            "by_year": {str(k): v for k, v in by_year.items()},
        },
        "historical_2011_2025_portfolio_at_100k": {
            "treasury_base_only_pretax_cagr": treas_cagr_pre,
            "treasury_base_only_after_tax_cagr": treas_cagr_aft,
            "treasury_plus_tender_pretax_cagr": cagr_pre,
            "treasury_plus_tender_after_tax_cagr": cagr_aft,
            "treasury_plus_tender_after_tax_max_dd": dd_aft,
            "terminal_pretax": float(s_pre.iloc[-1]),
            "terminal_after_tax": float(s_aft.iloc[-1]),
            "cumulative_treasury_pretax_dollars": cum_treas_interest,
            "cumulative_tender_net_pretax_dollars": cum_tender_net_pnl,
        },
        "trades": executed_trades,
    }


def evaluate_funding_plan(
    *,
    treasury_ladder_yield: float,
    treasury_tax_rate: float,
    annual_after_tax_tender_dollars: float,
    start_equity: float = FUND_START_EQUITY,
) -> dict[str, Any]:
    """Combine forward Treasury ladder base + fixed odd-lot dollar capacity on exact payment calendar."""
    after_tax_treas_rate = treasury_ladder_yield * (1.0 - treasury_tax_rate)

    def _run(extra_annual_dollars: float) -> dict[str, Any]:
        bal = float(start_equity)
        cur = FUND_START
        steps: list[dict[str, Any]] = []
        funded = True
        for idx, pay_dt in enumerate(FUND_PAYMENTS, start=1):
            dt_yr = (pay_dt - cur).days / 365.25
            bal = bal * ((1.0 + after_tax_treas_rate) ** dt_yr) + extra_annual_dollars * dt_yr
            pre_pay = bal
            shortfall = max(0.0, FUND_PAYMENT_AMOUNT - pre_pay)
            if shortfall > 0:
                funded = False
            bal = pre_pay - FUND_PAYMENT_AMOUNT
            steps.append(
                {
                    "payment_number": idx,
                    "date": pay_dt.isoformat(),
                    "balance_before_payment": round(pre_pay, 2),
                    "payment_due": FUND_PAYMENT_AMOUNT,
                    "shortfall_at_date": round(shortfall, 2),
                    "balance_after_payment": round(bal, 2),
                }
            )
            cur = pay_dt

        rem_yr = (FUND_END - cur).days / 365.25
        term_bal = bal * ((1.0 + after_tax_treas_rate) ** rem_yr) + (
            extra_annual_dollars * rem_yr if bal > 0 else extra_annual_dollars * rem_yr
        )
        term_shortfall = max(0.0, FUND_TARGET_TERMINAL - term_bal)
        if term_shortfall > 0:
            funded = False

        # Constant CAGR before withdrawals over identical horizon without withdrawals
        total_years = (FUND_END - FUND_START).days / 365.25
        g_bal = float(start_equity)
        g_bal = g_bal * ((1.0 + after_tax_treas_rate) ** total_years) + (
            extra_annual_dollars
            * (((1.0 + after_tax_treas_rate) ** total_years - 1.0) / after_tax_treas_rate if after_tax_treas_rate > 0 else total_years)
        )
        eff_after_tax_cagr = (g_bal / start_equity) ** (1.0 / total_years) - 1.0 if g_bal > 0 else -1.0

        return {
            "funded_all_4_plus_100k_terminal": funded,
            "combined_effective_after_tax_cagr": eff_after_tax_cagr,
            "payments": steps,
            "terminal_date": FUND_END.isoformat(),
            "terminal_balance": round(term_bal, 2),
            "terminal_target": FUND_TARGET_TERMINAL,
            "terminal_shortfall": round(term_shortfall, 2),
        }

    # Verify exact calibration checkpoints referenced in operator prompt
    def _constant_rate_terminal(rate: float, init_eq: float) -> list[float]:
        v = init_eq
        cur = FUND_START
        out = []
        for p in FUND_PAYMENTS:
            v = v * ((1.0 + rate) ** ((p - cur).days / 365.25)) - FUND_PAYMENT_AMOUNT
            out.append(round(v, 2))
            cur = p
        v *= (1.0 + rate) ** ((FUND_END - cur).days / 365.25)
        out.append(round(v, 2))
        return out

    return {
        "assumptions": {
            "start_date": FUND_START.isoformat(),
            "start_equity": start_equity,
            "payment_dates": [d.isoformat() for d in FUND_PAYMENTS],
            "payment_net": FUND_PAYMENT_AMOUNT,
            "terminal_date": FUND_END.isoformat(),
            "terminal_target": FUND_TARGET_TERMINAL,
            "treasury_ladder_pretax_yield": treasury_ladder_yield,
            "treasury_tax_rate": treasury_tax_rate,
            "treasury_after_tax_yield": after_tax_treas_rate,
            "annual_after_tax_tender_dollars": annual_after_tax_tender_dollars,
        },
        "treasury_ladder_only": _run(0.0),
        "treasury_plus_tender_sleeve": _run(annual_after_tax_tender_dollars),
        "calibration_checkpoints": {
            "constant_after_tax_cagr_needed_at_100k_start": 0.364785,
            "at_17_17pct_balances_after_pay1_to_term": _constant_rate_terminal(0.1717, 100_000.0),
            "upfront_needed_at_2_5pct": round(
                sum(FUND_PAYMENT_AMOUNT / (1.025 ** ((d - FUND_START).days / 365.25)) for d in FUND_PAYMENTS)
                + FUND_TARGET_TERMINAL / (1.025 ** ((FUND_END - FUND_START).days / 365.25)),
                2,
            ),
            "upfront_needed_at_10pct": round(
                sum(FUND_PAYMENT_AMOUNT / (1.10 ** ((d - FUND_START).days / 365.25)) for d in FUND_PAYMENTS)
                + FUND_TARGET_TERMINAL / (1.10 ** ((FUND_END - FUND_START).days / 365.25)),
                2,
            ),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=Path("data/sec_tenders"))
    parser.add_argument("--out", type=Path, default=Path("results/tender_priority.json"))
    parser.add_argument("--deals-csv", type=Path, default=Path("results/tender_priority_deals.csv"))
    parser.add_argument("--min-net-spread", type=float, default=0.015)
    parser.add_argument("--slippage-bps", type=float, default=15.0)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--rebuild-catalog", action="store_true")
    args = parser.parse_args(argv)

    try:
        funnel, deals = build_or_load_tender_catalog(
            args.cache_dir, offline=args.offline, rebuild_catalog=args.rebuild_catalog
        )
        treasury_yield = load_or_fetch_treasury_rates(args.cache_dir, offline=args.offline)
    except FileNotFoundError as exc:
        print(json.dumps({"status": "DATA_BLOCKER", "reason": str(exc)}, indent=2))
        return 2

    prices_dir = args.cache_dir / "prices"
    unique_tickers = sorted({str(d.get("price_ticker") or "") for d in deals if d.get("price_ticker")})
    if not args.offline:
        print(f"[prices] Loading/fetching split-unadjusted daily bars for {len(unique_tickers)} collision-verified tickers...", flush=True)
    prices: dict[str, pd.DataFrame] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = {
            pool.submit(fetch_yahoo_unsplit_ohlcv, t, prices_dir, offline=args.offline): t
            for t in unique_tickers
        }
        for fut in concurrent.futures.as_completed(futs):
            t = futs[fut]
            df = fut.result()
            if df is not None and not df.empty:
                prices[t] = df

    bt = backtest_tender_sleeve(
        deals,
        prices,
        treasury_yield,
        min_net_spread=args.min_net_spread,
        slippage_bps=args.slippage_bps,
    )
    spread_sensitivity = []
    for sp_margin in (0.005, 0.01, 0.015, 0.02, 0.03):
        sb = backtest_tender_sleeve(
            deals,
            prices,
            treasury_yield,
            min_net_spread=sp_margin,
            slippage_bps=args.slippage_bps,
        )
        spread_sensitivity.append(
            {
                "min_net_spread": sp_margin,
                "executed_deals": sb["per_deal_summary_at_100k"]["executed_deals"],
                "terminated_entered": sb["per_deal_summary_at_100k"]["terminated_deals_entered"],
                "deals_per_year": sb["per_deal_summary_at_100k"]["deals_per_year_capturable"],
                "avg_net_spread_pct": sb["per_deal_summary_at_100k"]["avg_net_spread_pct"],
                "annual_after_tax_dollars": sb["annual_aggregate_and_capacity"]["annual_after_tax_tender_dollars"],
                "hist_after_tax_cagr": sb["historical_2011_2025_portfolio_at_100k"]["treasury_plus_tender_after_tax_cagr"],
            }
        )

    latest_yield = float(treasury_yield.iloc[-1]) if not treasury_yield.empty else 0.043
    ann_aft_dollars = float(bt["annual_aggregate_and_capacity"]["annual_after_tax_tender_dollars"])
    funding = evaluate_funding_plan(
        treasury_ladder_yield=latest_yield,
        treasury_tax_rate=0.25,
        annual_after_tax_tender_dollars=ann_aft_dollars,
    )
    funding_at_37pct_tax = evaluate_funding_plan(
        treasury_ladder_yield=latest_yield,
        treasury_tax_rate=ST_TAX_RATE,
        annual_after_tax_tender_dollars=ann_aft_dollars,
    )
    late_10bd_bt = backtest_tender_sleeve(
        deals,
        prices,
        treasury_yield,
        min_net_spread=args.min_net_spread,
        slippage_bps=args.slippage_bps,
        max_bdays_before_orig_exp=11,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "status": "RAN",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "min_net_spread": args.min_net_spread,
            "slippage_bps": args.slippage_bps,
            "initial_capital": 100_000.0,
            "st_tax_rate": ST_TAX_RATE,
            "treasury_tax_rate": 0.25,
        },
        "sec_funnel": funnel,
        "pricing_coverage_audit": bt["pricing_coverage_audit"],
        "per_deal_summary_at_100k": bt["per_deal_summary_at_100k"],
        "annual_aggregate_and_capacity": bt["annual_aggregate_and_capacity"],
        "historical_2011_2025_portfolio_at_100k": bt["historical_2011_2025_portfolio_at_100k"],
        "funding_evaluation_2027_2034": funding,
        "funding_evaluation_at_37pct_treasury_tax": funding_at_37pct_tax["treasury_plus_tender_sleeve"],
        "late_10_session_window_sensitivity": {
            "per_deal": late_10bd_bt["per_deal_summary_at_100k"],
            "annual_after_tax_tender_dollars": late_10bd_bt["annual_aggregate_and_capacity"]["annual_after_tax_tender_dollars"],
            "hist_after_tax_cagr": late_10bd_bt["historical_2011_2025_portfolio_at_100k"]["treasury_plus_tender_after_tax_cagr"],
        },
        "spread_threshold_sensitivity": spread_sensitivity,
        "sample_deals": bt["trades"][:25],
    }
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    args.deals_csv.parent.mkdir(parents=True, exist_ok=True)
    if bt["trades"]:
        pd.DataFrame(bt["trades"]).to_csv(args.deals_csv, index=False)

    print(json.dumps({
        "sec_funnel": funnel,
        "per_deal": bt["per_deal_summary_at_100k"],
        "annual_cap": bt["annual_aggregate_and_capacity"]["annual_after_tax_tender_dollars"],
        "hist_cagr_after_tax": bt["historical_2011_2025_portfolio_at_100k"]["treasury_plus_tender_after_tax_cagr"],
        "funded": funding["treasury_plus_tender_sleeve"]["funded_all_4_plus_100k_terminal"],
        "fwd_after_tax_cagr": funding["treasury_plus_tender_sleeve"]["combined_effective_after_tax_cagr"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
