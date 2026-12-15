"""
Autenticação da API: operador/master + PIN, sessão assinada em cookie HttpOnly.

Antes a identidade vinha dos headers `x-operator-*`: o cliente dizia "sou master"
e o servidor acreditava, e qualquer pessoa na internet chamava a API sem login.
Agora toda rota /api/* exige uma sessão assinada com SESSION_SECRET (HMAC-SHA256,
só stdlib); a identidade sai dela, nunca de header.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from typing import Optional

from starlette.responses import JSONResponse

EM_PRODUCAO = bool(os.getenv("RAILWAY_ENVIRONMENT"))  # PORT existe local também: não serve de sinal

SEGREDO = os.getenv("SESSION_SECRET", "")
if not SEGREDO:
    if EM_PRODUCAO:
        raise RuntimeError("SESSION_SECRET não configurada no ambiente de produção.")
    SEGREDO = secrets.token_urlsafe(48)  # dev: cada restart desloga, aceitável localmente
_SEGREDO = SEGREDO.encode()

COOKIE = "nvs_sessao"
VALIDADE_SEGUNDOS = int(os.getenv("SESSION_TTL_SECONDS", str(12 * 3600)))
VALIDADE_MASTER = int(os.getenv("MASTER_SESSION_TTL_SECONDS", str(90 * 86400)))

# Sem PIN padrão em produção: variável ausente = ninguém entra (falha fechada).
_PIN_DEV = "" if EM_PRODUCAO else "1234"
PIN_MASTER = os.getenv("MASTER_PIN", _PIN_DEV)

# Rotas chamadas por fora (marketplaces, OAuth, Olist buscando imagem) ou antes do login.
_PUBLICAS_EXATAS = {
    ("GET", "/api/health"),
    ("GET", "/api/sessao"),
    ("POST", "/api/sessao/entrar"),
    ("POST", "/api/sessao/sair"),
    ("POST", "/api/ml/notificacoes"),  # webhook do Mercado Livre
}
_PUBLICAS_PREFIXO = (
    "/api/ml/callback", "/api/olist/callback", "/api/shopee/callback",
    "/api/shopee/webhook", "/api/imagem-quadrada/",
)


# Chave de serviço do Escritório: só lê, e só /api/agentes/*. Sem a variável, ninguém entra (falha fechada).
CHAVE_AGENTES = os.getenv("AGENTES_API_KEY", "")


def chave_de_servico_valida(chave: str) -> bool:
    return bool(CHAVE_AGENTES) and hmac.compare_digest(chave.encode(), CHAVE_AGENTES.encode())


def chave_de_agente_valida(metodo: str, caminho: str, chave: str) -> bool:
    return metodo == "GET" and caminho.startswith("/api/agentes/") and chave_de_servico_valida(chave)


# --- Bloqueio de origem (CSRF, sem PIN) ----------------------------------------------
# Sem PIN, qualquer site aberto no navegador do operador poderia mandar escrita para a API.
# Escrita em /api/* exige `X-NVS: 1` e Origin/Sec-Fetch-Site da própria casa. O cabeçalho não é
# segredo: quem barra é o preflight CORS que ele força (só o localhost de dev passa) + Origin + Sec-Fetch-Site.
_METODOS_LEITURA = {"GET", "HEAD", "OPTIONS"}
# Servidores de fora que escrevem sem o cabeçalho. Callbacks OAuth (/api/ml|olist|shopee/callback) e a
# validação GET do webhook Shopee são GET: já passam como leitura.
_ISENTOS_ORIGEM = {
    ("POST", "/api/ml/notificacoes"),  # webhook do Mercado Livre
    ("POST", "/api/shopee/webhook"),   # push da Shopee Open Platform
}
_ORIGEM_DEV = re.compile(r"http://(localhost|127\.0\.0\.1):\d+")
# Quem cai aqui na prática é aba aberta antes do deploy (sem o X-NVS). As telas leem campos diferentes.
_TEXTO_RECUSA = "Esta tela está desatualizada. Recarregue a página (F5) e tente de novo."
RECUSA_ORIGEM = {"erro": _TEXTO_RECUSA, "error": _TEXTO_RECUSA, "detail": _TEXTO_RECUSA}


def origem_aceita(metodo: str, caminho: str, headers: dict) -> bool:
    if metodo in _METODOS_LEITURA or (metodo, caminho.rstrip("/")) in _ISENTOS_ORIGEM:
        return True
    if chave_de_servico_valida(headers.get("x-chave-agentes", "")):
        return True  # servidor com a chave de serviço (Escritório/WMS)
    if headers.get("x-nvs") != "1":
        return False
    origem = headers.get("origin")
    dev = not EM_PRODUCAO and origem is not None and bool(_ORIGEM_DEV.fullmatch(origem))
    if origem is not None and not dev and origem.split("://", 1)[-1] != headers.get("host"):
        return False
    # Vite em localhost:5173 -> API em localhost:8000 é same-site (porta não conta).
    return headers.get("sec-fetch-site", "none") in ({"same-origin", "none", "same-site"} if dev
                                                     else {"same-origin", "none"})


def rota_publica(metodo: str, caminho: str) -> bool:
    if metodo == "OPTIONS":
        return True
    caminho = caminho.rstrip("/") or "/"
    return (metodo, caminho) in _PUBLICAS_EXATAS or caminho.startswith(_PUBLICAS_PREFIXO)


# --- Token assinado ----------------------------------------------------------
def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(txt: str) -> bytes:
    return base64.urlsafe_b64decode(txt + "=" * (-len(txt) % 4))


def _assinar(dados_b64: str) -> str:
    return _b64e(hmac.new(_SEGREDO, dados_b64.encode(), hashlib.sha256).digest())


def criar_sessao(operador_id: Optional[int], nome: str, papel: str, validade: Optional[int] = None) -> str:
    dados = {"id": operador_id, "nome": nome, "papel": papel,
             "exp": time.time() + (validade if validade is not None else VALIDADE_SEGUNDOS)}
    dados_b64 = _b64e(json.dumps(dados, separators=(",", ":")).encode())
    return f"{dados_b64}.{_assinar(dados_b64)}"


def ler_sessao(token: Optional[str]) -> Optional[dict]:
    """Payload da sessão, ou None se ausente, adulterada ou vencida (falha fechada)."""
    if not token or "." not in token:
        return None
    try:
        dados_b64, assinatura = token.rsplit(".", 1)
        if not hmac.compare_digest(_assinar(dados_b64), assinatura):
            return None
        dados = json.loads(_b64d(dados_b64))
        if float(dados.get("exp", 0)) <= time.time():
            return None
        return dados
    except Exception:
        return None


_inativos: Optional[set] = None  # ids de operadores excluídos; carregado do banco no 1º uso


def _carregar_inativos() -> set:
    global _inativos
    if _inativos is None:
        from database import SessionLocal
        from app.models import Operador
        db = SessionLocal()
        try:
            _inativos = {i for (i,) in db.query(Operador.id).filter(Operador.ativo != 1)}
        finally:
            db.close()
    return _inativos


def operador_inativo(operador_id) -> bool:
    return operador_id in _carregar_inativos()


def marcar_operador_ativo(operador_id: int, ativo: bool) -> None:
    # ponytail: estado em memória do processo; com vários workers, trocar por consulta ao banco
    (_carregar_inativos().discard if ativo else _carregar_inativos().add)(operador_id)


def pin_confere(pin: str, esperado: str) -> bool:
    return bool(esperado) and hmac.compare_digest(str(pin or "").encode(), esperado.encode())


# --- Anti força bruta ----------------------------------------------------------
# ponytail: contador em memória (1 processo); com mais réplicas, mover pro banco.
_TENTATIVAS_IP = 5
_TENTATIVAS_GERAL = 30
_JANELA = 15 * 60
_falhas: dict = {}
_falhas_lock = threading.Lock()


def _recentes(chave: str, agora: float) -> list:
    lista = [t for t in _falhas.get(chave, []) if agora - t < _JANELA]
    _falhas[chave] = lista
    return lista


def login_bloqueado(ip: str) -> bool:
    agora = time.time()
    with _falhas_lock:
        return (len(_recentes(ip, agora)) >= _TENTATIVAS_IP
                or len(_recentes("*", agora)) >= _TENTATIVAS_GERAL)


def registrar_falha(ip: str) -> None:
    agora = time.time()
    with _falhas_lock:
        for chave in (ip, "*"):
            _recentes(chave, agora).append(agora)


def limpar_falhas(ip: str) -> None:
    with _falhas_lock:
        _falhas.pop(ip, None)


def ip_cliente(headers) -> str:
    encaminhado = headers.get("x-forwarded-for", "")
    return encaminhado.split(",")[0].strip() if encaminhado else "local"


# --- Cookie ----------------------------------------------------------------------
def cookie_da_requisicao(headers) -> Optional[str]:
    bruto = headers.get("cookie")
    if not bruto:
        return None
    jar = SimpleCookie()
    try:
        jar.load(bruto)
    except Exception:
        return None
    return jar[COOKIE].value if COOKIE in jar else None


def gravar_cookie(resposta, token: str, https: bool, max_age: int = VALIDADE_SEGUNDOS) -> None:
    resposta.set_cookie(COOKIE, token, max_age=max_age, path="/",
                        httponly=True, samesite="lax", secure=https)


def apagar_cookie(resposta) -> None:
    resposta.delete_cookie(COOKIE, path="/")


# --- Middleware ------------------------------------------------------------------
# Sem PIN (decisão do dono, ciente do risco — app público): sem cookie válido a requisição segue como este
# operador anônimo. Nunca master: rotas só-master continuam fechadas. Cookie adulterado/vencido cai aqui também.
SESSAO_ANONIMA = {"id": None, "nome": "NVS", "papel": "operador"}


class ProtecaoApi:
    """Barra escrita de origem desconhecida e lê a sessão assinada de /api/* para scope['sessao']
    (sem sessão válida, operador anônimo)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers", [])}
            if not origem_aceita(scope["method"], scope["path"], headers):
                await JSONResponse(RECUSA_ORIGEM, status_code=403)(scope, receive, send)
                return
            sessao = ler_sessao(cookie_da_requisicao(headers))
            if sessao and sessao.get("papel") == "operador" and operador_inativo(sessao.get("id")):
                sessao = None  # operador excluído perde a sessão na hora
            scope["sessao"] = sessao or dict(SESSAO_ANONIMA)
        await self.app(scope, receive, send)
