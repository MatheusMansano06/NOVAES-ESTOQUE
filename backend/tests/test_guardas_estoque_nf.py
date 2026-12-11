"""Guardas da entrada de NF e dos vínculos salvos (auditoria 11/12/2026: I2, I4, I9).
Nenhuma chamada real à Olist: OlistIntegration.atualizar_estoque é trocada por um registrador."""

import threading
import uuid
from datetime import datetime

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app.integracoes.olist import OlistIntegration
from app.models import EmbaleFU, ItemEmbaleFU, ItemEstoque, NotaFiscal, VinculoOlist
from app.rotas import comum, olist as rota_olist
from database import SessionLocal

app_teste = Starlette(routes=[
    Route("/api/atualizar", rota_olist.atualizar_estoque_olist, methods=["POST"]),
    Route("/api/vinculo/deletar", rota_olist.olist_deletar_vinculo, methods=["POST"]),
])
cliente = TestClient(app_teste)


@pytest.fixture
def escritas(monkeypatch):
    lista = []

    def fake(self, produto_id, quantidade, tipo="E", **_):
        lista.append((str(produto_id), float(quantidade), tipo))
        return True

    monkeypatch.setattr(OlistIntegration, "atualizar_estoque", fake)
    return lista


@pytest.fixture
def nf():
    db = SessionLocal()
    pid = f"t-{uuid.uuid4().hex[:8]}"
    n = NotaFiscal(numero_nf=f"T{uuid.uuid4().hex[:10]}", serie="1", fornecedor="x")
    db.add(n)
    db.flush()
    itens = [ItemEstoque(nf_id=n.id, codigo_produto=f"C{i}", descricao="d", quantidade_nf=10,
                         preco_unitario=1, olist_produto_id=pid, olist_sku="SKU") for i in range(2)]
    db.add_all(itens)
    db.commit()
    ids = [i.id for i in itens]
    yield db, pid, ids
    db.rollback()
    db.query(ItemEstoque).filter(ItemEstoque.nf_id == n.id).delete()
    db.query(NotaFiscal).filter_by(id=n.id).delete()
    db.commit()
    db.close()


def _marcar_enviado(db, ids):
    for i in ids:
        it = db.get(ItemEstoque, i)
        it.estoque_olist_atualizado_em = datetime.utcnow()
        it.quantidade_olist_enviada = 10
    db.commit()


def test_reserva_nf_pula_item_nao_enviar():
    db = SessionLocal()
    pid = f"t-{uuid.uuid4().hex[:8]}"
    e = EmbaleFU(nome_embalde="t", arquivo_original="t.pdf", arquivo_uuid=f"t-{uuid.uuid4()}")
    db.add(e)
    db.flush()
    it = ItemEmbaleFU(embalde_id=e.id, titulo_anuncio="X", sku_inbound="XSKU", quantidade_separada=40,
                      quantidade_baixar=40, olist_produto_id=pid, nao_enviar=1)
    db.add(it)
    db.commit()
    eid, iid = e.id, it.id
    try:
        assert comum._calcular_reserva_inbound(db, pid, "", disponivel=300, aplicar=True)[0] == 0
        db.commit()
        assert (db.get(ItemEmbaleFU, iid).quantidade_baixada or 0) == 0
    finally:
        db.rollback()
        db.query(ItemEmbaleFU).filter_by(id=iid).delete()
        db.query(EmbaleFU).filter_by(id=eid).delete()
        db.commit()
        db.close()


def test_subir_nf_repetida_recusa_409(nf, escritas):
    db, pid, ids = nf
    corpo = {"item_id": ids[0], "item_ids": ids, "quantidade": 20, "tipo": "E"}
    assert cliente.post("/api/atualizar", json=corpo).status_code == 200
    assert len(escritas) == 1
    r = cliente.post("/api/atualizar", json=corpo)
    assert r.status_code == 409
    assert sorted(r.json()["ja_enviados"]) == sorted(ids)
    assert "erro" in r.json()
    assert len(escritas) == 1


