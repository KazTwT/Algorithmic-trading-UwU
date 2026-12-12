"""Mechanism 1 insider research module: SEC audit, event study, and portfolio overlay.

Deterministic, offline Python 3.12+ research pipeline using only stdlib, numpy,
and pandas. Produces three JSON outputs:
  * results/insider_audit.json       (Task 1: panel rebuild + cluster audit)
  * results/mechanism1_event.json    (Task 2: Director->Officer event study)
  * results/mechanism1_portfolio.json(Task 3: frozen 5%-slot overlay vs champion)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_PRICE_DIR = Path("/tmp/v19_sp1500")
DEFAULT_FUNDAMENTALS_PATH = Path("data/sec_fundamentals/annual.csv")
DEFAULT_INSIDERS_PATH = Path("data/sec_insiders/insider_purchases.csv.gz")
DEFAULT_ZIPS_DIR = Path("data/sec_insiders/_zips")
DEFAULT_QUARTERS_DIR = Path("data/sec_insiders/quarters")
DEFAULT_CHAMPION_PATH = Path("results/insider_champion.json")

DEFAULT_AUDIT_OUT = Path("results/insider_audit.json")
DEFAULT_EVENT_OUT = Path("results/mechanism1_event.json")
DEFAULT_PORTFOLIO_OUT = Path("results/mechanism1_portfolio.json")

FOOTNOTE_EXCLUSION_PATTERNS: tuple[str, ...] = (
    "private placement",
    "subscription agreement",
    "rights offering",
    "outside the range",
    "not in the open market",
    "affiliate purchase",
    "issuer repurchase",
)

EXTENDED_REQUIRED_COLUMNS: tuple[str, ...] = (
    "ACCESSION_NUMBER",
    "RPTOWNERCIK",
    "RPTOWNERNAME",
    "RPTOWNER_RELATIONSHIP",
    "RPTOWNER_TITLE",
    "DIRECT_INDIRECT_OWNERSHIP",
    "SHRS_OWND_FOLWNG_TRANS",
    "TRANS_ACQUIRED_DISP_CD",
    "TRANS_FORM_TYPE",
    "TRANS_CODE",
    "FOOTNOTE_TEXT",
)

FOLDS: tuple[tuple[str, str], ...] = (
    ("2011-06-30", "2014-12-31"),
    ("2013-01-01", "2016-12-31"),
    ("2015-01-01", "2018-12-31"),
    ("2017-01-01", "2020-12-31"),
    ("2019-01-01", "2021-12-31"),
)
DEV_WINDOW: tuple[str, str] = ("2011-06-30", "2021-12-31")
HOLDOUT_WINDOW: tuple[str, str] = ("2022-01-01", "2024-12-31")

CHAMPION_BASELINE: dict[str, Any] = {
    "name": "INSIDER-0",
    "buyers": 2,
    "window_days": 60,
    "top_n": 10,
    "hold_months": 3,
    "min_mcap": 0.0,
    "max_mcap": None,
    "roic_min": None,
    "stop_loss": None,
    "cash": 0.0,
    "max_per_sector": None,
    "max_positions": None,
}

ST_TAX_RATE = 0.37
LT_TAX_RATE = 0.20
LONG_TERM_DAYS = 365
REENTRY_BAN_DAYS = 31

_NON_COMMON_RE = re.compile(
    r"\b(preferred|pref|warrant|option|right|note|bond|debenture|unit|convertible|depositary)\b",
    re.IGNORECASE,
)
_COMMON_RE = re.compile(
    r"\b(common|ordinary|class\s+[a-z]|cl\s+[a-z]|com\b|shares?)\b",
    re.IGNORECASE,
)
_FN_TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _clean_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean_json(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        val = float(obj)
        return val if math.isfinite(val) else None
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, pd.Timestamp):
        return None if pd.isna(obj) else obj.strftime("%Y-%m-%d")
    return obj


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_clean_json(payload), indent=2), encoding="utf-8")


def parse_sec_date(values: pd.Series) -> pd.Series:
    """Parse SEC Form 3/4/5 date strings (%d-%b-%Y or ISO %Y-%m-%d)."""
    raw = values.fillna("").astype(str).str.strip()
    parsed = pd.to_datetime(raw.str.title(), format="%d-%b-%Y", errors="coerce")
    mask = parsed.isna() & raw.ne("")
    if mask.any():
        parsed.loc[mask] = pd.to_datetime(raw.loc[mask], format="%Y-%m-%d", errors="coerce")
    mask = parsed.isna() & raw.ne("")
    if mask.any():
        parsed.loc[mask] = pd.to_datetime(raw.loc[mask], errors="coerce")
    return parsed


def _read_tsv_from_zip(
    archive: zipfile.ZipFile,
    member_name: str,
    wanted_cols: list[str] | None = None,
    *,
    include_fn_cols: bool = False,
) -> pd.DataFrame:
    matches = [
        name for name in archive.namelist()
        if Path(name).name.upper() == member_name.upper()
    ]
    if not matches:
        return pd.DataFrame()
    target = sorted(matches)[0]
    with archive.open(target) as raw:
        text_bytes = raw.read()
    text = text_bytes.decode("latin-1", errors="replace")
    header_reader = csv.reader(io.StringIO(text.splitlines()[0] if text else ""), delimiter="\t")
    header = next(header_reader, [])
    if not header:
        return pd.DataFrame()
    if wanted_cols is None:
        usecols = list(header)
    else:
        wanted_upper = {c.upper() for c in wanted_cols}
        usecols = [
            col for col in header
            if col.upper() in wanted_upper or (include_fn_cols and col.upper().endswith("_FN"))
        ]
    if not usecols:
        return pd.DataFrame()
    try:
        df = pd.read_csv(
            io.StringIO(text),
            sep="\t",
            usecols=usecols,
            dtype=str,
            na_values=[""],
            keep_default_na=False,
        )
    except pd.errors.ParserError:
        df = pd.read_csv(
            io.StringIO(text),
            sep="\t",
            usecols=usecols,
            dtype=str,
            na_values=[""],
            keep_default_na=False,
            quoting=csv.QUOTE_NONE,
            on_bad_lines="skip",
        )
    df.columns = [c.upper() for c in df.columns]
    return df


def _join_row_footnotes(
    df: pd.DataFrame,
    fn_cols: list[str],
    fn_lookup: dict[tuple[str, str], str],
) -> pd.Series:
    if not fn_cols or not fn_lookup or df.empty:
        return pd.Series("", index=df.index, dtype="object")
    accessions = df["ACCESSION_NUMBER"].fillna("").astype(str).str.strip().tolist()
    col_lists = [df[col].fillna("").astype(str).tolist() for col in fn_cols]
    joined: list[str] = []
    for idx, acc in enumerate(accessions):
        seen_ids: set[str] = set()
        texts: list[str] = []
        for col_vals in col_lists:
            cell = col_vals[idx].strip()
            if not cell:
                continue
            for token in _FN_TOKEN_RE.findall(cell):
                fid = token.upper()
                if fid in seen_ids:
                    continue
                seen_ids.add(fid)
                txt = fn_lookup.get((acc, fid))
                if txt:
                    texts.append(txt)
        joined.append(" | ".join(texts))
    return pd.Series(joined, index=df.index, dtype="object")


def ingest_sec_zip(zip_path: Path) -> pd.DataFrame:
    """Ingest one SEC Form 3/4/5 quarterly zip with extended fields & footnotes.

    Returns one row per reporting owner per transaction (joint-filing rows
    deduplicated by (ACCESSION_NUMBER, trans_key, RPTOWNERCIK)), carrying
    accession_owner_count so Task 1 can enforce single-owner accessions.
    """
    with zipfile.ZipFile(zip_path) as archive:
        subs = _read_tsv_from_zip(
            archive,
            "SUBMISSION.tsv",
            ["ACCESSION_NUMBER", "FILING_DATE", "ISSUERCIK", "ISSUERTRADINGSYMBOL"],
        )
        trans = _read_tsv_from_zip(
            archive,
            "NONDERIV_TRANS.tsv",
            [
                "ACCESSION_NUMBER",
                "NONDERIV_TRANS_SK",
                "SECURITY_TITLE",
                "TRANS_DATE",
                "TRANS_FORM_TYPE",
                "TRANS_CODE",
                "TRANS_SHARES",
                "TRANS_PRICEPERSHARE",
                "TRANS_ACQUIRED_DISP_CD",
                "SHRS_OWND_FOLWNG_TRANS",
                "DIRECT_INDIRECT_OWNERSHIP",
            ],
            include_fn_cols=True,
        )
        owners = _read_tsv_from_zip(
            archive,
            "REPORTINGOWNER.tsv",
            [
                "ACCESSION_NUMBER",
                "RPTOWNERCIK",
                "RPTOWNERNAME",
                "RPTOWNER_RELATIONSHIP",
                "RPTOWNER_TITLE",
            ],
            include_fn_cols=True,
        )
        footnotes = _read_tsv_from_zip(
            archive,
            "FOOTNOTES.tsv",
            ["ACCESSION_NUMBER", "FOOTNOTE_ID", "FOOTNOTE_TXT"],
        )

    if subs.empty or trans.empty or owners.empty:
        return pd.DataFrame()

    for col in ("ACCESSION_NUMBER", "FILING_DATE", "ISSUERCIK", "ISSUERTRADINGSYMBOL"):
        if col not in subs.columns:
            subs[col] = ""
    subs = subs.drop_duplicates(subset=["ACCESSION_NUMBER"], keep="first").copy()

    if "NONDERIV_TRANS_SK" not in trans.columns:
        trans = trans.copy()
        trans["NONDERIV_TRANS_SK"] = [str(i) for i in range(len(trans))]
    for col in (
        "SECURITY_TITLE",
        "TRANS_DATE",
        "TRANS_FORM_TYPE",
        "TRANS_CODE",
        "TRANS_SHARES",
        "TRANS_PRICEPERSHARE",
        "TRANS_ACQUIRED_DISP_CD",
        "SHRS_OWND_FOLWNG_TRANS",
        "DIRECT_INDIRECT_OWNERSHIP",
    ):
        if col not in trans.columns:
            trans[col] = ""

    for col in ("RPTOWNERCIK", "RPTOWNERNAME", "RPTOWNER_RELATIONSHIP", "RPTOWNER_TITLE"):
        if col not in owners.columns:
            owners[col] = ""

    owners = owners.copy()
    owners["ACCESSION_NUMBER"] = owners["ACCESSION_NUMBER"].fillna("").astype(str).str.strip()
    owners["RPTOWNERCIK_NORM"] = (
        owners["RPTOWNERCIK"].fillna("").astype(str).str.strip().str.lstrip("0")
    )
    owner_key = owners["RPTOWNERCIK_NORM"].where(
        owners["RPTOWNERCIK_NORM"].ne(""),
        owners["RPTOWNERNAME"].fillna("").astype(str).str.strip(),
    )
    owners["_OWNER_DEDUP_KEY"] = owner_key
    owners = owners.drop_duplicates(subset=["ACCESSION_NUMBER", "_OWNER_DEDUP_KEY"], keep="first")

    owner_counts = (
        owners.groupby("ACCESSION_NUMBER")["_OWNER_DEDUP_KEY"]
        .nunique()
        .rename("accession_owner_count")
        .reset_index()
    )

    fn_lookup: dict[tuple[str, str], str] = {}
    if not footnotes.empty and {"ACCESSION_NUMBER", "FOOTNOTE_ID", "FOOTNOTE_TXT"}.issubset(
        footnotes.columns
    ):
        for acc, fid, txt in zip(
            footnotes["ACCESSION_NUMBER"].fillna("").astype(str).str.strip(),
            footnotes["FOOTNOTE_ID"].fillna("").astype(str).str.strip().str.upper(),
            footnotes["FOOTNOTE_TXT"].fillna("").astype(str).str.strip(),
        ):
            if acc and fid and txt:
                key = (acc, fid)
                if key in fn_lookup:
                    if txt not in fn_lookup[key]:
                        fn_lookup[key] = f"{fn_lookup[key]} | {txt}"
                else:
                    fn_lookup[key] = txt

    trans = trans.copy()
    trans["ACCESSION_NUMBER"] = trans["ACCESSION_NUMBER"].fillna("").astype(str).str.strip()
    trans_fn_cols = [c for c in trans.columns if c.endswith("_FN")]
    owner_fn_cols = [c for c in owners.columns if c.endswith("_FN")]

    trans["_TRANS_FN_TXT"] = _join_row_footnotes(trans, trans_fn_cols, fn_lookup)
    owners["_OWNER_FN_TXT"] = _join_row_footnotes(owners, owner_fn_cols, fn_lookup)

    merged = (
        trans.merge(subs, on="ACCESSION_NUMBER", how="inner")
        .merge(owners, on="ACCESSION_NUMBER", how="inner")
        .merge(owner_counts, on="ACCESSION_NUMBER", how="left")
    )
    if merged.empty:
        return pd.DataFrame()

    merged = merged.drop_duplicates(
        subset=["ACCESSION_NUMBER", "NONDERIV_TRANS_SK", "_OWNER_DEDUP_KEY"],
        keep="first",
    ).copy()

    def _combine_fn(t_txt: str, o_txt: str) -> str:
        parts: list[str] = []
        for s in (t_txt, o_txt):
            for piece in str(s).split(" | "):
                p = piece.strip()
                if p and p not in parts:
                    parts.append(p)
        return " | ".join(parts)

    merged["FOOTNOTE_TEXT"] = [
        _combine_fn(t_txt, o_txt)
        for t_txt, o_txt in zip(merged["_TRANS_FN_TXT"], merged["_OWNER_FN_TXT"])
    ]
    merged["shares"] = pd.to_numeric(merged["TRANS_SHARES"], errors="coerce")
    merged["price"] = pd.to_numeric(merged["TRANS_PRICEPERSHARE"], errors="coerce")
    merged["value"] = merged["shares"] * merged["price"]
    merged["SHRS_OWND_FOLWNG_TRANS"] = pd.to_numeric(
        merged["SHRS_OWND_FOLWNG_TRANS"], errors="coerce"
    )
    merged["filing_date"] = parse_sec_date(merged["FILING_DATE"])
    merged["trans_date"] = parse_sec_date(merged["TRANS_DATE"])

    out = pd.DataFrame(
        {
            "ACCESSION_NUMBER": merged["ACCESSION_NUMBER"],
            "NONDERIV_TRANS_SK": merged["NONDERIV_TRANS_SK"].fillna("").astype(str).str.strip(),
            "issuer_cik": merged["ISSUERCIK"].fillna("").astype(str).str.strip().str.lstrip("0"),
            "ticker": merged["ISSUERTRADINGSYMBOL"].fillna("").astype(str).str.strip().str.upper(),
            "filing_date": merged["filing_date"].dt.strftime("%Y-%m-%d"),
            "trans_date": merged["trans_date"].dt.strftime("%Y-%m-%d"),
            "RPTOWNERCIK": merged["RPTOWNERCIK_NORM"],
            "owner_cik": merged["RPTOWNERCIK_NORM"],
            "RPTOWNERNAME": merged["RPTOWNERNAME"].fillna("").astype(str).str.strip(),
            "RPTOWNER_RELATIONSHIP": merged["RPTOWNER_RELATIONSHIP"]
            .fillna("")
            .astype(str)
            .str.strip(),
            "relationship": merged["RPTOWNER_RELATIONSHIP"].fillna("").astype(str).str.strip(),
            "RPTOWNER_TITLE": merged["RPTOWNER_TITLE"].fillna("").astype(str).str.strip(),
            "title": merged["RPTOWNER_TITLE"].fillna("").astype(str).str.strip(),
            "DIRECT_INDIRECT_OWNERSHIP": merged["DIRECT_INDIRECT_OWNERSHIP"]
            .fillna("")
            .astype(str)
            .str.strip()
            .str.upper(),
            "SHRS_OWND_FOLWNG_TRANS": merged["SHRS_OWND_FOLWNG_TRANS"],
            "TRANS_ACQUIRED_DISP_CD": merged["TRANS_ACQUIRED_DISP_CD"]
            .fillna("")
            .astype(str)
            .str.strip()
            .str.upper(),
            "TRANS_FORM_TYPE": merged["TRANS_FORM_TYPE"].fillna("").astype(str).str.strip(),
            "TRANS_CODE": merged["TRANS_CODE"].fillna("").astype(str).str.strip().str.upper(),
            "SECURITY_TITLE": merged["SECURITY_TITLE"].fillna("").astype(str).str.strip(),
            "shares": merged["shares"],
            "price": merged["price"],
            "value": merged["value"],
            "FOOTNOTE_TEXT": merged["FOOTNOTE_TEXT"],
            "accession_owner_count": pd.to_numeric(
                merged["accession_owner_count"], errors="coerce"
            ).fillna(0).astype(int),
        }
    )
    return out


def _normalize_extended_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize an extended CSV frame from quarterly cache or direct input."""
    frame = df.copy()
    col_map = {c.upper(): c for c in frame.columns}

    def _get(name: str, default: Any = "") -> pd.Series:
        actual = col_map.get(name.upper())
        if actual is None:
            return pd.Series(default, index=frame.index)
        return frame[actual]

    out = pd.DataFrame(index=frame.index)
    out["ACCESSION_NUMBER"] = _get("ACCESSION_NUMBER").fillna("").astype(str).str.strip()
    out["NONDERIV_TRANS_SK"] = _get("NONDERIV_TRANS_SK").fillna("").astype(str).str.strip()
    out["issuer_cik"] = _get("ISSUER_CIK", _get("ISSUERCIK")).fillna("").astype(str).str.strip().str.lstrip("0")
    out["ticker"] = _get("TICKER").fillna("").astype(str).str.strip().str.upper()
    out["filing_date"] = parse_sec_date(_get("FILING_DATE")).dt.strftime("%Y-%m-%d")
    out["trans_date"] = parse_sec_date(_get("TRANS_DATE")).dt.strftime("%Y-%m-%d")
    owner = _get("RPTOWNERCIK", _get("OWNER_CIK")).fillna("").astype(str).str.strip().str.lstrip("0")
    out["RPTOWNERCIK"] = owner
    out["owner_cik"] = owner
    out["RPTOWNERNAME"] = _get("RPTOWNERNAME").fillna("").astype(str).str.strip()
    rel = _get("RPTOWNER_RELATIONSHIP", _get("RELATIONSHIP")).fillna("").astype(str).str.strip()
    out["RPTOWNER_RELATIONSHIP"] = rel
    out["relationship"] = rel
    title = _get("RPTOWNER_TITLE", _get("TITLE")).fillna("").astype(str).str.strip()
    out["RPTOWNER_TITLE"] = title
    out["title"] = title
    out["DIRECT_INDIRECT_OWNERSHIP"] = (
        _get("DIRECT_INDIRECT_OWNERSHIP").fillna("").astype(str).str.strip().str.upper()
    )
    out["SHRS_OWND_FOLWNG_TRANS"] = pd.to_numeric(
        _get("SHRS_OWND_FOLWNG_TRANS", np.nan), errors="coerce"
    )
    out["TRANS_ACQUIRED_DISP_CD"] = (
        _get("TRANS_ACQUIRED_DISP_CD").fillna("").astype(str).str.strip().str.upper()
    )
    out["TRANS_FORM_TYPE"] = _get("TRANS_FORM_TYPE").fillna("").astype(str).str.strip()
    trans_code = _get("TRANS_CODE").fillna("").astype(str).str.strip().str.upper()
    out["TRANS_CODE"] = trans_code
    out["SECURITY_TITLE"] = _get("SECURITY_TITLE").fillna("").astype(str).str.strip()
    out["shares"] = pd.to_numeric(_get("SHARES", np.nan), errors="coerce")
    out["price"] = pd.to_numeric(_get("PRICE", np.nan), errors="coerce")
    val = pd.to_numeric(_get("VALUE", np.nan), errors="coerce")
    out["value"] = val.where(val.notna(), out["shares"] * out["price"])
    out["FOOTNOTE_TEXT"] = _get("FOOTNOTE_TEXT").fillna("").astype(str)
    if "ACCESSION_OWNER_COUNT" in col_map:
        out["accession_owner_count"] = (
            pd.to_numeric(_get("ACCESSION_OWNER_COUNT", 0), errors="coerce")
            .fillna(0)
            .astype(int)
        )
    else:
        owner_counts = (
            out.groupby("ACCESSION_NUMBER")["owner_cik"]
            .nunique()
            .rename("accession_owner_count")
        )
        out["accession_owner_count"] = (
            out["ACCESSION_NUMBER"].map(owner_counts).fillna(0).astype(int)
        )

    dedup_key = out["NONDERIV_TRANS_SK"].where(
        out["NONDERIV_TRANS_SK"].ne(""),
        out["trans_date"].fillna("") + "|" + out["shares"].astype(str) + "|" + out["price"].astype(str),
    )
    out["_dedup"] = dedup_key
    out = out.drop_duplicates(
        subset=["ACCESSION_NUMBER", "_dedup", "RPTOWNERCIK"], keep="first"
    ).drop(columns=["_dedup"])
    return out


