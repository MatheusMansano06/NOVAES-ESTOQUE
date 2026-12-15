import threading
from datetime import datetime, timedelta

import pytest

from app import promocao_ml
from app.models import Base, MercadoLivreItemCache, MLPromocaoStatus
from database import SessionLocal, engine

T0 = datetime(2026, 12, 1, 10, 0, 0)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)


@pytest.fixture
def db():
    Base.metadata.create_all(bind=engine)
    sessao = SessionLocal()
    sessao.query(MLPromocaoStatus).filter(MLPromocaoStatus.item_id.like("MLBPROMO%")).delete(synchronize_session=False)
    sessao.commit()
    yield sessao
    sessao.rollback()
    sessao.query(MLPromocaoStatus).filter(MLPromocaoStatus.item_id.like("MLBPROMO%")).delete(synchronize_session=False)
    sessao.query(MercadoLivreItemCache).filter(MercadoLivreItemCache.item_id.like("MLBPROMO%")).delete(synchronize_session=False)
    sessao.commit()
    sessao.close()


def test_primeira_vez_sem_promocao_marca_desde(db):
    s = promocao_ml.registrar(db, "MLBPROMO1", [], T0)
    assert s.tem_promocao is False
    assert s.sem_promocao_desde == T0


def test_com_promocao_limpa_desde_e_guarda_ultima(db):
    s = promocao_ml.registrar(db, "MLBPROMO1", [{"status": "started", "type": "SMART", "name": "Aumente"}], T0)
    assert s.tem_promocao is True
    assert s.sem_promocao_desde is None
    assert s.ultima_promocao == "Aumente (SMART)"


def test_saiu_da_promocao_reinicia_desde(db):
    promocao_ml.registrar(db, "MLBPROMO1", [{"status": "started", "type": "SMART", "name": "A"}], T0)
    s = promocao_ml.registrar(db, "MLBPROMO1", [], T1)
    assert s.sem_promocao_desde == T1
    s = promocao_ml.registrar(db, "MLBPROMO1", [], T2)
    assert s.sem_promocao_desde == T1


def test_sem_resposta_mantem_estado(db):
    promocao_ml.registrar(db, "MLBPROMO1", [{"status": "started", "type": "SMART", "name": "A"}], T0)
    s = promocao_ml.registrar(db, "MLBPROMO1", None, T1)
    assert s.tem_promocao is True
    assert s.erro
    assert s.verificado_em == T0


def test_primeira_vez_sem_resposta_depois_sem_promocao(db):
    s = promocao_ml.registrar(db, "MLBPROMO1", None, T0)
    assert s.verificado_em is None and s.erro
    s = promocao_ml.registrar(db, "MLBPROMO1", [], T1)
    assert s.tem_promocao is False
    assert s.sem_promocao_desde == T1
    assert s.verificado_em == T1
    assert s.erro is None


def test_desconto_proprio_nao_conta(db):
    s = promocao_ml.registrar(db, "MLBPROMO1", [{"status": "started", "type": "PRICE_DISCOUNT"}], T0)
    assert s.tem_promocao is False


def test_candidatas_filtra_status():
    resposta = [
        {"id": "C1", "type": "DEAL", "name": "Oferta", "status": "candidate", "price": 10, "extra": 1},
        {"id": "S1", "type": "DEAL", "status": "started"},
    ]
    r = promocao_ml.candidatas(resposta)
    assert [c["id"] for c in r] == ["C1"]
    assert set(r[0]) == {"id", "type", "name", "start_date", "finish_date", "price", "original_price",
                         "suggested_discounted_price", "min_discounted_price",
                         "max_discounted_price", "meli_percentage"}


def test_candidatas_exclui_desconto_proprio():
    resposta = [
        {"type": "PRICE_DISCOUNT", "status": "candidate", "price": 0},
        {"id": "C1", "type": "DEAL", "status": "candidate"},
    ]
    assert [c["id"] for c in promocao_ml.candidatas(resposta)] == ["C1"]


def test_candidatas_exclui_cupom():
    # Caso real (farol MLB5269708473): 3 aplicáveis + 6 cupons, que o ML mostra bloqueados no anúncio.
    resposta = [
        {"id": "P-1", "type": "DEAL", "name": "Natal", "status": "candidate"},
        {"id": "C-2", "type": "SELLER_CAMPAIGN", "name": "DEZEMBRO FERIAS", "status": "candidate"},
        {"id": "C-3", "type": "SELLER_COUPON_CAMPAIGN", "name": "Cupom de recompra", "status": "candidate"},
        {"id": "C-4", "type": "SELLER_COUPON_CAMPAIGN", "name": "Cupom de live", "status": "candidate"},
    ]
    assert [c["id"] for c in promocao_ml.candidatas(resposta)] == ["P-1", "C-2"]


def test_verificar_todos_simultaneo_retorna_sem_chamar_ml(monkeypatch):
    chamadas = []
    monkeypatch.setattr(promocao_ml.ml, "get_access_token", lambda: chamadas.append(1) or "token")
    assert promocao_ml._rodando.acquire(blocking=False)
    try:
        r = promocao_ml.verificar_todos()
    finally:
        promocao_ml._rodando.release()
    assert r == {"verificados": 0, "sem_promocao": 0, "erros": ["verificação já em andamento"]}
    assert chamadas == []
    assert promocao_ml._rodando.acquire(blocking=False)  # lock liberado após uso normal
    promocao_ml._rodando.release()


