# Amazon Ads Optimizer — Instrucciones de Puesta en Marcha

## LO QUE NECESITAS ANTES DE EMPEZAR

1. Cuenta Vercel (ya la tienes)
2. Cuenta SendGrid gratuita → https://sendgrid.com (plan Free = 100 emails/día gratis)
3. 15 minutos

---

## PASO 1 — Obtener el Refresh Token de Amazon Ads (5 min)

El Refresh Token es la "llave permanente" que da acceso a tu cuenta de Amazon Ads.

```bash
cd amazon-ads-optimizer
pip install -r requirements.txt

# Copia el .env de ejemplo y rellénalo
cp .env.example .env
```

Edita `.env` y pon SOLO estas dos líneas por ahora:
```
AMAZON_ADS_CLIENT_ID=amzn1.application-oa2-client.dd115ba872c94521bacd7eb2dfdba408
AMAZON_ADS_CLIENT_SECRET=amzn1.oa2-cs.v1.a72485d11232f0779b59fced9d32f8123bc797e242dba097a47844805d74b25f
```

Luego ejecuta:
```bash
python -m lib.auth_helper
```

→ Se abrirá una ventana del navegador → Inicia sesión en Amazon → Autoriza
→ El script imprimirá tu **Refresh Token** → Cópialo

---

## PASO 2 — Configurar SendGrid (3 min)

1. Ve a https://sendgrid.com → Registro gratuito
2. Settings → API Keys → Create API Key → Full Access
3. Copia la key (empieza por SG.xxx...)
4. Ve a Settings → Sender Authentication → Single Sender Verification
5. Verifica pauloocaparros@gmail.com como remitente

---

## PASO 3 — Deploy a Vercel (5 min)

```bash
# Si no tienes Vercel CLI:
npm install -g vercel

# Desde la carpeta del proyecto:
cd amazon-ads-optimizer
vercel login

# Añadir variables de entorno (te preguntará el valor de cada una):
vercel env add AMAZON_ADS_CLIENT_ID
vercel env add AMAZON_ADS_CLIENT_SECRET
vercel env add AMAZON_ADS_REFRESH_TOKEN
vercel env add SENDGRID_API_KEY
vercel env add FROM_EMAIL          # pon: pauloocaparros@gmail.com
vercel env add DASHBOARD_SECRET_KEY  # invéntate una contraseña, ej: paulo2025secret

# Deploy:
vercel --prod
```

→ Vercel te dará una URL tipo: `https://amazon-ads-optimizer-xxx.vercel.app`

---

## PASO 4 — Verificar que funciona

Abre en el navegador:
```
https://tu-proyecto.vercel.app/api/status?key=TU_DASHBOARD_SECRET_KEY
```

→ Verás el panel de control con presupuesto, campañas y estado.

Para forzar una primera ejecución manual:
```
https://tu-proyecto.vercel.app/api/optimize?key=TU_DASHBOARD_SECRET_KEY
```

---

## CÓMO FUNCIONA EL DÍA A DÍA

### El sistema te escribe a ti
Cada día a las **08:00 (España)** recibes un email con:
- Gasto y ventas del día anterior
- ACOS y ROAS de cada campaña
- Lista de cambios automáticos realizados (pujas subidas/bajadas, ASINs pausados)
- ASINs nuevos añadidos (si los hay)

### Tú te comunicas con el sistema editando config.json
No hay que escribir código. Solo editas `config.json` y haces `vercel --prod`.

Ejemplos de lo que puedes cambiar:
| Qué quieres cambiar | Dónde en config.json |
|---|---|
| Objetivo ACOS de 35% a 25% | `objetivos.acos_maximo` → 0.25 |
| Más agresivo en fin de semana | `estacionalidad.boost_fin_de_semana_pct` → 0.10 |
| Pausar ASINs antes (con 10 clics) | `reglas_clicks.clicks_para_pausar_asin` → 10 |
| Subir presupuesto mensual | `presupuesto.mensual_max_eur` → 150 |
| Puja inicial de ASINs nuevos | `asins_nuevos.puja_inicial_eur` → 0.30 |

### Forzar una acción manual
Accede a tu panel:
```
https://tu-proyecto.vercel.app?key=TU_SECRET_KEY
```
Y pulsa el botón "Ejecutar Optimización Ahora".

---

## CONTROL DEL CRON JOB

El cron está configurado en `vercel.json`:
```json
"schedule": "0 6 * * *"   ← 06:00 UTC = 08:00 España (verano)
```

Para verlo en Vercel: Dashboard → tu proyecto → Settings → Crons

---

## ESTRUCTURA DE ARCHIVOS

```
amazon-ads-optimizer/
├── config.json          ← AQUÍ AJUSTAS MÉTRICAS Y REGLAS
├── vercel.json          ← Configuración Vercel + cron
├── requirements.txt
├── api/
│   ├── optimize.py      ← Función principal (cron la ejecuta)
│   └── status.py        ← Panel de control web
└── lib/
    ├── amazon_ads_client.py  ← Conexión con Amazon API
    ├── optimizer.py          ← Lógica de optimización
    ├── database.py           ← Historial y caché
    ├── notifier.py           ← Emails
    └── auth_helper.py        ← Obtener Refresh Token (solo 1 vez)
```
