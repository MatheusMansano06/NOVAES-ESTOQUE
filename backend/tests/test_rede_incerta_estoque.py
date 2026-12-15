"""Rede incerta (auditoria 11/12/2026: I5, I6, I7 e itens A–G da Task 3).
Timeout/conexão caída/processo morto no meio nunca lança em dobro nem prende o operador sem saída.
Nenhuma chamada real à Olist: FakeOlist (inbound/NF) e monkeypatch em central.olist.servico."""

import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.setdefault("CENTRAL_DATABASE_URL", f"sqlite:///{_tmp}/central.db")
os.environ.setdefault("CENTRAL_UPLOADS_DIR", _tmp)
for _k, _v in (("OLIST_DEPOSITO_VENDAVEL", "1"), ("OLIST_DEPOSITO_AVARIA_MERCADO_LIVRE", "2")):
    os.environ.setdefault(_k, _v)

import asyncio  # noqa: E402
import json  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.routing import Route  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from app import seguranca  # noqa: E402
from app.integracoes.olist import ESTOQUE_INCERTO, MSG_ESTOQUE_INCERTO, OlistIntegration  # noqa: E402
from app.models import EmbaleFU, HistoricoFullEmbale, ItemEmbaleFU, ItemEstoque, LogOperacao, NotaFiscal  # noqa: E402
from app.rotas import comum, inbound, olist as rota_olist  # noqa: E402
from database import SessionLocal  # noqa: E402
from tests.test_guardas_estoque_inbound import (  # noqa: E402,F401
    OPERADOR, REQ, FakeOlist, _item, _rodar_juntas, fake, inbound_teste, juntos_na_trava,
)

app_teste = Starlette(routes=[
    Route("/api/e/{embale_id}/revisao", inbound.revisar_baixa_embale, methods=["GET"]),
    Route("/api/e/{embale_id}/confirmar-baixa", inbound.confirmar_baixa_embale, methods=["POST"]),
    Route("/api/e/{embale_id}", inbound.deletar_embale, methods=["DELETE"]),
    Route("/api/e/{embale_id}/i/{item_id}/kit", inbound.kit_componentes_embale, methods=["GET"]),
    Route("/api/e/{embale_id}/i/{item_id}/baixa", inbound.baixa_item_individual, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/balancear", inbound.balancear_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/baixar-kit", inbound.baixar_kit_componentes_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/balancear-kit", inbound.balancear_kit_componentes_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/vincular", inbound.vincular_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/desfazer", inbound.desfazer_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/i/{item_id}/saldo", inbound.saldo_item_embale, methods=["GET"]),
    Route("/api/e/{embale_id}/i/{item_id}/incerto", inbound.conferir_incerto_item_embale, methods=["GET"]),
    Route("/api/e/{embale_id}/i/{item_id}/resolver-incerto", inbound.resolver_incerto_item_embale, methods=["POST"]),
    Route("/api/e/{embale_id}/h/{hist_id}/decidir", inbound.decidir_pedido_full_embale, methods=["POST"]),
    Route("/api/nf/atualizar", rota_olist.atualizar_estoque_olist, methods=["POST"]),
    Route("/api/nf/resolver-incerto", rota_olist.resolver_envio_incerto_olist, methods=["POST"]),
])
cliente = TestClient(seguranca.ProtecaoApi(app_teste))
MASTER = {"Cookie": f"{seguranca.COOKIE}={seguranca.criar_sessao(1, 'Chefe', 'master')}"}


def _respostas(f: FakeOlist, regra):
    """Troca a escrita do fake: regra(produto_id, tipo) -> True | False | ESTOQUE_INCERTO.
    Toda tentativa fica em f.escritas (é o que mostra se algo foi postado duas vezes)."""
    def atualizar(_self, produto_id, quantidade, tipo="S", **_):
        time.sleep(f.espera)
        with f._lock:
            f.escritas.append((str(produto_id), float(quantidade), tipo))
        return regra(str(produto_id), tipo)
    f.atualizar_estoque = atualizar


def _resumo(iid):
    db = SessionLocal()
    try:
        return inbound._resumo_revisao_salva_item(db.get(ItemEmbaleFU, iid))
    finally:
        db.close()


def _gravar(iid, **campos):
    db = SessionLocal()
    try:
        db.query(ItemEmbaleFU).filter(ItemEmbaleFU.id == iid).update(campos, synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _op(minutos_atras, **extra):
    return json.dumps({"acao": "baixa", "iniciado_em": (datetime.utcnow() - timedelta(minutes=minutos_atras)).isoformat(),
                       **extra})


# ===================== I7: atualizar_estoque num timeout =====================

@pytest.fixture
def olist_sem_resposta(monkeypatch):
    """OlistIntegration real até o urlopen, que estoura timeout; leituras de saldo vêm da lista."""
    saldos = []

    def urlopen(*_a, **_k):
        raise socket.timeout("timed out")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(OlistIntegration, "get_access_token", lambda self, *a, **k: "tok")
    monkeypatch.setattr(OlistIntegration, "_throttle", lambda self: None)
    monkeypatch.setattr(OlistIntegration, "obter_estoque", lambda self, pid, **k: {"saldo": saldos.pop(0)})
    return saldos


def test_timeout_olist_aplicado_relido_conta_como_sucesso(olist_sem_resposta):
    olist_sem_resposta.extend([10, 7])  # antes 10; depois do timeout a releitura mostra a S de 3 aplicada
    assert OlistIntegration().atualizar_estoque("P1", 3, tipo="S") is True
    olist_sem_resposta.extend([50])  # B é absoluto: confere direto pelo valor pedido
    assert OlistIntegration().atualizar_estoque("P1", 50, tipo="B") is True


def test_timeout_olist_nao_aplicado_vira_incerto_409(olist_sem_resposta, inbound_teste, monkeypatch):
    olist_sem_resposta.extend([10, 10])  # saldo igual NÃO prova que não entrou (Olist pode estar processando)
    r = OlistIntegration().atualizar_estoque("P1", 3, tipo="S")
    assert r is ESTOQUE_INCERTO and not r

    # Na rota: 409 com a mensagem para o operador, o item fica preso (incerto) e não é postado de novo.
    fake = FakeOlist()
    for nome in ("atualizar_estoque", "obter_estoque", "obter_detalhes_completo"):
        monkeypatch.setattr(OlistIntegration, nome, lambda s, *a, _n=nome, **kw: getattr(fake, _n)(s, *a, **kw))
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    eid, (iid,) = inbound_teste([dict(olist_produto_id="INC-1")])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR)
    assert r.status_code == 409, r.text
    assert r.json()["erro"] == "A Olist não respondeu a tempo. Confira o saldo na Olist antes de repetir."
    assert r.json()["incerto"] is True
    assert _item(iid).baixa_aplicada == 2
    assert _resumo(iid)["estado"] == "incerto"
    assert _resumo(iid)["operacao_incerta"]["movimentos"] == [
        {"produto_id": "INC-1", "tipo": "S", "quantidade": 10.0, "sku": ""}]
    for _ in range(2):  # repetir (individual ou em massa) não posta de novo
        assert cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR).status_code == 409
        cliente.post(f"/api/e/{eid}/confirmar-baixa", json={}, headers=OPERADOR)
    assert fake.escritas == [("INC-1", 10.0, "S")]


# ===================== I6: Central de Devoluções =====================

from app.central.conferencia import servico as conferencia  # noqa: E402
from app.central.conferencia.modelo import Conferencia  # noqa: E402
from app.central.db import Sessao  # noqa: E402
from app.central.devolucoes import servico as devolucoes  # noqa: E402
from app.central.devolucoes.modelo import Devolucao  # noqa: E402
from app.central.olist import client as central_client, servico as central_olist  # noqa: E402
from app.central import retirada_full, routes as central_routes  # noqa: E402,F401  (routes cria as tabelas)
from sqlalchemy import select  # noqa: E402


def _devolucao_conferida() -> int:
    agora = datetime(2026, 12, 11, 12)
    ext = f"RI-{uuid.uuid4().hex[:8]}"
    devolucoes.salvar([{
        "plataforma": "mercado_livre", "id_externo": ext, "pedido": ext, "pacote": None, "rastreio": None,
        "etapa": "entregue", "status_plataforma": "delivered", "em_mediacao": False, "pode_contestar": False,
        "motivo": "defeito", "motivo_plataforma": "PDD", "responsavel": "vendedor", "destino": "vendedor",
        "valor_reembolso": 10.0, "custo_plataforma": 0.0, "afeta_reputacao": False, "condicao_produto": None,
        "resultado_mediacao": None, "cobertura_aplicada": None, "prazo_vendedor": agora,
        "itens": [{"sku": "KIT-X", "quantidade": 1}], "aberta_em": agora, "atualizada_em": agora, "bruto": {},
        "codigos": [ext]}])
    with Sessao.begin() as s:
        d = s.scalar(select(Devolucao).where(Devolucao.id_externo == ext))
        s.add(Conferencia(devolucao_id=d.id, produto_correto=True, completo=True, sem_uso=True, revendavel=True,
                          erro_nosso=False, classe="A", contestar=False, motivo="ok", conferida_em=agora,
                          lancamentos=[{"sku": "vendido", "deposito": "vendavel", "tipo": "E"}]))
        return d.id


