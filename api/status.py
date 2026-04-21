import json
import os
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# Lazy path setup — done inside handler to avoid build-time import failures
def _setup_path():
    root = str(Path(__file__).parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)

SECRET_KEY = os.environ.get("DASHBOARD_SECRET_KEY", "")


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        _setup_path()
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        key = params.get("key", [""])[0]

        if SECRET_KEY and key != SECRET_KEY:
            body = b"<h1>401 - Acceso denegado</h1><p>Anade ?key=tu_password a la URL.</p>"
            self.send_response(401)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
            return

        try:
            from lib.database import Database
            db = Database()
            config_path = Path(__file__).parent.parent / "config.json"
            config = json.load(open(config_path)) if config_path.exists() else {}

            month_spend = db.get_month_spend()
            monthly_max = config.get("presupuesto", {}).get("mensual_max_eur", 120)
            budget_pct = (month_spend / monthly_max * 100) if monthly_max > 0 else 0
            learning_asins = list(db.get_learning_asins())
            meta = db._meta
            budget_color = "#16a34a" if budget_pct < 70 else "#ca8a04" if budget_pct < 90 else "#dc2626"

            recent_changes = meta.get("added_asins", [])[-10:][::-1]
            recent_html = "".join(
                f"<tr><td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;font-family:monospace;'>{a['asin']}</td>"
                f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;'>{a['campaign']}</td>"
                f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;color:#6b7280;'>{a['added_date']}</td></tr>"
                for a in recent_changes
            )
            learning_html = "".join(
                f'<span style="background:#dbeafe;color:#1e40af;padding:4px 8px;border-radius:4px;font-family:monospace;font-size:13px;margin:4px;">{a}</span>'
                for a in learning_asins
            ) or "<em style='color:#6b7280;'>Ninguno actualmente.</em>"

            camps_html = "".join(
                f"<tr><td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;'>{c['nombre']}</td>"
                f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;color:{'#16a34a' if c.get('estado_deseado')=='enabled' else '#dc2626'};font-weight:600;'>{c.get('estado_deseado','—')}</td>"
                f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;'>{c.get('estrategia','—')}</td></tr>"
                for c in config.get("campanas", {}).values()
            )

            html = f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Amazon Ads Panel</title>
<style>*{{box-sizing:border-box;margin:0;padding:0}}body{{font-family:system-ui,sans-serif;background:#f9fafb;color:#111827;padding:24px}}
.card{{background:white;border-radius:12px;padding:24px;margin-bottom:20px;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
h2{{font-size:16px;font-weight:600;margin-bottom:16px}}.grid{{display:flex;gap:16px;flex-wrap:wrap}}
.stat{{flex:1;min-width:140px;background:#f8fafc;border-radius:8px;padding:16px}}
.stat-label{{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:#6b7280;margin-bottom:6px}}
.stat-value{{font-size:26px;font-weight:700}}
table{{width:100%;border-collapse:collapse;font-size:14px}}th{{padding:10px 12px;text-align:left;font-weight:600;background:#f3f4f6}}
.btn{{display:inline-block;background:#1e40af;color:white;padding:12px 24px;border-radius:8px;text-decoration:none;font-weight:600}}</style>
</head><body><div style="max-width:900px;margin:0 auto;">
<div class="card" style="background:linear-gradient(135deg,#1e40af,#3b82f6);color:white;margin-bottom:24px;">
  <h1 style="font-size:22px;font-weight:700;margin-bottom:4px;">📊 Amazon Ads — Panel de Control</h1>
  <p style="opacity:.85;">Los Personajes Que Te Habitan · B0FNL4HXKX · {date.today()}</p>
</div>
<div class="card"><h2>Presupuesto del Mes</h2><div class="grid">
  <div class="stat"><div class="stat-label">Gastado</div><div class="stat-value" style="color:{budget_color};">€{month_spend:.2f}</div></div>
  <div class="stat"><div class="stat-label">Máximo</div><div class="stat-value">€{monthly_max:.0f}</div></div>
  <div class="stat"><div class="stat-label">Restante</div><div class="stat-value" style="color:{budget_color};">€{monthly_max-month_spend:.2f}</div></div>
  <div class="stat"><div class="stat-label">% Consumido</div><div class="stat-value" style="color:{budget_color};">{budget_pct:.0f}%</div></div>
</div>
<div style="margin-top:16px;background:#e5e7eb;border-radius:4px;height:8px;overflow:hidden;">
  <div style="height:100%;background:{budget_color};width:{min(budget_pct,100):.0f}%;"></div>
</div></div>
<div class="card"><h2>Campañas</h2>
  <table><thead><tr><th>Campaña</th><th>Estado</th><th>Estrategia</th></tr></thead>
  <tbody>{camps_html}</tbody></table>
</div>
<div class="card"><h2>ASINs en Período de Aprendizaje</h2>
  <div style="display:flex;flex-wrap:wrap;gap:8px;">{learning_html}</div>
</div>
<div class="card"><h2>ASINs Añadidos Recientemente</h2>
  {"<table><thead><tr><th>ASIN</th><th>Campaña</th><th>Fecha</th></tr></thead><tbody>"+recent_html+"</tbody></table>" if recent_changes else "<p style='color:#6b7280;'>Ninguno todavía.</p>"}
</div>
<div class="card"><h2>Ejecutar Optimización Manual</h2>
  <p style="color:#6b7280;margin-bottom:12px;">Lanza el optimizador ahora sin esperar al cron de las 08:00.</p>
  <a class="btn" href="/api/optimize?key={key}">▶ Ejecutar Ahora</a>
</div>
<div class="card" style="background:#fffbeb;border:1px solid #fde68a;"><h2>⚙️ Ajustar métricas</h2>
  <p style="font-size:14px;line-height:1.7;">Edita <code style="background:#fef3c7;padding:2px 6px;border-radius:4px;">config.json</code> en GitHub. Los cambios se despliegan automáticamente.</p>
</div>
</div></body></html>"""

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
