"""
Claude-powered executor: loads campaign data, runs Claude AI analysis,
applies decisions to Amazon Ads, and sends a detailed email report.
"""

import gzip
import json
import logging
import os
import smtplib
import ssl
from datetime import date, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from .amazon_ads_client import AmazonAdsClient
from .claude_decision_maker import ClaudeDecisionMaker
from .database import Database

logger = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("DATA_DIR", "/tmp/amazon-ads-data"))
ANALYSIS_FILE = DATA_DIR / "claude_last_analysis.json"

REPORT_EMAIL = os.environ.get("REPORT_EMAIL", "pauloocaparros@gmail.com")
GMAIL_USER = os.environ.get("GMAIL_USER", "pauloocaparros@gmail.com")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")


def _load_config() -> Dict:
    config_path = Path(__file__).parent.parent / "config.json"
    if config_path.exists():
        with open(config_path) as f:
            return json.load(f)
    return {}


class ClaudeExecutor:
    def __init__(self, client: AmazonAdsClient, db: Database):
        self.client = client
        self.db = db
        self.today = date.today()
        self.config = _load_config()
        self.changes: List[Dict] = []
        self.analysis_result: Dict = {}

    # ── Public entry point ────────────────────────────────────────────────────

    def run(self):
        """Load data, get Claude's decisions, apply them."""
        logger.info("=== Iniciando optimización con Claude AI ===")

        campaign_data = self._load_campaign_summary(days=14)
        keyword_data = self._load_keyword_data(days=14)
        target_data = self._load_target_data(days=14)
        budget_info = self._get_budget_info()

        decision_maker = ClaudeDecisionMaker()
        self.analysis_result = decision_maker.analyze(
            campaign_data=campaign_data,
            keyword_data=keyword_data,
            target_data=target_data,
            budget_info=budget_info,
            config=self.config,
        )

        self._execute_decisions(self.analysis_result.get("decisions", []))
        self._save_analysis()
        self._send_email(campaign_data)

        logger.info(
            "=== Optimización Claude completa. %d cambios aplicados ===",
            len(self.changes),
        )

    def get_summary(self) -> Dict:
        return {
            "date": str(self.today),
            "analysis_summary": self.analysis_result.get("analysis_summary", ""),
            "recommendations": self.analysis_result.get("recommendations", []),
            "decisions_count": len(self.analysis_result.get("decisions", [])),
            "changes_applied": self.changes,
        }

    # ── Data loading ──────────────────────────────────────────────────────────

    def _fetch_raw(self, report_type: str, days: int) -> pd.DataFrame:
        frames = []
        for i in range(1, days + 1):
            d_key = (self.today - timedelta(days=i)).strftime("%Y%m%d")
            d_api = (self.today - timedelta(days=i)).strftime("%Y-%m-%d")
            cached = self.db.get_report(report_type, d_key)
            if cached is not None:
                frames.append(cached)
                continue
            try:
                if report_type == "keyword":
                    raw = self.client.get_keyword_report(d_api, d_api)
                elif report_type == "target":
                    raw = self.client.get_target_report(d_api, d_api)
                elif report_type == "campaign":
                    raw = self.client.get_campaign_report(d_api, d_api)
                else:
                    continue
                df = pd.read_json(BytesIO(gzip.decompress(raw)))
                self.db.save_report(report_type, d_key, df)
                frames.append(df)
            except Exception as exc:
                logger.warning("No se pudo cargar %s para %s: %s", report_type, d_key, exc)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    @staticmethod
    def _col(df: pd.DataFrame, *names: str) -> str:
        """Return first column name that exists in the dataframe."""
        for n in names:
            if n in df.columns:
                return n
        return names[0]

    def _load_campaign_summary(self, days: int) -> List[Dict]:
        df = self._fetch_raw("campaign", days)
        if df.empty:
            return []
        sales_col = self._col(df, "sales14d", "attributedSales14d")
        purchases_col = self._col(df, "purchases14d", "attributedConversions14d")
        agg = (
            df.groupby("campaignName")
            .agg(
                impressions=("impressions", "sum"),
                clicks=("clicks", "sum"),
                cost=("cost", "sum"),
                sales=(sales_col, "sum"),
                purchases=(purchases_col, "sum"),
            )
            .reset_index()
        )
        result = []
        for _, row in agg.iterrows():
            cost = float(row["cost"])
            sales = float(row["sales"])
            result.append({
                "nombre": row["campaignName"],
                "impresiones": int(row["impressions"]),
                "clicks": int(row["clicks"]),
                "gasto_eur": round(cost, 2),
                "ventas_eur": round(sales, 2),
                "conversiones": int(row["purchases"]),
                "acos_pct": round(cost / sales * 100, 1) if sales > 0 else None,
                "roas": round(sales / cost, 2) if cost > 0 else None,
            })
        return sorted(result, key=lambda x: x["gasto_eur"], reverse=True)

    def _load_keyword_data(self, days: int) -> List[Dict]:
        df = self._fetch_raw("keyword", days)
        if df.empty:
            return []
        try:
            keywords_api = {str(k["keywordId"]): k for k in self.client.list_keywords()}
        except Exception:
            keywords_api = {}

        sales_col = self._col(df, "sales14d", "attributedSales14d")
        purchases_col = self._col(df, "purchases14d", "attributedConversions14d")
        agg = (
            df.groupby("keywordId")
            .agg(
                keyword=("keywordText", "first"),
                match_type=("matchType", "first"),
                impressions=("impressions", "sum"),
                clicks=("clicks", "sum"),
                cost=("cost", "sum"),
                sales=(sales_col, "sum"),
                purchases=(purchases_col, "sum"),
            )
            .reset_index()
        )
        result = []
        for _, row in agg.iterrows():
            kid = str(int(row["keywordId"]))
            cost = float(row["cost"])
            sales = float(row["sales"])
            kw = keywords_api.get(kid, {})
            result.append({
                "keywordId": kid,
                "keyword": row["keyword"],
                "match_type": row.get("match_type", ""),
                "puja_actual_eur": round(float(kw["bid"]), 2) if kw.get("bid") else None,
                "estado": kw.get("state", "unknown"),
                "impresiones_14d": int(row["impressions"]),
                "clicks_14d": int(row["clicks"]),
                "gasto_eur_14d": round(cost, 2),
                "ventas_eur_14d": round(sales, 2),
                "conversiones_14d": int(row["purchases"]),
                "acos_pct": round(cost / sales * 100, 1) if sales > 0 else None,
                "roas": round(sales / cost, 2) if cost > 0 else None,
            })
        return sorted(result, key=lambda x: x["gasto_eur_14d"], reverse=True)

    def _load_target_data(self, days: int) -> List[Dict]:
        df = self._fetch_raw("target", days)
        if df.empty:
            return []
        try:
            targets_api = {str(t["targetId"]): t for t in self.client.list_targets()}
        except Exception:
            targets_api = {}

        learning_asins = self.db.get_learning_asins()
        sales_col = self._col(df, "sales14d", "attributedSales14d")
        purchases_col = self._col(df, "purchases14d", "attributedConversions14d")
        agg = (
            df.groupby("targetId")
            .agg(
                targeting=("targetingText", "first"),
                impressions=("impressions", "sum"),
                clicks=("clicks", "sum"),
                cost=("cost", "sum"),
                sales=(sales_col, "sum"),
                purchases=(purchases_col, "sum"),
            )
            .reset_index()
        )
        result = []
        for _, row in agg.iterrows():
            tid = str(int(row["targetId"]))
            cost = float(row["cost"])
            sales = float(row["sales"])
            t = targets_api.get(tid, {})
            targeting_text = row["targeting"]
            result.append({
                "targetId": tid,
                "asin_o_categoria": targeting_text,
                "en_aprendizaje": targeting_text in learning_asins,
                "puja_actual_eur": round(float(t["bid"]), 2) if t.get("bid") else None,
                "estado": t.get("state", "unknown"),
                "impresiones_14d": int(row["impressions"]),
                "clicks_14d": int(row["clicks"]),
                "gasto_eur_14d": round(cost, 2),
                "ventas_eur_14d": round(sales, 2),
                "conversiones_14d": int(row["purchases"]),
                "acos_pct": round(cost / sales * 100, 1) if sales > 0 else None,
                "roas": round(sales / cost, 2) if cost > 0 else None,
            })
        return sorted(result, key=lambda x: x["gasto_eur_14d"], reverse=True)

    def _get_budget_info(self) -> Dict:
        pres = self.config.get("presupuesto", {})
        monthly_max = pres.get("mensual_max_eur", 120.0)
        month_spend = self.db.get_month_spend()
        return {
            "mensual_max_eur": monthly_max,
            "gastado_este_mes_eur": round(month_spend, 2),
            "restante_este_mes_eur": round(monthly_max - month_spend, 2),
            "diario_eur": pres.get("diario_eur", 10.0),
            "pct_consumido": round(month_spend / monthly_max * 100, 1) if monthly_max > 0 else 0,
        }

    # ── Decision execution ────────────────────────────────────────────────────

    def _execute_decisions(self, decisions: List[Dict]):
        learning_asins = self.db.get_learning_asins()
        keyword_updates: List[Dict] = []
        target_updates: List[Dict] = []

        for dec in decisions:
            action = dec.get("action")
            entity_type = dec.get("entity_type")
            entity_id = str(dec.get("entity_id", ""))
            entity_name = dec.get("entity_name", "")
            new_bid = dec.get("new_bid")
            reason = dec.get("reason", "")

            if entity_type == "target" and entity_name in learning_asins:
                logger.info("Saltando %s — en período de aprendizaje.", entity_name)
                continue

            if entity_type == "keyword":
                if action in ("raise_bid", "lower_bid") and new_bid:
                    keyword_updates.append({"keywordId": entity_id, "bid": new_bid})
                    self.changes.append({
                        "type": "keyword_bid_update",
                        "keyword": entity_name,
                        "action": action,
                        "new_bid": new_bid,
                        "reason": reason,
                    })
                elif action == "pause":
                    keyword_updates.append({"keywordId": entity_id, "state": "paused"})
                    self.changes.append({
                        "type": "keyword_paused",
                        "keyword": entity_name,
                        "reason": reason,
                    })

            elif entity_type == "target":
                if action in ("raise_bid", "lower_bid") and new_bid:
                    target_updates.append({"targetId": entity_id, "bid": new_bid})
                    self.changes.append({
                        "type": "target_bid_update",
                        "asin": entity_name,
                        "action": action,
                        "new_bid": new_bid,
                        "reason": reason,
                    })
                elif action == "pause":
                    target_updates.append({"targetId": entity_id, "state": "paused"})
                    self.changes.append({
                        "type": "target_paused",
                        "asin": entity_name,
                        "reason": reason,
                    })

        for i in range(0, len(keyword_updates), 100):
            self.client.update_keywords(keyword_updates[i:i + 100])
        for i in range(0, len(target_updates), 100):
            self.client.update_targets(target_updates[i:i + 100])

        if keyword_updates:
            logger.info("Actualizados %d keywords.", len(keyword_updates))
        if target_updates:
            logger.info("Actualizados %d targets.", len(target_updates))

    # ── Analysis persistence ──────────────────────────────────────────────────

    def _save_analysis(self):
        try:
            ANALYSIS_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(ANALYSIS_FILE, "w") as f:
                json.dump(
                    {
                        "date": str(self.today),
                        "analysis_summary": self.analysis_result.get("analysis_summary", ""),
                        "recommendations": self.analysis_result.get("recommendations", []),
                        "decisions": self.analysis_result.get("decisions", []),
                        "changes_applied": self.changes,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as exc:
            logger.warning("No se pudo guardar análisis: %s", exc)

    @staticmethod
    def load_last_analysis() -> Optional[Dict]:
        try:
            if ANALYSIS_FILE.exists():
                with open(ANALYSIS_FILE) as f:
                    return json.load(f)
        except Exception:
            pass
        return None

    # ── Email ─────────────────────────────────────────────────────────────────

    def _send_email(self, campaign_data: List[Dict]):
        if not GMAIL_APP_PASSWORD:
            logger.warning("GMAIL_APP_PASSWORD no configurado — email omitido.")
            return

        analysis = self.analysis_result
        decisions = analysis.get("decisions", [])
        recommendations = analysis.get("recommendations", [])
        summary_text = analysis.get("analysis_summary", "—")

        campaign_rows = "".join(
            f"<tr>"
            f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;'>{c['nombre']}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;'>{c['impresiones']:,}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;'>{c['clicks']:,}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;'>€{c['gasto_eur']:.2f}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;'>€{c['ventas_eur']:.2f}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid #e5e7eb;text-align:right;"
            f"color:{\"#16a34a\" if (c[\"acos_pct\"] or 999) <= 40 else \"#dc2626\"};font-weight:600;'>"
            f"{'{}%'.format(c['acos_pct']) if c['acos_pct'] else '—'}</td>"
            f"</tr>"
            for c in campaign_data
        )

        decision_items = ""
        for dec in decisions:
            action_label = {
                "raise_bid": "⬆️ Subir puja",
                "lower_bid": "⬇️ Bajar puja",
                "pause": "⏸️ Pausar",
            }.get(dec.get("action", ""), dec.get("action", ""))
            entity_icon = "🔑" if dec.get("entity_type") == "keyword" else "🎯"
            new_bid_str = f" → <strong>€{dec['new_bid']:.2f}</strong>" if dec.get("new_bid") else ""
            decision_items += (
                f"<li style='margin-bottom:10px;'>"
                f"{entity_icon} <strong>{dec.get('entity_name', '—')}</strong> — {action_label}{new_bid_str}<br>"
                f"<span style='color:#6b7280;font-size:13px;'>{dec.get('reason', '')}</span>"
                f"</li>"
            )

        rec_items = "".join(
            f"<li style='margin-bottom:6px;'>{r}</li>" for r in recommendations
        )

        budget = self._get_budget_info()
        budget_color = (
            "#16a34a" if budget["pct_consumido"] < 70
            else "#ca8a04" if budget["pct_consumido"] < 90
            else "#dc2626"
        )

        html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="font-family:system-ui,-apple-system,sans-serif;max-width:700px;margin:0 auto;padding:24px;color:#374151;">
  <div style="background:linear-gradient(135deg,#4f46e5,#7c3aed);color:white;padding:24px;border-radius:12px;margin-bottom:24px;">
    <h1 style="margin:0 0 4px;font-size:22px;">🤖 Amazon Ads — Análisis Claude AI</h1>
    <p style="margin:0;opacity:.85;">Los Personajes Que Te Habitan · {self.today}</p>
  </div>

  <div style="background:#f5f3ff;border:1px solid #ddd6fe;border-radius:10px;padding:20px;margin-bottom:24px;">
    <h2 style="font-size:15px;font-weight:600;margin:0 0 10px;color:#5b21b6;">📊 Análisis de Claude</h2>
    <p style="margin:0;line-height:1.7;color:#374151;">{summary_text}</p>
  </div>

  <div style="display:flex;gap:12px;margin-bottom:24px;flex-wrap:wrap;">
    <div style="flex:1;min-width:130px;background:#eff6ff;border-radius:8px;padding:16px;">
      <div style="font-size:11px;color:#6b7280;text-transform:uppercase;">Gastado este mes</div>
      <div style="font-size:24px;font-weight:700;color:{budget_color};">€{budget['gastado_este_mes_eur']:.2f}</div>
    </div>
    <div style="flex:1;min-width:130px;background:#f0fdf4;border-radius:8px;padding:16px;">
      <div style="font-size:11px;color:#6b7280;text-transform:uppercase;">Restante mes</div>
      <div style="font-size:24px;font-weight:700;color:{budget_color};">€{budget['restante_este_mes_eur']:.2f}</div>
    </div>
    <div style="flex:1;min-width:130px;background:#faf5ff;border-radius:8px;padding:16px;">
      <div style="font-size:11px;color:#6b7280;text-transform:uppercase;">Decisiones IA</div>
      <div style="font-size:24px;font-weight:700;color:#7c3aed;">{len(decisions)}</div>
    </div>
    <div style="flex:1;min-width:130px;background:#fefce8;border-radius:8px;padding:16px;">
      <div style="font-size:11px;color:#6b7280;text-transform:uppercase;">Cambios aplicados</div>
      <div style="font-size:24px;font-weight:700;color:#ca8a04;">{len(self.changes)}</div>
    </div>
  </div>

  <h2 style="font-size:15px;font-weight:600;margin:0 0 12px;">Rendimiento por Campaña (14 días)</h2>
  <table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:24px;">
    <thead>
      <tr style="background:#f3f4f6;">
        <th style="padding:10px 12px;text-align:left;">Campaña</th>
        <th style="padding:10px 12px;text-align:right;">Impr.</th>
        <th style="padding:10px 12px;text-align:right;">Clicks</th>
        <th style="padding:10px 12px;text-align:right;">Gasto</th>
        <th style="padding:10px 12px;text-align:right;">Ventas</th>
        <th style="padding:10px 12px;text-align:right;">ACOS</th>
      </tr>
    </thead>
    <tbody>{campaign_rows or "<tr><td colspan='6' style='padding:12px;color:#6b7280;'>Sin datos disponibles.</td></tr>"}</tbody>
  </table>

  <h2 style="font-size:15px;font-weight:600;margin:0 0 12px;">Decisiones de Claude</h2>
  {"<ul style='line-height:1.8;padding-left:20px;'>" + decision_items + "</ul>" if decision_items else "<p style='color:#6b7280;'>No se realizaron cambios — todo está dentro de los objetivos.</p>"}

  <h2 style="font-size:15px;font-weight:600;margin:24px 0 12px;">Recomendaciones Estratégicas</h2>
  {"<ul style='line-height:1.8;padding-left:20px;color:#374151;'>" + rec_items + "</ul>" if rec_items else "<p style='color:#6b7280;'>Sin recomendaciones adicionales.</p>"}

  <div style="margin-top:32px;padding-top:16px;border-top:1px solid #e5e7eb;font-size:12px;color:#9ca3af;text-align:center;">
    Amazon Ads Optimizer · Claude AI · ASIN: B0FNL4HXKX · Objetivo ACOS: 30–40%
  </div>
</body>
</html>"""

        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = f"🤖 Claude Ads {self.today} — {len(decisions)} decisiones, {len(self.changes)} cambios"
            msg["From"] = GMAIL_USER
            msg["To"] = REPORT_EMAIL
            msg.attach(MIMEText(html, "html", "utf-8"))
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx) as server:
                server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
                server.sendmail(GMAIL_USER, REPORT_EMAIL, msg.as_string())
            logger.info("Email Claude enviado a %s", REPORT_EMAIL)
        except Exception as exc:
            logger.error("Error enviando email Claude: %s", exc)
