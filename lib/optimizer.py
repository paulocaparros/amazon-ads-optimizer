"""
Campaign Optimizer
Applies all optimization rules: bid adjustments, ASIN management, seasonality.
"""

import gzip
import json
import logging
import os
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

from .amazon_ads_client import AmazonAdsClient
from .database import Database

logger = logging.getLogger(__name__)


def _load_config() -> Dict:
    """Load config.json from project root. Falls back to safe defaults."""
    config_path = Path(__file__).parent.parent / "config.json"
    if config_path.exists():
        with open(config_path) as f:
            return json.load(f)
    return {}


def _cfg(config: Dict, *keys, default=None):
    """Safe nested key access."""
    val = config
    for k in keys:
        if not isinstance(val, dict):
            return default
        val = val.get(k, default)
    return val if val is not None else default

# Campaign names → IDs will be resolved at runtime from the API
CAMPAIGN_NAMES = [
    "automática 9/9/2025",
    "LZ ASIN AMPLIA 25/8/2025",
    "LZ AMPLIA KW 25/8/2025",
    "ASIN EXACTA 18/9/2025",
    "exacta kw 1- 7/10/2025",
]

BOOK_ASIN = "B0FNL4HXKX"
REPORT_EMAIL = "pauloocaparros@gmail.com"