@pytest.fixture
def central_kit(monkeypatch):
    """Kit de 2 peças; cada movimento vai para `movimentos`. falhar = {pid: exceção a levantar uma vez}."""
    movimentos, falhar = [], {}
    lock = threading.Lock()

    def movimentar(pid, deposito, tipo, qtd, custo, obs):
        time.sleep(central_kit_espera[0])
        with lock:
            movimentos.append((pid, tipo, qtd))
        if pid in falhar:
            raise falhar.pop(pid)
        return {}

    central_kit_espera = [0.0]
    monkeypatch.setattr(central_olist, "movimentar", movimentar)
    monkeypatch.setattr(central_olist, "pecas", lambda pid, sku, q: [(1, "C1", q), (2, "C2", q)])
    monkeypatch.setattr(conferencia, "_produto_vendido", lambda d: (100, "KIT-X"))
    monkeypatch.setattr(conferencia, "custo_do_sku", lambda sku: 0)
    yield SimpleNamespace(movimentos=movimentos, falhar=falhar, espera=central_kit_espera)
    # Banco da Central é compartilhado com test_central_devolucoes (lista as devoluções): limpa o que criou.
    with Sessao.begin() as s:
        ids = s.scalars(select(Devolucao.id).where(Devolucao.id_externo.like("RI-%"))).all()
        s.query(Conferencia).filter(Conferencia.devolucao_id.in_(ids)).delete(synchronize_session=False)
        s.query(Devolucao).filter(Devolucao.id.in_(ids)).delete(synchronize_session=False)
        s.query(retirada_full.RetiradaFull).filter(retirada_full.RetiradaFull.item_id == "MLB-RI") \
            .delete(synchronize_session=False)


def _conf(dev_id):
    with Sessao() as s:
        c = s.scalar(select(Conferencia).filter_by(devolucao_id=dev_id))
        return SimpleNamespace(resultado=c.estoque_resultado, lancado=c.estoque_lancado_em, lancando=c.estoque_lancando_em)


def test_conferencia_timeout_grava_feitos_e_nao_repete(central_kit):
    dev = _devolucao_conferida()
    central_kit.falhar[2] = httpx.ReadTimeout("sem resposta")
    rota = TestClient(Starlette(routes=central_routes.rotas))
    r = rota.post(f"/api/central/conferencia/{dev}/lancar-estoque", json={})
    assert r.status_code == 409 and r.json()["incerto"] is True, r.text
    tentativa = {"movimento": r.json()["movimento"], "marcador": r.json()["marcador"]}
    assert tentativa["movimento"] == "2:vendavel:E" and tentativa["marcador"]
    c = _conf(dev)
    assert c.resultado[0]["feitos"] == ["1:vendavel:E"] and c.resultado[0]["incerto"] == "2:vendavel:E"
    assert c.lancado is None and c.lancando is None

    # Clique de novo sem dizer se entrou: recusa e não posta nada.
    assert rota.post(f"/api/central/conferencia/{dev}/lancar-estoque", json={}).status_code == 409
    assert central_kit.movimentos == [(1, "E", 1), (2, "E", 1)]

    # Operador conferiu: não entrou. Só a peça 2 é lançada; a 1 não repete.
    r = rota.post(f"/api/central/conferencia/{dev}/lancar-estoque", json={"incerto": "nao_foi", **tentativa})
    assert r.status_code == 200, r.text
    assert central_kit.movimentos == [(1, "E", 1), (2, "E", 1), (2, "E", 1)]
    assert _conf(dev).lancado is not None


def test_conferencia_incerto_que_entrou_nao_relanca(central_kit):
    dev = _devolucao_conferida()
    central_kit.falhar[1] = httpx.ReadTimeout("sem resposta")
    with pytest.raises(conferencia.LancamentoIncerto) as e:
        conferencia.lancar_estoque(dev)
    conferencia.lancar_estoque(dev, incerto="foi", movimento=e.value.movimento, marcador=e.value.marcador)
    assert central_kit.movimentos == [(1, "E", 1), (2, "E", 1)]  # a peça 1 não foi repetida


def test_conferencia_resposta_de_tentativa_velha_recusa_409(central_kit):
    """Tela velha responde "não foi" a uma tentativa anterior: o servidor recusa e não reenvia nada,
    porque o movimento pode ter entrado na tentativa nova (auditoria: resposta amarrada à tentativa)."""
    dev = _devolucao_conferida()
    central_kit.falhar[2] = httpx.ReadTimeout("sem resposta")
    rota = TestClient(Starlette(routes=central_routes.rotas))
    velha = rota.post(f"/api/central/conferencia/{dev}/lancar-estoque", json={}).json()
    # Nova tentativa do mesmo movimento ficou sem resposta (outra tela respondeu "não foi" e a Olist calou de novo).
    central_kit.falhar[2] = httpx.ReadTimeout("sem resposta")
    nova = rota.post(f"/api/central/conferencia/{dev}/lancar-estoque",
                     json={"incerto": "nao_foi", "movimento": velha["movimento"], "marcador": velha["marcador"]})
    assert nova.status_code == 409 and nova.json()["marcador"] != velha["marcador"], nova.text
    antes = list(central_kit.movimentos)

    for corpo in ({"incerto": "nao_foi", "movimento": velha["movimento"], "marcador": velha["marcador"]},
                  {"incerto": "nao_foi"},  # sem dizer qual tentativa
                  {"incerto": "foi", "movimento": "1:vendavel:E", "marcador": nova.json()["marcador"]}):
        r = rota.post(f"/api/central/conferencia/{dev}/lancar-estoque", json=corpo)
        assert r.status_code == 409 and r.json()["incerto"] is True, (corpo, r.text)
    assert central_kit.movimentos == antes  # nada foi reenviado
    assert _conf(dev).resultado[0]["incerto"] == "2:vendavel:E"

    r = rota.post(f"/api/central/conferencia/{dev}/lancar-estoque",
                  json={"incerto": "foi", "movimento": nova.json()["movimento"], "marcador": nova.json()["marcador"]})
    assert r.status_code == 200, r.text
    assert central_kit.movimentos == antes and _conf(dev).lancado is not None


def test_lancar_estoque_concorrente_so_uma_vez(central_kit, monkeypatch):
    dev = _devolucao_conferida()
    central_kit.espera[0] = 0.3
    barreira = threading.Barrier(2, timeout=10)
    original = conferencia._reservar_lancamento
    disputas = []

    def reservar(*a, **k):
        barreira.wait()
        ganhou = original(*a, **k)
        disputas.append(ganhou)
        return ganhou

    monkeypatch.setattr(conferencia, "_reservar_lancamento", reservar)
    saidas = []

    def lancar():
        try:
            conferencia.lancar_estoque(dev)
            saidas.append("ok")
        except conferencia.Travada:
            saidas.append("travada")

    _rodar_juntas(lancar)
    assert sorted(disputas) == [False, True]
    assert sorted(saidas) == ["ok", "travada"]
    assert central_kit.movimentos == [(1, "E", 1), (2, "E", 1)]


def test_lancamento_preso_vira_incerto_e_reserva_vence(central_kit):
    """Processo morreu com a peça 2 em voo: a reserva vence pelo prazo e o próximo clique pergunta."""
    dev = _devolucao_conferida()
    with Sessao.begin() as s:
        c = s.scalar(select(Conferencia).filter_by(devolucao_id=dev))
        c.estoque_resultado = [{"sku": "vendido", "deposito": "vendavel", "tipo": "E", "ok": False,
                                "feitos": ["1:vendavel:E"], "incerto": "2:vendavel:E"}]
        c.estoque_lancando_em = datetime.utcnow() - timedelta(minutes=30)
    with pytest.raises(conferencia.LancamentoIncerto):
        conferencia.lancar_estoque(dev)
    assert central_kit.movimentos == []


