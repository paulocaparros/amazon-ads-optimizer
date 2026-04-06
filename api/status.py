"""
Vercel Serverless Function — /api/status
Panel de control web. Accesible en:
  https://tu-proyecto.vercel.app/api/status?key=TU_SECRET_KEY

Desde aquí puedes:
  - Ver métricas actuales
  - Forzar una optimización manual
  - Ver los últimos cambios
  - Ver el estado del presupuesto del mes
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from lib.database import Database

SECRET_KEY = os.environ.get("DASHBOARD_SECRET_KEY", "")


def _load_config():
    config_path = Path(__file__).parent.parent / "config.json"
    if config_path.exists():
        with open(config_path) as f:
            return json.load(f)
    return {}


def handler(request, response):
    # Simple auth via query param
    key = (request.query or {}).get("key", "")
    if SECRET_KEY and key != SECRET_KEY:
        response.status_code = 401
        response.headers["Content-Type"] = "text/html"
        response.body = "<h1>401 — Acceso denegado</h1><p>Añade ?key=TU_SECRET_KEY a la URL.</p>"
        return response

    db = Database()
    config = _load_config()
    month_spend = db.get_month_spend()
    monthly_max = config.get("presupuesto", {}).get("mensual_max_eur", 120)
    budget_pct = (month_spend / monthly_max * 100) if monthly_max > 0 else 0
    learning_asins = list(db.get_learning_asins())
    meta = db._meta

    budget_color = "#16a34a" if budget_pct < 70 else "#ca8a04" if budget_pct < 90 else "#dc2626"

    recent_changes = meta.get("added_asins", [])[-10:][::-1]
    recent_html = ""
    for a in recent_changes:
        recent_html += f"""
        <tr>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;font-family:monospace;">{a['asin']}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;">{a['campaign']}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;color:#6b7280;">{a['added_date']}</td>
        </tr>"""

    learning_html = "".join(
        f'<span style="background:#dbeafe;color:#1e40af;padding:4px 8px;border-radius:4px;font-family:monospace;font-size:13px;margin:4px;">{a}</span>'
        for a in learning_asins
    ) or "<em style='color:#6b7280;'>Ninguno actualmente.</em>"

    campaigns_html = ""
    for key_id, camp in config.get("campanas", {}).items():
        estado = camp.get("estado_deseado", "—")
        estrategia = camp.get("estrategia", "—")
        color = "#16a34a" if estado == "enabled" else "#dc2626"
        campaigns_html += f"""
        <tr>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;">{camp['nombre']}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;color:{color};font-weight:600;">{estado}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;">{estrategia}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Amazon Ads — Panel de Control</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: system-ui,-apple-system,sans-serif; background:#f9fafb; color:#111827; padding:24px; }}
    .card {{ background:white; border-radius:12px; padding:24px; margin-bottom:20px; box-shadow:0 1px 3px rgba(0,0,0,.08); }}
    h1 {{ font-size:22px; font-weight:700; margin-bottom:4px; }}
    h2 {{ font-size:16px; font-weight:600; margin-bottom:16px; color:#374151; }}
    .badge {{ display:inline-block; padding:2px 10px; border-radius:20px; font-size:12px; font-weight:600; }}
    table {{ width:100%; border-collapse:collapse; font-size:14px; }}
    th {{ padding:10px 12px; text-align:left; font-weight:600; background:#f3f4f6; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:16px; }}
    .stat {{ background:#f8fafc; border-radius:8px; padding:16px; }}
    .stat-label {{ font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:#6b7280; margin-bottom:6px; }}
    .stat-value {{ font-size:26px; font-weight:700; }}
    .trigger-btn {{
      display:inline-block; background:#1e40af; color:white; padding:12px 24px;
      border-radius:8px; text-decoration:none; font-weight:600; margin-top:8px;
      cursor:pointer; border:none; font-size:15px;
    }}
    .trigger-btn:hover {{ background:#1d4ed8; }}
  </style>
</head>
<body>
  <div style="max-width:900px;margin:0 auto;">

    <div class="card" style="background:linear-gradient(135deg,#1e40af,#3b82f6);color:white;margin-bottom:24px;">
      <h1>📊 Amazon Ads — Panel de Control</h1>
      <p style="opacity:.85;margin-top:4px;">Los Personajes Que Te Habitan · ASIN: B0FNL4HXKX · {date.today()}</p>
    </div>

    <div class="card">
      <h2>Presupuesto del Mes</h2>
      <div class="grid">
        <div class="stat">
          <div class="stat-label">Gastado este mes</div>
          <div class="stat-value" style="color:{budget_color};">€{month_spend:.2f}</div>
        </div>
        <div class="stat">
          <div class="stat-label">Presupuesto máximo</div>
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
        <div style="height:100%;background:{budget_color};width:{min(budget_pct,100):.0f}%;transition:width .3s;"></div>
      </div>
    </div>

    <div class="card">
      <h2>Campañas Configuradas</h2>
      <table>
        <thead><tr>
          <th>Campaña</th>
          <th>Estado</th>
          <th>Estrategia</th>
        </tr></thead>
        <tbody>{campaigns_html}</tbody>
      </table>
    </div>

    <div class="card">
      <h2>ASINs en Período de Aprendizaje (sin optimizar)</h2>
      <div style="display:flex;flex-wrap:wrap;gap:8px;">{learning_html}</div>
    </div>

    <div class="card">
      <h2>ASINs Añadidos Recientemente</h2>
      {"<table><thead><tr><th>ASIN</th><th>Campaña</th><th>Fecha</th></tr></thead><tbody>" + recent_html + "</tbody></table>" if recent_changes else "<p style='color:#6b7280;'>Ninguno todavía.</p>"}
    </div>

    <div class="card">
      <h2>Forzar Optimización Manual</h2>
      <p style="color:#6b7280;margin-bottom:12px;">Ejecuta el optimizador ahora sin esperar al cron de las 08:00.</p>
      <a class="trigger-btn" href="/api/optimize?key={key}">▶ Ejecutar Optimización Ahora</a>
    </div>

    <div class="card" style="background:#fffbeb;border:1px solid #fde68a;">
      <h2>⚙️ Cómo ajustar métricas</h2>
      <p style="font-size:14px;line-height:1.7;color:#374151;">
        Edita el archivo <code style="background:#fef3c7;padding:2px 6px;border-radius:4px;">config.json</code> en la raíz del proyecto y haz redeploy con <code>vercel --prod</code>.<br><br>
        Puedes cambiar: objetivos ACOS/ROAS, presupuesto, reglas de clics, pujas de ASINs nuevos, boost de estacionalidad, y más.
      </p>
    </div>

  </div>
</body>
</html>"""

    response.status_code = 200
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    response.body = html
    return response