class Optimizer:
    def __init__(self, client: AmazonAdsClient, db: Database):
        self.client = client
        self.db = db
        self.today = date.today()
        self.changes: List[Dict] = []
        self.new_asins: List[Dict] = []
        self.config = _load_config()

        # Load all values from config.json (with fallbacks)
        obj = self.config.get("objetivos", {})
        self.ACOS_TARGET_LOW = obj.get("acos_minimo", 0.30)
        self.ACOS_TARGET_HIGH = obj.get("acos_maximo", 0.40)
        self.ROAS_LOW = obj.get("roas_minimo", 1.5)
        self.ROAS_HIGH = obj.get("roas_objetivo", 3.0)

        adj = self.config.get("ajustes_puja", {})
        self.BID_RAISE_PCT = adj.get("subir_pct_roas_alto", 0.05)
        self.BID_LOWER_PCT = adj.get("bajar_pct_roas_bajo", 0.10)
        self.BID_LOWER_HIGH_ACOS_PCT = adj.get("bajar_pct_acos_muy_alto", 0.20)
        self.BID_IMPRESSIONS_BOOST = adj.get("boost_impresiones_bajas_eur", 0.02)

        sn = self.config.get("estacionalidad", {})
        self.BID_WEEKEND_BOOST = sn.get("boost_fin_de_semana_pct", 0.075)
        self.BID_MONTH_START_BOOST = sn.get("boost_inicio_mes_pct", 0.05)
        self.MONTH_START_DAYS = sn.get("dias_inicio_mes", [1, 2, 3, 4, 5])

        rc = self.config.get("reglas_clicks", {})
        self.CLICKS_REMOVE_THRESHOLD = rc.get("clicks_para_pausar_asin", 14)
        self.CLICKS_LOWER_THRESHOLD = rc.get("clicks_para_bajar_puja", 8)

        na = self.config.get("asins_nuevos", {})
        self.NEW_ASIN_INITIAL_BID = na.get("puja_inicial_eur", 0.24)
        self.NEW_ASIN_LEARNING_DAYS = na.get("dias_aprendizaje", 7)
        self.SEARCH_TERM_MIN_CLICKS = na.get("min_clicks_para_descubrir", 10)
        self.SEARCH_TERM_MIN_CVR = na.get("min_conversion_rate_pct", 0.20)

        pres = self.config.get("presupuesto", {})
        self.DAILY_BUDGET_EUR = pres.get("diario_eur", 10.0)
        self.MONTHLY_BUDGET_MAX_EUR = pres.get("mensual_max_eur", 120.0)

    # ──────────────────────────────────────────────────────────
    # Public entry points
    # ──────────────────────────────────────────────────────────

    def run_bid_optimization(self):
        """Run every 24 h: adjust bids based on performance."""
        logger.info("=== Starting bid optimization ===")
        keyword_df = self._load_report("keyword", days=14)
        target_df = self._load_report("target", days=14)

        seasonality_mult = self._seasonality_multiplier()
        logger.info("Seasonality multiplier: %.3f", seasonality_mult)

        if not keyword_df.empty:
            self._optimize_keywords(keyword_df, seasonality_mult)

        if not target_df.empty:
            self._optimize_targets(target_df, seasonality_mult)

        logger.info("=== Bid optimization complete. %d changes made ===", len(self.changes))

    def run_asin_management(self):
        """Run every 5 days: remove bad ASINs, add new ones."""
        logger.info("=== Starting ASIN management ===")
        target_df = self._load_report("target", days=30)

        if not target_df.empty:
            self._remove_bad_asins(target_df)
            self._discover_new_asins()

        logger.info("=== ASIN management complete ===")

    def reactivate_paused_campaigns(self):
        """Reactivate 'exacta kw 1- 7/10/2025' if currently paused."""
        campaigns = self.client.list_campaigns()
        for camp in campaigns:
            if camp.get("name") == "exacta kw 1- 7/10/2025" and camp.get("state") == "paused":
                self.client.update_campaign(
                    camp["campaignId"], {"state": "enabled"}
                )
                msg = f"Reactivated paused campaign: {camp['name']}"
                logger.info(msg)
                self.changes.append({"type": "campaign_reactivated", "name": camp["name"]})

    # ──────────────────────────────────────────────────────────
    # Report loading helpers
    # ──────────────────────────────────────────────────────────

    def _load_report(self, report_type: str, days: int = 14) -> pd.DataFrame:
        """Download and concatenate reports for the last `days` days."""
        frames = []
        for i in range(1, days + 1):
            d = (self.today - timedelta(days=i)).strftime("%Y%m%d")
            cached = self.db.get_report(report_type, d)
            if cached is not None:
                frames.append(cached)
                continue
            try:
                if report_type == "keyword":
                    raw = self.client.get_keyword_report(d)
                elif report_type == "target":
                    raw = self.client.get_target_report(d)
                elif report_type == "search_term":
                    raw = self.client.get_search_term_report(d)
                elif report_type == "campaign":
                    raw = self.client.get_campaign_report(d)
                else:
                    raise ValueError(f"Unknown report type: {report_type}")

                df = pd.read_json(BytesIO(gzip.decompress(raw)))
                self.db.save_report(report_type, d, df)
                frames.append(df)
            except Exception as exc:
                logger.warning("Could not load %s report for %s: %s", report_type, d, exc)

        if not frames:
            return pd.DataFrame()
        return pd.concat(frames, ignore_index=True)

    def _aggregate_report(self, df: pd.DataFrame, group_col: str) -> pd.DataFrame:
        """Aggregate metrics by an ID column."""
        agg = (
            df.groupby(group_col)
            .agg(
                impressions=("impressions", "sum"),
                clicks=("clicks", "sum"),
                cost=("cost", "sum"),
                sales=("attributedSales14d", "sum"),
                conversions=("attributedConversions14d", "sum"),
            )
            .reset_index()
        )
        agg["acos"] = agg.apply(
            lambda r: r["cost"] / r["sales"] if r["sales"] > 0 else float("inf"), axis=1
        )
        agg["roas"] = agg.apply(
            lambda r: r["sales"] / r["cost"] if r["cost"] > 0 else 0.0, axis=1
        )
        agg["cvr"] = agg.apply(
            lambda r: r["conversions"] / r["clicks"] if r["clicks"] > 0 else 0.0, axis=1
        )
        return agg

    # ──────────────────────────────────────────────────────────
    # Seasonality
    # ──────────────────────────────────────────────────────────

    def _seasonality_multiplier(self) -> float:
        mult = 1.0
        weekday = self.today.weekday()  # 5=Sat, 6=Sun
        if weekday in (5, 6):
            mult *= 1.0 + self.BID_WEEKEND_BOOST
        if 1 <= self.today.day <= 5:
            mult *= 1.0 + self.BID_MONTH_START_BOOST
        return mult

    # ──────────────────────────────────────────────────────────
    # Keyword bid optimization
    # ──────────────────────────────────────────────────────────

    def _optimize_keywords(self, raw_df: pd.DataFrame, seasonality_mult: float):
        agg = self._aggregate_report(raw_df, "keywordId")

        # Get current bids
        keywords_api = {
            kw["keywordId"]: kw
            for kw in self.client.list_keywords()
        }

        updates = []
        for _, row in agg.iterrows():
            kid = str(row["keywordId"])
            kw_data = keywords_api.get(kid)
            if not kw_data:
                continue

            current_bid = float(kw_data.get("bid", 0.24))
            new_bid = self._compute_new_bid(
                current_bid=current_bid,
                impressions=row["impressions"],
                clicks=row["clicks"],
                sales=row["sales"],
                acos=row["acos"],
                roas=row["roas"],
                seasonality_mult=seasonality_mult,
                entity_name=kw_data.get("keywordText", kid),
            )

            if new_bid is not None and abs(new_bid - current_bid) > 0.005:
                updates.append({"keywordId": kid, "bid": round(new_bid, 2)})
                self.changes.append({
                    "type": "keyword_bid_update",
                    "keywordId": kid,
                    "keyword": kw_data.get("keywordText"),
                    "old_bid": current_bid,
                    "new_bid": round(new_bid, 2),
                    "reason": self._bid_reason(current_bid, new_bid),
                })

        if updates:
            # Batch in groups of 100
            for i in range(0, len(updates), 100):
                self.client.update_keywords(updates[i:i + 100])
            logger.info("Updated %d keyword bids.", len(updates))

    # ──────────────────────────────────────────────────────────
    # Target (ASIN) bid optimization
    # ──────────────────────────────────────────────────────────

    def _optimize_targets(self, raw_df: pd.DataFrame, seasonality_mult: float):
        # Skip targets still in learning period
        learning_asins = self.db.get_learning_asins()

        agg = self._aggregate_report(raw_df, "targetId")
        targets_api = {
            str(t["targetId"]): t
            for t in self.client.list_targets()
        }

        updates = []
        for _, row in agg.iterrows():
            tid = str(row["targetId"])
            t_data = targets_api.get(tid)
            if not t_data:
                continue

            targeting_text = t_data.get("targetingText", "")
            if targeting_text in learning_asins:
                logger.debug("Skipping %s — still in learning period.", targeting_text)
                continue

            current_bid = float(t_data.get("bid", self.NEW_ASIN_INITIAL_BID))
            new_bid = self._compute_new_bid(
                current_bid=current_bid,
                impressions=row["impressions"],
                clicks=row["clicks"],
                sales=row["sales"],
                acos=row["acos"],
                roas=row["roas"],
                seasonality_mult=seasonality_mult,
                entity_name=targeting_text,
            )

            if new_bid is not None and abs(new_bid - current_bid) > 0.005:
                updates.append({"targetId": tid, "bid": round(new_bid, 2)})
                self.changes.append({
                    "type": "target_bid_update",
                    "targetId": tid,
                    "asin": targeting_text,
                    "old_bid": current_bid,
                    "new_bid": round(new_bid, 2),
                    "reason": self._bid_reason(current_bid, new_bid),
                })

        if updates:
            for i in range(0, len(updates), 100):
                self.client.update_targets(updates[i:i + 100])
            logger.info("Updated %d target bids.", len(updates))

    # ──────────────────────────────────────────────────────────
    # Core bid computation logic
    # ──────────────────────────────────────────────────────────

    def _compute_new_bid(
        self,
        current_bid: float,
        impressions: int,
        clicks: int,
        sales: float,
        acos: float,
        roas: float,
        seasonality_mult: float,
        entity_name: str = "",
    ) -> Optional[float]:
        """
        Returns new bid or None if no change needed.
        Rules are evaluated in priority order.
        """
        new_bid = current_bid

        # Rule 1: 14+ clicks, 0 sales → signal to remove (handled in _remove_bad_asins)
        # Rule 2: 8-13 clicks, 0 sales → lower bid
        if clicks >= self.CLICKS_LOWER_THRESHOLD and sales == 0:
            new_bid *= (1 - self.BID_LOWER_PCT)
            logger.debug("%s: %d clicks, 0 sales → lowering bid", entity_name, clicks)

        # Rule 3: Low impressions, no sales → small boost to gain visibility
        elif impressions < 100 and sales == 0:
            new_bid += self.BID_IMPRESSIONS_BOOST

        # Rule 4: ROAS < 1.5 → lower bid
        elif 0 < roas < self.ROAS_LOW:
            new_bid *= (1 - self.BID_LOWER_PCT)
            logger.debug("%s: ROAS=%.2f < 1.5 → lowering bid", entity_name, roas)

        # Rule 5: ROAS > 3 → raise bid 5 %
        elif roas > self.ROAS_HIGH:
            new_bid *= (1 + self.BID_RAISE_PCT)
            logger.debug("%s: ROAS=%.2f > 3 → raising bid", entity_name, roas)

        # Rule 6: High ACOS but has sales → only lower bid, don't remove
        elif acos > self.ACOS_TARGET_HIGH and sales > 0:
            new_bid *= (1 - self.BID_LOWER_PCT)
            logger.debug("%s: ACOS=%.1f%% → lowering bid", entity_name, acos * 100)

        else:
            # No adjustment needed before seasonality
            return None

        # Apply seasonality on top
        new_bid *= seasonality_mult

        # Enforce minimum bid
        new_bid = max(new_bid, 0.02)
        return new_bid

    def _bid_reason(self, old: float, new: float) -> str:
        if new > old:
            return "increased"
        return "decreased"

    # ──────────────────────────────────────────────────────────
    # ASIN removal
    # ──────────────────────────────────────────────────────────

    def _remove_bad_asins(self, raw_df: pd.DataFrame):
        """Pause ASIN targets with 14+ clicks and 0 sales."""
        agg = self._aggregate_report(raw_df, "targetId")
        bad = agg[(agg["clicks"] >= self.CLICKS_REMOVE_THRESHOLD) & (agg["conversions"] == 0)]

        if bad.empty:
            return

        targets_api = {
            str(t["targetId"]): t
            for t in self.client.list_targets()
        }

        updates = []
        for _, row in bad.iterrows():
            tid = str(row["targetId"])
            t_data = targets_api.get(tid)
            if not t_data:
                continue
            # Skip if still in learning period
            if t_data.get("targetingText") in self.db.get_learning_asins():
                continue

            updates.append({"targetId": tid, "state": "paused"})
            self.changes.append({
                "type": "asin_paused",
                "targetId": tid,
                "asin": t_data.get("targetingText"),
                "clicks": int(row["clicks"]),
                "reason": f"{int(row['clicks'])} clicks, 0 sales",
            })
            logger.info("Pausing target %s (%s): 0 sales after %d clicks",
                        tid, t_data.get("targetingText"), row["clicks"])

        if updates:
            for i in range(0, len(updates), 100):
                self.client.update_targets(updates[i:i + 100])

    # ──────────────────────────────────────────────────────────
    # New ASIN discovery
    # ──────────────────────────────────────────────────────────

    def _discover_new_asins(self):
        """
        Analyse search term report for high-CVR terms.
        Add ASINs that look like related products to ASIN targeting campaigns.
        """
        yesterday = (self.today - timedelta(days=1)).strftime("%Y%m%d")
        search_df = self._load_report("search_term", days=30)
        if search_df.empty:
            return

        # Filter: query looks like an ASIN (B0XXXXXXXXX), high clicks & CVR
        asin_pattern = r"^B0[A-Z0-9]{8}$"
        search_df["cvr"] = search_df.apply(
            lambda r: r["attributedConversions14d"] / r["clicks"]
            if r["clicks"] > 0 else 0,
            axis=1,
        )
        good_terms = search_df[
            (search_df["clicks"] >= self.SEARCH_TERM_MIN_CLICKS)
            & (search_df["cvr"] >= self.SEARCH_TERM_MIN_CVR)
            & (search_df["query"].str.match(asin_pattern, na=False))
        ]

        if good_terms.empty:
            return

        # Identify campaigns that are ASIN-targeting style
        campaigns = {c["name"]: c for c in self.client.list_campaigns()}
        asin_campaigns = [
            c for name, c in campaigns.items()
            if "asin" in name.lower() and c.get("state") == "enabled"
        ]

        if not asin_campaigns:
            logger.warning("No enabled ASIN campaigns found for new targets.")
            return

        # Get ad groups for each ASIN campaign
        already_targeted = set(
            t.get("targetingText", "")
            for t in self.client.list_targets()
        )

        for _, row in good_terms.iterrows():
            candidate_asin = row["query"]
            if candidate_asin in already_targeted:
                continue
            if self.db.was_asin_rejected(candidate_asin):
                continue

            # Add to first relevant ASIN campaign
            for camp in asin_campaigns:
                ad_groups = self.client.list_ad_groups(camp["campaignId"])
                if not ad_groups:
                    continue
                ag_id = ad_groups[0]["adGroupId"]

                new_target = {
                    "campaignId": camp["campaignId"],
                    "adGroupId": ag_id,
                    "expressionType": "manual",
                    "expression": [{"type": "asinSameAs", "value": candidate_asin}],
                    "bid": self.NEW_ASIN_INITIAL_BID,
                    "state": "enabled",
                }
                try:
                    self.client.create_targets([new_target])
                    self.db.record_new_asin(candidate_asin, camp["name"])
                    self.db.set_learning_period(candidate_asin, NEW_ASIN_LEARNING_DAYS)
                    already_targeted.add(candidate_asin)

                    asin_info = {
                        "asin": candidate_asin,
                        "campaign": camp["name"],
                        "clicks": int(row["clicks"]),
                        "cvr": round(float(row["cvr"]) * 100, 1),
                        "amazon_link": f"https://www.amazon.es/dp/{candidate_asin}",
                    }
                    self.new_asins.append(asin_info)
                    logger.info("Added new ASIN target %s to campaign '%s'",
                                candidate_asin, camp["name"])
                    break  # Only add to one campaign
                except Exception as exc:
                    logger.error("Failed to add ASIN %s: %s", candidate_asin, exc)

    # ──────────────────────────────────────────────────────────
    # Daily summary data
    # ──────────────────────────────────────────────────────────

    def build_daily_summary(self) -> Dict:
        """Build a dict of today's stats for the email report."""
        yesterday = (self.today - timedelta(days=1)).strftime("%Y%m%d")
        camp_df = self._load_report("campaign", days=1)

        if camp_df.empty:
            return {"date": str(self.today), "campaigns": [], "changes": self.changes, "new_asins": self.new_asins}

        summary_rows = []
        for _, row in camp_df.iterrows():
            acos = row["cost"] / row["attributedSales14d"] if row.get("attributedSales14d", 0) > 0 else None
            roas = row["attributedSales14d"] / row["cost"] if row.get("cost", 0) > 0 else None
            summary_rows.append({
                "campaign": row.get("campaignName", "—"),
                "impressions": int(row.get("impressions", 0)),
                "clicks": int(row.get("clicks", 0)),
                "cost": round(float(row.get("cost", 0)), 2),
                "sales": round(float(row.get("attributedSales14d", 0)), 2),
                "conversions": int(row.get("attributedConversions14d", 0)),
                "acos": round(acos * 100, 1) if acos else None,
                "roas": round(roas, 2) if roas else None,
            })

        total_cost = sum(r["cost"] for r in summary_rows)
        total_sales = sum(r["sales"] for r in summary_rows)
        month_spend = self.db.get_month_spend()

        return {
            "date": str(self.today),
            "campaigns": summary_rows,
            "total_cost": round(total_cost, 2),
            "total_sales": round(total_sales, 2),
            "total_acos": round(total_cost / total_sales * 100, 1) if total_sales > 0 else None,
            "month_spend": round(month_spend, 2),
            "budget_remaining": round(self.MONTHLY_BUDGET_MAX_EUR - month_spend, 2),
            "changes": self.changes,
            "new_asins": self.new_asins,
        }