def test_subir_nf_repetida_com_forcar_aceita(nf, escritas):
    db, pid, ids = nf
    corpo = {"item_id": ids[0], "item_ids": ids, "quantidade": 20, "tipo": "E"}
    assert cliente.post("/api/atualizar", json=corpo).status_code == 200
    assert cliente.post("/api/atualizar", json={**corpo, "forcar": True}).status_code == 200
    assert len(escritas) == 2


def test_subir_nf_parcial_recusa_409_sem_postar(nf, escritas):
    db, pid, ids = nf
    _marcar_enviado(db, ids[:1])
    r = cliente.post("/api/atualizar", json={"item_id": ids[0], "item_ids": ids, "quantidade": 20, "tipo": "E"})
    assert r.status_code == 409
    j = r.json()
    assert j["ja_enviados"] == ids[:1] and j["pendentes"] == ids[1:]
    assert j["erro"] == j["error"]
    assert escritas == []


def test_subir_nf_parcial_somente_pendentes_posta_quantidade_exata(nf, escritas):
    db, pid, ids = nf
    _marcar_enviado(db, ids[:1])
    corpo = {"item_id": ids[0], "item_ids": ids, "quantidade": 7, "tipo": "E", "somente_pendentes": True}
    assert cliente.post("/api/atualizar", json=corpo).status_code == 200
    assert escritas == [(pid, 7.0, "E")]
    db.expire_all()
    assert db.get(ItemEstoque, ids[1]).estoque_olist_atualizado_em is not None
    # segunda vez: tudo enviado -> 409
    assert cliente.post("/api/atualizar", json=corpo).status_code == 409
    assert len(escritas) == 1


def test_subir_nf_quantidade_fracionada_ou_negativa_400(nf, escritas):
    db, pid, ids = nf
    for q in (2.5, -1, "x"):
        r = cliente.post("/api/atualizar", json={"item_id": ids[0], "item_ids": ids, "quantidade": q})
        assert r.status_code == 400 and r.json()["erro"] == r.json()["error"]
    assert escritas == []


def test_subir_nf_falha_na_olist_libera_reserva(nf, monkeypatch):
    db, pid, ids = nf
    monkeypatch.setattr(OlistIntegration, "atualizar_estoque", lambda self, *a, **k: False)
    r = cliente.post("/api/atualizar", json={"item_id": ids[0], "item_ids": ids, "quantidade": 20})
    assert r.status_code == 500
    db.expire_all()
    assert all(db.get(ItemEstoque, i).estoque_olist_atualizado_em is None for i in ids)


def test_subir_nf_simultanea_so_uma_posta(nf, escritas, monkeypatch):
    db, pid, ids = nf
    barreira = threading.Barrier(2, timeout=10)
    original = rota_olist._reservar_itens_nf

    def reservar(*a, **k):
        barreira.wait()
        return original(*a, **k)

    monkeypatch.setattr(rota_olist, "_reservar_itens_nf", reservar)
    corpo = {"item_id": ids[0], "item_ids": ids, "quantidade": 20, "tipo": "E"}
    codigos = []

    def disparar():
        codigos.append(TestClient(app_teste).post("/api/atualizar", json=corpo).status_code)

    ts = [threading.Thread(target=disparar) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codigos) == [200, 409]
    assert len(escritas) == 1


def test_deletar_vinculo_nao_mexe_na_olist(nf, escritas):
    db, pid, ids = nf
    _marcar_enviado(db, ids)
    v = VinculoOlist(nf_codigo="C0", nf_descricao="d", olist_produto_id=pid, olist_sku="SKU", olist_nome="n")
    db.add(v)
    db.commit()
    vid = v.id
    r = cliente.post("/api/vinculo/deletar", json={"id": vid})
    assert r.status_code == 200
    assert escritas == []
    db.expire_all()
    assert db.get(VinculoOlist, vid) is None
    assert db.get(ItemEstoque, ids[0]).estoque_olist_atualizado_em is not None
