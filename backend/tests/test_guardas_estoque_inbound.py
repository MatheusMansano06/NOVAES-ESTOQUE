"""Guardas do servidor na separação FULL (auditoria 11/12/2026: C1, C3, I1, I3, I8 e menores).
Nenhuma chamada real à Olist: tudo passa pelo FakeOlist abaixo."""

import asyncio
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app import seguranca
from app.integracoes.olist import OlistIntegration
from app.models import EmbaleFU, ItemEmbaleFU, LogOperacao
from app.rotas import inbound
from app.rotas.comum import _registrar_log_operacao
from database import SessionLocal

app_teste = Starlette(routes=[
    Route("/api/e/{embale_id}", inbound.deletar_embale, methods=["DELETE"]),
    Route("/api/e/{embale_id}/confirmar-baixa", inbound.confirmar_baixa_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/baixa", inbound.baixa_item_individual, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/balancear", inbound.balancear_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/balancear-kit", inbound.balancear_kit_componentes_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/baixar-kit", inbound.baixar_kit_componentes_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/vincular", inbound.vincular_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/qtd", inbound.ajustar_quantidade_full_embale, methods=["POST"]),
])
cliente = TestClient(seguranca.ProtecaoApi(app_teste))
OPERADOR = {"Cookie": f"{seguranca.COOKIE}={seguranca.criar_sessao(7, 'Joao', 'operador')}"}
REQ = SimpleNamespace(scope={"sessao": {"id": None, "nome": "Teste", "papel": "operador"}})


class FakeOlist:
    """Registra toda escrita; leituras devolvem o que o teste configurar."""

    def __init__(self, saldo=50, kits=(), espera=0.0):
        self.escritas = []
        self.leituras = 0
        self.saldo = saldo
        self.kits = set(kits)
        self.espera = espera
        self._lock = threading.Lock()

    def atualizar_estoque(self, _self, produto_id, quantidade, tipo="S", observacao="", **_):
        time.sleep(self.espera)
        with self._lock:
            self.escritas.append((str(produto_id), float(quantidade), tipo))
        return True

    def obter_estoque(self, _self, produto_id, usar_cache=True, **_):
        self.leituras += 1
        return {"saldo": self.saldo}

    def obter_detalhes_completo(self, _self, produto_id, **_):
        return {"tipo": "K" if str(produto_id) in self.kits else "S", "kit": [], "sku": ""}


@pytest.fixture
def fake(monkeypatch):
    f = FakeOlist()
    monkeypatch.setattr(OlistIntegration, "atualizar_estoque", lambda s, **kw: f.atualizar_estoque(s, **kw))
    monkeypatch.setattr(OlistIntegration, "obter_estoque", lambda s, pid, **kw: f.obter_estoque(s, pid, **kw))
    monkeypatch.setattr(OlistIntegration, "obter_detalhes_completo", lambda s, pid, **kw: f.obter_detalhes_completo(s, pid, **kw))
    monkeypatch.setattr(OlistIntegration, "buscar_produtos", lambda s, *a, **kw: [])
    monkeypatch.setattr(OlistIntegration, "buscar_kit_por_codigo", lambda s, *a, **kw: (None, None))
    return f


@pytest.fixture
def inbound_teste():
    """Cria inbounds/itens e apaga tudo no fim (itens, logs, inbounds)."""
    criados = {"embales": [], "itens": []}

    def criar(itens, status="processando"):
        db = SessionLocal()
        e = EmbaleFU(nome_embalde="teste-guardas", arquivo_original="t.pdf",
                     arquivo_uuid=f"t-{uuid.uuid4()}", status=status)
        db.add(e)
        db.flush()
        ids = []
        for campos in itens:
            base = dict(titulo_anuncio="Produto teste", sku_inbound="SKU-T", quantidade_separada=10,
                        olist_produto_id=f"p-{uuid.uuid4().hex[:8]}", olist_estoque_antes=50.0,
                        baixa_aplicada=0, validado=1)
            it = ItemEmbaleFU(embalde_id=e.id, **{**base, **campos})
            db.add(it)
            db.flush()
            ids.append(it.id)
        db.commit()
        criados["embales"].append(e.id)
        criados["itens"].extend(ids)
        eid = e.id
        db.close()
        return eid, ids

    yield criar

    db = SessionLocal()
    db.query(LogOperacao).filter(LogOperacao.entidade_tipo == "item_embale",
                                 LogOperacao.entidade_id.in_([str(i) for i in criados["itens"]])).delete(synchronize_session=False)
    db.query(ItemEmbaleFU).filter(ItemEmbaleFU.id.in_(criados["itens"])).delete(synchronize_session=False)
    db.query(EmbaleFU).filter(EmbaleFU.id.in_(criados["embales"])).delete(synchronize_session=False)
    db.commit()
    db.close()


