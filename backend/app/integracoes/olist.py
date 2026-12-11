"""
Integracao Profissional com Olist/Tiny ERP - API v3 (OAuth2 Authorization Code)
Endpoints de PRODUCAO corretos.

Fluxo:
1. Usuario acessa /api/olist/conectar -> redireciona para login Olist
2. Usuario autoriza no navegador
3. Olist redireciona de volta para /api/olist/callback com 'code'
4. Trocamos 'code' por access_token + refresh_token
5. Token e salvo em arquivo e renovado automaticamente
"""

import os
import json
import base64
import time
import threading
import re
import socket
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime, timedelta
from typing import Optional, Dict, List
from dotenv import load_dotenv

load_dotenv()

# Diretório de dados persistentes. Em produção (Railway) aponta para o volume
# (OLIST_DATA_DIR=/data) p/ o token OAuth sobreviver a redeploys; local usa
# a própria pasta backend/.
_DATA_DIR = os.getenv("OLIST_DATA_DIR") or os.path.join(os.path.dirname(__file__), "..", "..")
os.makedirs(_DATA_DIR, exist_ok=True)

# Caminho para armazenar o token de forma persistente
TOKEN_FILE = os.path.join(_DATA_DIR, "olist_token.json")

# Caminho para o cache de produtos (sobrevive a restart do servidor)
CACHE_FILE = os.path.join(_DATA_DIR, "produtos_cache.json")

# Seed do token OAuth em produção: se OLIST_TOKEN_JSON estiver definida e ainda
# não houver token salvo, grava o token (já autorizado) no volume. Assim a Olist
# funciona após o deploy sem precisar refazer o login OAuth no navegador.
_token_seed = os.getenv("OLIST_TOKEN_JSON")
if _token_seed and not os.path.exists(TOKEN_FILE):
    try:
        with open(TOKEN_FILE, "w", encoding="utf-8") as _f:
            _f.write(_token_seed)
        os.chmod(TOKEN_FILE, 0o600)
        print(f"[OLIST] Token inicial gravado em {TOKEN_FILE}")
    except Exception as _e:
        print(f"[OLIST] Falha ao gravar token inicial: {_e}")


def _fornecedores_validos(fornecedores: list) -> list:
    """Filtra fornecedores sem id válido e conserta 'padrao' nulo — a Olist
    rejeita o PUT inteiro se algum fornecedor.id não for > 0 ou padrao vier
    nulo (mesma classe de bug do marca/categoria.id nulo)."""
    validos = []
    for forn in fornecedores:
        try:
            fid = int(forn.get("id") or 0)
        except (TypeError, ValueError):
            fid = 0
        if fid <= 0:
            continue
        forn = dict(forn)
        if forn.get("padrao") is None:
            forn["padrao"] = False
        validos.append(forn)
    return validos


MSG_ESTOQUE_INCERTO = "A Olist não respondeu a tempo. Confira o saldo na Olist antes de repetir."


class _EstoqueIncerto:
    """Resultado de atualizar_estoque quando a Olist não respondeu e a releitura do saldo não confirmou.
    É falso para quem só testa `if ok`, mas não é uma falha que se possa repetir: o lançamento pode ter
    entrado. Quem chama usa estoque_incerto() e segura o item até o operador conferir a Olist."""

    incerto = True

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "ESTOQUE_INCERTO"


ESTOQUE_INCERTO = _EstoqueIncerto()


def estoque_incerto(resultado) -> bool:
    return getattr(resultado, "incerto", False) is True


def _nao_chegou_na_olist(erro: Exception) -> bool:
    """Erros em que o pedido com certeza não saiu daqui (DNS, conexão recusada): repetir é seguro."""
    motivo = getattr(erro, "reason", erro)
    return isinstance(motivo, (socket.gaierror, ConnectionRefusedError))


