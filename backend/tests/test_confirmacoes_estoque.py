"""O número que o operador confirmou é o número gravado (auditoria 11/12/2026, Task 5).
Prévia do desfazer, transferência do vínculo, subida da NF, estoque/duplicação no ML, baixa de
embalagens e o job que encerra inbounds. Nada fala com a Olist ou o ML de verdade."""

import threading
import time
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app import jobs, seguranca
from app.integracoes.mercado_livre import MLIntegration
from app.models import ItemEstoque
from app.rotas import inbound, olist as rota_olist
from app.rotas.comum import _registrar_log_operacao
from app.utils import embalagens
from database import SessionLocal
# Fixtures compartilhadas (FakeOlist e inbounds descartáveis).
from tests.test_guardas_estoque_inbound import OPERADOR, REQ, _item, fake, inbound_teste  # noqa: F401
from tests.test_guardas_estoque_nf import escritas, nf  # noqa: F401

app_teste = Starlette(routes=[
    Route("/api/e/{embale_id}/i/{item_id}/desfazer", inbound.desfazer_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/desfazer", inbound.previa_desfazer_item_embale, methods=["GET"]),
    Route("/api/e/{embale_id}/i/{item_id}/vincular", inbound.vincular_item_embale, methods=["POST"]),
    Route("/api/atualizar", rota_olist.atualizar_estoque_olist, methods=["POST"]),
])
cliente = TestClient(seguranca.ProtecaoApi(app_teste))


def _baixa_registrada(iid, eid, qtd):
    """Item baixado com o log da baixa (o desfazer lê o efeito pelos logs)."""
    _registrar_log_operacao(REQ, "baixa_item_full", "item_embale", iid, "baixa teste",
                            {"embale_id": eid, "item_id": iid, "quantidade": qtd, "status": "ok"})


# ---------------------------------------------------------------- desfazer

def test_previa_do_desfazer_mostra_movimentos_e_nao_escreve(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=7, olist_produto_id="DESF-P")])
    _baixa_registrada(iid, eid, 7)
    r = cliente.get(f"/api/e/{eid}/i/{iid}/desfazer", headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert r.json()["movimentos"] == [{"produto_id": "DESF-P", "sku": "", "ajuste": 7.0, "tipo": "E", "quantidade": 7.0}]
    assert fake.escritas == [] and _item(iid).baixa_aplicada == 1


def test_previa_do_desfazer_item_pendente_recusa(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict()])
    assert cliente.get(f"/api/e/{eid}/i/{iid}/desfazer", headers=OPERADOR).status_code == 400


def test_desfazer_com_movimentos_diferentes_da_previa_recusa_409(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=7, olist_produto_id="DESF-M")])
    _baixa_registrada(iid, eid, 7)
    previa = cliente.get(f"/api/e/{eid}/i/{iid}/desfazer", headers=OPERADOR).json()["movimentos"]
    errado = [{**previa[0], "ajuste": 5.0}]
    r = cliente.post(f"/api/e/{eid}/i/{iid}/desfazer", json={"movimentos_esperados": errado}, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["status"] == "mudou", r.text
    assert fake.escritas == [] and _item(iid).baixa_aplicada == 1  # nada lançado, reserva solta

    r = cliente.post(f"/api/e/{eid}/i/{iid}/desfazer", json={"movimentos_esperados": previa}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("DESF-M", 7.0, "E")]
    assert _item(iid).baixa_aplicada == 0


# ---------------------------------------------------------------- vínculo

def test_vincular_transferencia_com_quantidade_diferente_recusa_409(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=6, olist_produto_id="VELHO-1")])
    corpo = {"olist_produto_id": "NOVO-1", "olist_sku": "N", "olist_nome": "Novo"}
    r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular", json={**corpo, "quantidade_transferir": 10}, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["status"] == "mudou", r.text
    assert fake.escritas == []
    it = _item(iid)
    assert it.olist_produto_id == "VELHO-1" and it.baixa_aplicada == 1

    r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular", json={**corpo, "quantidade_transferir": 6}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("VELHO-1", 6.0, "E"), ("NOVO-1", 6.0, "S")]


