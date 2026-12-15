"""Compras por SKU para a Lista de Compra do WMS: só lê, abre com a chave dos agentes."""
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

from app import agentes, seguranca
from app.main import app
from app.models import ItemEstoque, NotaFiscal, StatusEstoque
from database import Base

ROTA = "/api/agentes/compras-por-sku"
CHAVE = "chave-de-teste-dos-agentes"


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _nf(db, numero, fornecedor, dia, itens):
    nf = NotaFiscal(numero_nf=numero, fornecedor=fornecedor, cnpj="00.000.000/0001-00",
                    data_emissao=datetime(2026, 10, dia), xml_processado="<xml muito grande/>")
    nf.itens = [ItemEstoque(**i) for i in itens]
    db.add(nf)
    db.commit()


def test_ultimas_cinco_compras_mais_nova_primeiro(db):
    for dia in range(1, 7):
        _nf(db, f"NF{dia}", f"Forn {dia}", dia, [dict(olist_sku="retr01", quantidade_nf=10 * dia,
                                                      quantidade_confirmada=None, preco_unitario=1.5 * dia,
                                                      status=StatusEstoque.CONFIRMADO)])
    compras = agentes.compras_por_sku(db)["skus"]["RETR01"]["compras"]
    assert [c["fornecedor"] for c in compras] == ["Forn 6", "Forn 5", "Forn 4", "Forn 3", "Forn 2"]
    assert compras[0] == {"fornecedor": "Forn 6", "cnpj": "00.000.000/0001-00", "nf_numero": "NF6",
                          "data_emissao": "2026-10-06T00:00:00", "quantidade": 60.0, "custo_unitario": 9.0}


def test_quantidade_confirmada_vale_mais_que_a_da_nota(db):
    _nf(db, "NF1", "X", 1, [dict(olist_sku="A", quantidade_nf=10, quantidade_confirmada=8,
                                 preco_unitario=2, status=StatusEstoque.CONFIRMADO)])
    assert agentes.compras_por_sku(db)["skus"]["A"]["compras"][0]["quantidade"] == 8.0


def test_quarentena_soma_em_conferencia_e_sem_vinculo_fica_fora(db):
    _nf(db, "NF1", "X", 1, [
        dict(olist_sku="A", quantidade_nf=10, preco_unitario=2, status=StatusEstoque.QUARENTENA),
        dict(olist_sku="a", quantidade_nf=5, preco_unitario=2, status=StatusEstoque.QUARENTENA),
        dict(olist_sku="A", quantidade_nf=7, preco_unitario=2, status=StatusEstoque.CONFIRMADO),
        dict(olist_sku=None, quantidade_nf=99, preco_unitario=2, status=StatusEstoque.QUARENTENA),
    ])
    skus = agentes.compras_por_sku(db)["skus"]
    assert skus["A"]["em_conferencia"] == 15.0
    assert set(skus) == {"A"}


@pytest.fixture
def chave(monkeypatch):
    monkeypatch.setattr(seguranca, "CHAVE_AGENTES", CHAVE)
    monkeypatch.setattr(agentes, "compras_por_sku", lambda db: {"skus": {}, "gerado_em": "x"})


def test_sem_chave_le_como_operador_anonimo(chave):  # sem PIN (adendo 2): sem cookie = operador anônimo
    assert TestClient(app).get(ROTA).status_code == 200


def test_chave_certa_le(chave):
    r = TestClient(app).get(ROTA, headers={"x-chave-agentes": CHAVE})
    assert r.status_code == 200 and r.json()["skus"] == {}


def test_chave_nao_permite_alterar(chave):
    assert TestClient(app).post(ROTA, headers={"x-chave-agentes": CHAVE}).status_code in (401, 405)


def test_quarentena_que_ja_subiu_para_a_olist_nao_conta_de_novo(db):
    _nf(db, "NF1", "X", 1, [
        dict(olist_sku="A", quantidade_nf=10, preco_unitario=2, status=StatusEstoque.QUARENTENA,
             estoque_olist_atualizado_em=datetime(2026, 10, 2)),
        dict(olist_sku="A", quantidade_nf=4, preco_unitario=2, status=StatusEstoque.QUARENTENA),
    ])
    assert agentes.compras_por_sku(db)["skus"]["A"]["em_conferencia"] == 4.0
