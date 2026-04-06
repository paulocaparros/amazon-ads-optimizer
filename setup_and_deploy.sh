#!/usr/bin/env bash
# ─── Amazon Ads Optimizer — Setup & Deploy ───────────────────────────────────
# Run this script step by step. Each section is labeled.
set -e

echo ""
echo "══════════════════════════════════════════════════════════"
echo "  Amazon Ads Optimizer — Setup & Deploy"
echo "══════════════════════════════════════════════════════════"

# ── PASO 1: Instalar dependencias locales ─────────────────────────────────────
echo ""
echo "▶ Paso 1: Instalando dependencias Python..."
pip install -r requirements.txt

# ── PASO 2: Obtener Refresh Token (solo la primera vez) ───────────────────────
echo ""
echo "▶ Paso 2: Obteniendo Refresh Token de Amazon Ads..."
echo "   Asegúrate de tener AMAZON_ADS_CLIENT_ID y AMAZON_ADS_CLIENT_SECRET en tu .env"
echo ""
echo "   Ejecuta manualmente cuando estés listo:"
echo "   python -m lib.auth_helper"
echo ""
echo "   (Presiona ENTER para continuar si ya tienes el token...)"
read -r

# ── PASO 3: Probar localmente ─────────────────────────────────────────────────
echo ""
echo "▶ Paso 3: Prueba local (requiere .env configurado)..."
echo "   python api/optimize.py"
echo ""
echo "   (Presiona ENTER para continuar al deploy...)"
read -r

# ── PASO 4: Deploy a Vercel ───────────────────────────────────────────────────
echo ""
echo "▶ Paso 4: Configurando variables de entorno en Vercel..."

# Install Vercel CLI if needed
if ! command -v vercel &> /dev/null; then
    echo "   Instalando Vercel CLI..."
    npm install -g vercel
fi

echo "   Añade estas variables en Vercel (o usa los comandos de abajo):"
echo ""
echo "   vercel env add AMAZON_ADS_CLIENT_ID"
echo "   vercel env add AMAZON_ADS_CLIENT_SECRET"
echo "   vercel env add AMAZON_ADS_REFRESH_TOKEN"
echo "   vercel env add AMAZON_ADS_PROFILE_ID     # opcional, auto-detectado"
echo "   vercel env add SENDGRID_API_KEY"
echo "   vercel env add FROM_EMAIL"
echo ""
echo "   O desde el dashboard: https://vercel.com/tu-proyecto/settings/environment-variables"
echo ""

# Deploy
echo "▶ Desplegando en Vercel..."
vercel --prod

echo ""
echo "══════════════════════════════════════════════════════════"
echo "  ✅ Deploy completado."
echo ""
echo "  El cron job se ejecutará todos los días a las 06:00 UTC"
echo "  (08:00 hora España en verano, 07:00 en invierno)."
echo ""
echo "  Verifica en: https://vercel.com/tu-proyecto/settings/crons"
echo "══════════════════════════════════════════════════════════"
