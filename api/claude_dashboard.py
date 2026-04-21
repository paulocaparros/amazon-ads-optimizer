"""
Claude AI Dashboard — shows Claude's analysis and allows manual trigger.
Routes:
  GET /api/claude_dashboard?key=...            → show dashboard
  GET /api/claude_dashboard?key=...&action=run → run Claude analysis now
"""

import json
import logging
import os
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

SECRET_KEY = os.environ.get("DASHBOARD_SECRET_KEY", "")


def _setup_path():
    root = str(Path(__file__).parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        _setup_path()
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        key = params.get("key", [""])[0]
        action = params.get("action", [""])[0]

        if SECRET_KEY and key != SECRET_KEY:
            self.send_response(401)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<h1>401 - Acceso denegado</h1><p>Añade ?key=tu_password a la URL.</p>"
            )
            return

        if action == "run":
            self._run_claude_analysis(key)
        else:
            self._show_dashboard(key)

    # ── Run Claude analysis ───────────────────────────────────────────────────

    def _run_claude_analysis(self, key: str):
        try:
            from lib.amazon_ads_client import AmazonAdsClient
            from lib.claude_executor import ClaudeExecutor
            from lib.database import Database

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
            executor = ClaudeExecutor(client, db)
            executor.run()
            summary = executor.get_summary()

            result = {
                "status": "ok",
                "date": str(date.today()),
                "decisions_count": summary["decisions_count"],
                "changes_applied": len(summary["changes_applied"]),
                "analysis_summary": summary["analysis_summary"],
            }
            body = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        except Exception as e:
            logger.exception("Error en análisis Claude: %s", e)
            body = json.dumps({"status": "error", "message": str(e)}).encode()
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    # ── Dashboard HTML ────────────────────────────────────────────────────────

    def _show_dashboard(self, key: str):
        try:
            from lib.claude_executor import ClaudeExecutor
            from lib.database import Database

            db = Database()
            last = ClaudeExecutor.load_last_analysis()

            month_spend = db.get_month_spend()
            config_path = Path(__file__).parent.parent / "config.json"
            config = json.load(open(config_path)) if config_path.exists() else {}
            monthly_max = config.get("presupuesto", {}).get("mensual_max_eur", 120)
            budget_pct = (month_spend / monthly_max * 100) if monthly_max > 0 else 0
            budget_color = (
                "#16a34a" if budget_pct < 70
                else "#ca8a04" if budget_pct < 90
                else "#dc2626"
            )

            # Last analysis blocks
            if last:
                analysis_date = last.get("date", "—")
                summary_text = last.get("analysis_summary", "Sin resumen disponible.")
                decisions = last.get("decisions", [])
                recommendations = last.get("recommendations", [])
                changes = last.get("changes_applied", [])

                decision_rows = "".join(
                    f"<tr>"
                    f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;'>"
                    f"{'🔑' if d.get('entity_type') == 'keyword' else '🎯'} "
                    f"<code style='background:#f3f4f6;padding:2px 6px;border-radius:4px;'>{d.get('entity_name','—')}</code>"
                    f"</td>"
                    f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;'>"
                    f"<span style='background:{'#dcfce7' if d.get('action') == 'raise_bid' else '#fee2e2' if d.get('action') in ('lower_bid','pause') else '#f3f4f6'};"
                    f"color:{'#16a34a' if d.get('action') == 'raise_bid' else '#dc2626' if d.get('action') in ('lower_bid','pause') else '#374151'};"
                    f"padding:2px 8px;border-radius:4px;font-size:12px;font-weight:600;'>"
                    f"{'⬆️ Subir' if d.get('action') == 'raise_bid' else '⬇️ Bajar' if d.get('action') == 'lower_bid' else '⏸️ Pausar'}</span>"
                    f"{'&nbsp;→ <strong>€' + str(d['new_bid']) + '</strong>' if d.get('new_bid') else ''}"
                    f"</td>"
                    f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;font-size:13px;color:#6b7280;'>{d.get('reason','')}</td>"
                    f"</tr>"
                    for d in decisions
                )

                rec_html = "".join(
                    f"<li style='margin-bottom:8px;'>{r}</li>" for r in recommendations
                )

                changes_html = "".join(
                    f"<li style='margin-bottom:6px;'>"
                    f"{'🔑' if 'keyword' in ch.get('type','') else '🎯'} "
                    f"<strong>{ch.get('keyword', ch.get('asin', '—'))}</strong> — "
                    f"{ch.get('reason', ch.get('action', '—'))}"
                    f"{'&nbsp;→ €' + str(ch['new_bid']) if ch.get('new_bid') else ''}"
                    f"</li>"
                    for ch in changes
                )

                analysis_block = f"""
<div class="card" style="border-left:4px solid #7c3aed;">
  <h2>📊 Último Análisis de Claude <span style="font-size:13px;font-weight:400;color:#6b7280;">({analysis_date})</span></h2>
  <p style="line-height:1.8;color:#374151;margin-bottom:16px;">{summary_text}</p>

  {"<h3 style='font-size:14px;font-weight:600;margin-bottom:10px;'>Decisiones tomadas</h3><table style='width:100%;border-collapse:collapse;font-size:13px;'><thead><tr style='background:#f3f4f6;'><th style='padding:10px 12px;text-align:left;'>Entidad</th><th style='padding:10px 12px;text-align:left;'>Acción</th><th style='padding:10px 12px;text-align:left;'>Razón</th></tr></thead><tbody>" + decision_rows + "</tbody></table>" if decisions else "<p style='color:#6b7280;'>No se necesitaron cambios.</p>"}

  {"<h3 style='font-size:14px;font-weight:600;margin:16px 0 10px;'>Recomendaciones estratégicas</h3><ul style='line-height:1.8;padding-left:20px;'>" + rec_html + "</ul>" if recommendations else ""}

  {"<h3 style='font-size:14px;font-weight:600;margin:16px 0 10px;'>Cambios aplicados (" + str(len(changes)) + ")</h3><ul style='line-height:1.8;padding-left:20px;'>" + changes_html + "</ul>" if changes else ""}
</div>"""
            else:
                analysis_block = """
<div class="card" style="border-left:4px solid #d1d5db;background:#f9fafb;">
  <h2>📊 Sin análisis previo</h2>
  <p style="color:#6b7280;">Todavía no se ha ejecutado ningún análisis con Claude AI. Haz clic en el botón de abajo para lanzarlo ahora.</p>
</div>"""

            html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Claude AI — Amazon Ads</title>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0}}
    body{{font-family:system-ui,sans-serif;background:#f9fafb;color:#111827;padding:24px}}
    .card{{background:white;border-radius:12px;padding:24px;margin-bottom:20px;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
    h2{{font-size:16px;font-weight:600;margin-bottom:16px}}
    h3{{font-size:14px;font-weight:600}}
    .grid{{display:flex;gap:16px;flex-wrap:wrap}}
    .stat{{flex:1;min-width:130px;background:#f8fafc;border-radius:8px;padding:16px}}
    .stat-label{{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:#6b7280;margin-bottom:6px}}
    .stat-value{{font-size:26px;font-weight:700}}
    .btn{{display:inline-block;padding:12px 24px;border-radius:8px;text-decoration:none;font-weight:600;cursor:pointer}}
    .btn-claude{{background:linear-gradient(135deg,#4f46e5,#7c3aed);color:white}}
    .btn-classic{{background:#1e40af;color:white;margin-left:12px}}
  </style>
</head>
<body>
<div style="max-width:960px;margin:0 auto;">

  <div class="card" style="background:linear-gradient(135deg,#4f46e5,#7c3aed);color:white;margin-bottom:24px;">
    <h1 style="font-size:22px;font-weight:700;margin-bottom:4px;">🤖 Amazon Ads — Panel Claude AI</h1>
    <p style="opacity:.85;">Los Personajes Que Te Habitan · B0FNL4HXKX · {date.today()}</p>
  </div>

  <div class="card">
    <h2>Presupuesto del Mes</h2>
    <div class="grid">
      <div class="stat">
        <div class="stat-label">Gastado</div>
        <div class="stat-value" style="color:{budget_color};">€{month_spend:.2f}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Máximo</div>
        <div class="stat-value">€{monthly_max:.0f}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Restante</div>
        <div class="stat-value" style="color:{budget_color};">€{monthly_max - month_spend:.2f}</div>
      </div>
      <div class="stat">
        <div class="stat-label">% Consumido</div>
        <div class="stat-value" style="color:{budget_color};">{budget_pct:.0f}%</div>
      </div>
    </div>
    <div style="margin-top:16px;background:#e5e7eb;border-radius:4px;height:8px;overflow:hidden;">
      <div style="height:100%;background:{budget_color};width:{min(budget_pct, 100):.0f}%;"></div>
    </div>
  </div>

  {analysis_block}

  <div class="card">
    <h2>Ejecutar Análisis Claude AI</h2>
    <p style="color:#6b7280;margin-bottom:16px;">
      Claude analizará todas tus campañas con IA avanzada, tomará decisiones razonadas y enviará
      un informe detallado por email con el motivo de cada cambio.
    </p>
    <a class="btn btn-claude" href="/api/claude_dashboard?key={key}&action=run">
      🤖 Ejecutar Análisis Claude Ahora
    </a>
    <a class="btn btn-classic" href="/api/optimize?key={key}">
      ⚙️ Optimizador Clásico
    </a>
  </div>

  <div class="card" style="background:#fffbeb;border:1px solid #fde68a;">
    <h2>ℹ️ Diferencia entre optimizadores</h2>
    <p style="font-size:14px;line-height:1.8;color:#374151;">
      <strong>Optimizador Clásico</strong>: aplica reglas fijas (si ACOS &gt;40% → baja puja 10%). Rápido y determinista.<br>
      <strong>Claude AI</strong>: analiza patrones completos, entiende el contexto, da razones específicas y recomendaciones estratégicas. Más inteligente y explicable.
    </p>
  </div>

</div>
</body>
</html>"""

            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        except Exception as e:
            msg = f"<h1>Error</h1><pre>{e}</pre>".encode()
            self.send_response(500)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(msg)

    def log_message(self, *args):
        pass
