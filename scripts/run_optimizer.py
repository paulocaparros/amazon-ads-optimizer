"""
Punto de entrada para la optimización diaria.
Se ejecuta desde GitHub Actions (sin límite de tiempo de Vercel).
"""

import logging
import os
import sys
from datetime import date
from pathlib import Path

# Añadir raíz del proyecto al path
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def main():
    from lib.amazon_ads_client import AmazonAdsClient
    from lib.database import Database
    from lib.notifier import send_daily_report, send_new_asin_alert
    from lib.optimizer import Optimizer

    logger.info("=== Amazon Ads Optimizer — %s ===", date.today())

    client = AmazonAdsClient(
        client_id=os.environ["AMAZON_ADS_CLIENT_ID"],
        client_secret=os.environ["AMAZON_ADS_CLIENT_SECRET"],
        refresh_token=os.environ["AMAZON_ADS_REFRESH_TOKEN"],
        profile_id=os.environ.get("AMAZON_ADS_PROFILE_ID"),
    )

    # Seleccionar perfil de España si no está configurado
    if not client.profile_id:
        profiles = client.list_profiles()
        spain = next((p for p in profiles if p.get("countryCode") == "ES"), None)
        client.set_profile(str((spain or profiles[0])["profileId"]))
        logger.info("Perfil seleccionado: %s", client.profile_id)

    db = Database()
    optimizer = Optimizer(client, db)

    # 1. Reactivar campañas que no deben estar pausadas
    optimizer.reactivate_paused_campaigns()

    # 2. Optimización de pujas (todas las campañas)
    optimizer.run_bid_optimization()

    # 3. Gestión semanal de ASINs (lunes)
    if date.today().weekday() == 0:
        logger.info("Lunes → ejecutando gestión de ASINs")
        optimizer.run_asin_management()

    # 4. Construir resumen y enviar email
    logger.info("Generando resumen mensual (puede tardar 2-4 minutos)…")
    summary = optimizer.build_daily_summary()

    db.record_spend(summary.get("total_cost", 0.0))
    db.record_sales(summary.get("total_sales", 0.0))

    logger.info(
        "Resumen: Gastado hoy €%.2f | Ganado hoy €%.2f | Gastado mes €%.2f | Ganado mes €%.2f",
        summary.get("total_cost", 0),
        summary.get("total_sales", 0),
        summary.get("month_spend", 0),
        summary.get("month_sales", 0),
    )

    send_daily_report(summary)
    logger.info("Email enviado a %s", os.environ.get("REPORT_EMAIL", "pauloocaparros@gmail.com"))

    if optimizer.new_asins:
        send_new_asin_alert(optimizer.new_asins)

    logger.info("=== Optimización completa. %d cambios realizados. ===", len(optimizer.changes))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.exception("ERROR CRÍTICO: %s", exc)
        sys.exit(1)