def test_client_central_timeout_vira_incerto(monkeypatch):
    monkeypatch.setattr(central_client, "token", lambda: "tok")
    monkeypatch.setattr(central_client, "_ritmo", lambda: None)

    def estoura(*_a, **_k):
        raise httpx.ReadTimeout("sem resposta")

    monkeypatch.setattr(central_client._http, "request", estoura)
    with pytest.raises(central_client.OlistIncerto):
        central_client.post("/estoque/1", {})

    def recusa(*_a, **_k):
        raise httpx.ConnectError("recusada")

    monkeypatch.setattr(central_client._http, "request", recusa)
    with pytest.raises(RuntimeError) as e:
        central_client.post("/estoque/1", {})
    assert not isinstance(e.value, central_client.OlistIncerto)


def test_retirada_full_timeout_grava_resultado(central_kit, monkeypatch):
    codigo = f"ABCD{uuid.uuid4().int % 100000:05d}"
    monkeypatch.setattr(retirada_full, "identificar", lambda c: {
        "codigo": c, "item_id": "MLB-RI", "titulo": "Kit", "thumbnail": None, "sku": "KIT-X", "produto_id": 100,
        "custo": None})
    monkeypatch.setattr(retirada_full, "_custo", lambda sku: None)
    central_kit.falhar[2] = httpx.ReadTimeout("sem resposta")
    with pytest.raises(central_client.OlistIncerto):
        retirada_full.dar_entrada(codigo, 1, "Joao")
    with Sessao() as s:
        linhas = s.scalars(select(retirada_full.RetiradaFull).where(retirada_full.RetiradaFull.codigo == codigo)).all()
        assert [(r.situacao, r.quantidade) for r in linhas] == [("incerto", 1)]
        assert "1x C1" in linhas[0].detalhe and "C2" in linhas[0].detalhe
    assert retirada_full.historico(30)["total"]["bipes"] >= 0  # fora dos totais, mas no bipe a bipe
    assert any(b["codigo"] == codigo and b["situacao"] == "incerto" for b in retirada_full.historico(30)["bipes"])


# ===================== I5: kit retenta só o que falta =====================

def test_retentativa_kit_pula_componentes_feitos(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITP")])
    _respostas(fake, lambda pid, tipo: pid != "C2")  # C2 falha na 1ª
    comps = {"componentes": [{"produto_id": "C1", "quantidade": 10, "sku": "S1"},
                             {"produto_id": "C2", "quantidade": 20, "sku": "S2"}]}
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit", json=comps, headers=OPERADOR)
    assert r.status_code == 502
    assert [c["produto_id"] for c in r.json()["componentes_feitos"]] == ["C1"]
    assert [c["produto_id"] for c in _resumo(iid)["componentes_feitos"]] == ["C1"]
    assert _item(iid).baixa_aplicada == 0

    _respostas(fake, lambda pid, tipo: True)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit", json=comps, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("C1", 10.0, "S"), ("C2", 20.0, "S"), ("C2", 20.0, "S")]  # C1 não repetiu
    assert _item(iid).baixa_aplicada == 1
    db = SessionLocal()
    log = db.query(LogOperacao).filter(LogOperacao.entidade_id == str(iid),
                                       LogOperacao.acao == "baixa_kit_componentes").one()
    db.close()
    assert sorted((x["produto_id"], x["sucesso"]) for x in json.loads(log.detalhes_json)["resultados"]) == [
        ("C1", True), ("C2", True)]  # o desfazer acha os dois


def test_kit_componente_incerto_resolvido_entra_em_feitos(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITQ")])
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO if pid == "C2" else True)
    comps = {"componentes": [{"produto_id": "C1", "quantidade": 1}, {"produto_id": "C2", "quantidade": 2}]}
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit", json=comps, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["incerto"] is True
    r = cliente.post(f"/api/e/{eid}/i/{iid}/resolver-incerto", json={"foi": True}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert [c["produto_id"] for c in r.json()["componentes_feitos"]] == ["C1", "C2"]
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit", json=comps, headers=OPERADOR)
    assert r.status_code == 200 and _item(iid).baixa_aplicada == 1
    assert fake.escritas == [("C1", 1.0, "S"), ("C2", 2.0, "S")]  # nada repetido


# ===================== A: estado preso e resolução =====================

def test_item_preso_em_2_vira_incerto_depois_do_prazo(fake, inbound_teste):
    eid, (novo, velho, legado) = inbound_teste([
        dict(baixa_aplicada=2, operacao_pendente=_op(0, movimentos=[{"produto_id": "X", "tipo": "S", "quantidade": 10}])),
        dict(baixa_aplicada=2, operacao_pendente=_op(5, movimentos=[{"produto_id": "X", "tipo": "S", "quantidade": 10}])),
        dict(baixa_aplicada=2),  # reserva antiga sem registro
    ])
    assert _resumo(novo)["estado"] == "em_andamento" and _resumo(novo)["operacao_incerta"] is None
    assert _resumo(velho)["estado"] == "incerto"
    assert _resumo(velho)["operacao_incerta"]["movimentos"] == [{"produto_id": "X", "tipo": "S", "quantidade": 10}]
    assert _resumo(legado)["estado"] == "incerto"
    # Nunca solta sozinho: baixar de novo recusa sem postar.
    assert cliente.post(f"/api/e/{eid}/i/{velho}/baixa", json={}, headers=OPERADOR).json()["status"] == "incerto"
    assert fake.escritas == []
    # O GET de conferência só lê.
    g = cliente.get(f"/api/e/{eid}/i/{velho}/incerto", headers=OPERADOR)
    assert g.status_code == 200 and g.json()["movimentos"][0]["saldo_atual"] == 50
    assert cliente.get(f"/api/e/{eid}/i/{novo}/incerto", headers=OPERADOR).status_code == 409
    assert fake.escritas == []


def test_resolver_incerto_foi_e_nao_foi(fake, inbound_teste):
    foi_se = {"baixa_aplicada": 1, "quantidade_baixar": 10, "quantidade_baixada": 10, "data_baixa": "agora"}
    eid, (a, b, c) = inbound_teste([
        dict(baixa_aplicada=2, operacao_pendente=_op(5, incerto=True, se_foi=foi_se, se_nao_foi={"baixa_aplicada": 0})),
        dict(baixa_aplicada=2, operacao_pendente=_op(5, incerto=True, se_foi=foi_se, se_nao_foi={"baixa_aplicada": 0})),
        dict(baixa_aplicada=2, operacao_pendente=_op(0)),  # ainda em andamento
    ])
    url = f"/api/e/{eid}/i/{{}}/resolver-incerto"
    assert cliente.post(url.format(a), json={}, headers=OPERADOR).status_code == 400  # "foi" é obrigatório
    r = cliente.post(url.format(a), json={"foi": True}, headers=OPERADOR)
    assert r.status_code == 200 and r.json()["estado"] == "baixado"
    assert (_item(a).baixa_aplicada, _item(a).quantidade_baixada) == (1, 10)
    r = cliente.post(url.format(b), json={"foi": False}, headers=OPERADOR)
    assert r.status_code == 200 and _item(b).baixa_aplicada == 0
    # Item que não está incerto (já resolvido, ou em andamento) é recusado.
    for iid in (a, b, c):
        assert cliente.post(url.format(iid), json={"foi": True}, headers=OPERADOR).status_code == 409
    assert _item(c).baixa_aplicada == 2
    assert fake.escritas == []  # resolver nunca escreve na Olist


def test_resolver_incerto_concorrente_aplica_uma_vez(fake, inbound_teste, monkeypatch):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=2, operacao_pendente=_op(5, incerto=True, se_foi={
        "baixa_aplicada": 0, "kit_feito": {"produto_id": "C9", "quantidade": 1}}))])
    antes, depois = threading.Barrier(2, timeout=10), threading.Barrier(2, timeout=10)
    original = inbound._reservar_resolucao
    disputas = []

    def reservar(*a, **k):  # as duas disputam juntas o UPDATE e só aplicam depois das duas tentarem
        antes.wait()
        ganhou = original(*a, **k)
        disputas.append(ganhou)
        depois.wait()
        return ganhou

    monkeypatch.setattr(inbound, "_reservar_resolucao", reservar)
    codigos = []
    req = SimpleNamespace(path_params={"embale_id": str(eid), "item_id": str(iid)}, scope=REQ.scope)

    async def corpo():
        return {"foi": True}

    req.json = corpo

    def resolver():
        codigos.append(asyncio.run(inbound.resolver_incerto_item_embale(req)).status_code)

    _rodar_juntas(resolver)
    assert sorted(disputas) == [False, True]
    assert sorted(codigos) == [200, 409]
    assert [c["produto_id"] for c in _resumo(iid)["componentes_feitos"]] == ["C9"]  # não duplicou


