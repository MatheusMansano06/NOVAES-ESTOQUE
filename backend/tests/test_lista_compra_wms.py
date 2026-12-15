"""Lista de Compra nova: proxy só-leitura da lista pronta do WMS (nenhuma chamada real)."""
import httpx
import pytest
from starlette.testclient import TestClient

from app.main import app
from app.rotas import compras

ROTA = "/api/lista-compra"
TOKEN = "segredo-de-teste"
LISTA = {"gerado_em": "2026-12-11T10:00:00", "linhas": [{"sku": "A1", "comprar": 3}]}


class _Resp:
    def __init__(self, status: int, corpo):
        self.status_code = status
        self._corpo = corpo

    def json(self):
        if isinstance(self._corpo, Exception):
            raise self._corpo
        return self._corpo


@pytest.fixture
def wms(monkeypatch):
    """Troca o httpx.get do módulo; cada teste diz o que o WMS responde."""
    monkeypatch.setenv("FINANCEIRO_SHARED_READ_TOKEN", TOKEN)
    monkeypatch.setitem(compras._lista_cache, "dados", None)
    monkeypatch.setitem(compras._lista_cache, "em", 0.0)
    monkeypatch.setitem(compras._lista_cache, "falha_em", None)
    monkeypatch.setitem(compras._lista_cache, "erro", None)
    chamadas = []
    estado = {"resposta": _Resp(200, LISTA)}

    def falso_get(url, **kw):
        chamadas.append({"url": url, **kw})
        if isinstance(estado["resposta"], Exception):
            raise estado["resposta"]
        return estado["resposta"]

    monkeypatch.setattr(compras.httpx, "get", falso_get)
    return estado, chamadas