@pytest.fixture
def juntos_na_trava(monkeypatch):
    """As duas threads passam pelas checagens do ORM e só então disputam o UPDATE
    condicional juntas: assim o teste exercita a trava atômica, não a pré-checagem."""
    barreira = threading.Barrier(2, timeout=10)
    original = inbound._reservar_item
    disputas = []

    def reservar(*a, **kw):
        barreira.wait()
        ganhou = original(*a, **kw)
        disputas.append(ganhou)
        return ganhou

    monkeypatch.setattr(inbound, "_reservar_item", reservar)
    return disputas


def _rodar_juntas(alvo):
    threads = [threading.Thread(target=alvo) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def _item(iid):
    db = SessionLocal()
    try:
        it = db.get(ItemEmbaleFU, iid)
        return None if it is None else SimpleNamespace(**{c: getattr(it, c) for c in
                                                         ("baixa_aplicada", "quantidade_baixada", "quantidade_baixar",
                                                          "olist_produto_id", "foi_balanceado")})
    finally:
        db.close()


def test_balancear_item_ja_baixado_recusa_409(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=10)])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/balancear", json={"quantidade_real": 35}, headers=OPERADOR)
    assert r.status_code == 409, r.text
    assert "erro" in r.json()
    assert fake.escritas == [] and fake.leituras == 0
    assert _item(iid).baixa_aplicada == 1


def test_baixa_em_massa_pula_nao_enviar_em_espera_falta_kit(fake, inbound_teste):
    fake.kits = {"KIT-1"}
    eid, ids = inbound_teste([
        dict(nao_enviar=1),
        dict(em_espera=1),
        dict(olist_estoque_antes=3.0),  # FULL 10, Olist 3 -> falta
        dict(olist_produto_id="KIT-1"),
        dict(olist_produto_id="NORMAL-1"),
    ])
    r = cliente.post(f"/api/e/{eid}/confirmar-baixa", json={}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("NORMAL-1", 10.0, "S")]
    pulados = {p["item_id"]: p["motivo"] for p in r.json()["pulados"]}
    assert pulados == {ids[0]: "nao_enviar", ids[1]: "em_espera", ids[2]: "tem_falta", ids[3]: "kit"}
    assert [_item(i).baixa_aplicada for i in ids] == [0, 0, 0, 0, 1]


def test_baixa_concorrente_so_uma_escrita(fake, inbound_teste, juntos_na_trava):
    fake.espera = 0.4
    eid, (iid,) = inbound_teste([dict()])
    resultados = []

    def baixar():
        db = SessionLocal()
        try:
            emb = db.get(EmbaleFU, eid)
            item = db.get(ItemEmbaleFU, iid)
            resultados.append(inbound._aplicar_baixa_item(db, item, emb))
            db.commit()
        finally:
            db.close()

    _rodar_juntas(baixar)

    assert sorted(juntos_na_trava) == [False, True]  # as duas chegaram ao UPDATE; só uma levou

    assert len(fake.escritas) == 1
    status = sorted(r["status"] for r in resultados)
    assert status == ["em_andamento", "ok"], resultados
    recusa = next(r for r in resultados if r["status"] == "em_andamento")
    assert inbound._HTTP_STATUS[recusa["status"]] == 409
    assert recusa["erro"] == "Já está sendo baixado ou já foi baixado"
    assert _item(iid).baixa_aplicada == 1


def test_baixa_desconta_o_que_nf_ja_segurou(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(quantidade_separada=20, quantidade_baixada=10, olist_produto_id="SEG-1")])
    db = SessionLocal()
    try:
        resumo = inbound._resumo_revisao_salva_item(db.get(ItemEmbaleFU, iid))
        assert (resumo["ja_segurado"], resumo["quantidade_a_baixar"], resumo["quantidade_baixada"]) == (10, 10, 10)
        r = inbound._aplicar_baixa_item(db, db.get(ItemEmbaleFU, iid), db.get(EmbaleFU, eid))
        db.commit()
    finally:
        db.close()
    assert r["status"] == "ok", r
    assert fake.escritas == [("SEG-1", 10.0, "S")]
    it = _item(iid)
    assert (it.baixa_aplicada, it.quantidade_baixada) == (1, 20)