def test_desfazer_incerto_confirmado_nao_repete(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=5, olist_produto_id="DI-1")])
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/desfazer", headers=OPERADOR)
    assert r.status_code == 409 and r.json()["incerto"] is True
    assert cliente.post(f"/api/e/{eid}/i/{iid}/resolver-incerto", json={"foi": True}, headers=OPERADOR).status_code == 200
    _respostas(fake, lambda pid, tipo: True)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/desfazer", headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("DI-1", 5.0, "E")]  # o estorno incerto que entrou não foi repetido
    assert _item(iid).baixa_aplicada == 0


def test_vincular_baixa_no_novo_incerta_troca_vinculo_e_prende(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(baixa_aplicada=1, quantidade_baixada=4, olist_produto_id="VELHO")])
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO if tipo == "S" else True)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular", json={"olist_produto_id": "NOVO", "olist_nome": "n", "quantidade_transferir": 4},
                     headers=OPERADOR)
    assert r.status_code == 409 and r.json()["incerto"] is True
    assert (_item(iid).olist_produto_id, _item(iid).baixa_aplicada) == ("NOVO", 2)
    assert _resumo(iid)["operacao_incerta"]["movimentos"][0]["produto_id"] == "NOVO"
    r = cliente.post(f"/api/e/{eid}/i/{iid}/resolver-incerto", json={"foi": False}, headers=OPERADOR)
    assert r.status_code == 200
    it = _item(iid)
    assert (it.olist_produto_id, it.baixa_aplicada, it.quantidade_baixada) == ("NOVO", 0, None)
    assert fake.escritas == [("VELHO", 4.0, "E"), ("NOVO", 4.0, "S")]


@pytest.fixture
def nf_reserva():
    """NF de 10 un + um inbound ativo do mesmo produto (FULL 4, sem baixa)."""
    db = SessionLocal()
    pid = f"t-{uuid.uuid4().hex[:8]}"
    n = NotaFiscal(numero_nf=f"T{uuid.uuid4().hex[:10]}", serie="1", fornecedor="x")
    e = EmbaleFU(nome_embalde="t-rede", arquivo_original="t.pdf", arquivo_uuid=f"t-{uuid.uuid4()}")
    db.add_all([n, e])
    db.flush()
    it = ItemEstoque(nf_id=n.id, codigo_produto="C", descricao="d", quantidade_nf=10, preco_unitario=1,
                     olist_produto_id=pid, olist_sku="SKU")
    emb = ItemEmbaleFU(embalde_id=e.id, titulo_anuncio="X", sku_inbound="XS", quantidade_separada=4,
                       quantidade_baixar=4, olist_produto_id=pid)
    db.add_all([it, emb])
    db.commit()
    ids = SimpleNamespace(pid=pid, nf=it.id, emb=emb.id)
    yield ids
    db.rollback()
    db.query(LogOperacao).filter(LogOperacao.entidade_tipo == "item_estoque",
                                 LogOperacao.entidade_id == str(ids.nf)).delete(synchronize_session=False)
    db.query(ItemEstoque).filter_by(id=ids.nf).delete()
    db.query(NotaFiscal).filter_by(id=n.id).delete()
    db.query(ItemEmbaleFU).filter_by(id=ids.emb).delete()
    db.query(EmbaleFU).filter_by(id=e.id).delete()
    db.commit()
    db.close()


def _nf(iid):
    db = SessionLocal()
    try:
        it = db.get(ItemEstoque, iid)
        from app.rotas.notas_fiscais import serialize_item
        return serialize_item(it)
    finally:
        db.close()