def test_verificar_todos_so_ativos(monkeypatch, db):
    db.add_all([MercadoLivreItemCache(item_id="MLBPROMO1", status="active", sku="A"),
                MercadoLivreItemCache(item_id="MLBPROMO2", status="paused", sku="P")])
    db.commit()
    consultados = []

    def responde(caminho, params, token):
        consultados.append(caminho)
        return []

    monkeypatch.setattr(promocao_ml.ml, "get_access_token", lambda: "token")
    monkeypatch.setattr(promocao_ml.ml, "_get_raw", responde)
    try:
        r = promocao_ml.verificar_todos()
    finally:  # o cache real também é varrido: limpa tudo que a rotina gravou
        ids = [c.rsplit("/", 1)[1] for c in consultados]
        db.query(MLPromocaoStatus).filter(MLPromocaoStatus.item_id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    assert "/seller-promotions/items/MLBPROMO1" in consultados
    assert "/seller-promotions/items/MLBPROMO2" not in consultados
    assert r["verificados"] >= 1 and r["erros"] == []


def test_verificar_todos_sem_token(monkeypatch):
    monkeypatch.setattr(promocao_ml.ml, "get_access_token", lambda: None)
    assert promocao_ml.verificar_todos()["erros"] == ["mercado_livre: sem autorização"]


# ---- rotas ----
from starlette.testclient import TestClient  # noqa: E402

import app.main  # noqa: E402
from app.models import CustoProduto  # noqa: E402


@pytest.fixture
def rota(db):
    yield TestClient(app.main.app)
    db.query(CustoProduto).filter(CustoProduto.produto_chave.like("SKUPROMO%")).delete(synchronize_session=False)
    db.commit()


def _anuncio(db, item_id, status="active", sku=None, desde=T0, tem=False, preco=100.0, original=None):
    db.add(MercadoLivreItemCache(item_id=item_id, status=status, titulo=f"T {item_id}", sku=sku,
                                 preco=preco, preco_original=original))
    db.add(MLPromocaoStatus(item_id=item_id, tem_promocao=tem, sem_promocao_desde=None if tem else desde,
                            verificado_em=T1, promocoes_json='[{"id":"P1","status":"candidate","type":"DEAL","name":"X"}]'))
    db.commit()


def _itens(rota):
    r = rota.get("/api/ml/sem-promocao")
    assert r.status_code == 200
    return r.json(), [i for i in r.json()["itens"] if i["item_id"].startswith("MLBPROMO")]


def test_lista_so_sem_promocao_e_ativos(db, rota):
    _anuncio(db, "MLBPROMO1")
    _anuncio(db, "MLBPROMO2", status="paused")
    _anuncio(db, "MLBPROMO3", tem=True)
    corpo, itens = _itens(rota)
    assert [i["item_id"] for i in itens] == ["MLBPROMO1"]
    assert corpo["verificado_em"] is not None
    assert itens[0]["candidatas"][0]["id"] == "P1"


def test_custo_ausente_vem_none(db, rota):
    _anuncio(db, "MLBPROMO1", sku="SKUPROMO1", original=150.0)
    _anuncio(db, "MLBPROMO2", sku="SKUPROMO2")
    db.add(CustoProduto(produto_chave="SKUPROMO2", custo=12.5))
    db.commit()
    _, itens = _itens(rota)
    por_id = {i["item_id"]: i for i in itens}
    assert por_id["MLBPROMO1"]["custo"] is None and por_id["MLBPROMO1"]["preco_cheio"] == 150.0
    assert por_id["MLBPROMO2"]["custo"] == 12.5 and por_id["MLBPROMO2"]["preco_cheio"] == 100.0


def test_ordem_mais_antigo_primeiro(db, rota):
    _anuncio(db, "MLBPROMO1", desde=T2)
    _anuncio(db, "MLBPROMO2", desde=T0)
    _, itens = _itens(rota)
    assert [i["item_id"] for i in itens] == ["MLBPROMO2", "MLBPROMO1"]


def test_nunca_verificado_nao_aparece(db, rota):
    _anuncio(db, "MLBPROMO1")
    db.get(MLPromocaoStatus, "MLBPROMO1").verificado_em = None
    db.commit()
    assert _itens(rota)[1] == []


def test_verificar_responde_na_hora(rota, monkeypatch):
    chamado = threading.Event()
    monkeypatch.setattr(promocao_ml, "verificar_todos", chamado.set)
    assert rota.post("/api/ml/sem-promocao/verificar").json() == {"ok": True}
    assert chamado.wait(2)


def test_inscrever_reverifica_item(rota, monkeypatch):
    from app.rotas import mercado_livre as rml
    visto = []
    monkeypatch.setattr(rml.ml, "inscrever_em_promocao", lambda *a: {"ok": True})
    monkeypatch.setattr(promocao_ml, "verificar_item", visto.append)
    r = rota.post("/api/ml/promocoes/itens/MLBPROMO1/inscrever", json={"promotion_id": "P1", "promotion_type": "DEAL"})
    assert r.status_code == 200 and visto == ["MLBPROMO1"]


def test_inscrever_ok_mesmo_se_reverificar_falhar(rota, monkeypatch):
    from app.rotas import mercado_livre as rml
    def quebra(_):
        raise RuntimeError("banco")
    monkeypatch.setattr(rml.ml, "inscrever_em_promocao", lambda *a: {"ok": True})
    monkeypatch.setattr(promocao_ml, "verificar_item", quebra)
    r = rota.post("/api/ml/promocoes/itens/MLBPROMO1/inscrever", json={"promotion_id": "P1", "promotion_type": "DEAL"})
    assert r.status_code == 200 and r.json()["ok"] is True
