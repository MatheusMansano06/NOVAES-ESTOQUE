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
    assert set(r[0]) == {"id", "type", "name", "finish_date", "price", "original_price",
                         "suggested_discounted_price", "min_discounted_price",
                         "max_discounted_price", "meli_percentage"}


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