def test_nf_sem_resposta_fica_incerta_e_resolve(fake, nf_reserva):
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    corpo = {"item_id": nf_reserva.nf, "quantidade": 10, "tipo": "E"}
    r = cliente.post("/api/nf/atualizar", json=corpo, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["incerto"] is True and r.json()["erro"] == MSG_ESTOQUE_INCERTO, r.text
    assert fake.escritas == [(nf_reserva.pid, 6.0, "E")]  # 4 seguradas pro FULL antes da chamada
    nf = _nf(nf_reserva.nf)
    assert nf["envio_olist_estado"] == "incerto"
    assert (nf["envio_olist_incerto"]["tipo"], nf["envio_olist_incerto"]["quantidade"]) == ("E", 6.0)
    assert _item(nf_reserva.emb).quantidade_baixada == 4  # segurado fica até o operador decidir

    # Reenviar (até com forcar) recusa sem postar.
    for extra in ({}, {"forcar": True}):
        r = cliente.post("/api/nf/atualizar", json={**corpo, **extra}, headers=OPERADOR)
        assert r.status_code == 409 and r.json()["incerto"] is True
    assert len(fake.escritas) == 1

    # Não foi: devolve o segurado e libera para enviar de novo.
    r = cliente.post("/api/nf/resolver-incerto", json={"item_id": nf_reserva.nf, "foi": False}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert _nf(nf_reserva.nf)["envio_olist_estado"] is None and _nf(nf_reserva.nf)["estoque_olist_atualizado_em"] is None
    assert (_item(nf_reserva.emb).quantidade_baixada or 0) == 0
    assert cliente.post("/api/nf/resolver-incerto", json={"item_id": nf_reserva.nf, "foi": True},
                        headers=OPERADOR).status_code == 409
    _respostas(fake, lambda pid, tipo: True)
    assert cliente.post("/api/nf/atualizar", json=corpo, headers=OPERADOR).status_code == 200
    assert fake.escritas[-1] == (nf_reserva.pid, 6.0, "E")


def test_nf_presa_enviando_vira_incerta_e_foi_marca_enviada(fake, nf_reserva):
    """Processo morreu entre a reserva e a resposta: depois do prazo a NF aparece incerta; 'foi' marca enviada."""
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    cliente.post("/api/nf/atualizar", json={"item_id": nf_reserva.nf, "quantidade": 10}, headers=OPERADOR)
    db = SessionLocal()
    it = db.get(ItemEstoque, nf_reserva.nf)
    d = json.loads(it.envio_olist_pendente)
    d.pop("incerto")
    d["iniciado_em"] = (datetime.utcnow() - timedelta(minutes=5)).isoformat()
    it.envio_olist_estado, it.envio_olist_pendente = "enviando", json.dumps(d)
    db.commit()
    db.close()
    assert _nf(nf_reserva.nf)["envio_olist_estado"] == "incerto"
    r = cliente.post("/api/nf/resolver-incerto", json={"item_id": nf_reserva.nf, "foi": True}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    nf = _nf(nf_reserva.nf)
    assert nf["envio_olist_estado"] is None and nf["estoque_olist_atualizado_em"] and nf["quantidade_olist_enviada"] == 6
    assert _item(nf_reserva.emb).baixa_aplicada == 1  # segurado (FULL inteiro) fica


def _disputa(monkeypatch, modulo, nome):
    """As duas threads chegam juntas ao UPDATE condicional e só seguem depois das duas tentarem."""
    antes, depois = threading.Barrier(2, timeout=10), threading.Barrier(2, timeout=10)
    original = getattr(modulo, nome)
    disputas = []

    def reservar(*a, **k):
        antes.wait()
        ganhou = original(*a, **k)
        disputas.append(bool(ganhou))
        depois.wait()
        return ganhou

    monkeypatch.setattr(modulo, nome, reservar)
    return disputas


def _em_paralelo(fn):
    codigos = []
    ts = [threading.Thread(target=lambda: codigos.append(fn())) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return sorted(codigos)


def test_nf_reenvio_forcado_simultaneo_so_um_posta(fake, nf_reserva, monkeypatch):
    corpo = {"item_id": nf_reserva.nf, "quantidade": 10}
    assert cliente.post("/api/nf/atualizar", json=corpo, headers=OPERADOR).status_code == 200
    disputas = _disputa(monkeypatch, rota_olist, "_reservar_itens_nf")
    c = TestClient(seguranca.ProtecaoApi(app_teste))
    assert _em_paralelo(lambda: c.post("/api/nf/atualizar", json={**corpo, "forcar": True},
                                       headers=OPERADOR).status_code) == [200, 409]
    assert sorted(disputas) == [False, True]
    assert len(fake.escritas) == 2  # a 1ª subida + um único reenvio


def test_nf_resolver_incerto_simultaneo_aplica_uma_vez(fake, nf_reserva, monkeypatch):
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    cliente.post("/api/nf/atualizar", json={"item_id": nf_reserva.nf, "quantidade": 10}, headers=OPERADOR)
    disputas = _disputa(monkeypatch, rota_olist, "_reservar_resolucao_nf")
    c = TestClient(seguranca.ProtecaoApi(app_teste))
    assert _em_paralelo(lambda: c.post("/api/nf/resolver-incerto", json={"item_id": nf_reserva.nf, "foi": False},
                                       headers=OPERADOR).status_code) == [200, 409]
    assert sorted(disputas) == [False, True]
    assert (_item(nf_reserva.emb).quantidade_baixada or 0) == 0


def test_nf_resolucao_que_quebra_no_meio_fica_resolvivel(fake, nf_reserva, monkeypatch):
    """Fix round 1: a resolução quebrou depois de reservar (banco travado, processo...): o grupo não
    pode ficar preso; o próximo clique resolve."""
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    cliente.post("/api/nf/atualizar", json={"item_id": nf_reserva.nf, "quantidade": 10}, headers=OPERADOR)
    original = rota_olist._confirmar_envio_nf

    def quebra(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(rota_olist, "_confirmar_envio_nf", quebra)
    corpo = {"item_id": nf_reserva.nf, "foi": True}
    assert cliente.post("/api/nf/resolver-incerto", json=corpo, headers=OPERADOR).status_code == 500
    assert _nf(nf_reserva.nf)["envio_olist_estado"] == "incerto"
    monkeypatch.setattr(rota_olist, "_confirmar_envio_nf", original)
    r = cliente.post("/api/nf/resolver-incerto", json=corpo, headers=OPERADOR)
    assert r.status_code == 200, r.text
    nf = _nf(nf_reserva.nf)
    assert nf["envio_olist_estado"] is None and nf["quantidade_olist_enviada"] == 6
    assert len(fake.escritas) == 1  # resolver nunca escreve na Olist


def test_nf_resolucao_morta_no_meio_libera_depois_do_prazo(fake, nf_reserva):
    """Processo morreu entre a reserva da resolução e o fim: depois do prazo o grupo resolve de novo."""
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO)
    cliente.post("/api/nf/atualizar", json={"item_id": nf_reserva.nf, "quantidade": 10}, headers=OPERADOR)
    db = SessionLocal()
    it = db.get(ItemEstoque, nf_reserva.nf)
    novo = json.dumps({**json.loads(it.envio_olist_pendente),
                       "resolvendo_em": (datetime.utcnow() - timedelta(seconds=10)).isoformat()})
    it.envio_olist_pendente = novo
    db.commit()
    corpo = {"item_id": nf_reserva.nf, "foi": False}
    assert cliente.post("/api/nf/resolver-incerto", json=corpo, headers=OPERADOR).status_code == 409  # em curso
    it.envio_olist_pendente = json.dumps({**json.loads(novo),
                                          "resolvendo_em": (datetime.utcnow() - timedelta(minutes=5)).isoformat()})
    db.commit()
    db.close()
    r = cliente.post("/api/nf/resolver-incerto", json=corpo, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert (_item(nf_reserva.emb).quantidade_baixada or 0) == 0


KIT_BAL = {"componentes": [
    {"produto_id": "K1", "sku": "S1", "quantidade_real": 30, "quantidade_baixar": 10},
    {"produto_id": "K2", "sku": "S2", "quantidade_real": 40, "quantidade_baixar": 20}]}
KIT_BAIXA = {"componentes": [{"produto_id": "K1", "quantidade": 10, "sku": "S1"},
                             {"produto_id": "K2", "quantidade": 20, "sku": "S2"}]}


@pytest.mark.parametrize("foi", [True, False])
def test_balanco_kit_s_incerta_prende_e_operador_resolve(fake, inbound_teste, foi):
    """Fix round 1: S sem resposta no balanço do kit prende o item (incerto); a baixa do kit recusa
    até resolver; 'foi' conta a peça como feita (não desce de novo), 'não foi' baixa ela."""
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITB")])
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO if (pid, tipo) == ("K2", "S") else True)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/balancear-kit", json=KIT_BAL, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["incerto"] is True, r.text
    assert r.json()["movimento"]["produto_id"] == "K2" and r.json()["movimento"]["tipo"] == "S"
    assert _item(iid).baixa_aplicada == 2 and _resumo(iid)["estado"] == "incerto"
    escritas = list(fake.escritas)
    assert escritas == [("K1", 30.0, "B"), ("K1", 10.0, "S"), ("K2", 40.0, "B"), ("K2", 20.0, "S")]

    # Enquanto incerto, nem baixa do kit nem novo balanço escrevem.
    for rota, corpo in (("baixar-kit", KIT_BAIXA), ("balancear-kit", KIT_BAL)):
        r = cliente.post(f"/api/e/{eid}/i/{iid}/{rota}", json=corpo, headers=OPERADOR)
        assert r.status_code == 409 and r.json()["incerto"] is True, (rota, r.text)
    assert fake.escritas == escritas

    r = cliente.post(f"/api/e/{eid}/i/{iid}/resolver-incerto", json={"foi": foi}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert [c["produto_id"] for c in r.json()["componentes_feitos"]] == (["K1", "K2"] if foi else ["K1"])
    _respostas(fake, lambda pid, tipo: True)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixar-kit", json=KIT_BAIXA, headers=OPERADOR)
    assert r.status_code == 200, r.text
    novas = fake.escritas[len(escritas):]
    # K1 já tinha B+S certos no balanço: não desce de novo. K2 só desce se a S incerta NÃO entrou.
    assert novas == ([] if foi else [("K2", 20.0, "S")])


def test_balanco_kit_b_incerto_nao_apaga_feitos_antes_de_resolver(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITC",
                                      componentes_feitos=json.dumps([{"produto_id": "K1", "quantidade": 10}]))])
    _respostas(fake, lambda pid, tipo: ESTOQUE_INCERTO if (pid, tipo) == ("K1", "B") else True)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/balancear-kit", json=KIT_BAL, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["incerto"] is True
    assert fake.escritas == [("K1", 30.0, "B")]  # parou no incerto
    assert [c["produto_id"] for c in _resumo(iid)["componentes_feitos"]] == ["K1"]  # feitos real ficou
    r = cliente.post(f"/api/e/{eid}/i/{iid}/resolver-incerto", json={"foi": True}, headers=OPERADOR)
    assert r.status_code == 200 and r.json()["componentes_feitos"] == []  # o B entrou: absorveu a baixa antiga


# ===================== B: kit sem confirmação =====================

def test_baixa_sem_confirmar_kit_recusa_sem_escrever(fake, inbound_teste, monkeypatch):
    monkeypatch.setattr(OlistIntegration, "obter_detalhes_completo", lambda s, pid, **kw: None)
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KQ-1")])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR)
    assert r.status_code == 409, r.text
    assert r.json()["erro"] == "Não consegui confirmar se é kit na Olist, tente de novo."
    assert fake.escritas == [] and _item(iid).baixa_aplicada == 0


# ===================== C: balanço com reserva parcial da NF =====================

def test_balanco_com_reserva_nf_grava_so_o_que_saiu(fake, inbound_teste):
    fake.saldo = 26
    eid, (iid,) = inbound_teste([dict(quantidade_separada=10, quantidade_baixada=4, olist_produto_id="BR-1")])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/balancear", json={"quantidade_real": 30}, headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas == [("BR-1", 30.0, "B"), ("BR-1", 10.0, "S")]
    assert (_item(iid).baixa_aplicada, _item(iid).quantidade_baixada) == (1, 10)  # não 4+10

    # Troca de vínculo transfere exatamente o que saiu.
    r = cliente.post(f"/api/e/{eid}/i/{iid}/vincular", json={"olist_produto_id": "BR-2", "olist_nome": "n", "quantidade_transferir": 10},
                     headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas[2:] == [("BR-1", 10.0, "E"), ("BR-2", 10.0, "S")]


def test_desfazer_balanco_devolve_o_segurado_da_nf(fake, inbound_teste):
    fake.saldo = 26
    eid, (iid,) = inbound_teste([dict(quantidade_separada=10, quantidade_baixada=4, olist_produto_id="BR-3")])
    assert cliente.post(f"/api/e/{eid}/i/{iid}/balancear", json={"quantidade_real": 30},
                        headers=OPERADOR).status_code == 200
    r = cliente.post(f"/api/e/{eid}/i/{iid}/desfazer", headers=OPERADOR)
    assert r.status_code == 200, r.text
    assert fake.escritas[2:] == [("BR-3", 6.0, "E")]  # -(30-26) do B e +10 da S
    assert (_item(iid).baixa_aplicada, _item(iid).quantidade_baixada) == (0, 4)  # volta a segurar


def test_balanco_divergente_com_reserva_nf_zera_segurado(fake, inbound_teste):
    fake.saldo = 6
    eid, (iid,) = inbound_teste([dict(quantidade_separada=20, quantidade_baixada=5, olist_produto_id="BD-1")])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/balancear", json={"quantidade_real": 12}, headers=OPERADOR)
    assert r.status_code == 200 and r.json()["tem_divergencia"] is True
    assert fake.escritas == [("BD-1", 12.0, "B")]
    assert (_item(iid).quantidade_baixada or 0) == 0
    assert _resumo(iid)["ja_segurado"] == 0 and _resumo(iid)["quantidade_a_baixar"] == 20  # uma baixa depois tira os 20


# ===================== D: TOCTOU entre a leitura e a reserva =====================

def test_baixa_nao_passa_item_excluido_entre_checagem_e_reserva(fake, inbound_teste, monkeypatch):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="TO-1")])
    original = inbound._reservar_item

    def reservar(db, item_id, *a, **k):
        _gravar(item_id, nao_enviar=1)  # outra tela exclui o item no meio
        return original(db, item_id, *a, **k)

    monkeypatch.setattr(inbound, "_reservar_item", reservar)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["motivo"] == "nao_enviar", r.text
    assert fake.escritas == [] and _item(iid).baixa_aplicada == 0


def test_baixa_recusa_se_nf_segurou_entre_checagem_e_reserva(fake, inbound_teste, monkeypatch):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="TO-2")])
    original = inbound._reservar_item

    def reservar(db, item_id, *a, **k):
        _gravar(item_id, quantidade_baixada=3)  # a NF segurou 3 no meio: o número do confirm mudou
        return original(db, item_id, *a, **k)

    monkeypatch.setattr(inbound, "_reservar_item", reservar)
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR)
    assert r.status_code == 409 and r.json()["status"] == "mudou", r.text
    assert fake.escritas == [] and _item(iid).baixa_aplicada == 0


