"""
Email notifier usando Gmail SMTP.
No requiere SendGrid ni cuentas externas.
Solo necesita una App Password de Gmail.
"""

import logging
import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Dict, List

logger = logging.getLogger(__name__)

REPORT_EMAIL = os.environ.get("REPORT_EMAIL", "pauloocaparros@gmail.com")
GMAIL_USER = os.environ.get("GMAIL_USER", "pauloocaparros@gmail.com")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")


def _send_gmail(subject: str, html: str, to_email: str = REPORT_EMAIL) -> bool:
    if not GMAIL_APP_PASSWORD:
        logger.warning("GMAIL_APP_PASSWORD no configurado — email omitido.")
        return False
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = GMAIL_USER
        msg["To"] = to_email
        msg.attach(MIMEText(html, "html", "utf-8"))

        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx) as server:
            server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
            server.sendmail(GMAIL_USER, to_email, msg.as_string())
        logger.info("Email enviado a %s", to_email)
        return True
    except Exception as exc:
        logger.error("Error enviando email: %s", exc)
        return False


# ────────────────────────────────────────────────────────────────────────────
# HTML builders
# ────────────────────────────────────────────────────────────────────────────

def _campaign_table(campaigns: List[Dict]) -> str:
    if not campaigns:
        return "<p><em>No hay datos de campañas disponibles.</em></p>"
    rows = ""
    for c in campaigns:
        acos_str = f"{c['acos']}%" if c["acos"] else "—"
        roas_str = str(c["roas"]) if c["roas"] else "—"
        acos_color = ""
        if c["acos"]:
            if c["acos"] <= 40:
                acos_color = "color:#16a34a;"
            elif c["acos"] <= 55:
                acos_color = "color:#ca8a04;"
            else:
                acos_color = "color:#dc2626;"
        rows += f"""
        <tr>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;">{c['campaign']}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;">{c['impressions']:,}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;">{c['clicks']:,}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;">€{c['cost']:.2f}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;">€{c['sales']:.2f}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;{acos_color}font-weight:600;">{acos_str}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;">{roas_str}x</td>
        </tr>"""
    return f"""
    <table style="width:100%;border-collapse:collapse;font-size:14px;">
      <thead>
        <tr style="background:#f3f4f6;">
          <th style="padding:10px 12px;text-align:left;font-weight:600;">Campaña</th>
          <th style="padding:10px 12px;text-align:right;font-weight:600;">Impresiones</th>
          <th style="padding:10px 12px;text-align:right;font-weight:600;">Clics</th>
          <th style="padding:10px 12px;text-align:right;font-weight:600;">Gasto</th>
          <th style="padding:10px 12px;text-align:right;font-weight:600;">Ventas</th>
          <th style="padding:10px 12px;text-align:right;font-weight:600;">ACOS</th>
          <th style="padding:10px 12px;text-align:right;font-weight:600;">ROAS</th>
        </tr>
      </thead>
      <tbody>{rows}</tbody>
    </table>"""


def _changes_section(changes: List[Dict]) -> str:
    if not changes:
        return "<p><em>No se realizaron cambios automáticos hoy.</em></p>"
    items = ""
    for ch in changes:
        t = ch.get("type", "")
        if t == "keyword_bid_update":
            items += f"<li>🔑 <strong>{ch.get('keyword','—')}</strong>: puja {ch.get('reason','')} €{ch.get('old_bid',0):.2f} → €{ch.get('new_bid',0):.2f}</li>"
        elif t == "target_bid_update":
            items += f"<li>🎯 ASIN <strong>{ch.get('asin','—')}</strong>: puja {ch.get('reason','')} €{ch.get('old_bid',0):.2f} → €{ch.get('new_bid',0):.2f}</li>"
        elif t == "asin_paused":
            items += f"<li>⏸️ ASIN <strong>{ch.get('asin','—')}</strong> pausado: {ch.get('reason','')}</li>"
        elif t == "campaign_reactivated":
            items += f"<li>▶️ Campaña reactivada: <strong>{ch.get('name','—')}</strong></li>"
        else:
            items += f"<li>{ch}</li>"
    return f"<ul style='line-height:1.8;'>{items}</ul>"


def _new_asins_section(new_asins: List[Dict]) -> str:
    if not new_asins:
        return "<p><em>No se añadieron ASINs nuevos hoy.</em></p>"
    items = ""
    for a in new_asins:
        items += f"""
        <div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:12px;margin:8px 0;">
          <strong>ASIN:</strong> <code>{a['asin']}</code><br>
          <strong>Campaña:</strong> {a['campaign']}<br>
          <strong>Clics:</strong> {a.get('clicks','—')} &nbsp;|&nbsp; <strong>CVR:</strong> {a.get('cvr','—')}%<br>
          <a href="{a.get('amazon_link','#')}" style="color:#16a34a;">Ver en Amazon.es →</a>
        </div>"""
    return items


