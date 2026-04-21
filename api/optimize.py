import json
import logging
import os
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

def _setup_path():
    root = str(Path(__file__).parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        _setup_path()

        try:
            from lib.amazon_ads_client import AmazonAdsClient
            from lib.database import Database
            from lib.notifier import send_daily_report, send_new_asin_alert
            from lib.optimizer import Optimizer

            client = AmazonAdsClient(
                client_id=os.environ["AMAZON_ADS_CLIENT_ID"],
                client_secret=os.environ["AMAZON_ADS_CLIENT_SECRET"],
                refresh_token=os.environ["AMAZON_ADS_REFRESH_TOKEN"],
                profile_id=os.environ.get("AMAZON_ADS_PROFILE_ID"),
            )
            if not client.profile_id:
                profiles = client.list_profiles()
                spain = next((p for p in profiles if p.get("countryCode") == "ES"), None)
                client.set_profile(str((spain or profiles[0])["profileId"]))

            db = Database()
            optimizer = Optimizer(client, db)
            optimizer.reactivate_paused_campaigns()
            optimizer.run_bid_optimization()

            if date.today().weekday() == 0:  # Lunes = gestión semanal de ASINs
                optimizer.run_asin_management()

            summary = optimizer.build_daily_summary()
            db.record_spend(summary.get("total_cost", 0.0))
            db.record_sales(summary.get("total_sales", 0.0))
            send_daily_report(summary)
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
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        except Exception as e:
            logger.exception("Error: %s", e)
            body = json.dumps({"status": "error", "message": str(e)}).encode()
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args):
        pass