def test_vincular_item_pendente_disputa_a_reserva_com_a_baixa(fake, inbound_teste, juntos_na_trava):
    fake.espera = 0.3
    eid, (iid,) = inbound_teste([dict(olist_produto_id="ANTIGO")])
    codigos = {}

    def baixar():
        codigos["baixa"] = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR).status_code

    def vincular():
        codigos["vincular"] = cliente.post(f"/api/e/{eid}/i/{iid}/vincular",
                                           json={"olist_produto_id": "NOVO-V", "olist_nome": "n"},
                                           headers=OPERADOR).status_code

    ts = [threading.Thread(target=baixar), threading.Thread(target=vincular)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(juntos_na_trava) == [False, True]  # os dois disputaram a mesma reserva
    if codigos["vincular"] == 200:  # a troca levou: a baixa não caiu em produto nenhum no meio
        assert codigos["baixa"] == 409 and fake.escritas == []
    else:  # a baixa levou: caiu no produto que era o vínculo, e a troca esperou
        assert codigos["baixa"] == 200 and fake.escritas == [("ANTIGO", 10.0, "S")]


# ===================== E: reserva da NF não pisa numa baixa em voo =====================

def test_reserva_nf_nao_sobrescreve_item_em_baixa(inbound_teste):
    pid = f"E-{uuid.uuid4().hex[:6]}"
    eid, (iid,) = inbound_teste([dict(olist_produto_id=pid, quantidade_baixar=10)])
    db = SessionLocal()
    try:
        lidos = [it for e in db.query(EmbaleFU).filter_by(id=eid).all() for it in e.itens]  # referência viva
        assert [it.baixa_aplicada for it in lidos] == [0]  # a NF leu o item sem baixa...
        _gravar(iid, baixa_aplicada=2)  # ...e uma baixa reservou o item depois da leitura
        reserva, _ = comum._calcular_reserva_inbound(db, pid, "", disponivel=10, aplicar=True)
        db.commit()
    finally:
        db.close()
    assert reserva == 0
    it = _item(iid)
    assert (it.baixa_aplicada, it.quantidade_baixada) == (2, None)


# ===================== F: segurado acima do FULL =====================

def test_baixa_com_segurado_acima_do_full_recusa_sem_reescrever(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(quantidade_baixar=5, quantidade_baixada=8)])
    r = cliente.post(f"/api/e/{eid}/i/{iid}/baixa", json={}, headers=OPERADOR)
    assert r.status_code == 409, r.text
    assert (_item(iid).quantidade_baixar, _item(iid).baixa_aplicada) == (5, 0)
    assert _resumo(iid)["baixa_proposta"] == 0  # necessario nunca negativo
    assert fake.escritas == []


def test_decidir_abaixo_do_segurado_recusa_409(fake, inbound_teste):
    eid, (iid,) = inbound_teste([dict(quantidade_baixar=10, quantidade_baixada=6)])
    db = SessionLocal()
    h = HistoricoFullEmbale(embale_id=eid, item_id=iid, quantidade_anterior=10, quantidade_nova=4, tipo="reducao",
                            status="pendente")
    db.add(h)
    db.commit()
    hid = h.id
    db.close()
    try:
        r = cliente.post(f"/api/e/{eid}/h/{hid}/decidir", json={"aprovar": True}, headers=MASTER)
        assert r.status_code == 409 and "6" in r.json()["erro"], r.text
        assert _item(iid).quantidade_baixar == 10
    finally:
        db = SessionLocal()
        db.query(HistoricoFullEmbale).filter_by(id=hid).delete()
        db.commit()
        db.close()


# ===================== G: falta igual à da revisão =====================

def test_falta_gravada_considera_o_segurado(fake, inbound_teste):
    fake.saldo = 12
    eid, (iid,) = inbound_teste([dict(quantidade_separada=20, quantidade_baixada=10)])
    r = cliente.get(f"/api/e/{eid}/i/{iid}/saldo", headers=OPERADOR)
    assert r.status_code == 200 and r.json()["falta"] == 0
    db = SessionLocal()
    assert db.get(ItemEmbaleFU, iid).falta == 0  # antes: 20-12 = 8, ignorando os 10 segurados
    db.close()


# ===================== Revisão final: balanço de kit seguido de "Baixar componentes" (C1) =====================

@pytest.fixture
def olist_viva(fake):
    """Olist com saldo por produto: aplica B/S/E de verdade, para conferir o número final.
    recusar = {(pid, tipo): resposta da vez} (consumida uma vez; exceção é levantada)."""
    saldos, recusar = {}, {}

    def atualizar(_self, produto_id, quantidade, tipo="S", **_):
        pid, q = str(produto_id), float(quantidade)
        fake.escritas.append((pid, q, tipo))
        if (pid, tipo) in recusar:
            resposta = recusar.pop((pid, tipo))
            if isinstance(resposta, Exception):
                raise resposta
            return resposta
        saldos[pid] = q if tipo == "B" else saldos.get(pid, 0) + (q if tipo == "E" else -q)
        return True

    def estoque(_self, produto_id, usar_cache=True, **_):
        saldo = saldos.get(str(produto_id), 0)
        return None if saldo is None else {"saldo": saldo}

    fake.atualizar_estoque, fake.obter_estoque = atualizar, estoque
    return SimpleNamespace(saldos=saldos, recusar=recusar, escritas=fake.escritas)


def _bal(*comps):
    """(pid, real, baixar) -> corpo do balancear-kit."""
    return {"componentes": [{"produto_id": p, "sku": p, "quantidade_real": r, "quantidade_baixar": b} for p, r, b in comps]}


def _bx(*comps):
    return {"componentes": [{"produto_id": p, "sku": p, "quantidade": q} for p, q in comps]}


def _post(eid, iid, rota, corpo=None):
    return cliente.post(f"/api/e/{eid}/i/{iid}/{rota}", json=corpo or {}, headers=OPERADOR)


def _feitos(iid):
    return [(f["produto_id"], f["quantidade"]) for f in _resumo(iid)["componentes_feitos"]]


def test_balanco_kit_com_falta_so_lanca_os_b(olist_viva, inbound_teste):
    """Cenário A: C2 não cobre o FULL. Só os B; depois de voltar pra separação, cada S sai uma vez."""
    olist_viva.saldos.update(CA1=12, CA2=5)
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITA", quantidade_separada=4)])
    r = _post(eid, iid, "balancear-kit", _bal(("CA1", 10, 4), ("CA2", 2, 4)))
    assert r.status_code == 200 and r.json()["tem_divergencia"] is True, r.text
    assert olist_viva.escritas == [("CA1", 10.0, "B"), ("CA2", 2.0, "B")]
    assert [x["status"] for x in r.json()["resultados"]] == ["balanceado", "divergencia"]
    assert _feitos(iid) == []

    _gravar(iid, em_espera=0, quantidade_baixar=2)  # declarou 2 e voltou pra separação
    r = _post(eid, iid, "baixar-kit", _bx(("CA1", 2), ("CA2", 2)))
    assert r.status_code == 200, r.text
    assert olist_viva.saldos == {"CA1": 8, "CA2": 0}
    # Desfazer devolve a correção do balanço e a baixa, uma vez cada.
    r = _post(eid, iid, "desfazer")
    assert r.status_code == 200 and olist_viva.saldos == {"CA1": 12, "CA2": 5}, r.text