def load_extended_insiders(
    zips_dir: Path | None,
    quarters_dir: Path | None,
) -> tuple[pd.DataFrame | None, dict[str, Any]]:
    """Load extended insider data from cached SEC Form 3/4/5 zips or extended quarterly CSVs."""
    zip_files = sorted(zips_dir.glob("*.zip")) if zips_dir and zips_dir.is_dir() else []
    if zip_files:
        frames = [f for f in (ingest_sec_zip(zp) for zp in zip_files) if not f.empty]
        if frames:
            combined = pd.concat(frames, ignore_index=True)
            return combined, {"source": "zips", "files": len(zip_files), "rows": len(combined)}

    q_files = sorted(quarters_dir.glob("*.csv.gz")) if quarters_dir and quarters_dir.is_dir() else []
    if q_files:
        sample = pd.read_csv(q_files[0], nrows=5)
        upper_cols = {c.upper() for c in sample.columns}
        required_min = {
            "ACCESSION_NUMBER",
            "DIRECT_INDIRECT_OWNERSHIP",
            "SHRS_OWND_FOLWNG_TRANS",
            "TRANS_ACQUIRED_DISP_CD",
            "TRANS_FORM_TYPE",
        }
        missing_cols = sorted(required_min - upper_cols)
        if not missing_cols:
            frames = [_normalize_extended_frame(pd.read_csv(qp)) for qp in q_files]
            frames = [f for f in frames if not f.empty]
            if frames:
                combined = pd.concat(frames, ignore_index=True)
                return combined, {"source": "quarters", "files": len(q_files), "rows": len(combined)}
        return None, {
            "reason": "quarterly cache lacks extended Form 3/4/5 columns and _zips has no .zip files",
            "missing_columns": missing_cols,
            "zips_dir": str(zips_dir) if zips_dir else None,
            "quarters_dir": str(quarters_dir) if quarters_dir else None,
        }

    return None, {
        "reason": "no raw SEC zips in _zips and no extended quarterly cache in quarters",
        "zips_dir": str(zips_dir) if zips_dir else None,
        "quarters_dir": str(quarters_dir) if quarters_dir else None,
    }


def load_legacy_insiders(path: Path) -> pd.DataFrame:
    """Load Input A (data/sec_insiders/insider_purchases.csv.gz)."""
    frame = pd.read_csv(path)
    frame["ticker"] = frame["ticker"].fillna("").astype(str).str.strip().str.upper()
    frame["owner_cik"] = frame["owner_cik"].fillna("").astype(str).str.strip().str.lstrip("0")
    for col in ("filing_date", "trans_date"):
        if col in frame.columns:
            frame[col] = pd.to_datetime(frame[col], errors="coerce")
    return frame.dropna(subset=["filing_date", "ticker"])


