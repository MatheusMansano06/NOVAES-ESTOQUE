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


def test_fresh_pula_a_copia(wms):
    _, chamadas = wms
    c = TestClient(app)
    c.get(ROTA)
    assert c.get(ROTA, params={"fresh": "1"}).status_code == 200
    assert len(chamadas) == 2
    assert chamadas[1]["params"] == {"fresh": "true"}


def test_falha_com_copia_devolve_a_ultima_marcada_desatualizada(wms):
    estado, _ = wms
    c = TestClient(app)
    c.get(ROTA)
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