def test_balanco_kit_parcial_guarda_a_s_que_entrou(olist_viva, inbound_teste):
    """Cenário B: a S do C2 falha (502). A baixa seguinte não repete o C1 e o desfazer não devolve em dobro."""
    olist_viva.saldos.update(CB1=12, CB2=30)
    olist_viva.recusar[("CB2", "S")] = False
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITBB", quantidade_separada=4)])
    r = _post(eid, iid, "balancear-kit", _bal(("CB1", 10, 4), ("CB2", 20, 4)))
    assert r.status_code == 502, r.text
    assert _feitos(iid) == [("CB1", 4)] and _item(iid).baixa_aplicada == 0

    r = _post(eid, iid, "baixar-kit", _bx(("CB1", 4), ("CB2", 4)))
    assert r.status_code == 200, r.text
    assert olist_viva.escritas.count(("CB1", 4.0, "S")) == 1
    assert olist_viva.saldos == {"CB1": 6, "CB2": 16}
    r = _post(eid, iid, "desfazer")
    assert r.status_code == 200 and olist_viva.saldos == {"CB1": 12, "CB2": 30}, r.text


def test_balanco_kit_completo_fecha_o_item_e_desfaz_uma_vez(olist_viva, inbound_teste):
    olist_viva.saldos.update(CT1=12, CT2=30)
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITT", quantidade_separada=4)])
    r = _post(eid, iid, "balancear-kit", _bal(("CT1", 10, 4), ("CT2", 20, 4)))
    assert r.status_code == 200 and r.json()["todos_ok"] is True, r.text
    assert olist_viva.saldos == {"CT1": 6, "CT2": 16}
    assert _item(iid).baixa_aplicada == 1 and _feitos(iid) == []
    assert _post(eid, iid, "baixar-kit", _bx(("CT1", 4), ("CT2", 4))).status_code == 400
    assert _post(eid, iid, "desfazer").status_code == 200
    assert olist_viva.saldos == {"CT1": 12, "CT2": 30}


def test_balanco_kit_refeito_troca_o_feito_antigo(olist_viva, inbound_teste):
    """O B absoluto absorve a S antiga: o feito velho sai na hora, mesmo se a S nova falhar."""
    olist_viva.saldos.update(CR1=6)
    olist_viva.recusar[("CR1", "S")] = False
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITR", quantidade_separada=4, componentes_feitos=json.dumps(
        [{"produto_id": "CR1", "quantidade": 4.0, "origem": "balanco"}]))])
    assert _post(eid, iid, "balancear-kit", _bal(("CR1", 10, 4))).status_code == 502
    assert _feitos(iid) == []
    assert _post(eid, iid, "baixar-kit", _bx(("CR1", 4))).status_code == 200
    assert olist_viva.saldos == {"CR1": 6}


def test_desfazer_nao_conta_duas_vezes_o_feito_do_balanco():
    bal = ("balanco_kit_componentes", {"resultados": [
        {"produto_id": "X", "status": "ok", "quantidade_real": 10, "quantidade_baixar": 4, "estoque_antes": 12},
        {"produto_id": "Y", "status": "balanceado", "quantidade_real": 7, "quantidade_baixar": 4, "estoque_antes": 5}]})
    baixa = ("baixa_kit_componentes", {"resultados": [
        {"produto_id": "X", "sucesso": True, "ja_feito": True, "quantidade": 4, "origem": "balanco"},
        {"produto_id": "Y", "sucesso": True, "quantidade": 4}]})
    movs = {m["produto_id"]: m["ajuste"] for m in inbound._movimentos_desfazer("K", 4, [baixa, bal])}
    assert movs == {"X": 6, "Y": 2}


@pytest.mark.parametrize("rota,tipo", [("balancear-kit", "B"), ("balancear-kit", "S"), ("baixar-kit", "S")])
@pytest.mark.parametrize("marcar_quebra", [False, True])
def test_excecao_com_movimento_em_voo_prende_o_item(olist_viva, inbound_teste, monkeypatch, rota, tipo, marcar_quebra):
    """Exceção depois que a chamada à Olist começou: ninguém sabe se entrou. Nunca solta o item, nem se
    gravar o "incerto" também falhar."""
    olist_viva.saldos.update(CX1=20, CX2=20)
    olist_viva.recusar[("CX2", tipo)] = RuntimeError("caiu no meio")
    if marcar_quebra:
        def quebrar(*_a, **_k):
            raise RuntimeError("database is locked")
        monkeypatch.setattr(inbound, "_marcar_incerto", quebrar)
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITX", quantidade_separada=4)])
    corpo = _bal(("CX1", 20, 4), ("CX2", 20, 4)) if rota == "balancear-kit" else _bx(("CX1", 4), ("CX2", 4))
    r = _post(eid, iid, rota, corpo)
    assert r.status_code == 409 and r.json()["incerto"] is True, r.text
    assert _item(iid).baixa_aplicada == 2
    assert _feitos(iid) == [("CX1", 4)]
    if marcar_quebra:  # sem o registro, o prazo (situacao_voo) o torna incerto; não fica preso a este processo
        assert ("item", iid) not in comum.EM_VOO
    else:
        assert _resumo(iid)["estado"] == "incerto"
        assert [(m["produto_id"], m["tipo"]) for m in _resumo(iid)["operacao_incerta"]["movimentos"]] == [("CX2", tipo)]
    antes = list(olist_viva.escritas)
    assert _post(eid, iid, "baixar-kit", _bx(("CX1", 4), ("CX2", 4))).status_code == 409
    assert olist_viva.escritas == antes


def test_s_que_entrou_mas_nao_gravou_prende_o_item(olist_viva, inbound_teste, monkeypatch):
    """A Olist aceitou a S e o banco falhou ao guardar: soltar o item repetiria a S."""
    olist_viva.saldos.update(CG1=20)
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITG", quantidade_separada=4)])

    def quebrar(*_a, **_k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(inbound, "_gravar_feitos", quebrar)
    r = _post(eid, iid, "baixar-kit", _bx(("CG1", 4)))
    assert r.status_code == 409 and _resumo(iid)["estado"] == "incerto", r.text
    monkeypatch.undo()


def test_incerto_que_nao_grava_no_desfazer_nao_solta(olist_viva, inbound_teste, monkeypatch):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="DSF", baixa_aplicada=1, quantidade_baixada=4)])
    olist_viva.recusar[("DSF", "E")] = ESTOQUE_INCERTO

    def quebrar(*_a, **_k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(inbound, "_marcar_incerto", quebrar)
    assert _post(eid, iid, "desfazer").status_code == 500
    assert _item(iid).baixa_aplicada == 2


def test_resolver_componente_que_ja_estava_em_feitos_nao_duplica(olist_viva, inbound_teste):
    """Processo morreu logo depois de guardar a S: o operador diz "entrou" e o componente não entra duas vezes."""
    mov = {"produto_id": "CD1", "tipo": "S", "quantidade": 4.0, "sku": ""}
    eid, (iid,) = inbound_teste([dict(
        olist_produto_id="KITD", baixa_aplicada=2, componentes_feitos=json.dumps([mov]),
        operacao_pendente=_op(30, movimentos=[mov], se_foi={"baixa_aplicada": 0, "kit_feito": mov},
                              se_nao_foi={"baixa_aplicada": 0}))])
    assert _post(eid, iid, "resolver-incerto", {"foi": True}).status_code == 200
    assert _feitos(iid) == [("CD1", 4)]


def test_kit_todo_feito_so_marca_sem_lancar(olist_viva, inbound_teste):
    """I5: o último componente ficou incerto e "Componente baixou": fechar o kit não lança nada."""
    feitos = [{"produto_id": p, "quantidade": 4.0, "sku": p} for p in ("CF1", "CF2")]
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITF", quantidade_separada=4,
                                      componentes_feitos=json.dumps(feitos))])
    corpo = {**_bx(("CF1", 4), ("CF2", 4)), "so_marcar": True}
    r = _post(eid, iid, "baixar-kit", corpo)
    assert r.status_code == 200 and r.json()["todos_ok"] is True, r.text
    assert olist_viva.escritas == [] and _item(iid).baixa_aplicada == 1