def _build_html(summary: Dict) -> str:
    total_acos_str = f"{summary.get('total_acos','—')}%" if summary.get("total_acos") else "—"
    month_spend = summary.get("month_spend", 0.0) or 0.0
    month_sales = summary.get("month_sales", 0.0) or 0.0
    budget_color = "#dc2626" if summary.get("budget_remaining", 999) < 20 else "#374151"

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="font-family:system-ui,-apple-system,sans-serif;max-width:700px;margin:0 auto;padding:24px;color:#374151;">
  <div style="background:linear-gradient(135deg,#1e40af,#3b82f6);color:white;padding:24px;border-radius:12px;margin-bottom:24px;">
    <h1 style="margin:0 0 4px;font-size:22px;">📊 Amazon Ads — Reporte Diario</h1>
    <p style="margin:0;opacity:.85;">Los Personajes Que Te Habitan · {summary['date']}</p>
  </div>

  <!-- HOY -->
  <h2 style="font-size:14px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:.05em;margin:0 0 10px;">HOY</h2>
  <div style="display:flex;gap:16px;margin-bottom:24px;flex-wrap:wrap;">
    <div style="flex:1;min-width:140px;background:#fef2f2;border-radius:8px;padding:16px;border-left:4px solid #ef4444;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;margin-bottom:4px;">Gastado Hoy</div>
      <div style="font-size:28px;font-weight:700;color:#dc2626;">€{summary.get('total_cost',0):.2f}</div>
    </div>
    <div style="flex:1;min-width:140px;background:#f0fdf4;border-radius:8px;padding:16px;border-left:4px solid #22c55e;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;margin-bottom:4px;">Ganado Hoy</div>
      <div style="font-size:28px;font-weight:700;color:#16a34a;">€{summary.get('total_sales',0):.2f}</div>
    </div>
    <div style="flex:1;min-width:140px;background:#fefce8;border-radius:8px;padding:16px;border-left:4px solid #eab308;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;margin-bottom:4px;">ACOS Hoy</div>
      <div style="font-size:28px;font-weight:700;color:#ca8a04;">{total_acos_str}</div>
    </div>
  </div>

  <!-- ESTE MES -->
  <h2 style="font-size:14px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:.05em;margin:0 0 10px;">ESTE MES</h2>
  <div style="display:flex;gap:16px;margin-bottom:24px;flex-wrap:wrap;">
    <div style="flex:1;min-width:140px;background:#fef2f2;border-radius:8px;padding:16px;border-left:4px solid #ef4444;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;margin-bottom:4px;">Gastado Este Mes</div>
      <div style="font-size:28px;font-weight:700;color:#dc2626;">€{month_spend:.2f}</div>
    </div>
    <div style="flex:1;min-width:140px;background:#f0fdf4;border-radius:8px;padding:16px;border-left:4px solid #22c55e;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;margin-bottom:4px;">Ganado Este Mes</div>
      <div style="font-size:28px;font-weight:700;color:#16a34a;">€{month_sales:.2f}</div>
    </div>
    <div style="flex:1;min-width:140px;background:#faf5ff;border-radius:8px;padding:16px;border-left:4px solid #a855f7;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;margin-bottom:4px;">Presupuesto Restante</div>
      <div style="font-size:28px;font-weight:700;color:{budget_color};">€{summary.get('budget_remaining',0):.2f}</div>
    </div>
  </div>
  <h2 style="font-size:16px;font-weight:600;margin:0 0 12px;">Rendimiento por Campaña</h2>
  {_campaign_table(summary.get('campaigns', []))}
  <h2 style="font-size:16px;font-weight:600;margin:24px 0 12px;">Cambios Automáticos</h2>
  {_changes_section(summary.get('changes', []))}
  <h2 style="font-size:16px;font-weight:600;margin:24px 0 12px;">🆕 ASINs Añadidos</h2>
  {_new_asins_section(summary.get('new_asins', []))}
  <div style="margin-top:32px;padding-top:16px;border-top:1px solid #e5e7eb;font-size:12px;color:#9ca3af;text-align:center;">
    Amazon Ads Optimizer · ASIN: B0FNL4HXKX · Objetivo ACOS: 30–40%
  </div>
</body>
</html>"""


def send_daily_report(summary: Dict, to_email: str = REPORT_EMAIL) -> bool:
    date_str = summary.get("date", "—")
    acos = summary.get("total_acos", "—")
    subject = f"📊 Amazon Ads {date_str} — ACOS {acos}% — Gasto €{summary.get('total_cost',0):.2f}"
    return _send_gmail(subject, _build_html(summary), to_email)


def send_new_asin_alert(new_asins: List[Dict], to_email: str = REPORT_EMAIL) -> bool:
    if not new_asins:
        return False
    items_html = _new_asins_section(new_asins)
    html = f"""<!DOCTYPE html>
<html><body style="font-family:system-ui,sans-serif;max-width:600px;margin:0 auto;padding:24px;">
  <h1 style="color:#16a34a;">🆕 Nuevos ASINs Añadidos</h1>
  <p>Se han añadido a tus campañas de Amazon Ads:</p>
  {items_html}
</body></html>"""
    return _send_gmail(
        f"🆕 {len(new_asins)} nuevo(s) ASIN(s) añadido(s)",
        html,
        to_email,
    )