class OlistIntegration:
    """Integracao com Olist/Tiny ERP - API v3 OAuth2 Authorization Code"""

    # Endpoints de PRODUCAO (Tiny ERP)
    AUTH_URL = "https://accounts.tiny.com.br/realms/tiny/protocol/openid-connect/auth"
    TOKEN_URL = "https://accounts.tiny.com.br/realms/tiny/protocol/openid-connect/token"
    API_BASE = "https://api.tiny.com.br/public-api/v3"

    def __init__(self):
        self.client_id = os.getenv("OLIST_CLIENT_ID", "")
        self.client_secret = os.getenv("OLIST_CLIENT_SECRET", "")
        self.redirect_uri = os.getenv(
            "OLIST_REDIRECT_URI",
            "http://localhost:8000/api/olist/callback"
        )
        self.enabled = bool(self.client_id and self.client_secret)

        # Token simples v2 (fallback legado)
        self.token_v2 = os.getenv("OLIST_API_TOKEN_SIMPLE", "")

        # Cache de produtos em memoria (evita recarregar a cada busca)
        self._cache_produtos: Optional[List[Dict]] = None
        self._cache_timestamp: Optional[datetime] = None
        self._cache_ttl_segundos = 1800  # 30 minutos

        # Cache de estoque (produto_id -> (dados, timestamp_epoch))
        self._estoque_cache: Dict[str, tuple] = {}
        self._estoque_cache_ttl = 300  # 5 minutos

        # Marca se a ultima listagem completa parou no meio (ver _buscar_produtos_api)
        self._listagem_parcial = False

        # Rate limiter: Olist permite 120 req/min. Usamos margem de seguranca.
        # Garante intervalo minimo entre requisicoes (thread-safe).
        self._rate_lock = threading.Lock()
        self._ultima_req = 0.0
        self._intervalo_min = 60.0 / 100.0  # ~100 req/min (margem sob 120)

        # Lock do refresh de token. O refresh_token da Olist e de USO UNICO (rotativo):
        # cada renovacao invalida o anterior. Sem este lock, duas threads (ex.: job do
        # APScheduler + request HTTP) renovam ao mesmo tempo com o MESMO refresh_token,
        # uma rotaciona e a outra manda o token ja invalidado -> a Olist mata a cadeia
        # inteira e o usuario precisa reconectar na mao a cada poucas horas.
        self._token_lock = threading.Lock()

        # Guarda o motivo real da última falha de atualizar_estoque, p/ a API
        # devolver ao frontend em vez do genérico "Falha ao atualizar estoque".
        self._ultimo_erro_estoque: Optional[str] = None

    def _throttle(self):
        """Garante o intervalo minimo entre requisicoes (rate limit global)."""
        with self._rate_lock:
            agora = time.monotonic()
            espera = self._intervalo_min - (agora - self._ultima_req)
            if espera > 0:
                time.sleep(espera)
            self._ultima_req = time.monotonic()

    # ========== PERSISTENCIA DE TOKEN ==========

    def _salvar_token(self, dados: Dict):
        """Salva token em arquivo JSON com permissões restritas"""
        try:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                json.dump(dados, f, indent=2)
            # 🔒 SEGURANÇA: Restringir permissões do arquivo (apenas dono pode ler)
            os.chmod(TOKEN_FILE, 0o600)
            print("[OLIST] Token salvo com sucesso (permissões restritas)")
        except Exception as e:
            print(f"[OLIST] Erro ao salvar token: {e}")

    def _carregar_token(self) -> Optional[Dict]:
        """Carrega token do arquivo JSON"""
        try:
            if os.path.exists(TOKEN_FILE):
                with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            print(f"[OLIST] Erro ao carregar token: {e}")
        return None

    # ========== FLUXO OAUTH2 ==========

    def get_authorization_url(self) -> str:
        """Gera a URL para o usuario autorizar o app no Olist"""
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "openid"
        }
        query = urllib.parse.urlencode(params)
        return f"{self.AUTH_URL}?{query}"

    def _basic_auth_header(self) -> str:
        """Gera header Basic Auth: base64(client_id:client_secret)"""
        credentials = f"{self.client_id}:{self.client_secret}"
        encoded = base64.b64encode(credentials.encode("utf-8")).decode("utf-8")
        return f"Basic {encoded}"

    def trocar_code_por_token(self, code: str) -> bool:
        """
        Troca o authorization code por access_token + refresh_token
        Chamado pelo callback apos usuario autorizar
        """
        try:
            print("[OLIST] Trocando code por token...")

            data = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri
            }

            post_data = urllib.parse.urlencode(data).encode("utf-8")
            headers = {
                "Authorization": self._basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded"
            }

            req = urllib.request.Request(
                self.TOKEN_URL, data=post_data, headers=headers, method="POST"
            )

            with urllib.request.urlopen(req, timeout=15) as response:
                resposta = json.loads(response.read().decode("utf-8"))

                if "access_token" in resposta:
                    expires_in = resposta.get("expires_in", 3600)
                    expires_at = (datetime.utcnow() + timedelta(seconds=expires_in)).isoformat()

                    dados = {
                        "access_token": resposta["access_token"],
                        "refresh_token": resposta.get("refresh_token", ""),
                        "expires_at": expires_at,
                        "obtido_em": datetime.utcnow().isoformat()
                    }
                    self._salvar_token(dados)
                    print("[OLIST] Autorizacao concluida com sucesso!")
                    return True

                print(f"[OLIST] Resposta sem token: {resposta}")
                return False

        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8")
            print(f"[OLIST] Erro HTTP {e.code} ao trocar code: {error_body}")
            return False
        except Exception as e:
            print(f"[OLIST] Erro ao trocar code: {e}")
            return False

    def _renovar_token(self, refresh_token: str) -> Optional[str]:
        """Renova o access_token usando o refresh_token"""
        try:
            print("[OLIST] Renovando token...")

            data = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token
            }

            post_data = urllib.parse.urlencode(data).encode("utf-8")
            headers = {
                "Authorization": self._basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded"
            }

            req = urllib.request.Request(
                self.TOKEN_URL, data=post_data, headers=headers, method="POST"
            )

            with urllib.request.urlopen(req, timeout=15) as response:
                resposta = json.loads(response.read().decode("utf-8"))

                if "access_token" in resposta:
                    expires_in = resposta.get("expires_in", 3600)
                    expires_at = (datetime.utcnow() + timedelta(seconds=expires_in)).isoformat()

                    dados = {
                        "access_token": resposta["access_token"],
                        "refresh_token": resposta.get("refresh_token", refresh_token),
                        "expires_at": expires_at,
                        "obtido_em": datetime.utcnow().isoformat()
                    }
                    self._salvar_token(dados)
                    print("[OLIST] Token renovado com sucesso")
                    return dados["access_token"]

        except urllib.error.HTTPError as e:
            corpo = ""
            try:
                corpo = e.read().decode("utf-8")
            except Exception:
                pass
            if e.code in (400, 401) and "invalid_grant" in corpo:
                print(f"[OLIST] Refresh token invalido/expirado (invalid_grant) — RECONECTAR em /api/olist/conectar. Resposta: {corpo[:300]}")
            else:
                print(f"[OLIST] Erro HTTP {e.code} ao renovar token: {corpo[:300]}")
        except Exception as e:
            print(f"[OLIST] Erro ao renovar token: {e}")

        return None

    def _token_valido(self, dados: Optional[Dict]) -> Optional[str]:
        """Retorna o access_token se ainda valido (com margem de 60s), senao None."""
        if not dados:
            return None
        expires_at = dados.get("expires_at")
        if expires_at:
            try:
                if datetime.utcnow() < (datetime.fromisoformat(expires_at) - timedelta(seconds=60)):
                    return dados.get("access_token")
            except (TypeError, ValueError):
                return None
        return None

    def get_access_token(self) -> Optional[str]:
        """
        Obtem um access_token valido.
        - Carrega do arquivo
        - Renova se expirado (com lock: so UMA renovacao por vez, ver _token_lock)
        - Retorna None se nunca foi autorizado
        Nota: Em caso de falha, retorna None para permitir fallback ao token simples
        """
        try:
            # Caminho rapido (sem lock): token ainda valido.
            token = self._token_valido(self._carregar_token())
            if token:
                return token

            # Token expirado/expirando: serializa a renovacao. O refresh_token e
            # rotativo (uso unico) — sem lock, renovacoes concorrentes matam a cadeia.
            with self._token_lock:
                # Double-check: outra thread pode ter renovado enquanto esperavamos.
                dados = self._carregar_token()
                token = self._token_valido(dados)
                if token:
                    return token

                if not dados:
                    return None

                refresh_token = dados.get("refresh_token")
                if refresh_token:
                    return self._renovar_token(refresh_token)  # salva e retorna o novo, ou None
                return None
        except Exception as e:
            print(f"[OLIST] Erro ao obter token: {e}")
            return None

    # ========== CACHE DE PRODUTOS ==========

    def _cache_valido(self) -> bool:
        """Verifica se o cache em memoria ainda esta dentro do TTL"""
        if self._cache_produtos is None or self._cache_timestamp is None:
            return False
        idade = (datetime.utcnow() - self._cache_timestamp).total_seconds()
        return idade < self._cache_ttl_segundos

    def _carregar_cache_arquivo(self) -> bool:
        """Carrega cache do arquivo para a memoria. Retorna True se valido."""
        try:
            if not os.path.exists(CACHE_FILE):
                return False
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                dados = json.load(f)
            ts = datetime.fromisoformat(dados["timestamp"])
            idade = (datetime.utcnow() - ts).total_seconds()
            if idade < self._cache_ttl_segundos and dados.get("produtos"):
                self._cache_produtos = dados["produtos"]
                self._cache_timestamp = ts
                print(f"[OLIST] Cache carregado do arquivo: {len(self._cache_produtos)} produtos ({int(idade)}s atras)")
                return True
        except Exception as e:
            print(f"[OLIST] Erro ao carregar cache do arquivo: {e}")
        return False

    def _salvar_cache(self, produtos: List[Dict]):
        """Salva produtos no cache (memoria + arquivo)"""
        self._cache_produtos = produtos
        self._cache_timestamp = datetime.utcnow()
        try:
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump({
                    "timestamp": self._cache_timestamp.isoformat(),
                    "produtos": produtos
                }, f, ensure_ascii=False)
            print(f"[OLIST] Cache salvo: {len(produtos)} produtos")
        except Exception as e:
            print(f"[OLIST] Erro ao salvar cache: {e}")

    def invalidar_cache(self):
        """Forca a proxima busca a recarregar da API"""
        self._cache_produtos = None
        self._cache_timestamp = None
        try:
            if os.path.exists(CACHE_FILE):
                os.remove(CACHE_FILE)
        except Exception:
            pass
        print("[OLIST] Cache invalidado")

    # ========== OPERACOES NA API ==========

    def listar_todos_produtos(self, limite: int = 2000, forcar_refresh: bool = False) -> List[Dict]:
        """
        Lista TODOS os produtos com cache.
        - Se cache valido (memoria ou arquivo), retorna instantaneo.
        - Senao, carrega da API (paginado) e salva no cache.
        """
        # 1) Cache em memoria
        if not forcar_refresh and self._cache_valido():
            print(f"[OLIST] Cache HIT (memoria): {len(self._cache_produtos)} produtos")
            return self._cache_produtos

        # 2) Cache em arquivo
        if not forcar_refresh and self._carregar_cache_arquivo():
            return self._cache_produtos

        # 3) Cache miss -> carregar da API
        print(f"[OLIST] Cache MISS -> carregando da API...")
        produtos = self._buscar_produtos_api(limite=limite)
        # So vai pro cache a coleta COMPLETA. Gravar uma listagem interrompida
        # serviria a base mutilada (ex.: 100 de 2000) por todo o TTL, a todas as
        # telas. Neste caso devolvemos o parcial so a quem pediu e tentamos de
        # novo na proxima chamada.
        if produtos and not self._listagem_parcial:
            self._salvar_cache(produtos)
        return produtos

    def _buscar_produtos_api(self, limite: int = 2000) -> List[Dict]:
        """Lista TODOS os produtos da API com paginação (sem cache)"""
        resultado = []
        pagina = 1
        total_recuperado = 0
        self._listagem_parcial = False
        MAX_PAGES = 20  # Aumentado para 20 páginas = até 2000 produtos
        page_size = 100  # Aumentar para 100 por página para ser mais rápido

        print(f"[OLIST] === Listando TODOS produtos (até {limite}) ===")

        # ESTRATÉGIA 1: Usar OAuth2 token (PRIORIDADE MÁXIMA - é sempre válido)
        token = self.get_access_token()
        if token:
            print(f"[OLIST] Usando OAuth2 com paginação (página {page_size} itens)...")
            try:
                while pagina <= MAX_PAGES and total_recuperado < limite:
                    # A v3 pagina por limit/offset. Com pageSize/page ela IGNORA a
                    # paginacao e devolve sempre os mesmos primeiros itens - eram
                    # 100 produtos repetidos 20x fingindo ser 2000.
                    url = f"{self.API_BASE}/produtos?limit={page_size}&offset={total_recuperado}"

                    print(f"[OLIST] Carregando página {pagina}... (total: {total_recuperado})")

                    self._throttle()  # respeita o rate limit (120/min) entre as paginas
                    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
                    req = urllib.request.Request(url, headers=headers, method="GET")

                    try:
                        with urllib.request.urlopen(req, timeout=15) as response:
                            resposta = json.loads(response.read().decode("utf-8"))

                            produtos = resposta.get("itens") or resposta.get("data") or resposta.get("results") or (resposta if isinstance(resposta, list) else [])

                            if pagina == 1 and isinstance(resposta, dict):
                                total_api = (resposta.get("paginacao") or {}).get("total")
                                if total_api is not None:
                                    print(f"[OLIST] A API informa {total_api} produtos no total")

                            if not produtos or len(produtos) == 0:
                                print(f"[OLIST] Fim! Página {pagina} vazia. Total: {total_recuperado}")
                                break

                            print(f"[OLIST] Página {pagina}: {len(produtos)} produtos | Total: {total_recuperado + len(produtos)}")

                            for prod in produtos:
                                resultado.append({
                                    "id": prod.get("id", ""),
                                    "sku": prod.get("sku", ""),
                                    "nome": prod.get("descricao") or prod.get("nome", ""),
                                    "preco": float(prod.get("precos", {}).get("preco", 0) if isinstance(prod.get("precos"), dict) else prod.get("preco", 0) or 0),
                                    "codigo_produto": prod.get("sku", ""),
                                    "tipo": prod.get("tipo") or "",
                                    "situacao": prod.get("situacao") or "",
                                    "gtin": prod.get("gtin") or "",
                                })
                                total_recuperado += 1

                                if total_recuperado >= limite:
                                    print(f"[OLIST] Limite atingido: {total_recuperado}")
                                    break

                            pagina += 1

                            if total_recuperado >= limite:
                                break
                    except Exception as page_error:
                        # Coleta incompleta: sinaliza pra nao virar cache (ver acima)
                        print(f"[OLIST] Erro na página {pagina}: {page_error}")
                        self._listagem_parcial = True
                        break

                if resultado:
                    print(f"[OLIST] OK: {len(resultado)} produtos retornados (total: {total_recuperado} de {limite})")
                    return resultado
            except Exception as e:
                print(f"[OLIST] OAuth2 falhou: {e}")

        # ESTRATÉGIA 2: Fallback para token simples (pode estar expirado)
        if self.token_v2 and not resultado:
            print(f"[OLIST] Tentando fallback: API v2 com token simples...")
            try:
                url = f"https://api.tiny.com.br/v2/produtos.json?token={self.token_v2}&formato=json"
                headers = {"Accept": "application/json"}
                req = urllib.request.Request(url, headers=headers, method="GET")

                with urllib.request.urlopen(req, timeout=15) as response:
                    resposta = json.loads(response.read().decode("utf-8"))

                    if "retorno" in resposta:
                        produtos = resposta["retorno"].get("produtos", [])
                        print(f"[OLIST] API v2 encontrou {len(produtos)} produtos")

                        for prod in produtos[:limite]:
                            resultado.append({
                                "id": prod.get("id", ""),
                                "sku": prod.get("codigo", ""),
                                "nome": prod.get("nome", ""),
                                "preco": float(prod.get("preco", 0) or 0),
                                "codigo_produto": prod.get("codigo", ""),
                                "tipo": prod.get("tipo") or "",
                                "situacao": prod.get("situacao") or "",
                            })

                        if resultado:
                            print(f"[OLIST] OK: {len(resultado)} produtos retornados via token simples")
                            return resultado
            except Exception as e:
                print(f"[OLIST] Token simples falhou (provavelmente expirado): {e}")

        print(f"[OLIST] ERRO: Nenhum produto listado")
        return resultado

    def _buscar_por_codigo_api(self, codigo: str) -> List[Dict]:
        """
        Busca um produto por SKU EXATO direto na API (parametro ?codigo=).
        Essencial para achar VARIACOES, que nao aparecem na listagem /produtos.
        """
        token = self.get_access_token()
        if not token:
            return []
        try:
            url = f"{self.API_BASE}/produtos?codigo={urllib.parse.quote(codigo)}&limit=20"
            self._throttle()  # respeita o rate limit (120/min)
            req = urllib.request.Request(
                url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                dados = json.loads(r.read().decode("utf-8"))

            itens = dados.get("itens", []) or []
            out = []
            for prod in itens:
                out.append({
                    "id": prod.get("id", ""),
                    "sku": prod.get("sku", ""),
                    "nome": prod.get("descricao") or prod.get("nome", ""),
                    "preco": float(prod.get("precos", {}).get("preco", 0) if isinstance(prod.get("precos"), dict) else prod.get("preco", 0) or 0),
                    "codigo_produto": prod.get("sku", ""),
                    "tipo": prod.get("tipo") or "",
                    "situacao": prod.get("situacao") or "",
                })
            if out:
                print(f"[OLIST] Busca por codigo '{codigo}': {len(out)} resultado(s) via API")
            return out
        except Exception as e:
            print(f"[OLIST] Busca por codigo '{codigo}' falhou: {e}")
            return []

    def _buscar_por_codigo_v2(self, codigo: str) -> List[Dict]:
        """Fallback via API v2 (token simples) para achar produtos por codigo.
        Necessario porque a v3 ?codigo= as vezes resolve o produto EXCLUIDO
        duplicado (mesmo codigo) em vez do produto ATIVO; a v2 traz o ativo.
        Retorna [{id, sku, situacao}]."""
        if not self.token_v2:
            return []
        try:
            url = (f"https://api.tiny.com.br/api2/produtos.pesquisa.php"
                   f"?token={self.token_v2}&formato=json&pesquisa={urllib.parse.quote(codigo)}")
            req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
            with urllib.request.urlopen(req, timeout=15) as r:
                dados = json.loads(r.read().decode("utf-8"))
            prods = ((dados.get("retorno") or {}).get("produtos") or [])
            out = []
            for wrap in prods:
                p = wrap.get("produto", wrap) or {}
                out.append({
                    "id": str(p.get("id") or ""),
                    "sku": p.get("codigo") or "",
                    "situacao": p.get("situacao") or "",
                })
            return out
        except Exception as e:
            print(f"[OLIST] v2 pesquisa por codigo '{codigo}' falhou: {e}")
            return []

    def buscar_kit_por_codigo(self, codigo: str, id_preferencial: Optional[str] = None):
        """Entre TODOS os produtos que compartilham o mesmo codigo na Olist, acha
        um que seja KIT (tipo 'K' com composicao) e devolve seu detalhe v3.

        Existe porque a Olist pode ter DOIS produtos com o mesmo codigo: um kit
        ativo e uma duplicata Simples/excluida. A v3 ?codigo= costuma resolver a
        duplicata errada; aqui reunimos os ids candidatos de v3 + v2 e testamos
        o detalhe de cada um ate achar o kit real.
        Retorna (detalhe_v3: dict|None, kit_id: str|None).
        """
        codigo = (codigo or "").strip()
        if not codigo:
            return None, None
        ids: List[str] = []
        if id_preferencial:
            ids.append(str(id_preferencial))
        # A v2 'pesquisa' e por TEXTO (nome contem): "BALACLAVA" trazia o kit
        # "Capuz Balaclava + Manguito". So vale candidato com o MESMO codigo.
        alvo = self._normalizar_sku_busca(codigo)
        candidatos = (self._buscar_por_codigo_api(codigo) or []) + (self._buscar_por_codigo_v2(codigo) or [])
        for p in candidatos:
            pid = str(p.get("id") or "")
            if self._normalizar_sku_busca(p.get("sku") or "") != alvo:
                continue
            if pid and pid not in ids:
                ids.append(pid)
        for pid in ids:
            det = self.obter_detalhes_completo(pid) or {}
            if det.get("tipo") == "K" and (det.get("kit") or []):
                print(f"[OLIST] Kit resolvido por codigo '{codigo}': id {pid}")
                return det, pid
        return None, None

    def _normalizar_sku_busca(self, valor: str) -> str:
        return re.sub(r'[^a-z0-9]', '', (valor or '').lower())

    @staticmethod
    def _produto_ativo(p: Dict) -> bool:
        """Busca do vinculo so mostra ATIVOS (A). Situacao vazia (cache antigo) passa."""
        return (p.get('situacao') or 'A').upper() == 'A'

    def _termo_parece_sku(self, termo: str) -> bool:
        termo = (termo or '').strip()
        return bool(termo) and ' ' not in termo and len(self._normalizar_sku_busca(termo)) >= 3

    def _score_busca_produto(self, produto: Dict, termo: str, sku_like: bool) -> int:
        termo_norm = self._normalizar_sku_busca(termo)
        termo_lower = (termo or '').lower().strip()
        sku = produto.get('sku', '') or produto.get('codigo_produto', '')
        nome = produto.get('nome', '') or produto.get('descricao', '')
        sku_norm = self._normalizar_sku_busca(sku)
        nome_lower = nome.lower()
        score = 0

        if termo_norm and sku_norm == termo_norm:
            score = max(score, 1000)
        elif termo_norm and sku_norm.startswith(termo_norm):
            score = max(score, 850)
        elif termo_norm and termo_norm in sku_norm:
            score = max(score, 700)

        if not sku_like:
            if nome_lower == termo_lower:
                score = max(score, 650)
            elif termo_lower and nome_lower.startswith(termo_lower):
                score = max(score, 560)
            elif termo_lower and termo_lower in nome_lower:
                score = max(score, 420)

        return score

    def _deduplicar_produtos(self, produtos: List[Dict]) -> List[Dict]:
        vistos = set()
        saida = []
        for p in produtos:
            sku_norm = self._normalizar_sku_busca(p.get('sku') or p.get('codigo_produto') or '')
            nome_norm = re.sub(r'\s+', ' ', (p.get('nome') or p.get('descricao') or '').strip().lower())
            chave = (sku_norm, nome_norm)
            if chave in vistos:
                continue
            vistos.add(chave)
            saida.append(p)
        return saida

    def buscar_produtos(self, termo: str, limite_resultados: int = 30) -> List[Dict]:
        """
        Busca hibrida:
        1. Cache local (rapido) - cobre busca por NOME e SKUs da listagem.
        2. API ?codigo= (1 req) - acha SKU EXATO incluindo VARIACOES que nao
           aparecem na listagem /produtos.
        O estoque NAO e carregado aqui (seria lento) - e buscado sob demanda
        quando o usuario seleciona um produto.
        """
        if not termo or len(termo) < 1:
            return []

        termo = termo.strip()
        termo_lower = termo.lower()
        termo_norm = self._normalizar_sku_busca(termo)
        sku_like = self._termo_parece_sku(termo)

        # 1) Cache local (instantaneo apos a 1a vez)
        todos = self.listar_todos_produtos(limite=3000)

        matches = []
        achou_sku_exato = False
        for p in todos:
            if not self._produto_ativo(p):
                continue
            sku = p.get('sku', '') or p.get('codigo_produto', '')
            sku_norm = self._normalizar_sku_busca(sku)

            if termo_norm and sku_norm == termo_norm:
                achou_sku_exato = True

            score = self._score_busca_produto(p, termo, sku_like)
            if score > 0:
                item = dict(p)
                item['_score'] = score
                matches.append(item)

        # 2) Busca na API por codigo (1 req) SEMPRE que o termo parece um SKU e o
        #    cache nao trouxe o match EXATO. O cache cobre so os ~2000 primeiros
        #    produtos (MAX_PAGES) e nao traz variacoes; um SKU fora do cache caia
        #    em matches PARCIAIS ("520" dentro de "5200"/"11520") e o usuario
        #    acabava vinculando o produto errado. ?codigo= e autoritativo (e o que
        #    o ERP da Olist faz), entao consultamos sempre — sem depender de quantos
        #    matches parciais o cache trouxe.
        if sku_like and not achou_sku_exato:
            via_api = self._buscar_por_codigo_api(termo.strip())
            for p in via_api:
                if not self._produto_ativo(p):
                    continue
                item = dict(p)
                item['_score'] = max(1100, self._score_busca_produto(item, termo, sku_like))
                matches.append(item)
                if self._normalizar_sku_busca(item.get('sku') or item.get('codigo_produto') or '') == termo_norm:
                    achou_sku_exato = True

        matches.sort(
            key=lambda p: (
                -int(p.get('_score', 0)),
                len((p.get('sku') or p.get('codigo_produto') or '')),
                len(p.get('nome') or ''),
            )
        )
        resultado = self._deduplicar_produtos(matches)

        if sku_like:
            exatos = [
                p for p in resultado
                if self._normalizar_sku_busca(p.get('sku') or p.get('codigo_produto') or '') == termo_norm
            ]
            if exatos:
                resultado = exatos
            else:
                fortes = [p for p in resultado if int(p.get('_score', 0)) >= 700]
                if fortes:
                    resultado = fortes

        for p in resultado:
            p.pop('_score', None)

        resultado = resultado[:limite_resultados]
        print(f"[OLIST] Busca '{termo}': {len(resultado)} resultados (cache={len(todos)})")
        return resultado

    def obter_detalhes_completo(self, produto_id: str, max_retries: int = 3) -> Optional[Dict]:
        """Obtém os detalhes COMPLETOS de um produto incluindo composição de kit.
        Aplica throttle e retentativa em 429, igual obter_estoque — sem isso, uma
        varredura em lote (ex.: conferencia de NCM) apanha rate limit e devolve
        None (interpretado como "produto sem dado") para uma fração dos itens.
        """
        token = self.get_access_token()
        if not token:
            token = self.token_v2
            if not token:
                return None

        url = f"{self.API_BASE}/produtos/{produto_id}"
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

        for tentativa in range(max_retries):
            self._throttle()
            try:
                req = urllib.request.Request(url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=15) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 429 and tentativa < max_retries - 1:
                    reset = e.headers.get("x-ratelimit-reset") or e.headers.get("Retry-After")
                    try:
                        espera = float(reset)
                    except (TypeError, ValueError):
                        espera = 2.0 * (tentativa + 1)
                    espera = min(espera, 15.0)
                    print(f"[OLIST] 429 em detalhes de {produto_id}, aguardando {espera:.1f}s (tentativa {tentativa+1})")
                    time.sleep(espera)
                    continue
                print(f"[OLIST] Erro HTTP {e.code} ao obter detalhes de {produto_id}")
                return None
            except Exception as e:
                print(f"[OLIST] Erro ao obter detalhes de {produto_id}: {e}")
                return None

    def detectar_e_buscar_kit(self, termo: str) -> Optional[Dict]:
        """
        Detecta se um produto é um KIT e retorna seus componentes
        Retorna: {
            "eh_kit": bool,
            "produto_principal": {...},
            "componentes": [
                {"sku": "...", "descricao": "...", "id": "...", "preco": ..., "estoque": ...},
                ...
            ]
        }
        """
        # Primeiro, busca o produto
        produtos = self.buscar_produtos(termo)

        if not produtos or len(produtos) == 0:
            return {"eh_kit": False, "erro": "Produto não encontrado"}

        # Pega o primeiro resultado
        produto = produtos[0]
        produto_id = produto.get("id")

        if not produto_id:
            return {"eh_kit": False, "erro": "Produto inválido"}

        # Busca detalhes completos para ver se é kit
        detalhes = self.obter_detalhes_completo(str(produto_id))

        if not detalhes:
            return {"eh_kit": False, "erro": "Não conseguiu buscar detalhes do produto"}

        # Verifica se é kit (tipo = "K")
        tipo = detalhes.get("tipo", "")

        if tipo != "K" or not (detalhes.get("kit") or []):
            # Pode ser uma duplicata Simples/excluída com o mesmo código do kit ativo.
            # Procura o kit real pelo código (v3 + v2) antes de desistir.
            codigo = produto.get("sku") or produto.get("codigo_produto") or detalhes.get("sku") or termo
            alt, alt_id = self.buscar_kit_por_codigo(codigo, id_preferencial=produto_id)
            if alt:
                detalhes = alt
                produto_id = alt_id
                tipo = "K"
            else:
                return {"eh_kit": False, "tipo": tipo, "produto": produto}

        # É um kit! Busca componentes
        kit_data = detalhes.get("kit", [])

        if not kit_data:
            return {"eh_kit": True, "produto_principal": produto, "componentes": [], "erro": "Kit sem componentes configurados"}

        # Processa componentes
        componentes = []
        for comp in kit_data:
            comp_produto = comp.get("produto", {})
            sku_comp = comp_produto.get("sku", "")
            id_comp = comp_produto.get("id", "")

            # Busca estoque do componente
            estoque_comp = self.obter_estoque(str(id_comp)) if id_comp else None

            # Busca dados mais recentes do componente
            comp_dados = self.buscar_produtos(sku_comp)
            if comp_dados:
                comp_produto_data = comp_dados[0]
            else:
                comp_produto_data = {
                    "id": id_comp,
                    "sku": sku_comp,
                    "nome": comp_produto.get("descricao", ""),
                    "preco": 0,
                    "estoque_atual": estoque_comp.get("disponivel", 0) if estoque_comp else 0
                }

            componentes.append({
                "sku": sku_comp,
                "id": id_comp,
                "descricao": comp_produto.get("descricao", ""),
                "nome": comp_produto_data.get("nome", ""),
                "preco": comp_produto_data.get("preco", 0),
                "estoque_atual": comp_produto_data.get("estoque_atual", estoque_comp.get("disponivel", 0) if estoque_comp else 0),
                "quantidade_no_kit": comp.get("quantidade", 1)
            })

        return {
            "eh_kit": True,
            "sku_principal": produto.get("sku", ""),
            "nome_kit": detalhes.get("descricao", ""),
            "preco_kit": detalhes.get("precos", {}).get("preco", 0),
            "id_principal": produto_id,
            "componentes": componentes
        }

    def obter_estoque(self, produto_id: str, usar_cache: bool = True,
                      max_retries: int = 3) -> Optional[Dict]:
        """
        Obtem o estoque atual de um produto (saldo, reservado, disponivel).
        - Usa cache de 5 min (usar_cache=True) para evitar repetir requisicoes.
        - Aplica throttle (rate limit 120/min da Olist).
        - Em caso de HTTP 429, espera o tempo indicado e tenta de novo.
        """
        # 1) Cache
        if usar_cache:
            cached = self._estoque_cache.get(str(produto_id))
            if cached and (time.time() - cached[1]) < self._estoque_cache_ttl:
                return cached[0]

        token = self.get_access_token()
        if not token:
            # Fallback para token simples (legado v2)
            token = self.token_v2
            if not token:
                return None

        url = f"{self.API_BASE}/estoque/{produto_id}"
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

        for tentativa in range(max_retries):
            self._throttle()  # respeita o rate limit antes de cada requisicao
            try:
                req = urllib.request.Request(url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=15) as response:
                    dados = json.loads(response.read().decode("utf-8"))
                    resultado = {
                        "saldo": int(dados.get("saldo", 0) or 0),
                        "reservado": int(dados.get("reservado", 0) or 0),
                        "disponivel": int(dados.get("disponivel", 0) or 0),
                    }
                    self._estoque_cache[str(produto_id)] = (resultado, time.time())
                    return resultado
            except urllib.error.HTTPError as e:
                if e.code == 429 and tentativa < max_retries - 1:
                    # Rate limit: espera o tempo indicado (ou um default crescente)
                    reset = e.headers.get("x-ratelimit-reset") or e.headers.get("Retry-After")
                    try:
                        espera = float(reset)
                    except (TypeError, ValueError):
                        espera = 2.0 * (tentativa + 1)
                    espera = min(espera, 15.0)  # nunca espera mais que 15s
                    print(f"[OLIST] 429 em {produto_id}, aguardando {espera:.1f}s (tentativa {tentativa+1})")
                    time.sleep(espera)
                    continue
                print(f"[OLIST] Erro HTTP {e.code} ao obter estoque de {produto_id}")
                return None
            except Exception as e:
                print(f"[OLIST] Erro ao obter estoque de {produto_id}: {e}")
                return None

        return None

    def _buscar_por_campo(self, token: str, campo: str, termo: str) -> List[Dict]:
        """Busca produtos por um campo especifico"""
        try:
            # Mapear nomes de campos para o que a API espera
            campo_map = {
                "sku": "sku",
                "codigo": "codigo",
                "nome": "nome",
                "descricao": "descricao"
            }
            campo_api = campo_map.get(campo, campo)

            # Tentar busca com filtro - token como header Bearer
            params = {campo_api: termo, "limit": 100}
            query = urllib.parse.urlencode(params)
            url = f"{self.API_BASE}/produtos?{query}"

            headers = {
                "Accept": "application/json",
                "Authorization": f"Bearer {token}"
            }

            print(f"[OLIST] GET {url[:100]}...")
            req = urllib.request.Request(url, headers=headers, method="GET")

            with urllib.request.urlopen(req, timeout=15) as response:
                resposta = json.loads(response.read().decode("utf-8"))

                # API v3 retorna {"itens": [...]} ou {"data": [...]} ou lista direta
                produtos = []
                if isinstance(resposta, dict):
                    produtos = (resposta.get("itens") or resposta.get("data")
                                or resposta.get("results") or [])
                elif isinstance(resposta, list):
                    produtos = resposta

                resultado = []
                for prod in produtos:
                    resultado.append({
                        "id": prod.get("id", ""),
                        "sku": prod.get("sku") or prod.get("codigo", ""),
                        "codigo_produto": prod.get("sku") or prod.get("codigo", ""),
                        "nome": prod.get("descricao") or prod.get("nome", ""),
                        "descricao": prod.get("descricao") or prod.get("nome", ""),
                        "preco": float(prod.get("precos", {}).get("preco", 0) if isinstance(prod.get("precos"), dict) else prod.get("preco", 0) or 0),
                        "estoque_atual": int(prod.get("estoque", {}).get("quantidade", 0) if isinstance(prod.get("estoque"), dict) else prod.get("estoque", 0) or 0),
                    })

                if resultado:
                    print(f"[OLIST] ✓ {len(resultado)} resultado(s) encontrado(s)")
                else:
                    print(f"[OLIST] ✗ Nenhum resultado para {campo}='{termo}'")
                return resultado

        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8")
            print(f"[OLIST] HTTP {e.code}: {error_body[:150]}")
            return []
        except Exception as e:
            print(f"[OLIST] ✗ Erro: {str(e)[:150]}")
            return []

    def atualizar_estoque(self, produto_id: str, quantidade: float,
                          tipo: str = "E", preco_unitario: float = 0,
                          observacao: str = "Entrada via Estoque Virtual (NF-e)") -> bool:
        """
        Atualiza o estoque de um produto na Olist
        tipo: 'E' = Entrada (soma), 'S' = Saida (subtrai), 'B' = Balanco (absoluto)
        Devolve True, False (não entrou: pode repetir) ou ESTOQUE_INCERTO (timeout/conexão
        caída depois de enviar e a releitura do saldo não confirmou: NÃO repetir sem conferir).
        """
        self._ultimo_erro_estoque = None
        # Saldo antes da escrita: é com ele que se confere, num timeout, se a E/S entrou.
        saldo_antes = None
        if tipo in ("E", "S"):
            try:
                saldo_antes = (self.obter_estoque(produto_id, usar_cache=False) or {}).get("saldo")
            except Exception:
                saldo_antes = None
        token = self.get_access_token()
        if not token:
            # Fallback para token simples (legado v2)
            token = self.token_v2
            if not token:
                self._ultimo_erro_estoque = "Sem token válido da Olist (reconecte a integração)."
                return False

        url = f"{self.API_BASE}/estoque/{produto_id}"
        data = {
            "tipo": tipo,
            "quantidade": float(quantidade),
            "precoUnitario": float(preco_unitario),
            "observacoes": observacao
        }
        post_data = json.dumps(data).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}"
        }

        for tentativa in range(3):
            self._throttle()  # respeita o rate limit
            try:
                req = urllib.request.Request(url, data=post_data, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=15) as response:
                    print(f"[OLIST] Estoque ({tipo}) atualizado: produto {produto_id} qtd {quantidade}")
                    # Invalida o cache de estoque deste produto (mudou)
                    self._estoque_cache.pop(str(produto_id), None)
                    return True
            except urllib.error.HTTPError as e:
                if e.code == 429 and tentativa < 2:
                    reset = e.headers.get("x-ratelimit-reset") or e.headers.get("Retry-After")
                    try:
                        espera = min(float(reset), 15.0)
                    except (TypeError, ValueError):
                        espera = 2.0 * (tentativa + 1)
                    print(f"[OLIST] 429 ao baixar {produto_id}, aguardando {espera:.1f}s")
                    time.sleep(espera)
                    continue
                try:
                    error_body = e.read().decode("utf-8")
                except Exception:
                    error_body = ""
                print(f"[OLIST] Erro HTTP {e.code} ao atualizar estoque (produto {produto_id}, tipo {tipo}): {error_body[:500]}")
                self._ultimo_erro_estoque = f"Olist HTTP {e.code}: {error_body[:400]}"
                if e.code in (500, 502, 504):  # gateway/servidor: o lançamento pode ter entrado
                    return self._conferir_lancamento(produto_id, tipo, quantidade, saldo_antes)
                return False
            except Exception as e:
                print(f"[OLIST] Erro ao atualizar estoque: {e}")
                self._ultimo_erro_estoque = f"Erro de conexão com a Olist: {str(e)[:300]}"
                if _nao_chegou_na_olist(e):
                    return False
                return self._conferir_lancamento(produto_id, tipo, quantidade, saldo_antes)

        self._ultimo_erro_estoque = "Olist recusou após retentativas (rate limit 429)."
        return False

    def _conferir_lancamento(self, produto_id, tipo, quantidade, saldo_antes):
        """Timeout/conexão caída depois de enviar: relê o saldo. Bate com o esperado → entrou (True);
        senão ESTOQUE_INCERTO. Saldo igual ao de antes NÃO prova que não entrou (a Olist pode ainda
        estar processando), por isso nunca devolve False aqui."""
        self._estoque_cache.pop(str(produto_id), None)
        if tipo == "B":
            esperado = float(quantidade)
        elif saldo_antes is None:
            esperado = None
        else:
            esperado = float(saldo_antes) + (float(quantidade) if tipo == "E" else -float(quantidade))
        try:
            atual = (self.obter_estoque(produto_id, usar_cache=False) or {}).get("saldo")
        except Exception:
            atual = None
        if esperado is not None and atual is not None and abs(float(atual) - esperado) < 1e-9:
            print(f"[OLIST] Sem resposta, mas o saldo de {produto_id} confere ({atual}): lançamento {tipo} entrou")
            self._ultimo_erro_estoque = None
            return True
        print(f"[OLIST] Lançamento {tipo} de {quantidade} em {produto_id} INCERTO (antes {saldo_antes}, agora {atual})")
        self._ultimo_erro_estoque = MSG_ESTOQUE_INCERTO
        return ESTOQUE_INCERTO

    def listar_ativos_com_estoque_zero(self) -> List[Dict]:
        """
        Produtos ativos (situacao=A) com estoque zerado — para a lista de compra.

        A listagem em lote (/produtos?situacao=A) não traz a quantidade (só
        localização), então após listar precisamos consultar /estoque/{id} um a
        um — daí a varredura ser mais lenta que uma listagem simples (throttle
        de 120/min da Olist).
        """
        token = self.get_access_token() or self.token_v2
        if not token:
            return []

        produtos = []
        offset = 0
        page_size = 100
        while True:
            self._throttle()
            url = f"{self.API_BASE}/produtos?situacao=A&limit={page_size}&offset={offset}"
            headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
            try:
                req = urllib.request.Request(url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=15) as response:
                    resposta = json.loads(response.read().decode("utf-8"))
            except Exception as e:
                print(f"[OLIST] Erro ao listar produtos ativos (offset {offset}): {e}")
                break

            itens = resposta.get("itens") or []
            if not itens:
                break
            produtos.extend(itens)
            offset += len(itens)
            total = (resposta.get("paginacao") or {}).get("total")
            if total is not None and offset >= total:
                break

        zerados = []
        for prod in produtos:
            produto_id = prod.get("id")
            if not produto_id:
                continue
            est = self.obter_estoque(str(produto_id))
            saldo = (est or {}).get("disponivel", (est or {}).get("saldo"))
            if saldo == 0:
                zerados.append({
                    "produto_id": str(produto_id),
                    "sku": prod.get("sku") or "",
                    "nome": prod.get("descricao") or "",
                    "estoque": 0,
                })
        return zerados

    def atualizar_ncm_produto(self, produto_id: str, novo_ncm: str, max_retries: int = 3) -> Dict:
        """Atualiza SOMENTE o NCM de um produto no cadastro da Olist."""
        def ajustar(body: Dict, detalhe: Dict) -> Dict:
            body["ncm"] = novo_ncm
            return {"ncm_anterior": detalhe.get("ncm") or "", "ncm_novo": novo_ncm}
        return self._reenviar_produto(produto_id, ajustar, "NCM", max_retries)

    def preencher_dimensoes_produto(self, produto_id: str, medidas: Dict, max_retries: int = 3,
                                    sobrescrever: bool = False) -> Dict:
        """Grava altura/largura/comprimento (cm) e peso bruto/líquido (kg) do ML.
        Padrão: SÓ onde o cadastro da Olist está vazio. sobrescrever=True: troca
        também o que já existe, mas só se divergir do ML (diverge_olist); o peso
        líquido só muda se estiver vazio ou maior que o novo bruto.
        Relê o cadastro na hora da escrita e devolve os valores anteriores."""
        from app.utils.divergencia_dimensoes import diverge_olist
        novos = {
            "altura": medidas.get("altura"), "largura": medidas.get("largura"),
            "comprimento": medidas.get("comprimento"),
            "pesoBruto": medidas.get("peso_kg"), "pesoLiquido": medidas.get("peso_kg"),
        }

        def ajustar(body: Dict, detalhe: Dict) -> Optional[Dict]:
            dim = body["dimensoes"]
            if sobrescrever:
                if not diverge_olist(dim, medidas):
                    return None
                preenchidos = {k: v for k, v in novos.items() if v and k != "pesoLiquido"}
                liq = dim.get("pesoLiquido")
                if novos["pesoLiquido"] and (not liq or liq > novos["pesoLiquido"]):
                    preenchidos["pesoLiquido"] = novos["pesoLiquido"]
            else:
                preenchidos = {k: v for k, v in novos.items() if v and not dim.get(k)}
            if not preenchidos:
                return None
            anteriores = {k: dim.get(k) for k in preenchidos}
            dim.update(preenchidos)
            return {"preenchidos": preenchidos, "anteriores": anteriores}
        return self._reenviar_produto(produto_id, ajustar, "dimensões", max_retries)

    def _anexos(self, metodo: str, produto_id: str, body=None, max_retries: int = 3) -> Dict:
        """GET/PUT em /produtos/{id}/anexos (imagens). Devolve {"sucesso", "dados"|"erro"}."""
        return self._v3(metodo, f"/produtos/{produto_id}/anexos", body, max_retries)

    def marca_id(self, nome: str) -> Optional[int]:
        """id da marca com essa descrição; cria se não existir."""
        r = self._v3("GET", f"/marcas?descricao={urllib.parse.quote(nome)}")
        for m in ((r.get("dados") or {}).get("itens") or []) if r.get("sucesso") else []:
            if (m.get("descricao") or "").strip().lower() == nome.lower():
                return m.get("id")
        r = self._v3("POST", "/marcas", {"descricao": nome})
        return (r.get("dados") or {}).get("id") if r.get("sucesso") else None

    def atualizar_marca(self, produto_id: str, marca_id: int, sobrescrever: bool = False) -> Dict:
        def ajustar(body: Dict, detalhe: Dict) -> Optional[Dict]:
            atual = detalhe.get("marca") or {}
            if atual.get("id") == marca_id or (atual.get("id") and not sobrescrever):
                return None
            body["marca"] = {"id": marca_id}
            return {"anterior": atual.get("nome")}
        return self._reenviar_produto(produto_id, ajustar, "marca")

    def _v3(self, metodo: str, path: str, body=None, max_retries: int = 3) -> Dict:
        """Chamada genérica à API v3. Devolve {"sucesso", "dados"|"erro"}."""
        token = self.get_access_token()
        if not token:
            return {"sucesso": False, "erro": "Sem token válido da Olist (reconecte a integração)."}
        url = f"{self.API_BASE}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
        for tentativa in range(max_retries):
            self._throttle()
            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=metodo)
                with urllib.request.urlopen(req, timeout=30) as response:
                    texto = response.read().decode("utf-8") or "null"
                    return {"sucesso": True, "dados": json.loads(texto)}
            except urllib.error.HTTPError as e:
                if e.code == 429 and tentativa < max_retries - 1:
                    time.sleep(2.0 * (tentativa + 1))
                    continue
                return {"sucesso": False, "erro": f"Olist recusou (HTTP {e.code}): {e.read().decode('utf-8', errors='ignore')[:300]}"}
            except Exception as e:
                return {"sucesso": False, "erro": str(e)}
        return {"sucesso": False, "erro": "Olist recusou após retentativas (rate limit 429)."}

    def obter_anexos(self, produto_id: str) -> Dict:
        return self._anexos("GET", produto_id)

    def substituir_anexos(self, produto_id: str, urls: List[str], externo: bool = False) -> Dict:
        """Troca TODAS as imagens/anexos do produto pela lista de URLs, nessa ordem."""
        return self._anexos("PUT", produto_id, [{"url": u, "externo": externo} for u in urls])

    def atualizar_preco_descricao(self, produto_id: str, preco: Optional[float], descricao: Optional[str]) -> Dict:
        """Grava preço de venda e/ou descrição complementar (None = não mexe). Devolve os valores anteriores."""
        def ajustar(body: Dict, detalhe: Dict) -> Optional[Dict]:
            ant = {"preco": body["precos"]["preco"], "descricao": body.get("descricaoComplementar")}
            mudou = False
            if preco is not None and abs(float(ant["preco"] or 0) - preco) > 0.009:
                body["precos"]["preco"] = preco
                mudou = True
            if descricao is not None and (ant["descricao"] or "").strip() != descricao.strip():
                body["descricaoComplementar"] = descricao
                mudou = True
            return {"anteriores": ant} if mudou else None
        return self._reenviar_produto(produto_id, ajustar, "preço/descrição")

    def _reenviar_produto(self, produto_id: str, ajustar, rotulo: str, max_retries: int = 3) -> Dict:
        """
        A API v3 (PUT /produtos/{id}) exige o objeto completo do produto — não
        existe PATCH parcial. Por isso lemos o cadastro atual (obter_detalhes_completo)
        e reenviamos os mesmos dados, deixando `ajustar(body, detalhe)` trocar só o
        que precisa, para não apagar preço, categoria, dimensões etc. Os sub-objetos
        abaixo seguem exatamente o schema de escrita da Olist (AtualizarProdutoRequestModel
        no swagger oficial), que aceita menos campos que o de leitura.
        `ajustar` devolve dados extras do resultado, ou None = nada a alterar (não grava).
        """
        detalhe = self.obter_detalhes_completo(str(produto_id))
        if not detalhe:
            return {"sucesso": False, "erro": "Não foi possível ler o cadastro atual do produto na Olist."}

        dim = detalhe.get("dimensoes") or {}
        emb = dim.get("embalagem") or {}
        precos = detalhe.get("precos") or {}
        estoque = detalhe.get("estoque") or {}
        tributacao = detalhe.get("tributacao") or {}
        marca = detalhe.get("marca") or {}
        categoria = detalhe.get("categoria") or {}

        try:
            origem = int(detalhe.get("origem")) if detalhe.get("origem") not in (None, "") else None
        except (TypeError, ValueError):
            origem = None

        body = {
            "sku": detalhe.get("sku"),
            "descricao": detalhe.get("descricao"),
            "descricaoComplementar": detalhe.get("descricaoComplementar"),
            "unidade": detalhe.get("unidade"),
            "unidadePorCaixa": detalhe.get("unidadePorCaixa"),
            "ncm": detalhe.get("ncm"),
            "gtin": detalhe.get("gtin"),
            "origem": origem,
            "garantia": detalhe.get("garantia"),
            "observacoes": detalhe.get("observacoes"),
            "precos": {
                "preco": precos.get("preco"),
                "precoPromocional": precos.get("precoPromocional"),
                "precoCusto": precos.get("precoCusto"),
            },
            "dimensoes": {
                "largura": dim.get("largura"),
                "altura": dim.get("altura"),
                "comprimento": dim.get("comprimento"),
                "diametro": dim.get("diametro"),
                "pesoLiquido": dim.get("pesoLiquido"),
                "pesoBruto": dim.get("pesoBruto"),
            },
            "tributacao": {
                "gtinEmbalagem": tributacao.get("gtinEmbalagem"),
                "valorIPIFixo": tributacao.get("valorIPIFixo"),
                "classeIPI": tributacao.get("classeIPI"),
            },
            "estoque": {
                "controlar": estoque.get("controlar", True),
                "sobEncomenda": estoque.get("sobEncomenda", False),
                "minimo": estoque.get("minimo"),
                "maximo": estoque.get("maximo"),
                "diasPreparacao": estoque.get("diasPreparacao"),
                "localizacao": estoque.get("localizacao"),
            },
            "fornecedores": _fornecedores_validos(detalhe.get("fornecedores") or []),
        }
        # A Olist rejeita esses sub-objetos com id nulo ("Este valor não deve
        # ser nulo") — só reenvia quando o cadastro atual já tem um id.
        if marca.get("id"):
            body["marca"] = {"id": marca.get("id")}
        if categoria.get("id"):
            body["categoria"] = {"id": categoria.get("id")}
        if emb.get("id"):
            body["dimensoes"]["embalagem"] = {"id": emb.get("id"), "tipo": emb.get("tipo")}

        extra = ajustar(body, detalhe)
        if extra is None:
            return {"sucesso": True, "erro": None, "sem_alteracao": True}

        token = self.get_access_token()
        if not token:
            token = self.token_v2
            if not token:
                return {"sucesso": False, "erro": "Sem token válido da Olist (reconecte a integração)."}

        url = f"{self.API_BASE}/produtos/{produto_id}"
        post_data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}

        for tentativa in range(max_retries):
            self._throttle()
            try:
                req = urllib.request.Request(url, data=post_data, headers=headers, method="PUT")
                with urllib.request.urlopen(req, timeout=15) as response:
                    response.read()
                    return {"sucesso": True, "erro": None, **extra}
            except urllib.error.HTTPError as e:
                if e.code == 429 and tentativa < max_retries - 1:
                    reset = e.headers.get("x-ratelimit-reset") or e.headers.get("Retry-After")
                    try:
                        espera = min(float(reset), 15.0)
                    except (TypeError, ValueError):
                        espera = 2.0 * (tentativa + 1)
                    time.sleep(espera)
                    continue
                error_body = e.read().decode("utf-8", errors="ignore")
                print(f"[OLIST] Erro HTTP {e.code} ao atualizar {rotulo} do produto {produto_id}: {error_body[:500]}")
                return {"sucesso": False, "erro": f"Olist recusou (HTTP {e.code}): {error_body[:300]}"}
            except Exception as e:
                print(f"[OLIST] Erro ao atualizar {rotulo} do produto {produto_id}: {e}")
                return {"sucesso": False, "erro": str(e)}

        return {"sucesso": False, "erro": "Olist recusou após retentativas (rate limit 429)."}

    def sincronizar_historico_vendas(self, db, dias: int = 30) -> int:
        """
        Sincroniza histórico de vendas/pedidos da Olist para HistoricoVendas.
        Retorna número de vendas sincronizadas.
        """
        from app.models import HistoricoVendas
        from datetime import datetime, timedelta

        try:
            token = self.get_access_token()
            if not token:
                print("[OLIST] Token não disponível para sincronizar histórico")
                return 0

            # Data limite: últimos N dias
            data_limite = (datetime.utcnow() - timedelta(days=dias)).isoformat()

            # GET /pedidos com filtro de data
            url = f"{self.API_BASE}/pedidos?dataInicio={data_limite}"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=15) as response:
                dados = json.loads(response.read().decode("utf-8"))
                pedidos = dados.get("data", [])

                vendas_count = 0

                for pedido in pedidos:
                    pedido_id = pedido.get("numero", "")
                    data_venda_str = pedido.get("dataPedido", "")
                    itens_pedido = pedido.get("itens", [])

                    # Converter data
                    try:
                        data_venda = datetime.fromisoformat(data_venda_str.replace("Z", "+00:00"))
                    except:
                        data_venda = datetime.utcnow()

                    # Para cada item do pedido
                    for item in itens_pedido:
                        sku = item.get("sku", "")
                        produto_id = item.get("idProduto", "")
                        quantidade = int(item.get("quantidade", 0))
                        preco_unitario = float(item.get("precoUnitario", 0))
                        receita = quantidade * preco_unitario

                        # Verificar se já existe
                        existente = db.query(HistoricoVendas).filter(
                            HistoricoVendas.pedido_id == pedido_id,
                            HistoricoVendas.olist_sku == sku
                        ).first()

                        if not existente:
                            venda = HistoricoVendas(
                                olist_sku=sku,
                                olist_produto_id=produto_id,
                                data_venda=data_venda,
                                quantidade=quantidade,
                                preco_unitario=preco_unitario,
                                receita=receita,
                                marketplace="olist",
                                pedido_id=pedido_id
                            )
                            db.add(venda)
                            vendas_count += 1

                db.commit()
                print(f"[OLIST] {vendas_count} vendas sincronizadas")
                return vendas_count

        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8")
            print(f"[OLIST] Erro HTTP {e.code} ao sincronizar vendas: {error_body[:300]}")
            return 0
        except Exception as e:
            print(f"[OLIST] Erro ao sincronizar histórico de vendas: {e}")
            return 0

    def status(self) -> Dict:
        """Retorna status da integracao"""
        token = self.get_access_token()
        autorizado = token is not None

        return {
            "integrado": autorizado,
            "credenciais_configuradas": self.enabled,
            "autorizado": autorizado,
            "status": "OK Pronto" if autorizado else "PRECISA AUTORIZAR",
            "url_autorizacao": self.get_authorization_url() if (self.enabled and not autorizado) else None,
            "mensagem": (
                "Integracao ativa e funcionando!" if autorizado
                else "Acesse /api/olist/conectar para autorizar o aplicativo"
            )
        }

    def obter_imagem_produto(self, produto_id: str) -> Optional[str]:
        """Retorna a URL da 1a imagem do produto na Olist (campo 'anexos').
        Usado para mostrar a foto direto da Olist na Lista de Separação / Histórico.
        Retorna "" se o produto não tiver imagem e None se der erro (foto é opcional)."""
        if not produto_id:
            return None
        token = self.get_access_token()
        if not token:
            return None
        try:
            url = f"{self.API_BASE}/produtos/{produto_id}"
            self._throttle()  # respeita o rate limit (120/min)
            req = urllib.request.Request(
                url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, method="GET"
            )
            with urllib.request.urlopen(req, timeout=15) as response:
                data = json.loads(response.read().decode("utf-8"))

            # Tiny/Olist v3: anexos = [{"url": "...", "externo": true}, ...]
            for campo in ("anexos", "imagens"):
                lista = data.get(campo)
                if isinstance(lista, list):
                    for a in lista:
                        if isinstance(a, dict):
                            u = (a.get("url") or a.get("link") or "").strip()
                        else:
                            u = str(a or "").strip()
                        if u:
                            return u.replace("http://", "https://")
            return ""  # produto sem foto (≠ None = erro): quem chama pode cachear
        except Exception as e:
            print(f"[OLIST] Sem imagem para produto {produto_id}: {e}")
            return None

    def obter_produto_por_id(self, produto_id: str) -> Optional[Dict]:
        """Obtém um produto específico pela ID"""
        token = self.get_access_token()
        if not token:
            return None

        try:
            url = f"{self.API_BASE}/produtos/{produto_id}"
            headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
            req = urllib.request.Request(url, headers=headers, method="GET")

            with urllib.request.urlopen(req, timeout=15) as response:
                data = json.loads(response.read().decode("utf-8"))

                return {
                    "id": data.get("id", ""),
                    "sku": data.get("sku", ""),
                    "nome": data.get("descricao", ""),
                    "preco": float(data.get("precos", {}).get("preco", 0) if isinstance(data.get("precos"), dict) else 0),
                    "codigo_produto": data.get("sku", ""),
                    "estoque_atual": int(data.get("estoque", {}).get("quantidade", 0) if isinstance(data.get("estoque"), dict) else 0),
                }
        except Exception as e:
            print(f"[OLIST] Erro ao obter produto {produto_id}: {e}")
            return None


# Instancia global
olist = OlistIntegration()