def load_fundamentals(path: Path) -> pd.DataFrame:
    """Load point-in-time annual fundamentals (data/sec_fundamentals/annual.csv)."""
    frame = pd.read_csv(path)
    frame["ticker"] = frame["ticker"].fillna("").astype(str).str.strip().str.upper()
    frame["filed"] = pd.to_datetime(frame["filed"], errors="coerce")
    if "sector" in frame.columns:
        frame["sector"] = frame["sector"].fillna("").astype(str).str.strip()
    else:
        frame["sector"] = "UNKNOWN"
    return frame.dropna(subset=["filed", "ticker"])


def _select_adjclose_and_volume(
    closes: pd.Series,
    c5: pd.Series,
    c6: pd.Series,
    cols: list[str],
) -> tuple[pd.Series, pd.Series]:
    """Select (adjclose, volume) cleanly even when Yahoo swaps col 5/6 headers or volume < 10*close."""
    both = closes.notna() & (closes > 0) & c5.notna() & (c5 > 0) & c6.notna() & (c6 > 0)
    tail = both[both].index[-60:]
    if len(tail) > 0:
        cl_t = closes.loc[tail]
        err5 = float((c5.loc[tail] / cl_t - 1.0).abs().median())
        err6 = float((c6.loc[tail] / cl_t - 1.0).abs().median())
        if err5 <= 0.25 and err6 > max(err5 * 2.0 + 0.05, 0.25):
            return c5, c6
        if err6 <= 0.25 and err5 > max(err6 * 2.0 + 0.05, 0.25):
            return c6, c5
        if min(err5, err6) <= 0.25 and abs(err5 - err6) > 0.02:
            return (c5, c6) if err5 < err6 else (c6, c5)

    m5 = float(c5.median()) if c5.notna().any() else 0.0
    m6 = float(c6.median()) if c6.notna().any() else 0.0
    mc = float(closes.median()) if closes.notna().any() else 1.0
    if m5 > max(m6 * 10.0, mc * 10.0):
        return c6, c5
    if m6 > max(m5 * 10.0, mc * 10.0):
        return c5, c6

    col_lower = {c.lower(): idx for idx, c in enumerate(cols)}
    if col_lower.get("adjclose") == 5 and m5 <= mc * 2.0:
        return c5, c6
    if col_lower.get("adjclose") == 6 and m6 <= mc * 2.0:
        return c6, c5
    return closes, c5


def load_daily_prices(directory: Path) -> dict[str, pd.DataFrame]:
    """Load daily OHLCV CSVs (handling Yahoo adjclose/volume column order swap)."""
    prices: dict[str, pd.DataFrame] = {}
    for path in sorted(directory.glob("*.csv")):
        ticker = path.stem.upper()
        try:
            frame = pd.read_csv(path, header=0)
        except (OSError, pd.errors.ParserError):
            continue
        if frame.shape[1] < 6 or len(frame) < 2:
            continue
        cols = list(frame.columns)
        col_lower = {c.lower(): c for c in cols}
        dates = pd.to_datetime(frame[cols[0]], errors="coerce")
        opens = pd.to_numeric(frame[col_lower.get("open", cols[1])], errors="coerce")
        highs = pd.to_numeric(frame[col_lower.get("high", cols[2])], errors="coerce")
        lows = pd.to_numeric(frame[col_lower.get("low", cols[3])], errors="coerce")
        closes = pd.to_numeric(frame[col_lower.get("close", cols[4])], errors="coerce")

        if frame.shape[1] >= 7:
            c5 = pd.to_numeric(frame[cols[5]], errors="coerce")
            c6 = pd.to_numeric(frame[cols[6]], errors="coerce")
            adjcloses, volumes = _select_adjclose_and_volume(closes, c5, c6, cols)
        else:
            volumes = pd.to_numeric(frame[col_lower.get("volume", cols[5])], errors="coerce")
            adjcloses = closes

        cleaned = pd.DataFrame(
            {
                "open": opens.values,
                "high": highs.values,
                "low": lows.values,
                "close": closes.values,
                "volume": volumes.values,
                "adjclose": adjcloses.values,
            },
            index=dates,
        )
        cleaned = cleaned[~cleaned.index.isna()]
        cleaned = cleaned[(cleaned["close"] > 0) & (cleaned["adjclose"] > 0) & (cleaned["open"] > 0)]
        cleaned = cleaned[~cleaned.index.duplicated(keep="last")].sort_index()
        if cleaned.empty:
            continue
        cleaned["adj_open"] = cleaned["open"] * (cleaned["adjclose"] / cleaned["close"])
        prices[ticker] = cleaned
    return prices