def test_kit_so_marcar_recusa_se_falta_componente(olist_viva, inbound_teste):
    """A tela confirmou "nada será lançado", mas outro aparelho desfez: não lança pelas costas do operador."""
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITH", quantidade_separada=4)])
    r = _post(eid, iid, "baixar-kit", {**_bx(("CH1", 4)), "so_marcar": True})
    assert r.status_code == 409 and r.json()["status"] == "mudou", r.text
    assert olist_viva.escritas == [] and _item(iid).baixa_aplicada == 0


# ===================== I1: produto do vínculo conferido na própria reserva =====================

@pytest.mark.parametrize("rota,corpo", [("baixa", {}), ("balancear", {"quantidade_real": 30})])
def test_vinculo_trocado_antes_da_reserva_recusa(olist_viva, inbound_teste, monkeypatch, rota, corpo):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="P-VELHO")])
    original = inbound._reservar_item

    def trocar_e_reservar(*a, **kw):
        _gravar(iid, olist_produto_id="P-NOVO")  # outro aparelho trocou o vínculo entre a leitura e a reserva
        return original(*a, **kw)
    monkeypatch.setattr(inbound, "_reservar_item", trocar_e_reservar)
    r = _post(eid, iid, rota, corpo)
    assert r.status_code == 409 and r.json()["status"] == "mudou", r.text
    assert olist_viva.escritas == [] and _item(iid).baixa_aplicada == 0


def test_baixa_de_item_sem_vinculo_recusa(olist_viva, inbound_teste, monkeypatch):
    """Antes baixava no 1º resultado da busca, produto que o operador nunca viu."""
    monkeypatch.setattr(OlistIntegration, "buscar_produtos", lambda s, *a, **kw: [{"id": "ACHADO", "sku": "SKU-T", "nome": "x"}])
    eid, (iid,) = inbound_teste([dict(olist_produto_id=None)])
    r = _post(eid, iid, "baixa")
    assert r.status_code == 400 and "Vincule" in r.json()["erro"], r.text
    r = cliente.post(f"/api/e/{eid}/confirmar-baixa", json={}, headers=OPERADOR)
    assert r.json()["erros_count"] == 1
    assert olist_viva.escritas == [] and _item(iid).baixa_aplicada == 0


# ===================== I2 / I3: kit fora da separação e kit pela metade =====================

@pytest.mark.parametrize("campo", ["nao_enviar", "em_espera"])
@pytest.mark.parametrize("rota,corpo", [("baixar-kit", _bx(("CE1", 4))), ("balancear-kit", _bal(("CE1", 10, 4)))])
@pytest.mark.parametrize("na_reserva", [False, True])
def test_kit_fora_da_separacao_recusa(olist_viva, inbound_teste, monkeypatch, campo, rota, corpo, na_reserva):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITE", **({} if na_reserva else {campo: 1}))])
    if na_reserva:  # marcado em outro aparelho depois da checagem
        original = inbound._reservar_item

        def marcar_e_reservar(*a, **kw):
            _gravar(iid, **{campo: 1})
            return original(*a, **kw)
        monkeypatch.setattr(inbound, "_reservar_item", marcar_e_reservar)
    r = _post(eid, iid, rota, corpo)
    assert r.status_code == 409 and (na_reserva or "fora da separação" in r.json()["erro"]), r.text
    assert olist_viva.escritas == [] and _item(iid).baixa_aplicada == 0


def test_kit_pela_metade_segura_exclusao_reenvio_e_vinculo(olist_viva, inbound_teste, monkeypatch):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITM", componentes_feitos=json.dumps(
        [{"produto_id": "CM1", "quantidade": 4.0}]))])
    db = SessionLocal()
    assert inbound._tem_progresso(db.get(EmbaleFU, eid)) is True  # reenvio do PDF não apaga
    db.close()
    assert cliente.delete(f"/api/e/{eid}", headers=OPERADOR).status_code == 409
    r = _post(eid, iid, "vincular", {"olist_produto_id": "OUTRO", "olist_nome": "n"})
    assert r.status_code == 409 and "componentes" in r.json()["erro"], r.text
    assert _item(iid).olist_produto_id == "KITM"


def test_vincular_disputando_com_kit_pela_metade_recusa(olist_viva, inbound_teste, monkeypatch):
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KITN")])
    original = inbound._reservar_item

    def baixar_um_e_reservar(*a, **kw):
        _gravar(iid, componentes_feitos=json.dumps([{"produto_id": "CN1", "quantidade": 4.0}]))
        return original(*a, **kw)
    monkeypatch.setattr(inbound, "_reservar_item", baixar_um_e_reservar)
    assert _post(eid, iid, "vincular", {"olist_produto_id": "OUTRO", "olist_nome": "n"}).status_code == 409
    assert _item(iid).olist_produto_id == "KITN"


# ===================== I4: balanço entrou e a baixa não =====================

def _estoque_antes(iid):
    return _resumo(iid)["estoque_atual"]


def test_balanco_com_s_recusada_avisa_e_guarda_o_real(olist_viva, inbound_teste):
    olist_viva.saldos["BF-1"] = 50
    olist_viva.recusar[("BF-1", "S")] = False
    eid, (iid,) = inbound_teste([dict(olist_produto_id="BF-1", quantidade_separada=4)])
    r = _post(eid, iid, "balancear", {"quantidade_real": 5, "quantidade_full": 4})
    assert r.status_code == 502 and r.json()["status"] == "baixa_falhou" and "NÃO" in r.json()["erro"], r.text
    assert (_item(iid).baixa_aplicada, _estoque_antes(iid)) == (0, 5)
    assert _post(eid, iid, "baixa").status_code == 200  # antes: "falta", com o saldo gravado em 1
    assert olist_viva.saldos["BF-1"] == 1
    r = _post(eid, iid, "desfazer")
    assert r.status_code == 200 and olist_viva.saldos["BF-1"] == 50, r.text


@pytest.mark.parametrize("foi,saldo", [(False, 5), (True, 1)])
def test_balanco_com_s_incerta_guarda_o_real(olist_viva, inbound_teste, foi, saldo):
    olist_viva.recusar[("BI-1", "S")] = ESTOQUE_INCERTO
    eid, (iid,) = inbound_teste([dict(olist_produto_id="BI-1", quantidade_separada=4)])
    r = _post(eid, iid, "balancear", {"quantidade_real": 5, "quantidade_full": 4})
    assert r.status_code == 409 and r.json()["incerto"] is True, r.text
    assert _estoque_antes(iid) == 5
    assert _post(eid, iid, "resolver-incerto", {"foi": foi}).status_code == 200
    assert _estoque_antes(iid) == saldo


# ===================== Menores: leitura falha e GET /kit =====================

@pytest.mark.parametrize("rota,corpo", [("balancear", {"quantidade_real": 5}),
                                        ("balancear-kit", _bal(("CL1", 10, 4), ("CL2", 10, 4)))])
def test_balanco_sem_ler_o_saldo_antes_recusa_502(olist_viva, inbound_teste, rota, corpo):
    """Sem o saldo de antes o log ficaria 0 e o Desfazer proporia o número errado."""
    olist_viva.saldos.update({"PL": None, "CL1": 12, "CL2": None})
    eid, (iid,) = inbound_teste([dict(olist_produto_id="PL", quantidade_separada=4)])
    r = _post(eid, iid, rota, corpo)
    assert r.status_code == 502 and "erro" in r.json(), r.text
    assert olist_viva.escritas == [] and _item(iid).baixa_aplicada == 0


@pytest.mark.parametrize("estado,vinculo", [(0, "KIT-ATIVO"), (1, "KIT-VELHO"), (2, "KIT-VELHO")])
def test_get_kit_so_corrige_vinculo_de_item_pendente(olist_viva, inbound_teste, monkeypatch, estado, vinculo):
    monkeypatch.setattr(OlistIntegration, "obter_detalhes_completo", lambda s, pid, **kw: {"tipo": "S", "sku": "KX"})
    monkeypatch.setattr(OlistIntegration, "buscar_kit_por_codigo", lambda s, *a, **kw: (
        {"tipo": "K", "sku": "KX", "descricao": "kit", "kit": [{"produto": {"id": "C1"}, "quantidade": 1}]}, "KIT-ATIVO"))
    eid, (iid,) = inbound_teste([dict(olist_produto_id="KIT-VELHO", baixa_aplicada=estado)])
    r = cliente.get(f"/api/e/{eid}/i/{iid}/kit", headers=OPERADOR)
    assert r.status_code == 200 and r.json()["eh_kit"] is True, r.text
    assert _item(iid).olist_produto_id == vinculo
