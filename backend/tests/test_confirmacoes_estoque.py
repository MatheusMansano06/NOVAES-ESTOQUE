"""O número que o operador confirmou é o número gravado (auditoria 11/12/2026, Task 5).
Prévia do desfazer, transferência do vínculo, subida da NF, estoque/duplicação no ML, baixa de
embalagens e o job que encerra inbounds. Nada fala com a Olist ou o ML de verdade."""

import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import update
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app import jobs, seguranca
from app.central import retirada_full, routes as central_routes
from app.central.conferencia import servico as conferencia
from app.central.db import Sessao
from app.central.olist import servico as central_olist
from app.integracoes.mercado_livre import MLIntegration
from app.models import ItemEstoque
from app.rotas import inbound, olist as rota_olist
from app.rotas.comum import _registrar_log_operacao
from app.utils import embalagens
from database import SessionLocal
# Fixtures compartilhadas (FakeOlist e inbounds descartáveis).
from tests.test_guardas_estoque_inbound import OPERADOR, REQ, _item, fake, inbound_teste  # noqa: F401
from tests.test_guardas_estoque_nf import escritas, nf  # noqa: F401
from tests.test_rede_incerta_estoque import _conf, _devolucao_conferida, central_kit  # noqa: F401

app_teste = Starlette(routes=[
    Route("/api/e/{embale_id}/i/{item_id}/desfazer", inbound.desfazer_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/desfazer", inbound.previa_desfazer_item_embale, methods=["GET"]),
    Route("/api/e/{embale_id}/i/{item_id}/vincular", inbound.vincular_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/balancear", inbound.balancear_item_embale, methods=["POST"]),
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
                               itens=[SimpleNamespace(id=n, **{"componentes_feitos": None, **c})
                                      for n, c in enumerate(itens)])

    segurado = inb(dict(baixa_aplicada=0, quantidade_baixada=4))           # NF segurou 4, baixa não saiu
    em_voo = inb(dict(baixa_aplicada=2, quantidade_baixada=None))           # escrita em voo/incerta
    kit_pela_metade = inb(dict(baixa_aplicada=0, quantidade_baixada=None,
                               componentes_feitos='[{"produto_id": "C1", "quantidade": 4}]'))
    limpo = inb(dict(baixa_aplicada=1, quantidade_baixada=10), dict(baixa_aplicada=0, quantidade_baixada=None))
    sessao = _DbFalso([segurado, em_voo, kit_pela_metade, limpo])
    sessao.rollback = sessao.close = lambda: None
    monkeypatch.setattr(jobs, "SessionLocal", lambda: sessao)
    jobs.encerrar_inbounds_vencidos()
    assert [x.status for x in (segurado, em_voo, kit_pela_metade, limpo)] == ["processando"] * 3 + ["encerrado"]


# ---------------------------------------------------------------- correção 1 da Task 5

def test_vincular_sem_confirmar_transferencia_recusa_409(fake, inbound_teste):
    """Outro aparelho baixou o item; esta tela ainda o mostra pendente e troca o vínculo (manda 0 ou nada)."""
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=6, olist_produto_id="VELHO-2")])
    for extra in ({}, {"quantidade_transferir": 0}, {"quantidade_transferir": None}):
        r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular",
                         json={"olist_produto_id": "NOVO-2", "olist_nome": "n", **extra}, headers=OPERADOR)
        assert r.status_code == 409 and r.json()["status"] == "mudou", (extra, r.text)
    assert fake.escritas == []
    assert (_item(iid).olist_produto_id, _item(iid).baixa_aplicada) == ("VELHO-2", 1)


def test_vincular_item_pendente_com_zero_so_troca_o_vinculo(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="VELHO-3")])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular",
                     json={"olist_produto_id": "NOVO-3", "olist_nome": "n", "quantidade_transferir": 0}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [] and _item(iid).olist_produto_id == "NOVO-3"


