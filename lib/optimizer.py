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
        self.BID_LOWER_HIGH_ACOS_PCT = adj.get("bajar_pct_acos_muy_alto", 0.10)
        self.BID_IMPRESSIONS_BOOST = adj.get("boost_impresiones_bajas_eur", 0.02)
        self.BID_MAX_CHANGE_EUR = adj.get("max_subida_eur", 0.03)
        self.BID_NORMAL = adj.get("puja_normal_eur", 0.30)
        self.BID_MAX = adj.get("puja_maxima_eur", 0.50)
        self.BID_MIN = adj.get("puja_minima_eur", 0.10)

        sn = self.config.get("estacionalidad", {})
        self.BID_WEEKEND_BOOST = sn.get("boost_fin_de_semana_pct", 0.075)
        self.BID_MONTH_START_BOOST = sn.get("boost_inicio_mes_pct", 0.05)
        self.MONTH_START_DAYS = sn.get("dias_inicio_mes", [1, 2, 3, 4, 5])

        rc = self.config.get("reglas_clicks", {})
        self.CLICKS_REMOVE_THRESHOLD = rc.get("clicks_para_pausar_asin", 12)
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

    def _get_enabled_campaign_ids(self) -> set:
        """Return set of campaignId strings for all ENABLED campaigns."""
        campaigns = self.client.list_campaigns()
        return {str(c["campaignId"]) for c in campaigns if c.get("state") == "ENABLED"}

    def run_bid_optimization(self):
        """Run every 24 h: adjust bids based on performance across ALL campaigns."""
        logger.info("=== Starting bid optimization (all campaigns) ===")
        keyword_df = self._load_report("keyword", days=14)
        target_df  = self._load_report("target",  days=14)

        seasonality_mult = self._seasonality_multiplier()
        logger.info("Seasonality multiplier: %.3f", seasonality_mult)

        # 1. Performance-based rules FIRST — most precise, uses real data
        #    Returns the set of IDs that were already adjusted.
        perf_kw_ids:  set = set()
        perf_tgt_ids: set = set()

        if not keyword_df.empty:
            perf_kw_ids = self._optimize_keywords(keyword_df, seasonality_mult)
        if not target_df.empty:
            perf_tgt_ids = self._optimize_targets(target_df, seasonality_mult)
            # Pause ASINs with 12+ clicks and 0 sales — every day, not just Mondays
            self._remove_bad_asins(target_df)

        # 2. Micro-adjust ONLY keywords/targets NOT handled by performance rules
        #    This prevents the conflict: micro raises to €0.30, performance lowers €0.03 → net zero
        self._micro_adjust_all_keywords(skip_ids=perf_kw_ids)
        self._micro_adjust_all_targets(skip_ids=perf_tgt_ids)

        logger.info("=== Bid optimization complete. %d changes made ===", len(self.changes))

    def run_asin_management(self):
        """Run weekly (Mondays): discover new ASINs to add."""
        logger.info("=== Starting ASIN management ===")
        self._discover_new_asins()
        logger.info("=== ASIN management complete ===")

    def reactivate_paused_campaigns(self):
        """Keep all expected campaigns enabled."""
        campaigns = self.client.list_campaigns()
        for camp in campaigns:
            # Only reactivate campaigns we know should be running
            if camp.get("state") == "PAUSED" and "exacta kw 1" in camp.get("name", "").lower():
                self.client.update_campaigns([{"campaignId": str(camp["campaignId"]), "state": "ENABLED"}])
                logger.info("Reactivated: %s", camp["name"])
                self.changes.append({"type": "campaign_reactivated", "name": camp["name"]})

    # ──────────────────────────────────────────────────────────
    # Micro-adjustment sweep (daily activity even without report data)
    # ──────────────────────────────────────────────────────────

    def _micro_adjust_all_keywords(self, skip_ids: set = None):
        """
        Daily sweep: nudge keywords toward BID_NORMAL if no performance data.
        skip_ids: keyword IDs already handled by performance-based rules (don't touch them).
        """
        skip_ids = skip_ids or set()
        enabled_ids = self._get_enabled_campaign_ids()
        keywords = self.client.list_keywords()
        active_kw = [k for k in keywords
                     if str(k.get("campaignId")) in enabled_ids
                     and k.get("state") == "ENABLED"
                     and str(k["keywordId"]) not in skip_ids]

        updates = []
        for k in active_kw:
            bid = float(k.get("bid", self.BID_NORMAL))
            kid = str(k["keywordId"])
            text = k.get("keywordText", kid)

            if bid < self.BID_NORMAL - 0.005:
                new_bid = round(min(bid + self.BID_MAX_CHANGE_EUR, self.BID_NORMAL), 2)
                updates.append({"keywordId": kid, "bid": new_bid})
                self.changes.append({
                    "type": "keyword_bid_update",
                    "keyword": text,
                    "old_bid": bid,
                    "new_bid": new_bid,
                    "reason": f"increased (+€{self.BID_MAX_CHANGE_EUR:.2f} micro-ajuste)",
                })
            elif bid > self.BID_MAX + 0.005:
                new_bid = round(max(bid - self.BID_MAX_CHANGE_EUR, self.BID_MAX), 2)
                updates.append({"keywordId": kid, "bid": new_bid})
                self.changes.append({
                    "type": "keyword_bid_update",
                    "keyword": text,
                    "old_bid": bid,
                    "new_bid": new_bid,
                    "reason": "decreased (por encima del máximo)",
                })

        if updates:
            for i in range(0, len(updates), 100):
                self.client.update_keywords(updates[i:i + 100])
            logger.info("Micro-ajuste keywords: %d actualizados", len(updates))

    def _micro_adjust_all_targets(self, skip_ids: set = None):
        """Daily sweep for ASIN targets: same logic as keywords."""
        skip_ids = skip_ids or set()
        enabled_ids = self._get_enabled_campaign_ids()
        targets = self.client.list_targets()
        learning = self.db.get_learning_asins()
        active_t = [t for t in targets
                    if str(t.get("campaignId")) in enabled_ids
                    and t.get("state") == "ENABLED"
                    and t.get("targetingText") not in learning
                    and str(t["targetId"]) not in skip_ids]

        updates = []
        for t in active_t:
            bid = float(t.get("bid", self.BID_NORMAL))
            tid = str(t["targetId"])
            name = t.get("targetingText", tid)

            if bid < self.BID_NORMAL - 0.005:
                new_bid = round(min(bid + self.BID_MAX_CHANGE_EUR, self.BID_NORMAL), 2)
                updates.append({"targetId": tid, "bid": new_bid})
                self.changes.append({
                    "type": "target_bid_update",
                    "asin": name,
                    "old_bid": bid,
                    "new_bid": new_bid,
                    "reason": f"increased (+€{self.BID_MAX_CHANGE_EUR:.2f} micro-ajuste)",
                })
            elif bid > self.BID_MAX + 0.005:
                new_bid = round(max(bid - self.BID_MAX_CHANGE_EUR, self.BID_MAX), 2)
                updates.append({"targetId": tid, "bid": new_bid})
                self.changes.append({
                    "type": "target_bid_update",
                    "asin": name,
                    "old_bid": bid,
                    "new_bid": new_bid,
                    "reason": "decreased (por encima del máximo)",
                })

        if updates:
            for i in range(0, len(updates), 100):
                self.client.update_targets(updates[i:i + 100])
            logger.info("Micro-ajuste targets: %d actualizados", len(updates))

    # ──────────────────────────────────────────────────────────
    # Report loading helpers
    # ──────────────────────────────────────────────────────────

    def _request_report_async(self, report_type: str, d_api: str, d_key: str):
        """Request a report from the API and store the reportId for later retrieval."""
        try:
            if report_type == "keyword":
                r = self.client.request_report(
                    "spKeywords", d_api, d_api,
                    metrics=["campaignId", "campaignName", "adGroupId", "keywordId", "keywordText",
                             "matchType", "impressions", "clicks", "cost", "purchases14d", "sales14d", "bid"],
                    group_by=["keyword"],
                )
            elif report_type == "target":
                r = self.client.request_report(
                    "spTargeting", d_api, d_api,
                    metrics=["campaignId", "campaignName", "adGroupId", "targetId", "targetingText",
                             "impressions", "clicks", "cost", "purchases14d", "sales14d", "bid"],
                    group_by=["targeting"],
                )
            elif report_type == "search_term":
                r = self.client.request_report(
                    "spSearchTerm", d_api, d_api,
                    metrics=["campaignId", "campaignName", "adGroupId", "keywordId", "keywordText",
                             "query", "impressions", "clicks", "cost", "purchases14d", "sales14d"],
                    group_by=["searchTerm"],
                )
            elif report_type == "campaign":
                r = self.client.request_report(
                    "spCampaigns", d_api, d_api,
                    metrics=["campaignId", "campaignName", "impressions", "clicks",
                             "cost", "purchases14d", "sales14d"],
                    group_by=["campaign"],
                )
            else:
                return
            report_id = r.get("reportId")
            if report_id:
                self.db.store_pending_report(report_type, d_key, report_id)
                logger.info("Report %s/%s requested → %s (will download next run)", report_type, d_api, report_id)
        except Exception as exc:
            logger.warning("Could not request %s report for %s: %s", report_type, d_api, exc)

    def _try_download_pending_report(self, report_type: str, d_key: str) -> Optional[pd.DataFrame]:
        """If a pending reportId exists for this date, check if ready and download."""
        report_id = self.db.pop_pending_report(report_type, d_key)
        if not report_id:
            return None
        try:
            status = self.client.get_report_status(report_id)
            s = status.get("status", "")
            if s == "COMPLETED":
                url = status.get("url") or status.get("location")
                raw = self.client.download_report(url)
                df = pd.read_json(BytesIO(gzip.decompress(raw)))
                self.db.save_report(report_type, d_key, df)
                logger.info("Downloaded pending report %s/%s (%d rows)", report_type, d_key, len(df))
                return df
            elif s == "FAILED":
                logger.warning("Pending report %s failed — will re-request", report_id)
                return None
            else:
                # Still pending — put it back
                self.db.store_pending_report(report_type, d_key, report_id)
                logger.debug("Report %s still %s", report_id, s)
                return None
        except Exception as exc:
            logger.warning("Could not download pending report %s: %s", report_id, exc)
            return None

    def _load_report(self, report_type: str, days: int = 14) -> pd.DataFrame:
        """
        Load reports for the last `days` days using async pattern:
        - If cached locally → use it
        - If a pending reportId exists → check if ready and download
        - Otherwise → request a new report (will be available next run)
        """
        frames = []
        for i in range(1, days + 1):
            day = self.today - timedelta(days=i)
            d_key = day.strftime("%Y%m%d")       # cache key
            d_api = day.strftime("%Y-%m-%d")      # API format

            # 1. Use local cache if available
            cached = self.db.get_report(report_type, d_key)
            if cached is not None:
                frames.append(cached)
                continue

            # 2. Try to download a previously requested (pending) report
            df = self._try_download_pending_report(report_type, d_key)
            if df is not None:
                frames.append(df)
                continue

            # 3. Request a fresh report (async — will be ready on next run)
            self._request_report_async(report_type, d_api, d_key)

        if not frames:
            return pd.DataFrame()
        return pd.concat(frames, ignore_index=True)

    def _aggregate_report(self, df: pd.DataFrame, group_col: str) -> pd.DataFrame:
        """Aggregate metrics by an ID column.
        Amazon v3 report columns: sales14d, purchases14d (not attributed* v2 names).
        """
        # Support both v2 and v3 column naming
        sales_col = "sales14d" if "sales14d" in df.columns else "attributedSales14d"
        conv_col = "purchases14d" if "purchases14d" in df.columns else "attributedConversions14d"

        agg = (
            df.groupby(group_col)
            .agg(
                impressions=("impressions", "sum"),
                clicks=("clicks", "sum"),
                cost=("cost", "sum"),
                sales=(sales_col, "sum"),
                conversions=(conv_col, "sum"),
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

    def _optimize_keywords(self, raw_df: pd.DataFrame, seasonality_mult: float) -> set:
        """Returns set of keywordId strings that were evaluated (to skip in micro-adjust)."""
        agg = self._aggregate_report(raw_df, "keywordId")
        keywords_api = {
            str(kw["keywordId"]): kw
            for kw in self.client.list_keywords()
        }
        evaluated_ids: set = set()
        updates = []

        for _, row in agg.iterrows():
            kid = str(row["keywordId"])
            kw_data = keywords_api.get(kid)
            if not kw_data:
                continue
            evaluated_ids.add(kid)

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
            for i in range(0, len(updates), 100):
                self.client.update_keywords(updates[i:i + 100])
            logger.info("Updated %d keyword bids.", len(updates))

        return evaluated_ids

    # ──────────────────────────────────────────────────────────
    # Target (ASIN) bid optimization
    # ──────────────────────────────────────────────────────────

    def _optimize_targets(self, raw_df: pd.DataFrame, seasonality_mult: float) -> set:
        """Returns set of targetId strings that were evaluated (to skip in micro-adjust)."""
        learning_asins = self.db.get_learning_asins()
        agg = self._aggregate_report(raw_df, "targetId")
        targets_api = {
            str(t["targetId"]): t
            for t in self.client.list_targets()
        }
        evaluated_ids: set = set()
        updates = []

        for _, row in agg.iterrows():
            tid = str(row["targetId"])
            t_data = targets_api.get(tid)
            if not t_data:
                continue

            targeting_text = t_data.get("targetingText", "")
            if targeting_text in learning_asins:
                continue
            evaluated_ids.add(tid)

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

        return evaluated_ids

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

        # Rule 1: 12+ clicks, 0 sales → signal to remove (handled in _remove_bad_asins)
        # Rule 2: 8-11 clicks, 0 sales → lower bid by max €0.03
        if clicks >= self.CLICKS_LOWER_THRESHOLD and sales == 0:
            change = min(current_bid * self.BID_LOWER_PCT, self.BID_MAX_CHANGE_EUR)
            new_bid = current_bid - change
            logger.debug("%s: %d clicks, 0 sales → lowering bid -€%.3f", entity_name, clicks, change)

        # Rule 3: Low impressions, no sales → tiny boost to gain visibility
        elif impressions < 100 and sales == 0:
            new_bid = current_bid + min(self.BID_IMPRESSIONS_BOOST, self.BID_MAX_CHANGE_EUR)

        # Rule 4: ROAS < 1.5 → lower bid by max €0.03
        elif 0 < roas < self.ROAS_LOW:
            change = min(current_bid * self.BID_LOWER_PCT, self.BID_MAX_CHANGE_EUR)
            new_bid = current_bid - change
            logger.debug("%s: ROAS=%.2f < 1.5 → lowering bid -€%.3f", entity_name, roas, change)

        # Rule 5: ROAS > 3 AND has sales → raise bid by max €0.03
        elif roas > self.ROAS_HIGH and sales > 0:
            change = min(current_bid * self.BID_RAISE_PCT, self.BID_MAX_CHANGE_EUR)
            new_bid = current_bid + change
            logger.debug("%s: ROAS=%.2f > 3 → raising bid +€%.3f", entity_name, roas, change)

        # Rule 6: High ACOS but has sales → lower bid by max €0.03
        elif acos > self.ACOS_TARGET_HIGH and sales > 0:
            change = min(current_bid * self.BID_LOWER_HIGH_ACOS_PCT, self.BID_MAX_CHANGE_EUR)
            new_bid = current_bid - change
            logger.debug("%s: ACOS=%.1f%% → lowering bid -€%.3f", entity_name, acos * 100, change)

        else:
            # No adjustment needed
            return None

        # Apply seasonality on top (only tiny nudge)
        new_bid *= seasonality_mult

        # Hard limits: never below €0.10, never above €0.50
        new_bid = max(new_bid, self.BID_MIN)
        new_bid = min(new_bid, self.BID_MAX)

        return round(new_bid, 2)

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
                    self.db.set_learning_period(candidate_asin, self.NEW_ASIN_LEARNING_DAYS)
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
        """
        Build today's stats for the email.
        Uses a DAILY-grain monthly campaign report so every run gets fresh data
        without needing /tmp persistence between invocations.
        """
        yesterday = (self.today - timedelta(days=1)).strftime("%Y-%m-%d")
        month_start = self.today.replace(day=1).strftime("%Y-%m-%d")

        empty = {
            "date": str(self.today),
            "campaigns": [],
            "total_cost": 0.0,
            "total_sales": 0.0,
            "total_acos": None,
            "month_spend": 0.0,
            "month_sales": 0.0,
            "budget_remaining": round(self.MONTHLY_BUDGET_MAX_EUR, 2),
            "changes": self.changes,
            "new_asins": self.new_asins,
        }

        try:
            raw = self.client.get_monthly_campaign_report(month_start, yesterday)
            all_df = pd.read_json(BytesIO(gzip.decompress(raw)))
        except Exception as exc:
            logger.error("No se pudo obtener el reporte mensual: %s", exc)
            return empty

        if all_df.empty:
            return empty

        sales_col = "sales14d" if "sales14d" in all_df.columns else "attributedSales14d"
        conv_col = "purchases14d" if "purchases14d" in all_df.columns else "attributedConversions14d"

        # ── Hoy (ayer) ────────────────────────────────────────────────────────
        today_df = all_df[all_df.get("date", pd.Series(dtype=str)) == yesterday] if "date" in all_df.columns else all_df

        summary_rows = []
        for _, row in today_df.iterrows():
            row_sales = float(row.get(sales_col, 0) or 0)
            row_cost  = float(row.get("cost", 0) or 0)
            acos = row_cost / row_sales if row_sales > 0 else None
            roas = row_sales / row_cost if row_cost > 0 else None
            summary_rows.append({
                "campaign":    row.get("campaignName", "—"),
                "impressions": int(row.get("impressions", 0) or 0),
                "clicks":      int(row.get("clicks", 0) or 0),
                "cost":        round(row_cost, 2),
                "sales":       round(row_sales, 2),
                "conversions": int(row.get(conv_col, 0) or 0),
                "acos":        round(acos * 100, 1) if acos else None,
                "roas":        round(roas, 2) if roas else None,
            })

        total_cost  = sum(r["cost"]  for r in summary_rows)
        total_sales = sum(r["sales"] for r in summary_rows)

        # ── Este mes (todos los días) ─────────────────────────────────────────
        month_spend = float(all_df["cost"].sum()) if "cost" in all_df.columns else 0.0
        month_sales = float(all_df[sales_col].sum()) if sales_col in all_df.columns else 0.0

        return {
            "date": str(self.today),
            "campaigns": summary_rows,
            "total_cost":  round(total_cost, 2),
            "total_sales": round(total_sales, 2),
            "total_acos":  round(total_cost / total_sales * 100, 1) if total_sales > 0 else None,
            "month_spend": round(month_spend, 2),
            "month_sales": round(month_sales, 2),
            "budget_remaining": round(self.MONTHLY_BUDGET_MAX_EUR - month_spend, 2),
            "changes":    self.changes,
            "new_asins":  self.new_asins,
        }
