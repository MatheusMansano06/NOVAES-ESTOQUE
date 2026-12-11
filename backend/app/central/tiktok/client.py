"""Chamadas à TikTok Shop da Central. O token mora no WMS (nvs-wms-v2), que é o único a renová-lo:
aqui ele só é pedido emprestado. Renovar dos dois lados derruba a cadeia (lição da Olist)."""

import hashlib
import hmac
import json
import os
import threading
import time
import uuid

import httpx

API = "https://open-api.tiktokglobalshop.com"
_http = httpx.Client(timeout=30)
_trava = threading.Lock()
_cache: dict = {"token": None, "cipher": None, "ate": 0.0}


def _env(nome: str) -> str:
    valor = os.environ.get(nome, "").strip()
    if not valor:
        raise RuntimeError(f"TikTok não configurado: falta {nome} no ambiente")
    return valor


def assinar(path: str, params: dict, corpo: str, segredo: str) -> str:
    base = path + "".join(f"{k}{params[k]}" for k in sorted(params) if k not in ("sign", "access_token"))
    return hmac.new(segredo.encode(), (segredo + base + corpo + segredo).encode(), hashlib.sha256).hexdigest()


def _credencial() -> tuple[str, str]:
    """Token e shop_cipher vigentes, pedidos ao WMS e guardados por 30 min (o WMS renova com 1 dia de folga)."""
    with _trava:
        if _cache["token"] and time.time() < _cache["ate"]:
            return _cache["token"], _cache["cipher"]
        url = os.environ.get("WMS_URL", "https://nvs-wms-v2-production.up.railway.app").rstrip("/")
        r = _http.get(f"{url}/api/tiktok/token-interno", headers={"X-Token-Interno": _env("TIKTOK_TOKEN_INTERNO")})
        if r.status_code != 200:
            raise RuntimeError(f"WMS não entregou o token TikTok (HTTP {r.status_code}): {r.text[:200]}")
        d = r.json()
        _cache.update(token=d["access_token"], cipher=d["shop_cipher"], ate=time.time() + 1800)
        return d["access_token"], d["shop_cipher"]


def chamar(metodo: str, path: str, params: dict | None = None, corpo: dict | None = None, escrita: bool = False) -> dict:
    """Leitura repete em erro transitório; escrita nunca (repetir pode duplicar a decisão)."""
    token, cipher = _credencial()
    q = {k: str(v) for k, v in (params or {}).items() if v is not None}
    q["app_key"] = _env("TIKTOK_APP_KEY")
    if cipher:
        q["shop_cipher"] = cipher
    if escrita:
        q["idempotency_key"] = str(uuid.uuid4())
    bruto = json.dumps(corpo, separators=(",", ":")) if corpo is not None else ""
    for tentativa in range(1 if escrita else 3):
        q["timestamp"] = str(int(time.time()))
        q["sign"] = assinar(path, q, bruto, _env("TIKTOK_APP_SECRET"))
        try:
            r = _http.request(metodo, API + path, params=q, content=bruto or None,
                              headers={"x-tts-access-token": token, "content-type": "application/json"})
            resp = r.json()
        except (httpx.TransportError, ValueError) as e:
            resp = {"code": -1, "message": f"{type(e).__name__}: {e}"}
        if resp.get("code") == 0:
            return resp.get("data") or {}
        if resp.get("code") in (105001, 105002, 36004004):  # token inválido/expirado: pede de novo ao WMS
            _cache["ate"] = 0
        if escrita or tentativa == 2:
            raise RuntimeError(f"TikTok {path}: {resp.get('code')} {resp.get('message')}")
        time.sleep(2 ** tentativa)


def paginar(path: str, chave: str, corpo: dict, por_pagina: int = 50):
    params = {"page_size": por_pagina}
    while True:
        dados = chamar("POST", path, params, corpo)
        yield from dados.get(chave) or []
        if not (token := dados.get("next_page_token")):
            return
        params["page_token"] = token


def enviar_imagem(arquivo) -> dict:
    """Foto de evidência: o upload de imagem de produto devolve o uri que a recusa aceita como image_id."""
    token, cipher = _credencial()
    path = "/product/202309/images/upload"
    q = {"app_key": _env("TIKTOK_APP_KEY"), "shop_cipher": cipher, "timestamp": str(int(time.time()))}
    q["sign"] = assinar(path, q, "", _env("TIKTOK_APP_SECRET"))  # multipart: o corpo não entra na assinatura
    with open(arquivo, "rb") as f:
        resp = _http.post(API + path, params=q, headers={"x-tts-access-token": token},
                          files={"data": (os.path.basename(arquivo), f)}, data={"use_case": "MAIN_IMAGE"}, timeout=60).json()
    if resp.get("code") != 0:
        raise RuntimeError(f"TikTok upload de foto: {resp.get('code')} {resp.get('message')}")
    d = resp["data"]
    return {"image_id": d["uri"], "mime_type": f"image/{os.path.splitext(arquivo)[1].lstrip('.').lower().replace('jpg', 'jpeg') or 'jpeg'}",
            "width": d.get("width") or 0, "height": d.get("height") or 0}