def test_balanco_com_full_diferente_do_mostrado_recusa_409(fake, inbound_teste):
    """O modal mostrou FULL 100 com 90 no físico ("NÃO será baixado"); o FULL salvo já era 80."""
    eid, (iid,) = inbound_teste([dict(quantidade_separada=80, olist_produto_id="BAL-F")])
    url = f"/api/e/{eid}/i/{iid}/balancear"
    r = cliente.post(url, json={"quantidade_real": 90, "quantidade_full": 100}, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["quantidade_full"] == 80, r.text
    assert fake.escritas == [] and _item(iid).baixa_aplicada == 0  # nada lançado, reserva solta

    r = cliente.post(url, json={"quantidade_real": 90, "quantidade_full": 80}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("BAL-F", 90.0, "B"), ("BAL-F", 80.0, "S")]


@pytest.fixture
def central(central_kit, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OLIST_DEPOSITO_VENDAVEL", "1")
    monkeypatch.setenv("OLIST_DEPOSITO_AVARIA_MERCADO_LIVRE", "2")
    monkeypatch.setattr(conferencia, "_pedido_com_nota", lambda d: {"nota_devolucao": {"id": 1}})
    monkeypatch.setattr(central_olist, "pecas", lambda pid, sku, q: [(1, "C1", q), (2, "C2", 3 * q)])
    central_kit.rota = TestClient(Starlette(routes=central_routes.rotas))
    return central_kit


def _avaria():
    dev = _devolucao_conferida()
    with Sessao.begin() as s:
        s.execute(update(conferencia.Conferencia).where(conferencia.Conferencia.devolucao_id == dev).values(
            classe="B", lancamentos=[{"sku": "vendido", "deposito": "avaria", "tipo": "E"}]))
    return dev


def _linhas(resposta):
    assert resposta.status_code == 200, resposta.text
    return [(m["tipo"], m["quantidade"], m["sku"], m["deposito"]) for m in resposta.json()["movimentos"]]


def test_central_previa_da_avaria_lista_saida_e_entrada_por_componente(central):
    dev = _avaria()
    url = f"/api/central/conferencia/{dev}/lancar-estoque"
    previa = central.rota.get(url, params={"via_olist": "1"})
    assert _linhas(previa) == [("S", 1, "C1", "vendavel"), ("E", 1, "C1", "avaria"),
                               ("S", 3, "C2", "vendavel"), ("E", 3, "C2", "avaria")]
    assert central.movimentos == [] and not _conf(dev).resultado  # só leitura

    r = central.rota.post(url, json={"via_olist": True, "movimentos_esperados": previa.json()["movimentos"]})
    assert r.status_code == 200, r.text
    assert central.movimentos == [(1, "S", 1), (1, "E", 1), (2, "S", 3), (2, "E", 3)]


def test_central_movimentos_diferentes_dos_confirmados_recusa_409(central):
    dev = _avaria()
    url = f"/api/central/conferencia/{dev}/lancar-estoque"
    previa = central.rota.get(url, params={"via_olist": "1"}).json()["movimentos"]
    for torto in (previa[:-1], [], [{**previa[0], "quantidade": 9}, *previa[1:]], ["x"], 5):
        r = central.rota.post(url, json={"via_olist": True, "movimentos_esperados": torto})
        assert r.status_code == 409 and "Nada foi lançado" in r.json()["erro"], (torto, r.text)
    assert central.movimentos == [] and _conf(dev).lancado is None


def test_central_incerto_guarda_o_componente_em_duvida_e_o_que_falta(central):
    """A peça 1 entrou e a SAÍDA do Geral da peça 2 ficou sem resposta: a dúvida é essa, não o kit nem a avaria."""
    dev = _avaria()
    url = f"/api/central/conferencia/{dev}/lancar-estoque"
    central.falhar[2] = httpx.ReadTimeout("sem resposta")
    r = central.rota.post(url, json={"via_olist": True})
    detalhe = {"produto_id": 2, "sku": "C2", "quantidade": 3, "deposito": "vendavel", "tipo": "S"}
    assert r.status_code == 409 and r.json()["movimento_detalhe"] == detalhe, r.text
    assert "Saída de 3 un de C2" in r.json()["erro"]
    assert _conf(dev).resultado[0]["incerto_mov"] == detalhe

    # Sem resposta do operador a prévia também recusa; com ela, mostra só o que falta de verdade.
    assert central.rota.get(url, params={"via_olist": "1"}).status_code == 409
    foi = central.rota.get(url, params={"via_olist": "1", "incerto": "foi"})
    nao = central.rota.get(url, params={"via_olist": "1", "incerto": "nao_foi"})
    assert _linhas(foi) == [("E", 3, "C2", "avaria")]
    assert _linhas(nao) == [("S", 3, "C2", "vendavel"), ("E", 3, "C2", "avaria")]
    assert _conf(dev).resultado[0]["incerto"] == "2:vendavel:S"  # a prévia não respondeu por ele

    antes = len(central.movimentos)
    r = central.rota.post(url, json={"via_olist": True, "incerto": "foi", "movimento": r.json()["movimento"],
                                     "marcador": r.json()["marcador"], "movimentos_esperados": foi.json()["movimentos"]})
    assert r.status_code == 200, r.text
    assert central.movimentos[antes:] == [(2, "E", 3)]
    assert not {"incerto", "incerto_em", "incerto_mov"} & set(_conf(dev).resultado[0])


def test_retirada_full_previa_abre_o_kit_e_confere_o_confirmado(central, monkeypatch):
    monkeypatch.setattr(retirada_full, "identificar", lambda c: {
        "codigo": c, "item_id": "MLB-RI", "titulo": "Kit", "thumbnail": None, "sku": "KIT-X", "produto_id": 100,
        "custo": None})
    monkeypatch.setattr(retirada_full, "_custo", lambda sku: None)
    previa = central.rota.get("/api/central/retirada-full/ABCD12345").json()
    assert [(p["sku"], p["quantidade"]) for p in previa["pecas"]] == [("C1", 1), ("C2", 3)]

    def entrar(pecas):
        return central.rota.post("/api/central/retirada-full/ABCD12345/entrada",
                                 json={"quantidade": 2, "pecas_esperadas": pecas})

    assert entrar(previa["pecas"]).status_code == 409  # quantidades de 1 un: não é o que entraria
    assert central.movimentos == []
    assert entrar([{**p, "quantidade": p["quantidade"] * 2} for p in previa["pecas"]]).status_code == 200
    assert central.movimentos == [(1, "E", 2), (2, "E", 6)]
