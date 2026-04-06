"""
Ejecuta: python3 get_token.py
1. Abre Amazon en el navegador
2. Tú haces login y autorizas
3. Captura el token automáticamente
4. Lo guarda en refresh_token.txt
"""

import os, sys, time, webbrowser, requests
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode, urlparse, parse_qs
from threading import Thread

CLIENT_ID     = "amzn1.application-oa2-client.dd115ba872c94521bacd7eb2dfdba408"
CLIENT_SECRET = "amzn1.oa2-cs.v1.a72485d11232f0779b59fced9d32f8123bc797e242dba097a47844805d74b25f"
REDIRECT_URI  = "http://localhost:9090/callback"
TOKEN_URL     = "https://api.amazon.com/auth/o2/token"
AUTH_URL      = "https://eu.account.amazon.com/ap/oa"

received_code = [None]

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        params = parse_qs(urlparse(self.path).query)
        if "code" in params:
            received_code[0] = params["code"][0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<h1 style='font-family:sans-serif;color:green;padding:40px'>Autorizado. Vuelve al terminal.</h1>")
        else:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"<h1 style='font-family:sans-serif;color:red;padding:40px'>Error: no se encontro el codigo.</h1>")
    def log_message(self, *a): pass

print("\n=== Amazon Ads — Obteniendo Refresh Token ===\n")

# Comprobar si el puerto está libre
import socket
s = socket.socket()
try:
    s.bind(("localhost", 9090))
    s.close()
except OSError:
    print("ERROR: el puerto 9090 está ocupado.")
    print("Ejecuta en otra terminal: sudo lsof -ti:9090 | xargs kill")
    sys.exit(1)

server = HTTPServer(("localhost", 9090), Handler)

def serve():
    server.handle_request()

t = Thread(target=serve, daemon=True)
t.start()

auth_url = (AUTH_URL + "?" + urlencode({
    "client_id": CLIENT_ID,
    "scope": "advertising::campaign_management",
    "response_type": "code",
    "redirect_uri": REDIRECT_URI,
}))

print("Abriendo Amazon en el navegador...")
print(f"\nSi no se abre solo, ve a esta URL:\n{auth_url}\n")
webbrowser.open(auth_url)
print("Esperando que autorices en el navegador", end="", flush=True)

for _ in range(120):
    if received_code[0]:
        break
    time.sleep(1)
    print(".", end="", flush=True)

if not received_code[0]:
    print("\n\nTiempo agotado. Vuelve a intentarlo.")
    sys.exit(1)

print(f"\n\nCódigo recibido. Obteniendo tokens...")

resp = requests.post(TOKEN_URL, data={
    "grant_type": "authorization_code",
    "code": received_code[0],
    "redirect_uri": REDIRECT_URI,
    "client_id": CLIENT_ID,
    "client_secret": CLIENT_SECRET,
}, timeout=30)

if resp.status_code != 200:
    print(f"Error de Amazon: {resp.status_code} — {resp.text}")
    sys.exit(1)

tokens = resp.json()
rt = tokens.get("refresh_token")

if not rt:
    print(f"Respuesta inesperada: {tokens}")
    sys.exit(1)

with open("refresh_token.txt", "w") as f:
    f.write(rt)

print("\n" + "="*50)
print("REFRESH TOKEN GUARDADO en refresh_token.txt")
print("="*50)
print(f"\n{rt}\n")
print("Cópialo y dáselo a Claude.")