# ---------------------------------------------------------------- NF

def test_subir_nf_com_numero_diferente_do_confirmado_recusa_409(nf, escritas):
    db, pid, ids = nf
    corpo = {"item_id": ids[0], "item_ids": ids, "quantidade": 20, "tipo": "E"}
    r = cliente.post("/api/atualizar", json={**corpo, "quantidade_olist_esperada": 15})
    assert r.status_code == 409 and r.json()["mudou"] is True, r.text
    assert r.json()["quantidade_olist"] == 20
    assert escritas == []
    db.expire_all()
    assert all(db.get(ItemEstoque, i).estoque_olist_atualizado_em is None and db.get(ItemEstoque, i).envio_olist_estado is None
               for i in ids)  # itens soltos: dá para confirmar de novo

    r = cliente.post("/api/atualizar", json={**corpo, "quantidade_olist_esperada": 20})
    assert r.status_code == 200, r.text
    assert escritas == [(pid, 20.0, "E")]


def test_balanco_nf_com_total_diferente_do_confirmado_recusa_409(nf, escritas):
    db, pid, ids = nf
    corpo = {"item_id": ids[0], "quantidade": 10, "estoque_real": 4}
    r = cliente.post("/api/atualizar", json={**corpo, "quantidade_olist_esperada": 10})
    assert r.status_code == 409 and r.json()["quantidade_olist"] == 14, r.text
    assert escritas == []
    r = cliente.post("/api/atualizar", json={**corpo, "quantidade_olist_esperada": 14})
    assert r.status_code == 200, r.text
    assert escritas == [(pid, 14.0, "B")]


# ---------------------------------------------------------------- Mercado Livre

@pytest.fixture
def ml_falso(monkeypatch):
    chamadas = []
    origem = {"id": "MLB1", "title": "T", "category_id": "C", "price": 10, "available_quantity": 4,
              "pictures": [], "attributes": [], "status": "active", "shipping": {}}

    def get(self, caminho, params=None):
        chamadas.append(("GET", caminho))
        return dict(origem)

    def req(self, metodo, caminho, corpo=None, *a, **k):
        chamadas.append((metodo, caminho, corpo))
        return {"id": "MLB2", "permalink": "x"} if metodo == "POST" and caminho == "/items" else {"ok": True}

    monkeypatch.setattr(MLIntegration, "_get", get)
    monkeypatch.setattr(MLIntegration, "_request_json", req)
    monkeypatch.setattr(MLIntegration, "sync_item", lambda self, *a, **k: None)
    return SimpleNamespace(chamadas=chamadas, origem=origem, ml=MLIntegration.__new__(MLIntegration))


@pytest.mark.parametrize("qtd", [3.5, "2.5", True, "abc", -1])
def test_ml_estoque_fracao_ou_invalido_recusa_sem_escrever(ml_falso, qtd):
    r = ml_falso.ml.atualizar_quantidade("MLB1", qtd)
    assert r.get("erro") and r.get("status_code") == 400, r
    assert ml_falso.chamadas == []


def test_ml_estoque_inteiro_grava_o_numero(ml_falso):
    r = ml_falso.ml.atualizar_quantidade("MLB1", 7.0)
    assert r.get("ok"), r
    assert ("PUT", "/items/MLB1", {"available_quantity": 7}) in ml_falso.chamadas