def test_sucesso_repassa_a_lista_e_manda_o_token(wms):
    _, chamadas = wms
    r = TestClient(app).get(ROTA)
    assert r.status_code == 200
    assert r.json() == {**LISTA, "desatualizada": False}
    assert chamadas[0]["url"].endswith("/api/financeiro-ml/lista-compra")
    assert chamadas[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert chamadas[0]["params"] == {"fresh": "false"}
    assert TOKEN not in r.text


def test_segunda_leitura_usa_a_copia(wms):
    _, chamadas = wms
    c = TestClient(app)
    c.get(ROTA)
    assert c.get(ROTA).json()["linhas"] == LISTA["linhas"]
    assert len(chamadas) == 1


def _envelhecer(chave: str, segundos: float):
    compras._lista_cache[chave] -= segundos


def test_fresh_pula_a_copia(wms):
    _, chamadas = wms
    c = TestClient(app)
    c.get(ROTA)
    _envelhecer("em", 16)
    assert c.get(ROTA, params={"fresh": "1"}).status_code == 200
    assert len(chamadas) == 2
    assert chamadas[1]["params"] == {"fresh": "true"}


def test_falha_com_copia_devolve_a_ultima_marcada_desatualizada(wms):
    estado, _ = wms
    c = TestClient(app)
    c.get(ROTA)
    _envelhecer("em", 16)
    estado["resposta"] = httpx.ConnectError("caiu")
    r = c.get(ROTA, params={"fresh": "1"})
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["desatualizada"] is True
    assert corpo["linhas"] == LISTA["linhas"]
    assert "não respondeu" in corpo["erro"]


def test_falha_sem_copia_da_503(wms):
    estado, _ = wms
    estado["resposta"] = _Resp(500, {"detail": "erro"})
    r = TestClient(app).get(ROTA)
    assert r.status_code == 503
    assert "HTTP 500" in r.json()["erro"]


def test_resposta_fora_do_formato_nao_vira_copia(wms):
    estado, _ = wms
    estado["resposta"] = _Resp(200, ValueError("não é json"))
    assert TestClient(app).get(ROTA).status_code == 503
    assert compras._lista_cache["dados"] is None


def test_sem_token_da_503_sem_chamar_o_wms(wms, monkeypatch):
    _, chamadas = wms
    monkeypatch.delenv("FINANCEIRO_SHARED_READ_TOKEN")
    r = TestClient(app).get(ROTA)
    assert r.status_code == 503
    assert r.json()["erro"] == "Conexão com o sistema do Júlio não configurada"
    assert chamadas == []


def test_fresh_logo_apos_busca_boa_usa_a_copia(wms):
    _, chamadas = wms
    c = TestClient(app)
    c.get(ROTA)
    r = c.get(ROTA, params={"fresh": "1"})
    assert r.status_code == 200 and r.json()["desatualizada"] is False
    assert len(chamadas) == 1


def test_depois_de_falhar_espera_30s_sem_chamar_o_wms(wms):
    estado, chamadas = wms
    estado["resposta"] = httpx.ReadTimeout("lento")
    c = TestClient(app)
    assert c.get(ROTA).status_code == 503
    r = c.get(ROTA, params={"fresh": "1"})
    assert r.status_code == 503 and "não respondeu" in r.json()["erro"]
    assert len(chamadas) == 1
    # Passada a espera, tenta de novo e volta a funcionar.
    _envelhecer("falha_em", 31)
    estado["resposta"] = _Resp(200, LISTA)
    assert c.get(ROTA).json()["desatualizada"] is False
    assert len(chamadas) == 2


def test_espera_apos_falha_devolve_a_copia_velha(wms):
    estado, chamadas = wms
    c = TestClient(app)
    c.get(ROTA)
    _envelhecer("em", 601)
    estado["resposta"] = httpx.ConnectError("caiu")
    assert c.get(ROTA).json()["desatualizada"] is True
    r = c.get(ROTA)
    assert r.json()["desatualizada"] is True and r.json()["linhas"] == LISTA["linhas"]
    assert len(chamadas) == 2
    assert isinstance(chamadas[0]["timeout"], httpx.Timeout)


# ---- última compra lida das notas daqui (WMS sem a chave dos agentes) ----
COMPRA = {"fornecedor": "Forn X", "quantidade": 50.0, "custo_unitario": 2.5}
SEM_NOTAS = {"compras_disponivel": False, "linhas": [
    {"sku": "A1", "necessidade": 100, "estoque": {"total": 30.0}, "em_conferencia": 0.0, "comprar": 70, "compras": []},
    {"sku": "B2", "necessidade": 10, "estoque": {"total": 4.0}, "em_conferencia": 0.0, "comprar": 6, "compras": []},
]}


def _notas(monkeypatch, skus):
    monkeypatch.setattr(compras.agentes, "compras_por_sku", lambda db: {"skus": skus})


def test_ultima_compra_vem_das_notas_e_conferencia_desconta(wms, monkeypatch):
    estado, _ = wms
    estado["resposta"] = _Resp(200, SEM_NOTAS)
    _notas(monkeypatch, {"A1": {"compras": [COMPRA], "em_conferencia": 20.0}})
    d = TestClient(app).get(ROTA).json()
    assert d["compras_disponivel"] is True
    a1, b2 = d["linhas"]
    assert (a1["compras"], a1["em_conferencia"], a1["comprar"]) == ([COMPRA], 20.0, 50)
    assert b2 == SEM_NOTAS["linhas"][1]


def test_wms_com_as_notas_passa_intacto(wms, monkeypatch):
    estado, _ = wms
    pronta = {**SEM_NOTAS, "compras_disponivel": True}
    estado["resposta"] = _Resp(200, pronta)
    _notas(monkeypatch, {"A1": {"compras": [COMPRA], "em_conferencia": 20.0}})
    assert TestClient(app).get(ROTA).json() == {**pronta, "desatualizada": False}


# ---- a caminho do Full ML: observação ----
@pytest.fixture
def caminho(monkeypatch):
    monkeypatch.setitem(compras._caminho_cache, "skus", None)
    monkeypatch.setitem(compras._caminho_cache, "em", None)


def test_a_caminho_usa_copia(caminho, monkeypatch):
    vezes = []
    monkeypatch.setattr(compras, "a_caminho_por_sku", lambda ml, db: vezes.append(1) or {"A1": 40})
    c = TestClient(app)
    assert c.get(ROTA + "/a-caminho").json() == {"disponivel": True, "skus": {"A1": 40}}
    c.get(ROTA + "/a-caminho")
    assert len(vezes) == 1


def test_a_caminho_sem_ml_avisa_indisponivel(caminho, monkeypatch):
    def quebra(ml, db):
        raise RuntimeError("ML fora")
    monkeypatch.setattr(compras, "a_caminho_por_sku", quebra)
    r = TestClient(app).get(ROTA + "/a-caminho")
    assert (r.status_code, r.json()) == (200, {"disponivel": False, "skus": {}})


def test_a_caminho_nao_conta_duas_vezes_o_mesmo_estoque(monkeypatch):
    from types import SimpleNamespace as N
    from app.utils import radar_full
    itens = [N(item_id="1", sku="a1"), N(item_id="2", sku="A1"), N(item_id="3", sku="B2")]
    class Db:
        def query(self, *_): return self
        def filter(self, *_): return self
        def all(self): return itens
    monkeypatch.setattr(radar_full, "_estoque_ao_vivo", lambda *_: (
        {"1": ["X"], "2": ["X", "Y"], "3": ["Z"]}, {"X": (5, 10), "Y": (0, 3), "Z": (9, 0)}))
    assert radar_full.a_caminho_por_sku(N(get_access_token=lambda: "t"), Db()) == {"A1": 13}
