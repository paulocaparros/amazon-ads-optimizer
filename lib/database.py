"""
Simple file-based database using JSON + Parquet files.
Tracks: report cache, learning periods, ASIN history, monthly spend.
Works locally and on Vercel (with /tmp persistence per invocation).
"""

import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set

import pandas as pd

logger = logging.getLogger(__name__)

# On Vercel, /tmp is the only writable directory
DATA_DIR = Path(os.environ.get("DATA_DIR", "/tmp/amazon-ads-data"))


class Database:
    def __init__(self, data_dir: Optional[Path] = None):
        self.dir = data_dir or DATA_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._reports_dir = self.dir / "reports"
        self._reports_dir.mkdir(exist_ok=True)
        self._meta_file = self.dir / "meta.json"
        self._meta = self._load_meta()

    # ──────────────────────────────────────────────────────────
    # Meta persistence
    # ──────────────────────────────────────────────────────────

    def _load_meta(self) -> Dict:
        if self._meta_file.exists():
            with open(self._meta_file) as f:
                return json.load(f)
        return {
            "learning_asins": {},   # asin → expiry_date (ISO)
            "rejected_asins": [],
            "added_asins": [],      # [{asin, campaign, added_date}]
            "daily_spend": {},      # "YYYY-MM-DD" → EUR spend
            "daily_sales": {},      # "YYYY-MM-DD" → EUR sales
            "pending_reports": {},  # "type_YYYYMMDD" → reportId
        }

    def _save_meta(self):
        with open(self._meta_file, "w") as f:
            json.dump(self._meta, f, indent=2)

    # ──────────────────────────────────────────────────────────
    # Report cache
    # ──────────────────────────────────────────────────────────

    def _report_path(self, report_type: str, date_str: str) -> Path:
        return self._reports_dir / f"{report_type}_{date_str}.parquet"

    def get_report(self, report_type: str, date_str: str) -> Optional[pd.DataFrame]:
        p = self._report_path(report_type, date_str)
        if p.exists():
            return pd.read_parquet(p)
        return None

    def save_report(self, report_type: str, date_str: str, df: pd.DataFrame):
        p = self._report_path(report_type, date_str)
        df.to_parquet(p, index=False)
        logger.debug("Cached %s report for %s", report_type, date_str)

    # ──────────────────────────────────────────────────────────
    # Learning period management
    # ──────────────────────────────────────────────────────────

    def set_learning_period(self, asin: str, days: int):
        expiry = (date.today() + timedelta(days=days)).isoformat()
        self._meta["learning_asins"][asin] = expiry
        self._save_meta()

    def get_learning_asins(self) -> Set[str]:
        today = date.today().isoformat()
        active = {
            asin for asin, expiry in self._meta["learning_asins"].items()
            if expiry >= today
        }
        return active

    # ──────────────────────────────────────────────────────────
    # ASIN tracking
    # ──────────────────────────────────────────────────────────

    def was_asin_rejected(self, asin: str) -> bool:
        return asin in self._meta.get("rejected_asins", [])

    def record_new_asin(self, asin: str, campaign: str):
        entry = {
            "asin": asin,
            "campaign": campaign,
            "added_date": date.today().isoformat(),
        }
        if not any(r["asin"] == asin for r in self._meta["added_asins"]):
            self._meta["added_asins"].append(entry)
            self._save_meta()

    def reject_asin(self, asin: str):
        if asin not in self._meta["rejected_asins"]:
            self._meta["rejected_asins"].append(asin)
            self._save_meta()

    # ──────────────────────────────────────────────────────────
    # Spend tracking
    # ──────────────────────────────────────────────────────────

    def record_spend(self, amount_eur: float, for_date: Optional[date] = None):
        key = (for_date or date.today()).isoformat()
        self._meta.setdefault("daily_spend", {})
        self._meta["daily_spend"][key] = round(amount_eur, 4)
        self._save_meta()

    def get_month_spend(self) -> float:
        today = date.today()
        prefix = today.strftime("%Y-%m-")
        return sum(
            v for k, v in self._meta.get("daily_spend", {}).items()
            if k.startswith(prefix)
        )

    def record_sales(self, amount_eur: float, for_date: Optional[date] = None):
        key = (for_date or date.today()).isoformat()
        self._meta.setdefault("daily_sales", {})
        self._meta["daily_sales"][key] = round(amount_eur, 4)
        self._save_meta()

    def get_month_sales(self) -> float:
        today = date.today()
        prefix = today.strftime("%Y-%m-")
        return sum(
            v for k, v in self._meta.get("daily_sales", {}).items()
            if k.startswith(prefix)
        )

    # ──────────────────────────────────────────────────────────
    # Async report ID tracking (report requested but not yet downloaded)
    # ──────────────────────────────────────────────────────────

    def store_pending_report(self, report_type: str, date_str: str, report_id: str):
        key = f"{report_type}_{date_str}"
        self._meta.setdefault("pending_reports", {})
        self._meta["pending_reports"][key] = report_id
        self._save_meta()

    def pop_pending_report(self, report_type: str, date_str: str) -> Optional[str]:
        key = f"{report_type}_{date_str}"
        report_id = self._meta.get("pending_reports", {}).pop(key, None)
        if report_id:
            self._save_meta()
        return report_id

    def get_all_pending_reports(self) -> Dict[str, str]:
        return dict(self._meta.get("pending_reports", {}))