def build_trading_calendar(prices: dict[str, pd.DataFrame]) -> pd.DatetimeIndex:
    """Sorted market trading calendar from loaded daily price bars."""
    if not prices:
        return pd.DatetimeIndex([])
    counts: dict[pd.Timestamp, int] = {}
    for df in prices.values():
        for dt in df.index:
            counts[dt] = counts.get(dt, 0) + 1
    min_active = min(5, max(1, len(prices) // 10))
    valid_days = sorted(dt for dt, cnt in counts.items() if cnt >= min_active)
    if not valid_days:
        valid_days = sorted(counts.keys())
    return pd.DatetimeIndex(valid_days)


def _monthly_close_series(
    prices: dict[str, pd.DataFrame],
    *,
    min_monthly_bars: int = 2,
) -> dict[str, pd.Series]:
    out: dict[str, pd.Series] = {}
    for ticker, df in prices.items():
        monthly = df["adjclose"].resample("ME").last().dropna()
        if len(monthly) >= min_monthly_bars:
            out[ticker] = monthly
    return out


# ---------------------------------------------------------------------------
# Task 1: Audit
# ---------------------------------------------------------------------------


def _footnote_mask(series: pd.Series, patterns: tuple[str, ...]) -> tuple[pd.Series, dict[str, int]]:
    txt = series.fillna("").astype(str).str.lower()
    per_pattern: dict[str, int] = {}
    any_match = pd.Series(False, index=series.index)
    for pat in patterns:
        matched = txt.str.contains(re.escape(pat), regex=True)
        per_pattern[pat] = int(matched.sum())
        any_match = any_match | matched
    return any_match, per_pattern


def filter_purchase_panel(raw_df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply Task 1 audit filters sequentially and report exact dropped counts."""
    df = raw_df.copy()
    df["ticker"] = df["ticker"].fillna("").astype(str).str.strip().str.upper()
    df["owner_cik"] = df["owner_cik"].fillna("").astype(str).str.strip().str.lstrip("0")
    df["filing_date_dt"] = pd.to_datetime(df["filing_date"], errors="coerce")
    df["trans_date_dt"] = pd.to_datetime(df["trans_date"], errors="coerce")
    df["shares"] = pd.to_numeric(df["shares"], errors="coerce")
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["value"] = df["shares"] * df["price"]
    df["TRANS_CODE"] = df["TRANS_CODE"].fillna("").astype(str).str.strip().str.upper()
    df["TRANS_ACQUIRED_DISP_CD"] = (
        df["TRANS_ACQUIRED_DISP_CD"].fillna("").astype(str).str.strip().str.upper()
    )
    df["DIRECT_INDIRECT_OWNERSHIP"] = (
        df["DIRECT_INDIRECT_OWNERSHIP"].fillna("").astype(str).str.strip().str.upper()
    )
    df["accession_owner_count"] = pd.to_numeric(
        df["accession_owner_count"], errors="coerce"
    ).fillna(0).astype(int)

    n_raw = int(len(df))
    m_p = df["TRANS_CODE"].eq("P")
    s1 = df[m_p]
    n_p = int(len(s1))

    m_a = s1["TRANS_ACQUIRED_DISP_CD"].eq("A")
    s2 = s1[m_a]
    n_a = int(len(s2))

    m_d = s2["DIRECT_INDIRECT_OWNERSHIP"].eq("D")
    s3 = s2[m_d]
    n_d = int(len(s3))

    m_single = s3["accession_owner_count"].eq(1)
    s4 = s3[m_single]
    n_single = int(len(s4))

    fn_matched, fn_seq_counts = _footnote_mask(s4["FOOTNOTE_TEXT"], FOOTNOTE_EXCLUSION_PATTERNS)
    s5 = s4[~fn_matched]
    n_fn = int(len(s5))

    m_pos = (
        s5["shares"].notna()
        & s5["price"].notna()
        & (s5["shares"] > 0)
        & (s5["price"] > 0)
        & s5["filing_date_dt"].notna()
        & s5["ticker"].ne("")
    )
    s6 = s5[m_pos]
    n_pos = int(len(s6))

    m_val = s6["value"].between(10_000.0, 1_000_000_000.0)
    clean = s6[m_val].copy()
    n_final = int(len(clean))

    # Marginal drops measured on TRANS_CODE == P & positive/valid value baseline
    base_p = s1[
        s1["shares"].notna()
        & s1["price"].notna()
        & (s1["shares"] > 0)
        & (s1["price"] > 0)
        & s1["value"].between(10_000.0, 1_000_000_000.0)
        & s1["filing_date_dt"].notna()
        & s1["ticker"].ne("")
    ]
    fn_base_mask, fn_base_counts = _footnote_mask(
        base_p["FOOTNOTE_TEXT"], FOOTNOTE_EXCLUSION_PATTERNS
    )

    clean["filing_date"] = clean["filing_date_dt"]
    clean["trans_date"] = clean["trans_date_dt"]
    clean = clean.drop(columns=["filing_date_dt", "trans_date_dt"])

    audit = {
        "raw_rows": n_raw,
        "after_trans_code_p": n_p,
        "dropped_trans_code_not_p": n_raw - n_p,
        "after_acquired_disp_a": n_a,
        "dropped_not_acquired_a": n_p - n_a,
        "after_direct_ownership_d": n_d,
        "dropped_not_direct_d": n_a - n_d,
        "after_single_owner_accession": n_single,
        "dropped_joint_or_multi_owner": n_d - n_single,
        "after_footnote_exclusion": n_fn,
        "dropped_footnote_total": n_single - n_fn,
        "dropped_footnote_by_keyword_sequential": fn_seq_counts,
        "after_positive_and_valid_date": n_pos,
        "dropped_non_positive_or_invalid": n_fn - n_pos,
        "after_value_10k_to_1b": n_final,
        "dropped_value_out_of_bounds": n_pos - n_final,
        "marginal_on_valid_p_baseline": {
            "baseline_rows": int(len(base_p)),
            "not_acquired_a": int((~base_p["TRANS_ACQUIRED_DISP_CD"].eq("A")).sum()),
            "not_direct_d": int((~base_p["DIRECT_INDIRECT_OWNERSHIP"].eq("D")).sum()),
            "multi_owner_accession": int((~base_p["accession_owner_count"].eq(1)).sum()),
            "footnote_excluded_total": int(fn_base_mask.sum()),
            "footnote_excluded_by_keyword": fn_base_counts,
        },
    }
    return clean, audit


def _mean_sem_stats(values: list[float]) -> dict[str, Any]:
    clean = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if len(clean) < 3:
        mean = sum(clean) / len(clean) if clean else None
        return {
            "n": len(clean),
            "mean": mean,
            "mean_excess_pct": mean * 100.0 if mean is not None else None,
            "t": None,
        }
    mean = sum(clean) / len(clean)
    var = sum((v - mean) ** 2 for v in clean) / (len(clean) - 1)
    sem = math.sqrt(var / len(clean))
    return {
        "n": len(clean),
        "mean": mean,
        "mean_excess_pct": mean * 100.0,
        "t": mean / sem if sem > 0 else None,
    }


def run_cluster_event_study(
    insiders: pd.DataFrame,
    monthly_prices: dict[str, pd.Series],
    *,
    start: str = "2011-06-30",
    end: str = "2023-12-31",
    buyers: int = 2,
    window_days: int = 60,
    horizon_months: int = 12,
    min_market_tickers: int = 50,
    min_event_tickers: int = 3,
) -> dict[str, Any]:
    """Recompute the existing monthly-cohort cluster event study."""
    ins = insiders.copy()
    ins["filing_date"] = pd.to_datetime(ins["filing_date"], errors="coerce")
    ins = ins.dropna(subset=["filing_date", "ticker"])
    ins["ticker"] = ins["ticker"].astype(str).str.upper()
    ins["owner_cik"] = ins["owner_cik"].fillna("").astype(str).str.strip().str.lstrip("0")

    end_ts = pd.Timestamp(end) + pd.DateOffset(months=horizon_months)
    months = list(pd.date_range(pd.Timestamp(start), end_ts, freq="ME"))
    last_cohort_ts = pd.Timestamp(end)

    cohort_excess: list[float] = []
    event_excess_all: list[float] = []
    events_count = 0

    for idx, month in enumerate(months):
        if month > last_cohort_ts:
            break
        if idx + horizon_months >= len(months):
            continue
        future = months[idx + horizon_months]
        w_start = month - pd.Timedelta(days=window_days)
        recent = ins[(ins["filing_date"] > w_start) & (ins["filing_date"] <= month)]
        if recent.empty:
            continue
        clusters = (
            recent.groupby("ticker")
            .agg(buyers=("owner_cik", "nunique"))
            .reset_index()
        )
        clusters = clusters[clusters["buyers"] >= buyers]
        if clusters.empty:
            continue

        market_returns: list[float] = []
        for series in monthly_prices.values():
            if month not in series.index or future not in series.index:
                continue
            a = float(series.loc[month])
            b = float(series.loc[future])
            if a > 0 and b > 0:
                market_returns.append(b / a - 1.0)
        if len(market_returns) < min_market_tickers:
            continue
        benchmark = sum(market_returns) / len(market_returns)

        event_returns: list[float] = []
        for ticker in clusters["ticker"]:
            series = monthly_prices.get(ticker)
            if series is None or month not in series.index or future not in series.index:
                continue
            a = float(series.loc[month])
            b = float(series.loc[future])
            if a > 0 and b > 0:
                event_returns.append(b / a - 1.0)
        if len(event_returns) < min_event_tickers:
            continue

        excesses = [r - benchmark for r in event_returns]
        cohort_excess.append(sum(excesses) / len(excesses))
        event_excess_all.extend(excesses)
        events_count += len(event_returns)

    stats = _mean_sem_stats(cohort_excess)
    stats["events"] = events_count
    stats["hit_rate"] = (
        sum(1 for e in event_excess_all if e > 0) / len(event_excess_all)
        if event_excess_all
        else None
    )
    return stats


def run_audit(
    raw_extended: pd.DataFrame,
    legacy_insiders: pd.DataFrame | None,
    prices: dict[str, pd.DataFrame],
    *,
    start: str = "2011-06-30",
    end: str = "2023-12-31",
    min_market_tickers: int = 50,
    min_event_tickers: int = 3,
    min_monthly_bars: int = 24,
) -> tuple[dict[str, Any], pd.DataFrame]:
    """Execute Task 1 audit and return (payload, clean_panel)."""
    clean_panel, panel_audit = filter_purchase_panel(raw_extended)
    monthly_prices = _monthly_close_series(prices, min_monthly_bars=min_monthly_bars)

    # Pre-filter baseline: Input A if supplied, else raw TRANS_CODE == P with value bounds
    base_raw = raw_extended.copy()
    base_raw["filing_date"] = pd.to_datetime(base_raw["filing_date"], errors="coerce")
    base_raw["trans_date"] = pd.to_datetime(base_raw["trans_date"], errors="coerce")
    base_raw["shares"] = pd.to_numeric(base_raw["shares"], errors="coerce")
    base_raw["price"] = pd.to_numeric(base_raw["price"], errors="coerce")
    base_raw["value"] = base_raw["shares"] * base_raw["price"]
    base_p = base_raw[
        base_raw["TRANS_CODE"].fillna("").astype(str).str.upper().eq("P")
        & (base_raw["shares"] > 0)
        & (base_raw["price"] > 0)
        & base_raw["value"].between(10_000.0, 1_000_000_000.0)
        & base_raw["filing_date"].notna()
        & base_raw["ticker"].ne("")
    ].copy()

    def _study(frame: pd.DataFrame) -> dict[str, Any]:
        return run_cluster_event_study(
            frame,
            monthly_prices,
            start=start,
            end=end,
            buyers=2,
            window_days=60,
            horizon_months=12,
            min_market_tickers=min_market_tickers,
            min_event_tickers=min_event_tickers,
        )

    pre_input = legacy_insiders if legacy_insiders is not None else base_p
    pre_stats = _study(pre_input)
    base_p_stats = _study(base_p)
    post_stats = _study(clean_panel)

    # Marginal event removal from base_p for each individual exclusion
    fn_all, _ = _footnote_mask(base_p["FOOTNOTE_TEXT"], FOOTNOTE_EXCLUSION_PATTERNS)
    exclusion_masks: list[tuple[str, pd.Series]] = [
        ("not_acquired_disp_A", base_p["TRANS_ACQUIRED_DISP_CD"].str.upper().eq("A")),
        ("not_direct_ownership_D", base_p["DIRECT_INDIRECT_OWNERSHIP"].str.upper().eq("D")),
        (
            "joint_or_multi_owner_accession",
            pd.to_numeric(base_p["accession_owner_count"], errors="coerce").fillna(0).eq(1),
        ),
        ("footnotes_all", ~fn_all),
    ]
    for pat in FOOTNOTE_EXCLUSION_PATTERNS:
        m_pat, _ = _footnote_mask(base_p["FOOTNOTE_TEXT"], (pat,))
        exclusion_masks.append((f"footnote:{pat}", ~m_pat))

    events_removed: dict[str, Any] = {}
    base_events = base_p_stats["events"]
    for label, keep_mask in exclusion_masks:
        sub_stats = _study(base_p[keep_mask])
        events_removed[label] = {
            "rows_removed": int((~keep_mask).sum()),
            "events_after": sub_stats["events"],
            "events_removed": base_events - sub_stats["events"],
            "mean_excess_pct": sub_stats["mean_excess_pct"],
            "t_stat": sub_stats["t"],
        }

    # Sequential waterfall on base_p
    waterfall_steps = [
        ("acquired_disp_A", lambda d: d["TRANS_ACQUIRED_DISP_CD"].str.upper().eq("A")),
        ("direct_ownership_D", lambda d: d["DIRECT_INDIRECT_OWNERSHIP"].str.upper().eq("D")),
        (
            "single_owner_accession",
            lambda d: pd.to_numeric(d["accession_owner_count"], errors="coerce").fillna(0).eq(1),
        ),
        ("footnotes_excluded", lambda d: ~_footnote_mask(d["FOOTNOTE_TEXT"], FOOTNOTE_EXCLUSION_PATTERNS)[0]),
    ]
    waterfall: list[dict[str, Any]] = []
    cur = base_p
    cur_events = base_events
    for step_name, pred in waterfall_steps:
        mask = pred(cur)
        cur = cur[mask]
        step_stats = _study(cur)
        waterfall.append(
            {
                "step": step_name,
                "rows_after": int(len(cur)),
                "events_after": step_stats["events"],
                "events_removed_step": cur_events - step_stats["events"],
                "mean_excess_pct": step_stats["mean_excess_pct"],
                "t_stat": step_stats["t"],
            }
        )
        cur_events = step_stats["events"]

    fn_only_t = events_removed["footnotes_all"]["t_stat"]
    fn_only_mean = events_removed["footnotes_all"]["mean_excess_pct"]
    post_t = post_stats["t"]
    post_mean = post_stats["mean"]
    survives_t3 = bool(
        post_t is not None and post_t >= 3.0 and post_mean is not None and post_mean > 0
    )

    matched_pre = run_cluster_event_study(
        pre_input,
        monthly_prices,
        start=start,
        end="2022-12-31",
        buyers=2,
        window_days=60,
        horizon_months=12,
        min_market_tickers=min_market_tickers,
        min_event_tickers=min_event_tickers,
    )
    matched_post = run_cluster_event_study(
        clean_panel,
        monthly_prices,
        start=start,
        end="2022-12-31",
        buyers=2,
        window_days=60,
        horizon_months=12,
        min_market_tickers=min_market_tickers,
        min_event_tickers=min_event_tickers,
    )

    payload = {
        "status": "RAN",
        "generated_utc": _utc_now(),
        "premium_pre": pre_stats["mean_excess_pct"],
        "premium_post": post_stats["mean_excess_pct"],
        "pre_t": pre_stats["t"],
        "post_t": post_t,
        "cluster_premium_survives_t_ge_3": survives_t3,
        "params": {
            "start": start,
            "end": end,
            "buyers": 2,
            "window_days": 60,
            "horizon_months": 12,
            "min_value": 10_000.0,
            "max_value": 1_000_000_000.0,
            "footnote_patterns": list(FOOTNOTE_EXCLUSION_PATTERNS),
        },
        "event_counts": {
            "pre_filter_events": pre_stats["events"],
            "raw_p_baseline_events": base_p_stats["events"],
            "post_filter_events": post_stats["events"],
            "net_events_removed_from_raw_p": base_p_stats["events"] - post_stats["events"],
            "pre_filter_cohorts": pre_stats["n"],
            "post_filter_cohorts": post_stats["n"],
        },
        "metrics": {
            "pre_filter_premium_pct": pre_stats["mean_excess_pct"],
            "pre_filter_t_stat": pre_stats["t"],
            "raw_p_baseline_premium_pct": base_p_stats["mean_excess_pct"],
            "raw_p_baseline_t_stat": base_p_stats["t"],
            "post_filter_premium_pct": post_stats["mean_excess_pct"],
            "post_filter_t_stat": post_t,
            "post_filter_hit_rate": post_stats["hit_rate"],
            "after_footnotes_only_premium_pct": fn_only_mean,
            "after_footnotes_only_t_stat": fn_only_t,
            "cluster_premium_survives_t_ge_3": survives_t3,
            "survives_after_private_placements_only_t_ge_3": bool(
                fn_only_t is not None and fn_only_t >= 3.0 and fn_only_mean is not None and fn_only_mean > 0
            ),
        },
        "matched_2011_2022_window": {
            "pre_filter": matched_pre,
            "post_filter": matched_post,
        },
        "panel_audit": panel_audit,
        "events_removed_by_exclusion": events_removed,
        "exclusion_waterfall": waterfall,
    }
    return payload, clean_panel


# ---------------------------------------------------------------------------
# Task 2: Mechanism 1 Event Study
# ---------------------------------------------------------------------------


def _parse_roles(rel_text: str) -> tuple[bool, bool]:
    tokens = {tok.strip().lower() for tok in re.split(r"[,;/|]+", str(rel_text)) if tok.strip()}
    is_director = any("director" in t for t in tokens)
    is_officer = any("officer" in t for t in tokens)
    return is_director, is_officer


def _is_common_stock(security_title: str) -> bool:
    txt = str(security_title or "").strip()
    if not txt:
        return True
    if _NON_COMMON_RE.search(txt):
        return False
    if _COMMON_RE.search(txt):
        return True
    # Unknown descriptive title without disqualifiers
    return "preferred" not in txt.lower()


def _sessions_between(
    calendar: pd.DatetimeIndex,
    start_date: pd.Timestamp,
    end_date: pd.Timestamp,
) -> int:
    """Number of trading sessions from start_date to end_date."""
    idx_a = int(calendar.searchsorted(start_date, side="right"))
    idx_b = int(calendar.searchsorted(end_date, side="right"))
    return idx_b - idx_a


def _signal_close_and_entry_dates(
    calendar: pd.DatetimeIndex,
    filing_date: pd.Timestamp,
) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    """Return (signal_close_date, next_session_open_date) without look-ahead."""
    entry_idx = int(calendar.searchsorted(filing_date, side="right"))
    if entry_idx <= 0 or entry_idx >= len(calendar):
        return None, None
    return calendar[entry_idx - 1], calendar[entry_idx]


def _split_adjusted_vwap(
    vwap: float,
    trans_date: pd.Timestamp,
    cutoff_date: pd.Timestamp,
    price_df: pd.DataFrame,
) -> float | None:
    """Adjust SEC nominal VWAP to price-series split scale using only bars <= cutoff_date."""
    if vwap <= 0 or price_df is None or price_df.empty:
        return None
    sub = price_df.loc[:cutoff_date]
    if sub.empty:
        return None
    pos = int(sub.index.searchsorted(trans_date, side="right")) - 1
    if pos < 0:
        # Transaction occurred just before first recorded bar; allow only if within 5 calendar days
        if (sub.index[0] - trans_date).days <= 5 and sub.index[0] <= cutoff_date:
            ref_close = float(sub["close"].iloc[0])
        else:
            return None
    else:
        if (trans_date - sub.index[pos]).days > 10:
            return None
        ref_close = float(sub["close"].iloc[pos])

    if ref_close <= 0:
        return None
    ratio = vwap / ref_close
    if 0.75 <= ratio <= 1.35:
        # Same split scale; preserve exact intraday Form 4 VWAP.
        return vwap
    # Snap clean integer or half-integer split factors when clear split/reverse-split exists.
    if ratio > 1.35:
        nearest_half = round(ratio * 2.0) / 2.0
        if nearest_half >= 1.5 and abs(ratio - nearest_half) / nearest_half <= 0.15:
            return vwap / nearest_half
        return vwap / ratio
    inv = 1.0 / ratio
    nearest_inv = round(inv * 2.0) / 2.0
    if nearest_inv >= 1.5 and abs(inv - nearest_inv) / nearest_inv <= 0.15:
        return vwap * nearest_inv
    return vwap / ratio


def aggregate_filings(clean_panel: pd.DataFrame) -> pd.DataFrame:
    """Aggregate clean purchase transactions to one row per filing (ACCESSION_NUMBER)."""
    if clean_panel.empty:
        return pd.DataFrame()
    df = clean_panel.copy()
    df["filing_date"] = pd.to_datetime(df["filing_date"], errors="coerce")
    df["trans_date"] = pd.to_datetime(df["trans_date"], errors="coerce")
    df = df.dropna(subset=["filing_date", "trans_date", "shares", "price", "value"])
    df = df[df["ACCESSION_NUMBER"].astype(str).str.strip().ne("") & df["owner_cik"].astype(str).ne("")]
    if df.empty:
        return pd.DataFrame()

    if "NONDERIV_TRANS_SK" in df.columns:
        df = df.sort_values(["ACCESSION_NUMBER", "NONDERIV_TRANS_SK"])

    rows: list[dict[str, Any]] = []
    for acc, grp in df.groupby("ACCESSION_NUMBER", sort=False):
        total_shares = float(grp["shares"].sum())
        total_value = float(grp["value"].sum())
        if total_shares <= 0 or total_value <= 0:
            continue
        sec_titles = [str(s) for s in grp.get("SECURITY_TITLE", pd.Series("", index=grp.index))]
        if not all(_is_common_stock(t) for t in sec_titles):
            continue
        rel = str(grp["RPTOWNER_RELATIONSHIP"].iloc[0])
        is_dir, is_off = _parse_roles(rel)
        shrs_after_vals = pd.to_numeric(grp["SHRS_OWND_FOLWNG_TRANS"], errors="coerce").dropna()
        post_shares = float(shrs_after_vals.max()) if not shrs_after_vals.empty else float("nan")
        rows.append(
            {
                "accession_number": str(acc),
                "ticker": str(grp["ticker"].iloc[0]).upper(),
                "issuer_cik": str(grp["issuer_cik"].iloc[0]),
                "owner_cik": str(grp["owner_cik"].iloc[0]),
                "filing_date": grp["filing_date"].max(),
                "min_trans_date": grp["trans_date"].min(),
                "max_trans_date": grp["trans_date"].max(),
                "shares": total_shares,
                "value": total_value,
                "vwap": total_value / total_shares,
                "post_shares": post_shares,
                "is_director": is_dir,
                "is_officer": is_off,
            }
        )
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values(["ticker", "filing_date", "accession_number"]).reset_index(
        drop=True
    )


@dataclass(frozen=True)
class Mechanism1Signal:
    ticker: str
    first_accession: str
    second_accession: str
    first_owner_cik: str
    second_owner_cik: str
    first_filing_date: pd.Timestamp
    first_trans_date: pd.Timestamp
    second_filing_date: pd.Timestamp
    second_trans_date: pd.Timestamp
    signal_close_date: pd.Timestamp
    entry_date: pd.Timestamp
    first_value: float
    second_value: float
    first_vwap_raw: float
    second_vwap_raw: float
    first_vwap_adj: float
    second_vwap_adj: float
    signal_close_price: float
    sessions_gap: int
    ownership_increase_pct: float | None


def detect_mechanism1_signals(
    filings: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
) -> tuple[list[Mechanism1Signal], dict[str, int]]:
    """Detect Mechanism 1 qualifying signals strictly without future data."""
    survivorship = {
        "structural_pairs_missing_price_ticker": 0,
        "structural_plus_raw_vwap_missing_price_ticker": 0,
        "missing_signal_or_entry_bars": 0,
        "missing_trans_date_price_for_split_adj": 0,
    }
    if filings.empty or len(calendar) < 3:
        return [], survivorship

    df = filings.copy()
    df["lag_min"] = [
        _sessions_between(calendar, td, fd) if fd >= td else -1
        for td, fd in zip(df["min_trans_date"], df["filing_date"])
    ]
    df["lag_max"] = [
        _sessions_between(calendar, td, fd) if fd >= td else -1
        for td, fd in zip(df["max_trans_date"], df["filing_date"])
    ]
    timely = df[(df["lag_min"] >= 0) & (df["lag_min"] <= 3) & (df["lag_max"] >= 0)]

    first_candidates = timely[
        timely["is_director"] & (~timely["is_officer"]) & (timely["value"] >= 25_000.0)
    ]
    second_candidates = timely[timely["is_officer"] & (timely["value"] >= 50_000.0)]

    # Condition 4: direct shares increased by >= 10% (or new position)
    qualifies_own: list[bool] = []
    inc_pcts: list[float | None] = []
    for post_sh, bought_sh in zip(second_candidates["post_shares"], second_candidates["shares"]):
        if not math.isfinite(post_sh) or post_sh <= 0 or bought_sh <= 0:
            qualifies_own.append(False)
            inc_pcts.append(None)
            continue
        prior = post_sh - bought_sh
        if prior < -1e-6:
            qualifies_own.append(False)
            inc_pcts.append(None)
        elif prior <= 1e-6:
            qualifies_own.append(True)
            inc_pcts.append(None)
        elif bought_sh / prior >= 0.10 - 1e-12:
            qualifies_own.append(True)
            inc_pcts.append(bought_sh / prior)
        else:
            qualifies_own.append(False)
            inc_pcts.append(bought_sh / prior)

    second_candidates = second_candidates.copy()
    second_candidates["_own_inc"] = inc_pcts
    second_candidates = second_candidates[qualifies_own]

    first_by_ticker = {t: g for t, g in first_candidates.groupby("ticker")}
    signals: list[Mechanism1Signal] = []

    for _, sec in second_candidates.iterrows():
        ticker = sec["ticker"]
        firsts = first_by_ticker.get(ticker)
        if firsts is None or firsts.empty:
            continue

        sec_trans_min = sec["min_trans_date"]
        sec_trans_max = sec["max_trans_date"]
        sec_filing = sec["filing_date"]
        sec_owner = sec["owner_cik"]

        structural_matches: list[tuple[pd.Series, int]] = []
        for _, fst in firsts.iterrows():
            if fst["owner_cik"] == sec_owner:
                continue
            fst_filing = fst["filing_date"]
            if sec_trans_min <= fst_filing:
                continue
            gap_min = _sessions_between(calendar, fst_filing, sec_trans_min)
            gap_max = _sessions_between(calendar, fst_filing, sec_trans_max)
            if gap_min >= 2 and gap_max <= 40:
                structural_matches.append((fst, gap_max))

        if not structural_matches:
            continue

        # Sort most recent first filing first for deterministic selection
        structural_matches.sort(
            key=lambda item: (item[0]["filing_date"], item[0]["accession_number"]),
            reverse=True,
        )

        price_df = prices.get(ticker)
        if price_df is None:
            survivorship["structural_pairs_missing_price_ticker"] += 1
            if any(sec["vwap"] <= 0.95 * fst["vwap"] for fst, _ in structural_matches):
                survivorship["structural_plus_raw_vwap_missing_price_ticker"] += 1
            continue

        sig_close_dt, entry_dt = _signal_close_and_entry_dates(calendar, sec_filing)
        if (
            sig_close_dt is None
            or entry_dt is None
            or sig_close_dt not in price_df.index
            or entry_dt not in price_df.index
        ):
            survivorship["missing_signal_or_entry_bars"] += 1
            continue

        # Use ONLY prices up to sig_close_dt (strictly before entry_dt)
        sig_close_px = float(price_df.loc[sig_close_dt, "close"])
        sec_vwap_adj = _split_adjusted_vwap(
            float(sec["vwap"]), sec_trans_max, sig_close_dt, price_df
        )
        if sec_vwap_adj is None:
            survivorship["missing_trans_date_price_for_split_adj"] += 1
            continue

        chosen: tuple[pd.Series, int, float] | None = None
        saw_missing_first_bar = False
        for fst, gap in structural_matches:
            fst_vwap_adj = _split_adjusted_vwap(
                float(fst["vwap"]), fst["max_trans_date"], sig_close_dt, price_df
            )
            if fst_vwap_adj is None:
                saw_missing_first_bar = True
                continue
            if sec_vwap_adj <= 0.95 * fst_vwap_adj and sig_close_px < fst_vwap_adj:
                chosen = (fst, gap, fst_vwap_adj)
                break

        if chosen is None:
            if saw_missing_first_bar:
                survivorship["missing_trans_date_price_for_split_adj"] += 1
            continue

        fst, gap, fst_vwap_adj = chosen
        signals.append(
            Mechanism1Signal(
                ticker=ticker,
                first_accession=str(fst["accession_number"]),
                second_accession=str(sec["accession_number"]),
                first_owner_cik=str(fst["owner_cik"]),
                second_owner_cik=str(sec_owner),
                first_filing_date=fst["filing_date"],
                first_trans_date=fst["max_trans_date"],
                second_filing_date=sec_filing,
                second_trans_date=sec_trans_max,
                signal_close_date=sig_close_dt,
                entry_date=entry_dt,
                first_value=float(fst["value"]),
                second_value=float(sec["value"]),
                first_vwap_raw=float(fst["vwap"]),
                second_vwap_raw=float(sec["vwap"]),
                first_vwap_adj=float(fst_vwap_adj),
                second_vwap_adj=float(sec_vwap_adj),
                signal_close_price=sig_close_px,
                sessions_gap=int(gap),
                ownership_increase_pct=sec["_own_inc"],
            )
        )

    signals.sort(key=lambda s: (s.entry_date, s.ticker, s.second_accession))
    return signals, survivorship


def _universe_buy_and_hold_return(
    prices: dict[str, pd.DataFrame],
    entry_date: pd.Timestamp,
    exit_date: pd.Timestamp,
) -> float | None:
    """Equal-weight universe return from entry_date open to exit_date close."""
    returns: list[float] = []
    for df in prices.values():
        if entry_date not in df.index:
            continue
        a = float(df.loc[entry_date, "adj_open"])
        if a <= 0:
            continue
        if exit_date in df.index:
            b = float(df.loc[exit_date, "adjclose"])
        else:
            # Ticker delisted inside holding window: realize up to its last traded close.
            sub = df.loc[entry_date:exit_date]
            if sub.empty:
                continue
            b = float(sub["adjclose"].iloc[-1])
        if b > 0:
            returns.append(b / a - 1.0)
    if not returns:
        return None
    return sum(returns) / len(returns)


def run_mechanism1_event_study(
    clean_panel: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    *,
    min_universe_tickers: int = 1,
) -> tuple[dict[str, Any], list[Mechanism1Signal]]:
    """Run Task 2 Mechanism 1 event study with daily mark-to-market."""
    filings = aggregate_filings(clean_panel)
    signals, survivorship = detect_mechanism1_signals(filings, prices, calendar)
    universe_end = calendar[-1] if len(calendar) else pd.Timestamp.min

    completed: list[dict[str, Any]] = []
    events_by_year: dict[str, int] = {}
    delisted_count = 0
    censored_count = 0

    for sig in signals:
        yr = str(sig.entry_date.year)
        events_by_year[yr] = events_by_year.get(yr, 0) + 1

        df = prices[sig.ticker]
        entry_px = float(df.loc[sig.entry_date, "adj_open"])
        target_exit = sig.entry_date + pd.DateOffset(months=12)
        after_target = df.loc[df.index >= target_exit]

        delisted = False
        if not after_target.empty:
            exit_date = after_target.index[0]
        else:
            last_bar = df.index[-1]
            if universe_end >= target_exit and last_bar < target_exit:
                exit_date = last_bar
                delisted = True
            else:
                censored_count += 1
                continue

        hold_bars = df.loc[sig.entry_date:exit_date, "adjclose"]
        if hold_bars.empty:
            censored_count += 1
            continue
        mtm_series = hold_bars / entry_px - 1.0
        ev_ret = float(mtm_series.iloc[-1])
        bench = _universe_buy_and_hold_return(prices, sig.entry_date, exit_date)
        if bench is None or len(prices) < min_universe_tickers:
            censored_count += 1
            continue
        if delisted:
            delisted_count += 1

        completed.append(
            {
                "ticker": sig.ticker,
                "entry_date": sig.entry_date.strftime("%Y-%m-%d"),
                "exit_date": exit_date.strftime("%Y-%m-%d"),
                "cohort_month": sig.entry_date.to_period("M").strftime("%Y-%m"),
                "event_return": ev_ret,
                "benchmark_return": bench,
                "excess_return": ev_ret - bench,
                "max_mtm_drawdown": float(
                    ((1.0 + mtm_series) / (1.0 + mtm_series).cummax() - 1.0).min()
                ),
                "delisted": delisted,
            }
        )

    excess_vals = [row["excess_return"] for row in completed]
    raw_vals = [row["event_return"] for row in completed]

    cohorts: dict[str, list[float]] = {}
    for row in completed:
        cohorts.setdefault(row["cohort_month"], []).append(row["excess_return"])
    cohort_means = [sum(vals) / len(vals) for _, vals in sorted(cohorts.items())]
    cohort_stats = _mean_sem_stats(cohort_means)

    median_excess = float(np.median(excess_vals)) if excess_vals else None
    median_raw = float(np.median(raw_vals)) if raw_vals else None
    mean_excess = float(np.mean(excess_vals)) if excess_vals else None
    mean_raw = float(np.mean(raw_vals)) if raw_vals else None

    payload = {
        "status": "RAN",
        "generated_utc": _utc_now(),
        "params": {
            "first_role": "Director and NOT Officer",
            "first_min_value": 25_000.0,
            "second_role": "Officer (different owner_cik)",
            "second_min_value": 50_000.0,
            "session_window": [2, 40],
            "vwap_ratio_max": 0.95,
            "min_direct_ownership_increase": 0.10,
            "max_filing_lag_sessions": 3,
            "require_signal_close_below_first_vwap": True,
            "entry": "next_session_open",
            "hold": "12_months_or_delisting",
        },
        "event_counts": {
            "total_qualifying_signals": len(signals),
            "completed_events": len(completed),
            "censored_incomplete_events": censored_count,
            "delisted_mid_hold": delisted_count,
            "monthly_cohorts": cohort_stats["n"],
        },
        "qualifying_events_by_year": dict(sorted(events_by_year.items())),
        "survivorship_audit": {
            **survivorship,
            "total_lost_missing_price_data": (
                survivorship["structural_plus_raw_vwap_missing_price_ticker"]
                + survivorship["missing_signal_or_entry_bars"]
                + survivorship["missing_trans_date_price_for_split_adj"]
            ),
        },
        "metrics": {
            "mean_12m_return": mean_raw,
            "median_12m_return": median_raw,
            "mean_12m_excess": mean_excess,
            "mean_12m_excess_pct": mean_excess * 100.0 if mean_excess is not None else None,
            "median_12m_excess": median_excess,
            "median_12m_excess_pct": median_excess * 100.0 if median_excess is not None else None,
            "cohort_mean_excess": cohort_stats["mean"],
            "cohort_mean_excess_pct": cohort_stats["mean_excess_pct"],
            "t_stat_monthly_cohorts": cohort_stats["t"],
            "hit_rate_vs_universe": (
                sum(1 for e in excess_vals if e > 0) / len(excess_vals) if excess_vals else None
            ),
            "hit_rate_positive_return": (
                sum(1 for r in raw_vals if r > 0) / len(raw_vals) if raw_vals else None
            ),
        },
    }
    return payload, signals


# ---------------------------------------------------------------------------
# Task 3: Portfolio Overlay vs Champion
# ---------------------------------------------------------------------------


def _latest_sector_map(fundamentals: pd.DataFrame, as_of: pd.Timestamp) -> dict[str, str]:
    elig = fundamentals[fundamentals["filed"] <= as_of]
    if elig.empty:
        return {}
    latest = elig.sort_values(["ticker", "filed"]).groupby("ticker").tail(1)
    return {
        str(t): (str(sec).strip() if str(sec).strip() else "UNKNOWN")
        for t, sec in zip(latest["ticker"], latest["sector"])
    }


def _tax_on_realized(
    gain: float,
    holding_days: int,
    loss_carryforward: float,
) -> tuple[float, float]:
    """Compute realized tax and updated loss carryforward."""
    if gain < 0:
        return 0.0, loss_carryforward + (-gain)
    net_gain = max(0.0, gain - loss_carryforward)
    new_carry = max(0.0, loss_carryforward - gain)
    rate = LT_TAX_RATE if holding_days > LONG_TERM_DAYS else ST_TAX_RATE
    return net_gain * rate, new_carry


def _curve_metrics(curve: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, float]:
    years = max((end - start).days / 365.25, 1.0 / 365.25)
    total_ret = float(curve.iloc[-1] / curve.iloc[0]) if len(curve) > 0 and curve.iloc[0] > 0 else 1.0
    cagr = total_ret ** (1.0 / years) - 1.0 if total_ret > 0 else -1.0
    dd = float((curve / curve.cummax() - 1.0).min()) if len(curve) > 0 else 0.0
    return {"cagr": float(cagr), "max_drawdown": dd, "terminal": float(curve.iloc[-1])}


def simulate_mechanism1_portfolio(
    signals: list[Mechanism1Signal],
    prices: dict[str, pd.DataFrame],
    fundamentals: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    cost_bps: float = 15.0,
    return_curve: bool = False,
) -> tuple[dict[str, Any], pd.Series | None]:
    """Frozen Task 3 daily portfolio overlay simulation."""
    days = calendar[(calendar >= start) & (calendar <= end)]
    if len(days) < 2:
        empty_metrics = {
            "pre_tax_cagr": 0.0,
            "pre_tax_max_drawdown": 0.0,
            "after_tax_cagr": 0.0,
            "after_tax_max_drawdown": 0.0,
            "realized_after_tax_cagr": 0.0,
            "trades": 0,
            "avg_positions": 0.0,
            "taxes_paid": 0.0,
            "years": 0.0,
        }
        return empty_metrics, pd.Series([1.0], index=days) if return_curve else None

    cost_rate = cost_bps / 10_000.0
    signals_by_entry: dict[pd.Timestamp, list[Mechanism1Signal]] = {}
    for sig in signals:
        if start <= sig.entry_date <= end:
            signals_by_entry.setdefault(sig.entry_date, []).append(sig)
    for dt in signals_by_entry:
        signals_by_entry[dt].sort(
            key=lambda s: (s.second_vwap_adj / s.first_vwap_adj, -s.second_value, s.ticker)
        )

    pre_cash = 1.0
    tax_cash = 1.0
    loss_carry = 0.0
    taxes_paid = 0.0

    # position dict: shares (in pre-tax units), tax_shares, entry_date, exit_date, basis, sector, last_px
    positions: dict[str, dict[str, Any]] = {}
    last_exit_date: dict[str, pd.Timestamp] = {}
    last_known_adjclose: dict[str, float] = {}
    ticker_last_bar = {t: df.index[-1] for t, df in prices.items()}

    pre_curve: list[float] = []
    tax_curve: list[float] = []
    pos_counts: list[int] = []
    trades = 0

    for day in days:
        # 1. Process scheduled exits and delisting exits
        to_close: list[tuple[str, float, pd.Timestamp]] = []
        for ticker, pos in list(positions.items()):
            df = prices.get(ticker)
            if df is None:
                continue
            if day > ticker_last_bar[ticker]:
                exit_px = last_known_adjclose.get(ticker, pos["last_px"])
                to_close.append((ticker, exit_px, ticker_last_bar[ticker]))
            elif day >= pos["exit_date"]:
                if day in df.index:
                    exit_px = float(df.loc[day, "adj_open"])
                    to_close.append((ticker, exit_px, day))
                elif day == ticker_last_bar[ticker]:
                    exit_px = float(df.loc[day, "adjclose"])
                    to_close.append((ticker, exit_px, day))

        for ticker, exit_px, exit_dt in to_close:
            pos = positions.pop(ticker)
            pre_proceeds = pos["pre_shares"] * exit_px * (1.0 - cost_rate)
            pre_cash += pre_proceeds

            tax_proceeds = pos["tax_shares"] * exit_px * (1.0 - cost_rate)
            gain = tax_proceeds - pos["tax_basis"]
            hold_days = (exit_dt - pos["entry_date"]).days
            tax_due, loss_carry = _tax_on_realized(gain, hold_days, loss_carry)
            taxes_paid += tax_due
            tax_cash += tax_proceeds - tax_due
            last_exit_date[ticker] = exit_dt

        # 2. Compute pre-open NAV for 5% position sizing
        pre_nav_open = pre_cash
        tax_nav_open = tax_cash
        for ticker, pos in positions.items():
            df = prices.get(ticker)
            if df is not None and day in df.index:
                px = float(df.loc[day, "adj_open"])
            else:
                px = pos["last_px"]
            pre_nav_open += pos["pre_shares"] * px
            tax_nav_open += pos["tax_shares"] * px

        # 3. Process new entries at session open
        day_signals = signals_by_entry.get(day, [])
        if day_signals and len(positions) < 20 and pre_cash > 1e-8 and tax_cash > 1e-8:
            sector_map = _latest_sector_map(fundamentals, day)
            sector_counts: dict[str, int] = {}
            for pos in positions.values():
                sec = pos["sector"]
                sector_counts[sec] = sector_counts.get(sec, 0) + 1

            for sig in day_signals:
                if len(positions) >= 20:
                    break
                ticker = sig.ticker
                if ticker in positions:
                    continue
                prev_exit = last_exit_date.get(ticker)
                if prev_exit is not None and (day - prev_exit).days < REENTRY_BAN_DAYS:
                    continue
                sector = sector_map.get(ticker, "UNKNOWN")
                if sector_counts.get(sector, 0) >= 4:
                    continue
                df = prices.get(ticker)
                if df is None or day not in df.index:
                    continue
                entry_px = float(df.loc[day, "adj_open"])
                if entry_px <= 0:
                    continue

                target_pre = min(0.05 * pre_nav_open, pre_cash / (1.0 + cost_rate))
                target_tax = min(0.05 * tax_nav_open, tax_cash / (1.0 + cost_rate))
                if target_pre <= 1e-6 * pre_nav_open or target_tax <= 1e-6 * tax_nav_open:
                    continue

                anniv = day + pd.DateOffset(months=12)
                future_idx = int(calendar.searchsorted(anniv, side="right"))
                if future_idx < len(calendar):
                    sched_exit = calendar[future_idx]
                else:
                    sched_exit = anniv + pd.Timedelta(days=1)
                if (sched_exit - day).days <= LONG_TERM_DAYS:
                    sched_exit = day + pd.Timedelta(days=LONG_TERM_DAYS + 1)

                pre_cash -= target_pre * (1.0 + cost_rate)
                tax_cash -= target_tax * (1.0 + cost_rate)
                positions[ticker] = {
                    "pre_shares": target_pre / entry_px,
                    "tax_shares": target_tax / entry_px,
                    "tax_basis": target_tax * (1.0 + cost_rate),
                    "entry_date": day,
                    "exit_date": sched_exit,
                    "sector": sector,
                    "last_px": float(df.loc[day, "adjclose"]),
                }
                sector_counts[sector] = sector_counts.get(sector, 0) + 1
                trades += 1

        # 4. Daily close mark-to-market
        pre_eod = pre_cash
        tax_eod = tax_cash
        for ticker, pos in positions.items():
            df = prices.get(ticker)
            if df is not None and day in df.index:
                px = float(df.loc[day, "adjclose"])
                pos["last_px"] = px
                last_known_adjclose[ticker] = px
            else:
                px = pos["last_px"]
            pre_eod += pos["pre_shares"] * px
            tax_eod += pos["tax_shares"] * px

        pre_curve.append(pre_eod)
        tax_curve.append(tax_eod)
        pos_counts.append(len(positions))

    pre_series = pd.Series(pre_curve, index=days)
    tax_series = pd.Series(tax_curve, index=days)
    pre_m = _curve_metrics(pre_series, days[0], days[-1])
    tax_m = _curve_metrics(tax_series, days[0], days[-1])

    # Liquidate unrealized gains at fold end at LT rate (matching v19_score terminal convention)
    unrealized_gain = 0.0
    for pos in positions.values():
        val = pos["tax_shares"] * pos["last_px"] * (1.0 - cost_rate)
        unrealized_gain += val - pos["tax_basis"]
    term_tax, _ = _tax_on_realized(unrealized_gain, LONG_TERM_DAYS + 1, loss_carry)
    terminal_liq = max(0.0, float(tax_series.iloc[-1]) - term_tax)
    years = max((days[-1] - days[0]).days / 365.25, 1.0 / 365.25)
    liq_cagr = (terminal_liq ** (1.0 / years) - 1.0) if terminal_liq > 0 else -1.0

    metrics = {
        "pre_tax_cagr": pre_m["cagr"],
        "pre_tax_max_drawdown": pre_m["max_drawdown"],
        "after_tax_cagr": float(liq_cagr),
        "after_tax_max_drawdown": tax_m["max_drawdown"],
        "realized_after_tax_cagr": tax_m["cagr"],
        "trades": trades,
        "avg_positions": float(sum(pos_counts) / max(len(pos_counts), 1)),
        "taxes_paid": float(taxes_paid + term_tax),
        "years": float(years),
    }
    return metrics, (tax_series if return_curve else None)


def _champion_candidates(
    as_of: pd.Timestamp,
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    monthly_prices: dict[str, pd.Series],
    variant: dict[str, Any],
) -> list[tuple[str, float]]:
    w_start = as_of - pd.Timedelta(days=int(variant.get("window_days", 60)))
    recent = insiders[(insiders["filing_date"] > w_start) & (insiders["filing_date"] <= as_of)]
    if recent.empty:
        return []
    clusters = (
        recent.groupby("ticker")
        .agg(distinct_buyers=("owner_cik", "nunique"), insider_value=("value", "sum"))
        .reset_index()
    )
    clusters = clusters[clusters["distinct_buyers"] >= int(variant.get("buyers", 2))]
    if clusters.empty:
        return []
    elig = fundamentals[fundamentals["filed"] <= as_of]
    if elig.empty:
        return []
    fund = elig.sort_values(["ticker", "filed"]).groupby("ticker").tail(1).set_index("ticker")

    rows = []
    for _, cl in clusters.iterrows():
        ticker = cl["ticker"]
        series = monthly_prices.get(ticker)
        if series is None or as_of not in series.index or ticker not in fund.index:
            continue
        px = float(series.loc[as_of])
        if px < 2.0:
            continue
        row = fund.loc[ticker]
        shares = row.get("shares")
        cfo = row.get("cfo")
        net_debt = row.get("net_debt")
        ebitda = row.get("ebitda")
        nopat = row.get("nopat")
        ic = row.get("invested_capital")
        vals = (shares, cfo, net_debt, ebitda)
        if not all(v is not None and math.isfinite(float(v)) for v in vals):
            continue
        if float(shares) <= 0 or float(cfo) <= 0 or float(ebitda) <= 0:
            continue
        if float(net_debt) / float(ebitda) >= 4.0:
            continue
        mcap = float(shares) * px
        if mcap < float(variant.get("min_mcap") or 0.0):
            continue
        max_mcap = variant.get("max_mcap")
        if max_mcap and mcap > float(max_mcap):
            continue
        roic_min = variant.get("roic_min")
        if roic_min is not None:
            roic = (
                float(nopat) / float(ic)
                if ic is not None and float(ic) > 0 and nopat is not None
                else None
            )
            if roic is None or not math.isfinite(roic) or roic < float(roic_min):
                continue
        rows.append(
            {
                "ticker": ticker,
                "score": float(cl["insider_value"]) / mcap,
                "sector": str(row.get("sector") or "UNKNOWN").strip() or "UNKNOWN",
            }
        )
    if not rows:
        return []
    frame = pd.DataFrame(rows).sort_values("score", ascending=False)
    limit = int(variant.get("top_n", 10))
    cap = variant.get("max_per_sector")
    if not cap:
        picked = frame.head(limit)
        return list(zip(picked["ticker"], picked["score"]))
    chosen: list[tuple[str, float]] = []
    counts: dict[str, int] = {}
    for _, r in frame.iterrows():
        sec = r["sector"]
        if counts.get(sec, 0) >= int(cap):
            continue
        chosen.append((str(r["ticker"]), float(r["score"])))
        counts[sec] = counts.get(sec, 0) + 1
        if len(chosen) >= limit:
            break
    return chosen


def simulate_champion_fold(
    variant: dict[str, Any],
    monthly_prices: dict[str, pd.Series],
    fundamentals: pd.DataFrame,
    insiders: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    cost_bps: float = 15.0,
    return_curve: bool = False,
) -> tuple[dict[str, Any], pd.Series | None]:
    """Replicate incumbent cluster champion monthly portfolio with LT/ST tax accounting."""
    months = list(pd.date_range(start, end, freq="ME"))
    if len(months) < 2:
        empty = {
            "pre_tax_cagr": 0.0,
            "pre_tax_max_drawdown": 0.0,
            "after_tax_cagr": 0.0,
            "after_tax_max_drawdown": 0.0,
            "realized_after_tax_cagr": 0.0,
            "avg_names": 0.0,
            "years": 0.0,
        }
        return empty, pd.Series([1.0], index=months) if return_curve else None

    ins = insiders.copy()
    ins["filing_date"] = pd.to_datetime(ins["filing_date"], errors="coerce")
    ins = ins.dropna(subset=["filing_date", "ticker"])
    ins["ticker"] = ins["ticker"].astype(str).str.upper()
    ins["owner_cik"] = ins["owner_cik"].fillna("").astype(str).str.strip().str.lstrip("0")

    cost_per_turnover = 2.0 * cost_bps / 10_000.0
    invest = 1.0 - float(variant.get("cash") or 0.0)
    hold_months = int(variant.get("hold_months") or 3)
    stop_loss = variant.get("stop_loss")
    slot_cap = variant.get("max_positions")

    pre_equity = [1.0]
    tax_equity = [1.0]
    positions: dict[str, dict[str, Any]] = {}
    # Track tax basis and entry date per held name across equal-weight rebalances
    tax_lots: dict[str, dict[str, Any]] = {}
    loss_carry = 0.0
    taxes_paid = 0.0
    names_held: list[int] = []

    for idx in range(1, len(months)):
        prev_m, curr_m = months[idx - 1], months[idx]
        scored = _champion_candidates(curr_m, ins, fundamentals, monthly_prices, variant)
        target = {t for t, _ in scored}
        score_map = dict(scored)

        next_positions: dict[str, dict[str, Any]] = {}
        for ticker, state in positions.items():
            series = monthly_prices.get(ticker)
            px_now = (
                float(series.loc[curr_m]) if series is not None and curr_m in series.index else None
            )
            if (
                stop_loss is not None
                and px_now is not None
                and px_now <= state["entry"] * (1.0 - float(stop_loss))
            ):
                continue
            if ticker in target:
                next_positions[ticker] = {
                    "entry": px_now or state["entry"],
                    "held": 0,
                    "score": state.get("score", score_map.get(ticker, 0.0)),
                }
            elif state["held"] + 1 < hold_months:
                next_positions[ticker] = {
                    "entry": state["entry"],
                    "held": state["held"] + 1,
                    "score": state.get("score", 0.0),
                }
        for ticker in target:
            series = monthly_prices.get(ticker)
            px_now = (
                float(series.loc[curr_m]) if series is not None and curr_m in series.index else None
            )
            if px_now and ticker not in next_positions:
                next_positions[ticker] = {
                    "entry": px_now,
                    "held": 0,
                    "score": score_map.get(ticker, 0.0),
                }
        if slot_cap and len(next_positions) > int(slot_cap):
            ranked = sorted(
                next_positions.items(), key=lambda it: it[1].get("score", 0.0), reverse=True
            )[: int(slot_cap)]
            next_positions = dict(ranked)

        held = sorted(next_positions)
        if not held:
            # Liquidate all closed lots at curr_m before returning to cash
            step_tax = 0.0
            for ticker, lot in list(tax_lots.items()):
                series = monthly_prices.get(ticker)
                end_px = float(series.asof(curr_m)) if series is not None else lot["entry_px"]
                gain = lot["shares"] * end_px - lot["basis"]
                tax_due, loss_carry = _tax_on_realized(
                    gain, (curr_m - lot["opened"]).days, loss_carry
                )
                step_tax += tax_due
                tax_lots.pop(ticker)
            taxes_paid += step_tax
            pre_equity.append(pre_equity[-1])
            tax_equity.append(max(0.0, tax_equity[-1] - step_tax))
            positions = next_positions
            names_held.append(0)
            continue

        weight = invest / len(held)
        monthly_ret = 0.0
        for ticker in held:
            series = monthly_prices.get(ticker)
            if series is None:
                continue
            try:
                a = float(series.asof(prev_m))
                b = float(series.asof(curr_m))
            except (KeyError, TypeError):
                continue
            if a > 0 and b > 0:
                monthly_ret += weight * (b / a - 1.0)

        turnover = len(set(next_positions) ^ set(positions)) / max(
            len(set(next_positions) | set(positions)), 1
        )
        gross_factor = (1.0 + monthly_ret) * (1.0 - cost_per_turnover * turnover)
        new_pre = pre_equity[-1] * gross_factor
        new_tax_pre = tax_equity[-1] * gross_factor

        # Realize tax for tickers exited from the book at prev_m->curr_m boundary
        closed_tickers = set(tax_lots.keys()) - set(held)
        step_tax = 0.0
        for ticker in closed_tickers:
            lot = tax_lots.pop(ticker)
            series = monthly_prices.get(ticker)
            exit_px = float(series.asof(curr_m)) if series is not None else lot["entry_px"]
            gain = lot["shares"] * exit_px - lot["basis"]
            tax_due, loss_carry = _tax_on_realized(
                gain, (curr_m - lot["opened"]).days, loss_carry
            )
            step_tax += tax_due
        taxes_paid += step_tax
        new_tax = max(0.0, new_tax_pre - step_tax)

        # Open tax lots for newly added tickers
        alloc = invest * new_tax / max(len(held), 1)
        for ticker in held:
            if ticker not in tax_lots:
                series = monthly_prices.get(ticker)
                px = float(series.asof(curr_m)) if series is not None else 1.0
                px = px if px > 0 else 1.0
                tax_lots[ticker] = {
                    "shares": alloc / px,
                    "basis": alloc,
                    "opened": curr_m,
                    "entry_px": px,
                }

        pre_equity.append(new_pre)
        tax_equity.append(new_tax)
        positions = next_positions
        names_held.append(len(held))

    pre_series = pd.Series(pre_equity, index=months)
    tax_series = pd.Series(tax_equity, index=months)
    pre_m = _curve_metrics(pre_series, months[0], months[-1])
    tax_m = _curve_metrics(tax_series, months[0], months[-1])

    # Liquidate open lots at fold end
    unrealized = 0.0
    for ticker, lot in tax_lots.items():
        series = monthly_prices.get(ticker)
        px = float(series.asof(months[-1])) if series is not None else lot["entry_px"]
        unrealized += lot["shares"] * px - lot["basis"]
    term_tax, _ = _tax_on_realized(unrealized, LONG_TERM_DAYS + 1, loss_carry)
    years = max((months[-1] - months[0]).days / 365.25, 1.0 / 365.25)
    term_val = max(0.0, float(tax_series.iloc[-1]) - term_tax)
    liq_cagr = (term_val ** (1.0 / years) - 1.0) if term_val > 0 else -1.0

    metrics = {
        "pre_tax_cagr": pre_m["cagr"],
        "pre_tax_max_drawdown": pre_m["max_drawdown"],
        "after_tax_cagr": float(liq_cagr),
        "after_tax_max_drawdown": tax_m["max_drawdown"],
        "realized_after_tax_cagr": tax_m["cagr"],
        "avg_names": float(sum(names_held) / max(len(names_held), 1)),
        "taxes_paid": float(taxes_paid + term_tax),
        "years": float(years),
    }
    return metrics, (tax_series if return_curve else None)


def _load_champion_spec(path: Path | None) -> tuple[dict[str, Any], str]:
    if path is not None and path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        spec = {**CHAMPION_BASELINE, **data}
        return spec, f"file:{path}"
    return dict(CHAMPION_BASELINE), "default_baseline_INSIDER-0"


def run_mechanism1_portfolio(
    signals: list[Mechanism1Signal],
    prices: dict[str, pd.DataFrame],
    fundamentals: pd.DataFrame,
    insiders_for_champion: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    *,
    champion_path: Path | None = DEFAULT_CHAMPION_PATH,
    folds: tuple[tuple[str, str], ...] = FOLDS,
    dev_window: tuple[str, str] = DEV_WINDOW,
    holdout_window: tuple[str, str] = HOLDOUT_WINDOW,
) -> dict[str, Any]:
    """Run Task 3 frozen portfolio overlay at 15bp and 30bp vs cluster champion."""
    champion_spec, champion_source = _load_champion_spec(champion_path)
    monthly_prices = _monthly_close_series(prices)

    cost_results: dict[str, Any] = {}
    for cost_bps in (15, 30):
        key = f"cost_{cost_bps}bp"
        fold_rows: list[dict[str, Any]] = []
        wins = 0
        for idx, (f_start, f_end) in enumerate(folds, start=1):
            s_ts, e_ts = pd.Timestamp(f_start), pd.Timestamp(f_end)
            m1_m, _ = simulate_mechanism1_portfolio(
                signals, prices, fundamentals, calendar, s_ts, e_ts, cost_bps=cost_bps
            )
            ch_m, _ = simulate_champion_fold(
                champion_spec,
                monthly_prices,
                fundamentals,
                insiders_for_champion,
                s_ts,
                e_ts,
                cost_bps=cost_bps,
            )
            won = m1_m["after_tax_cagr"] > ch_m["after_tax_cagr"]
            if won:
                wins += 1
            fold_rows.append(
                {
                    "fold": idx,
                    "start": f_start,
                    "end": f_end,
                    "mechanism1": m1_m,
                    "champion": ch_m,
                    "mechanism1_wins_after_tax_cagr": won,
                }
            )

        dev_s, dev_e = pd.Timestamp(dev_window[0]), pd.Timestamp(dev_window[1])
        m1_dev, m1_dev_curve = simulate_mechanism1_portfolio(
            signals, prices, fundamentals, calendar, dev_s, dev_e,
            cost_bps=cost_bps, return_curve=True,
        )
        ch_dev, ch_dev_curve = simulate_champion_fold(
            champion_spec, monthly_prices, fundamentals, insiders_for_champion,
            dev_s, dev_e, cost_bps=cost_bps, return_curve=True,
        )

        hold_s, hold_e = pd.Timestamp(holdout_window[0]), pd.Timestamp(holdout_window[1])
        m1_hold, _ = simulate_mechanism1_portfolio(
            signals, prices, fundamentals, calendar, hold_s, hold_e, cost_bps=cost_bps
        )
        ch_hold, _ = simulate_champion_fold(
            champion_spec, monthly_prices, fundamentals, insiders_for_champion,
            hold_s, hold_e, cost_bps=cost_bps,
        )

        # Monthly snapshot of the daily pooled dev curve keeps JSON compact & readable
        pooled_curve_rows = []
        if m1_dev_curve is not None and not m1_dev_curve.empty:
            monthly_m1 = m1_dev_curve.resample("ME").last().dropna()
            for dt, val in monthly_m1.items():
                ch_val = (
                    float(ch_dev_curve.asof(dt))
                    if ch_dev_curve is not None and not ch_dev_curve.empty
                    else None
                )
                pooled_curve_rows.append(
                    {"date": dt.strftime("%Y-%m-%d"), "mechanism1": float(val), "champion": ch_val}
                )

        cost_results[key] = {
            "cost_bps_per_side": cost_bps,
            "win_count": wins,
            "total_folds": len(folds),
            "folds": fold_rows,
            "pooled_dev": {"mechanism1": m1_dev, "champion": ch_dev},
            "holdout": {"mechanism1": m1_hold, "champion": ch_hold},
            "pooled_dev_curve": pooled_curve_rows,
        }

    c15 = cost_results["cost_15bp"]
    c30 = cost_results["cost_30bp"]
    return {
        "status": "RAN",
        "generated_utc": _utc_now(),
        "params": {
            "position_pct_nav": 0.05,
            "max_positions": 20,
            "max_per_sector": 4,
            "cost_bps_per_side": [15, 30],
            "leverage": 1.0,
            "idle_cash_rate": 0.0,
            "exit_rule": "first trading day after 12-month anniversary (LT >365d)",
            "reentry_ban_days": REENTRY_BAN_DAYS,
            "st_tax_rate": ST_TAX_RATE,
            "lt_tax_rate": LT_TAX_RATE,
            "folds": [list(f) for f in folds],
            "dev_window": list(dev_window),
            "holdout_window": list(holdout_window),
            "champion_name": champion_spec.get("name", "INSIDER-0"),
            "champion_source": champion_source,
            "champion_params": champion_spec,
        },
        "event_counts": {
            "total_signals": len(signals),
            "dev_trades_15bp": c15["pooled_dev"]["mechanism1"]["trades"],
            "holdout_trades_15bp": c15["holdout"]["mechanism1"]["trades"],
            "folds_evaluated": len(folds),
        },
        "metrics": {
            "win_count_15bp": c15["win_count"],
            "win_count_30bp": c30["win_count"],
            "dev_after_tax_cagr_15bp": c15["pooled_dev"]["mechanism1"]["after_tax_cagr"],
            "dev_after_tax_dd_15bp": c15["pooled_dev"]["mechanism1"]["after_tax_max_drawdown"],
            "champion_dev_after_tax_cagr_15bp": c15["pooled_dev"]["champion"]["after_tax_cagr"],
            "champion_dev_after_tax_dd_15bp": c15["pooled_dev"]["champion"]["after_tax_max_drawdown"],
            "holdout_after_tax_cagr_15bp": c15["holdout"]["mechanism1"]["after_tax_cagr"],
            "holdout_after_tax_dd_15bp": c15["holdout"]["mechanism1"]["after_tax_max_drawdown"],
            "dev_after_tax_cagr_30bp": c30["pooled_dev"]["mechanism1"]["after_tax_cagr"],
            "holdout_after_tax_cagr_30bp": c30["holdout"]["mechanism1"]["after_tax_cagr"],
        },
        **cost_results,
    }


def _blocker_payload(task: str, missing: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "DATA_BLOCKER",
        "generated_utc": _utc_now(),
        "task": task,
        "missing": missing,
        "params": params,
        "event_counts": {},
        "metrics": {},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", type=Path, default=DEFAULT_PRICE_DIR)
    parser.add_argument("--fundamentals", type=Path, default=DEFAULT_FUNDAMENTALS_PATH)
    parser.add_argument("--insiders", type=Path, default=DEFAULT_INSIDERS_PATH)
    parser.add_argument("--zips", type=Path, default=DEFAULT_ZIPS_DIR)
    parser.add_argument("--quarters", type=Path, default=DEFAULT_QUARTERS_DIR)
    parser.add_argument("--champion", type=Path, default=DEFAULT_CHAMPION_PATH)
    parser.add_argument("--audit-out", type=Path, default=DEFAULT_AUDIT_OUT)
    parser.add_argument("--event-out", type=Path, default=DEFAULT_EVENT_OUT)
    parser.add_argument("--portfolio-out", type=Path, default=DEFAULT_PORTFOLIO_OUT)
    parser.add_argument("--clean-panel-out", type=Path, default=None)
    parser.add_argument(
        "--task", choices=("all", "audit", "event", "portfolio"), default="all"
    )
    args = parser.parse_args(argv)

    run_t1 = args.task in ("all", "audit")
    run_t2 = args.task in ("all", "event", "portfolio")
    run_t3 = args.task in ("all", "portfolio")

    extended_df, ext_info = load_extended_insiders(args.zips, args.quarters)
    prices = load_daily_prices(args.prices) if args.prices.is_dir() else {}
    fundamentals = load_fundamentals(args.fundamentals) if args.fundamentals.is_file() else None
    legacy_df = load_legacy_insiders(args.insiders) if args.insiders.is_file() else None

    missing: dict[str, Any] = {}
    if extended_df is None:
        missing["extended_insiders"] = ext_info
    if not prices:
        missing["prices"] = str(args.prices)
    if run_t3 and fundamentals is None:
        missing["fundamentals"] = str(args.fundamentals)

    if missing:
        if run_t1:
            _write_json(args.audit_out, _blocker_payload("audit", missing, {}))
        if args.task in ("all", "event"):
            _write_json(args.event_out, _blocker_payload("mechanism1_event", missing, {}))
        if run_t3:
            _write_json(args.portfolio_out, _blocker_payload("mechanism1_portfolio", missing, {}))
        print(json.dumps({"status": "DATA_BLOCKER", "missing": missing}, indent=2))
        return 2

    assert extended_df is not None
    calendar = build_trading_calendar(prices)

    audit_payload, clean_panel = run_audit(extended_df, legacy_df, prices)
    if run_t1:
        _write_json(args.audit_out, audit_payload)
    if args.clean_panel_out is not None:
        out_df = clean_panel.copy()
        out_df["filing_date"] = pd.to_datetime(out_df["filing_date"]).dt.strftime("%Y-%m-%d")
        out_df["trans_date"] = pd.to_datetime(out_df["trans_date"]).dt.strftime("%Y-%m-%d")
        out_df = out_df.sort_values(["filing_date", "ticker", "ACCESSION_NUMBER"]).reset_index(drop=True)
        args.clean_panel_out.parent.mkdir(parents=True, exist_ok=True)
        comp = "gzip" if args.clean_panel_out.suffix == ".gz" else None
        out_df.to_csv(args.clean_panel_out, index=False, compression=comp)

    signals: list[Mechanism1Signal] = []
    if run_t2:
        event_payload, signals = run_mechanism1_event_study(clean_panel, prices, calendar)
        if args.task in ("all", "event"):
            _write_json(args.event_out, event_payload)

    if run_t3:
        assert fundamentals is not None
        champ_insiders = legacy_df if legacy_df is not None else clean_panel
        portfolio_payload = run_mechanism1_portfolio(
            signals,
            prices,
            fundamentals,
            champ_insiders,
            calendar,
            champion_path=args.champion,
        )
        _write_json(args.portfolio_out, portfolio_payload)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
