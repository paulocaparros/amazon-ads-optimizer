"""
Claude-powered decision maker for Amazon Ads optimization.
Sends campaign data to Claude API and returns structured optimization decisions.
"""

import json
import logging
import os
from datetime import date
from typing import Dict, List, Optional

import anthropic

logger = logging.getLogger(__name__)

MODEL = "claude-opus-4-6"
BOOK_ASIN = "B0FNL4HXKX"
BOOK_TITLE = "Los Personajes Que Te Habitan"

_DECISIONS_TOOL = {
    "name": "submit_optimization_decisions",
    "description": (
        "Submit structured optimization decisions for Amazon Ads campaigns. "
        "Call this once with all decisions after analyzing the campaign data."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "analysis_summary": {
                "type": "string",
                "description": "Summary of the overall campaign situation in Spanish (2-4 sentences).",
            },
            "decisions": {
                "type": "array",
                "description": "Actions to take. Include ONLY entities that need a change.",
                "items": {
                    "type": "object",
                    "properties": {
                        "entity_type": {
                            "type": "string",
                            "enum": ["keyword", "target"],
                        },
                        "entity_id": {
                            "type": "string",
                            "description": "The keywordId or targetId (as string).",
                        },
                        "entity_name": {
                            "type": "string",
                            "description": "Human-readable name: keyword text or ASIN.",
                        },
                        "action": {
                            "type": "string",
                            "enum": ["raise_bid", "lower_bid", "pause"],
                        },
                        "new_bid": {
                            "type": "number",
                            "description": "New bid in EUR. Required for raise_bid / lower_bid. Min 0.02.",
                        },
                        "reason": {
                            "type": "string",
                            "description": "Explanation in Spanish starting with 'PORQUE '.",
                        },
                    },
                    "required": ["entity_type", "entity_id", "entity_name", "action", "reason"],
                },
            },
            "recommendations": {
                "type": "array",
                "items": {"type": "string"},
                "description": "2-4 strategic recommendations for the advertiser in Spanish.",
            },
        },
        "required": ["analysis_summary", "decisions", "recommendations"],
    },
}

_SYSTEM_PROMPT = f"""Eres un experto en optimización de campañas de Amazon Ads para libros en España.

Tu objetivo es analizar el rendimiento del libro "{BOOK_TITLE}" (ASIN: {BOOK_ASIN}) y tomar decisiones inteligentes de optimización.

REGLAS DE OPTIMIZACIÓN:
- ACOS objetivo: 30–40% (por debajo de 30% → podríamos subir pujas; por encima de 40% → bajar pujas)
- ROAS objetivo: >3.0x (mínimo aceptable: 1.5x)
- Keywords con 8–13 clicks y 0 ventas → bajar puja 10–15%
- Keywords con 14+ clicks y 0 ventas → pausar
- Keywords con ROAS >3x → subir puja 5–10%
- Targets sin impresiones (<50) → pequeño aumento de puja (+€0.02–0.05) para ganar visibilidad
- NUNCA bajar una puja por debajo de €0.02
- NUNCA subir más del 20% de una vez
- Entities en período de aprendizaje: NO tocar
- Considera el presupuesto restante del mes: si queda poco, ser conservador

Al usar submit_optimization_decisions:
- Incluye SOLO los keywords/targets que necesitan cambio (omite los que están bien)
- Cada razón debe comenzar con "PORQUE " y citar datos específicos (ej. ACOS, clicks, ROAS)
- Las recomendaciones deben ser estratégicas y accionables"""


class ClaudeDecisionMaker:
    def __init__(self, api_key: Optional[str] = None):
        key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            raise ValueError("ANTHROPIC_API_KEY no está configurado.")
        self.client = anthropic.Anthropic(api_key=key)

    def analyze(
        self,
        campaign_data: List[Dict],
        keyword_data: List[Dict],
        target_data: List[Dict],
        budget_info: Dict,
        config: Dict,
    ) -> Dict:
        """
        Send campaign data to Claude and get structured optimization decisions.

        Returns:
            {
                "analysis_summary": str,
                "decisions": List[Dict],
                "recommendations": List[str],
            }
        """
        obj = config.get("objetivos", {})
        payload = {
            "fecha": str(date.today()),
            "libro": f"{BOOK_TITLE} (ASIN: {BOOK_ASIN})",
            "presupuesto": budget_info,
            "objetivos": {
                "acos_min_pct": int(obj.get("acos_minimo", 0.30) * 100),
                "acos_max_pct": int(obj.get("acos_maximo", 0.40) * 100),
                "roas_minimo": obj.get("roas_minimo", 1.5),
                "roas_objetivo": obj.get("roas_objetivo", 3.0),
            },
            "rendimiento_campanas_14d": campaign_data,
            "keywords_por_gasto": keyword_data[:50],
            "asin_targets_por_gasto": target_data[:30],
        }

        user_msg = (
            "Analiza los siguientes datos de rendimiento de las últimas 2 semanas "
            "y usa submit_optimization_decisions para indicar qué cambios realizar:\n\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)
        )

        logger.info(
            "Enviando datos a Claude (%d keywords, %d targets)...",
            len(keyword_data),
            len(target_data),
        )

        response = self.client.messages.create(
            model=MODEL,
            max_tokens=8000,
            thinking={"type": "adaptive"},
            system=_SYSTEM_PROMPT,
            tools=[_DECISIONS_TOOL],
            tool_choice={"type": "any"},
            messages=[{"role": "user", "content": user_msg}],
        )

        result = self._extract_decisions(response)
        logger.info("Claude tomó %d decisiones.", len(result.get("decisions", [])))
        return result

    def _extract_decisions(self, response) -> Dict:
        for block in response.content:
            if block.type == "tool_use" and block.name == "submit_optimization_decisions":
                data = block.input
                # Clamp bids to valid range
                for d in data.get("decisions", []):
                    if "new_bid" in d:
                        d["new_bid"] = max(round(float(d["new_bid"]), 2), 0.02)
                return data

        logger.warning("Claude no usó la herramienta de decisiones.")
        return {
            "analysis_summary": "No se pudo obtener análisis de Claude.",
            "decisions": [],
            "recommendations": [],
        }