def test_baixa_individual_com_qtd_acima_do_que_falta_recusa(fake, inbound_teste):
    # Front antigo manda o FULL inteiro: com 10 já segurados, baixar 20 descontaria duas vezes.
    eid, (iid,) = inbound_teste([dict(quantidade_separada=20, quantidade_baixada=10)])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={"quantidade": 20}, headers=OPERADOR)
    assert r.status_code == 409, r.text
    assert fake.escritas == []
    assert _item(iid).baixa_aplicada == 0


def test_vincular_kit_recusa_transferencia(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=5, olist_produto_id="KIT-OLD")])
    _registrar_log_operacao(REQ, "baixa_kit_componentes", "item_embale", iid, "kit",
                            {"resultados": [{"produto_id": "C1", "sucesso": True, "quantidade": 5}]})
    r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular", json={"olist_produto_id": "NOVO-1", "olist_nome": "Novo"},
                     headers=OPERADOR)
    assert r.status_code == 409, r.text
    assert fake.escritas == []
    it = _item(iid)
    assert (it.olist_produto_id, it.baixa_aplicada) == ("KIT-OLD", 1)


def test_baixar_kit_inbound_encerrado_recusa(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict()], status="encerrado")
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit",
                     json={"componentes": [{"produto_id": "C1", "quantidade": 10}]}, headers=OPERADOR)
    assert r.status_code == 400, r.text
    assert fake.escritas == []


def test_baixar_kit_fracao_recusa_400(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict()])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit",
                     json={"componentes": [{"produto_id": "C1", "quantidade": 10},
                                           {"produto_id": "C2", "quantidade": 1.5}]}, headers=OPERADOR)
    assert r.status_code == 400, r.text
    assert fake.escritas == []
    assert _item(iid).baixa_aplicada == 0


def test_quantidade_full_fracao_recusa_400(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(quantidade_baixar=10)])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/qtd", json={"quantidade_full": 1.527}, headers=OPERADOR)
    assert r.status_code == 400, r.text
    assert "erro" in r.json()
    assert _item(iid).quantidade_baixar == 10


def test_balanco_kit_componente_invalido_nao_lanca_nenhum(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict()])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/balancear-kit", json={"componentes": [
        {"produto_id": "C1", "quantidade_real": 20, "quantidade_baixar": 10, "quantidade_no_kit": 1},
        {"produto_id": "C2", "quantidade_real": 1.5, "quantidade_baixar": 10, "quantidade_no_kit": 1},
    ]}, headers=OPERADOR)
    assert r.status_code == 400, r.text
    assert fake.escritas == []
    it = _item(iid)
    assert (it.baixa_aplicada, it.foi_balanceado) == (0, 0)


def test_excluir_inbound_com_reserva_ou_baixa_recusa_409(fake, inbound_teste):
    eid_res, (i_res,) = inbound_teste([dict(quantidade_baixada=5)])  # NF segurou 5
    eid_bx, (i_bx,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=10)])
    for eid, iid in ((eid_res, i_res), (eid_bx, i_bx)):
        r = cliente.delete(f"/api/e/{eid}", headers=OPERADOR)
        assert r.status_code == 409, r.text
        assert _item(iid) is not None

    # Sem trabalho, ou já encerrado (desfazer já não é possível), continua apagando.
    eid_limpo, (i_limpo,) = inbound_teste([dict()])
    eid_enc, (i_enc,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=10)], status="encerrado")
    for eid, iid in ((eid_limpo, i_limpo), (eid_enc, i_enc)):
        assert cliente.delete(f"/api/e/{eid}", headers=OPERADOR).status_code == 200
        assert _item(iid) is None


def test_desfazer_concorrente_so_uma_escrita(fake, inbound_teste, juntos_na_trava):
    fake.espera = 0.4
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=5, olist_produto_id="DESF-1")])
    req = SimpleNamespace(path_params={"embale_id": str(eid), "item_id": str(iid)}, scope=REQ.scope)
    codigos = []

    def desfazer():
        codigos.append(asyncio.run(inbound.desfazer_item_embale(req)).status_code)

    _rodar_juntas(desfazer)

    assert sorted(juntos_na_trava) == [False, True]  # as duas chegaram ao UPDATE; só uma levou

    assert fake.escritas == [("DESF-1", 5.0, "E")]
    assert sorted(codigos) == [200, 409]
    assert _item(iid).baixa_aplicada == 0