def test_ml_duplicar_previa_e_estoque_diferente_recusa(ml_falso):
    previa = ml_falso.ml.previa_duplicar("MLB1")
    assert previa["estoque"] == 4 and previa["variacoes"] == []
    assert not any(c[0] == "POST" for c in ml_falso.chamadas)  # prévia não cria nada

    r = ml_falso.ml.duplicar_anuncio("MLB1", estoque_esperado=9)
    assert r.get("status_code") == 409 and r.get("estoque") == 4, r
    assert not any(c[0] == "POST" for c in ml_falso.chamadas)

    r = ml_falso.ml.duplicar_anuncio("MLB1", estoque_esperado=4)
    assert r.get("ok") and r["novo_id"] == "MLB2", r
    post = next(c for c in ml_falso.chamadas if c[0] == "POST" and c[1] == "/items")
    assert post[2]["available_quantity"] == 4


def test_ml_duplicar_previa_soma_variacoes(ml_falso):
    ml_falso.origem["variations"] = [
        {"attribute_combinations": [{"value_name": "Azul"}], "available_quantity": 2},
        {"attribute_combinations": [{"value_name": "Preto"}], "available_quantity": 5},
    ]
    previa = ml_falso.ml.previa_duplicar("MLB1")
    assert previa["estoque"] == 7
    assert previa["variacoes"] == [{"combinacao": "Azul", "quantidade": 2}, {"combinacao": "Preto", "quantidade": 5}]


# ---------------------------------------------------------------- embalagens

class _DbFalso:
    """Sessão mínima: a mesma linha de anúncio para as duas threads (o checkpoint é compartilhado)."""

    def __init__(self, linhas):
        self.linhas = linhas
        self.movimentos = []

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def all(self):
        return self.linhas

    def add(self, obj):
        self.movimentos.append(obj)

    def commit(self):
        pass

    def expire_all(self):
        pass


def test_baixa_de_embalagem_simultanea_desconta_uma_vez(monkeypatch):
    caixa = SimpleNamespace(id=1, estoque_atual=100, atualizado_em=None)
    linha = SimpleNamespace(item_id="MLB1", sku="S", vendidos=5, embalagem_baixa_vendidos=0, dimensoes_json=None)
    monkeypatch.setattr(embalagens, "_caixas_e_inserts", lambda db: ([caixa], [caixa], []))
    monkeypatch.setattr(embalagens, "_vinculos", lambda db: {})
    monkeypatch.setattr(embalagens, "resolver_caixa", lambda *a: caixa)

    def devagar(_):  # alarga a janela entre ler o checkpoint e gravá-lo
        time.sleep(0.3)
        return None

    monkeypatch.setattr(embalagens, "dims_do_produto", devagar)
    db = _DbFalso([linha])
    threads = [threading.Thread(target=embalagens.processar_baixas_embalagem, args=(db,)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert caixa.estoque_atual == 95  # 5 vendas, descontadas uma vez só
    assert len(db.movimentos) == 1


# ---------------------------------------------------------------- job de encerrar inbounds

def test_job_nao_encerra_inbound_com_reserva_parcial_pendente(monkeypatch):
    """Sessão falsa: o job só enxerga estes três inbounds (não encerra nada do banco de verdade)."""
    def inb(*itens):
        return SimpleNamespace(id=len(itens), numero_inbound="T", status="processando", data_encerramento=None,
                               itens=[SimpleNamespace(id=n, **c) for n, c in enumerate(itens)])

    segurado = inb(dict(baixa_aplicada=0, quantidade_baixada=4))           # NF segurou 4, baixa não saiu
    em_voo = inb(dict(baixa_aplicada=2, quantidade_baixada=None))           # escrita em voo/incerta
    limpo = inb(dict(baixa_aplicada=1, quantidade_baixada=10), dict(baixa_aplicada=0, quantidade_baixada=None))
    sessao = _DbFalso([segurado, em_voo, limpo])
    sessao.rollback = sessao.close = lambda: None
    monkeypatch.setattr(jobs, "SessionLocal", lambda: sessao)
    jobs.encerrar_inbounds_vencidos()
    assert [x.status for x in (segurado, em_voo, limpo)] == ["processando", "processando", "encerrado"]
