"""
Vercel Serverless Function — /api/optimize
Triggered by Vercel Cron at 06:00 UTC (08:00 España, UTC+2 verano).

Runs:
  - Daily bid optimization (every invocation)
  - ASIN management (every 5 days)
  - Sends daily report email
"""

import json
import logging
import os
import sys
from datetime import date
from pathlib import Path

# Ensure lib/ is importable when running as a Vercel function
sys.path.insert(0, str(Path(__file__).parent.parent))

from lib.amazon_ads_client import AmazonAdsClient
from lib.database import Database
from lib.notifier import send_daily_report, send_new_asin_alert
from lib.optimizer import Optimizer

# ────────────────────────────────────────────────────────────────────────────
# Logging
# ────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# ────────────────────────────────────────────────────────────────────────────
# Environment variables
# ────────────────────────────────────────────────────────────────────────────

def _require_env(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        raise EnvironmentError(f"Missing required env var: {name}")
    return val


def _build_client() -> AmazonAdsClient:
    client = AmazonAdsClient(
        client_id=_require_env("AMAZON_ADS_CLIENT_ID"),
        client_secret=_require_env("AMAZON_ADS_CLIENT_SECRET"),
        refresh_token=_require_env("AMAZON_ADS_REFRESH_TOKEN"),
        profile_id=os.environ.get("AMAZON_ADS_PROFILE_ID"),
    )

    # Auto-discover profile if not set
    if not client.profile_id:
        profiles = client.list_profiles()
        if not profiles:
            raise RuntimeError("No Amazon Ads profiles found for this account.")
        # Prefer Spain/ES profile
        spain = next((p for p in profiles if p.get("countryCode") == "ES"), None)
        selected = spain or profiles[0]
        client.set_profile(str(selected["profileId"]))
        logger.info(
            "Auto-selected profile: %s (%s)",
            selected.get("name", selected["profileId"]),
            selected.get("countryCode"),
        )

    return client


# ────────────────────────────────────────────────────────────────────────────
# ASIN management schedule: every 5 days
# ────────────────────────────────────────────────────────────────────────────

def _should_run_asin_management() -> bool:
    today = date.today()
    return today.day % 5 == 0  # days 5, 10, 15, 20, 25, 30


# ────────────────────────────────────────────────────────────────────────────
# Vercel handler
# ────────────────────────────────────────────────────────────────────────────

def handler(request, response):
    """Vercel Python serverless function handler."""
    log_messages = []

    try:
        logger.info("=== Amazon Ads Optimizer starting — %s ===", date.today())

        client = _build_client()
        db = Database()
        optimizer = Optimizer(client, db)

        # 1. Always: reactivate paused campaigns that should be running
        optimizer.reactivate_paused_campaigns()

        # 2. Always: bid optimization
        optimizer.run_bid_optimization()

        # 3. Every 5 days: ASIN management
        if _should_run_asin_management():
            logger.info("Running ASIN management (5-day cycle)")
            optimizer.run_asin_management()
        else:
            logger.info("Skipping ASIN management (not a 5-day cycle day)")

        # 4. Build summary and send report
        summary = optimizer.build_daily_summary()

        # Record today's spend in DB
        db.record_spend(summary.get("total_cost", 0.0))

        # Send daily report
        send_daily_report(summary)

        # Send immediate alert if new ASINs were added
        if optimizer.new_asins:
            send_new_asin_alert(optimizer.new_asins)

        result = {
            "status": "ok",
            "date": str(date.today()),
            "changes_count": len(optimizer.changes),
            "new_asins_count": len(optimizer.new_asins),
            "total_cost": summary.get("total_cost"),
            "total_sales": summary.get("total_sales"),
            "total_acos": summary.get("total_acos"),
        }
        logger.info("=== Completed successfully: %s ===", result)

        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response.body = json.dumps(result)

    except EnvironmentError as exc:
        logger.error("Configuration error: %s", exc)
        response.status_code = 500
        response.body = json.dumps({"status": "error", "message": str(exc)})

    except Exception as exc:
        logger.exception("Unexpected error: %s", exc)
        response.status_code = 500
        response.body = json.dumps({"status": "error", "message": str(exc)})

    return response


# ────────────────────────────────────────────────────────────────────────────
# Local execution
# ────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    """Run directly: python api/optimize.py"""
    from dotenv import load_dotenv
    load_dotenv()

    class _FakeResponse:
        status_code = 200
        headers: dict = {}
        body: str = ""

    class _FakeRequest:
        method = "GET"
        query = {}

    resp = handler(_FakeRequest(), _FakeResponse())
    print(f"\nStatus: {resp.status_code}")
    try:
        data = json.loads(resp.body)
        print(json.dumps(data, indent=2, ensure_ascii=False))
    except Exception:
        print(resp.body)
