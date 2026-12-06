"""Identity de mentira para os testes: par RSA, servidor JWKS local e emissor de tokens RS256.

O JWKS é servido por HTTP de verdade (127.0.0.1, porta livre), então os testes passam pelo
mesmo caminho da produção (busca por URL, cache, kid) sem depender da rede.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

KID = "identity-teste-1"
ISSUER = "https://identity.portal-b2b.local"
AUDIENCE = "portal-b2b"

CHAVE_IDENTITY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CHAVE_INTRUSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk_publica(chave, kid):
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(chave.public_key()))
    jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return jwk


class ServidorJwks:
    def __init__(self):
        self.chaves = [_jwk_publica(CHAVE_IDENTITY, KID)]
        self.buscas = 0
        dono = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                dono.buscas += 1
                corpo = json.dumps({"keys": dono.chaves}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/.well-known/jwks.json"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def parar(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def token_identity(chave=CHAVE_IDENTITY, kid=KID, **mudancas) -> str:
    """Token como o Identity emite: RS256, kid no cabeçalho, tenant_id/active_scope/view_mode.
    Claim com valor None é omitida."""
    agora = int(time.time())
    claims = {"sub": "usr-3", "tenant_id": "emp-12", "active_scope": "BUYER", "view_mode": "SINGLE",
              "iss": ISSUER, "aud": AUDIENCE, "iat": agora, "exp": agora + 300}
    claims.update(mudancas)
    claims = {k: v for k, v in claims.items() if v is not None}
    pem = chave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
    return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid} if kid else None)


def pem_publica_identity() -> bytes:
    return CHAVE_IDENTITY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
