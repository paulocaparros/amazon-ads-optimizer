"""
Amazon Ads OAuth2 — obtiene el Refresh Token.
Flujo manual: abre el navegador, el usuario autoriza,
y pega el código que aparece en la URL de retorno.
"""

import os
import webbrowser
from urllib.parse import urlencode, urlparse, parse_qs

import requests

CLIENT_ID = os.environ.get("AMAZON_ADS_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("AMAZON_ADS_CLIENT_SECRET", "")

# Usamos el redirect URI de "out-of-band" — no necesita servidor local
# y no necesita estar registrado en ningún sitio
REDIRECT_URI = "https://amazon-ads-auth.vercel.app/callback"

# Si el anterior no funciona, también probamos con este
REDIRECT_URI_FALLBACK = "http://localhost:9090/callback"

TOKEN_URL = "https://api.amazon.com/auth/o2/token"

# Amazon EU (España usa el endpoint europeo)
AUTH_URL_EU = "https://eu.account.amazon.com/ap/oa"
AUTH_URL_US = "https://www.amazon.com/ap/oa"


def get_auth_url(redirect_uri: str, use_eu: bool = True) -> str:
    base = AUTH_URL_EU if use_eu else AUTH_URL_US
    params = {
        "client_id": CLIENT_ID,
        "scope": "advertising::campaign_management",
        "response_type": "code",
        "redirect_uri": redirect_uri,
    }
    return f"{base}?{urlencode(params)}"


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict:
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    }
    resp = requests.post(TOKEN_URL, data=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()


def run():
    if not CLIENT_ID or not CLIENT_SECRET:
        print("ERROR: Faltan AMAZON_ADS_CLIENT_ID o AMAZON_ADS_CLIENT_SECRET.")
        return

    print("\n" + "="*60)
    print("  Amazon Ads — Obtener Refresh Token")
    print("="*60)
    print("\nVoy a abrir Amazon en tu navegador.")
    print("Inicia sesión con pauloocaparros@gmail.com y autoriza la app.\n")
    print("Después Amazon te redirigirá a una página.")
    print("Copia TODA la URL de esa página y pégala aquí.\n")

    # Intentamos primero con EU, con el redirect_uri que necesita estar registrado
    # Si falla mostramos instrucciones para el método manual
    redirect_uri = REDIRECT_URI_FALLBACK
    auth_url = get_auth_url(redirect_uri, use_eu=True)

    print(f"URL de autorización:\n{auth_url}\n")
    webbrowser.open(auth_url)

    print("\nCuando Amazon te redirija (aunque sea a una página de error),")
    print("copia la URL completa de la barra del navegador.")
    print("Debería contener '?code=...' en la URL.\n")

    raw_input = input("Pega aquí la URL completa (o solo el código después de 'code='): ").strip()

    # Extraer código de la URL si pegaron la URL completa
    code = raw_input
    if "code=" in raw_input:
        parsed = urlparse(raw_input)
        params = parse_qs(parsed.query)
        if "code" in params:
            code = params["code"][0]
        else:
            # Intentar extraer manualmente
            for part in raw_input.split("&"):
                if part.startswith("code=") or "?code=" in part:
                    code = part.split("code=")[-1].split("&")[0]
                    break

    if not code or len(code) < 10:
        print(f"\nERROR: No se pudo extraer el código. Recibido: '{code}'")
        return

    print(f"\nCódigo obtenido: {code[:20]}...")
    print("Intercambiando por tokens...")

    try:
        tokens = exchange_code_for_tokens(code, redirect_uri)
    except Exception as e:
        print(f"\nERROR al obtener tokens: {e}")
        print("\nPrueba registrando el redirect URI en:")
        print("https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html")
        print(f"Añade esta URL como 'Allowed Return URLs': {redirect_uri}")
        return

    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        print(f"\nRespuesta de Amazon: {tokens}")
        return

    print("\n" + "="*60)
    print("✅ ¡REFRESH TOKEN OBTENIDO!")
    print("="*60)
    print(f"\nREFRESH TOKEN:\n{refresh_token}")
    print("\n→ Copia este token y dáselo a Claude.")
    print("="*60)


if __name__ == "__main__":
    run()
