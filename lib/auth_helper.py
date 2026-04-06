"""
Amazon Ads OAuth2 helper.
Run this script ONCE locally to obtain the Refresh Token.
After obtaining it, store it as the AMAZON_ADS_REFRESH_TOKEN env var.

Usage:
    python -m lib.auth_helper
"""

import os
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import requests

CLIENT_ID = os.environ.get("AMAZON_ADS_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("AMAZON_ADS_CLIENT_SECRET", "")
REDIRECT_URI = "http://localhost:8080/callback"
AUTH_URL = "https://www.amazon.com/ap/oa"
TOKEN_URL = "https://api.amazon.com/auth/o2/token"

_auth_code: str = ""


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        global _auth_code
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        if "code" in params:
            _auth_code = params["code"][0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<h1>Autorizacion completada. Puedes cerrar esta ventana.</h1>")
        else:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"Error: no se encontro el codigo de autorizacion.")

    def log_message(self, *args):
        pass  # Suppress access logs


def get_authorization_url() -> str:
    params = {
        "client_id": CLIENT_ID,
        "scope": "advertising::campaign_management",
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
    }
    from urllib.parse import urlencode
    return f"{AUTH_URL}?{urlencode(params)}"


def exchange_code_for_tokens(code: str) -> dict:
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    }
    resp = requests.post(TOKEN_URL, data=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()


def run():
    if not CLIENT_ID or not CLIENT_SECRET:
        print("ERROR: Set AMAZON_ADS_CLIENT_ID and AMAZON_ADS_CLIENT_SECRET env vars first.")
        return

    auth_url = get_authorization_url()
    print("\n=== Amazon Ads OAuth2 — Obtener Refresh Token ===")
    print(f"\n1. Abre esta URL en tu navegador:\n   {auth_url}")
    print("\n2. Inicia sesión y autoriza la aplicación.")
    print("\n3. Esperando callback en http://localhost:8080/callback ...\n")
    webbrowser.open(auth_url)

    server = HTTPServer(("localhost", 8080), _CallbackHandler)
    server.handle_request()

    if not _auth_code:
        print("ERROR: No se recibió el código de autorización.")
        return

    tokens = exchange_code_for_tokens(_auth_code)
    refresh_token = tokens.get("refresh_token")
    access_token = tokens.get("access_token")

    print("\n✅ ¡Tokens obtenidos!")
    print(f"\nAccess Token  : {access_token[:30]}…")
    print(f"Refresh Token : {refresh_token}")
    print("\n→ Guarda el Refresh Token como variable de entorno:")
    print(f'   export AMAZON_ADS_REFRESH_TOKEN="{refresh_token}"')
    print("\n→ O añádelo a tu .env y a Vercel Environment Variables.")


if __name__ == "__main__":
    run()
