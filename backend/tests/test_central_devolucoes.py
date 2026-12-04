"""Encanamento da Central de Devoluções dentro do estoque: rotas /api/central, banco próprio, conferência e
evidência. Plataformas não são chamadas (Olist fora do ar aparece como erro na tela, não quebra a conferência)."""

import os
import tempfile
from datetime import datetime

_tmp = tempfile.mkdtemp()
os.environ["CENTRAL_DATABASE_URL"] = f"sqlite:///{_tmp}/central.db"
os.environ["CENTRAL_UPLOADS_DIR"] = _tmp
os.environ.update(OLIST_DEPOSITO_VENDAVEL="1", OLIST_DEPOSITO_AVARIA_MERCADO_LIVRE="2", OLIST_DEPOSITO_AVARIA_SHOPEE="3")

import pytest  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from app.central import routes  # noqa: E402
from app.central.devolucoes import servico as devolucoes  # noqa: E402
from app.central.olist import servico as olist  # noqa: E402

cliente = TestClient(Starlette(routes=routes.rotas))


def _registro(**extra) -> dict:
    agora = datetime(2026, 9, 20, 12)
    return {
        "plataforma": "mercado_livre", "id_externo": "C1", "pedido": "2000001", "pacote": None, "rastreio": "BR123456789BR",
        "etapa": "entregue", "status_plataforma": "delivered", "em_mediacao": False, "pode_contestar": True,
        "motivo": "defeito", "motivo_plataforma": "PDD", "responsavel": "vendedor", "destino": "vendedor",
        "valor_reembolso": 99.9, "custo_plataforma": 20.0, "afeta_reputacao": False, "condicao_produto": None,
        "resultado_mediacao": None, "cobertura_aplicada": None, "prazo_vendedor": agora,
        "itens": [{"sku": "SKU-1", "quantidade": 1}], "aberta_em": agora, "atualizada_em": agora, "bruto": {},
        "codigos": ["BR123456789BR", "2000001"], **extra,
    }


@pytest.fixture(autouse=True)
def sem_olist(monkeypatch):
    def fora(*_a, **_k):
        raise RuntimeError("Olist fora do ar")
    monkeypatch.setattr(olist, "pedidos_do_marketplace", fora)


def test_fluxo_conferencia():
    devolucoes.salvar([_registro()])
    lista = cliente.get("/api/central/devolucoes").json()
    assert [d["id_externo"] for d in lista] == ["C1"]
    dev_id = lista[0]["id"]

    tela = cliente.get("/api/central/conferencia/BR123456789BR").json()
    assert tela[0]["devolucao"]["id"] == dev_id and tela[0]["olist"]["erro"] == "Olist fora do ar"

    # Produto voltou avariado (nosso, não revendável) → classe B, entra na avaria do ML e vale contestar.
    r = cliente.post(f"/api/central/conferencia/{dev_id}", json={
        "produto_correto": True, "completo": True, "sem_uso": False, "revendavel": False})
    assert r.status_code == 200, r.text
    assert r.json()["classe"] == "B" and r.json()["contestar"] is True
    assert r.json()["lancamentos"][0]["deposito_olist"] == 2

    assert cliente.post(f"/api/central/conferencia/{dev_id}", json={"produto_correto": True}).status_code == 422
    assert cliente.post("/api/central/conferencia/999", json={
        "produto_correto": True, "completo": True, "sem_uso": True, "revendavel": True}).status_code == 404

    up = cliente.post(f"/api/central/conferencia/{dev_id}/evidencias",
                      files={"arquivo": ("x.png", b"\x89PNG fake", "image/png")})
    assert up.status_code == 200, up.text
    assert cliente.get(f"/api/central/conferencia/evidencias/{up.json()['id']}").content == b"\x89PNG fake"
    assert cliente.post(f"/api/central/conferencia/{dev_id}/evidencias",
                        files={"arquivo": ("x.exe", b"MZ", "application/x-msdownload")}).status_code == 422

    assert cliente.get("/api/central/operacao?destino=vendedor").status_code == 200
    reg = cliente.get("/api/central/operacao?mediacao=ganha,perdida,parcial").json()
    assert reg["total"] == 0 and reg["mediacoes"] == {"ganha": 0, "perdida": 0, "parcial": 0}
    assert cliente.get("/api/central/operacao/atencao").status_code == 200
    assert cliente.get("/api/central/bi/resumo?dias=30").status_code == 200
    assert cliente.get("/api/central/bi/resumo?dias=0").status_code == 422


def test_limpar_evidencias_apaga_arquivo_e_linha():
    from app.central.conferencia import servico as conferencia
    devolucoes.salvar([_registro(id_externo="C9", codigos=["C9"])])
    dev_id = next(d["id"] for d in cliente.get("/api/central/devolucoes").json() if d["id_externo"] == "C9")
    up = cliente.post(f"/api/central/conferencia/{dev_id}/evidencias", files={"arquivo": ("x.png", b"PNG fake", "image/png")}).json()
    arquivo = conferencia.arquivo_evidencia(up["id"])
    assert arquivo.exists()
    assert conferencia.limpar_evidencias(dev_id) == 1
    assert not arquivo.exists()
    assert cliente.get(f"/api/central/conferencia/evidencias/{up['id']}").status_code == 404


def test_prova_so_fica_enquanto_pode_servir():
    from datetime import timedelta
    from app.central.conferencia.servico import DIAS_APOS_MEDIACAO, DIAS_GUARDA, vencimento_provas
    dia = datetime(2026, 11, 1)

    def vence(status="resolvida", mediacao=None, conf=None, marca=False, contestada=False, etapa="entregue"):
        return vencimento_provas({"status": status, "mediacao": mediacao, "conferencia": conf, "em_mediacao": marca,
                                  "contestada": contestada, "etapa": etapa, "atualizada_em": dia})

    apos_resultado = dia + timedelta(days=DIAS_APOS_MEDIACAO)
    assert vence("em_mediacao") is None
    assert vence(mediacao="em_andamento") is None
    assert vence("precisa_acao", marca=True) is None  # estoque pendente não esconde a mediação aberta
    assert vence("precisa_acao", contestada=True) is None  # contestada, resultado ainda não veio
    assert vence(mediacao="ganha") == datetime.min
    assert vence(mediacao="perdida") == apos_resultado
    assert vence(mediacao="parcial") == apos_resultado
    assert vence("finalizada", contestada=True, etapa="encerrada") == apos_resultado
    assert vence(conf={"chamado_manual": True, "chamado_aberto_em": dia}) == apos_resultado
    assert vence(conf={"contestar": True, "conferida_em": dia}) == dia + timedelta(days=DIAS_GUARDA)
    assert vence(conf={"contestar": False, "chamado_manual": False}) == datetime.min  # sem mediação


def test_conferencia_sem_mediacao_apaga_prova_e_varredura_poupa_mediacao_aberta():
    from app.central.conferencia import servico as conferencia
    devolucoes.salvar([_registro(id_externo="C20", codigos=["C20"], responsavel="comprador", motivo="arrependimento"),
                       _registro(id_externo="C21", codigos=["C21"], em_mediacao=True),
                       _registro(id_externo="C22", codigos=["C22"], resultado_mediacao="ganha")])
    ids = {d["id_externo"]: d["id"] for d in cliente.get("/api/central/devolucoes").json()}
    enviar = lambda i: cliente.post(f"/api/central/conferencia/{i}/evidencias", files={"arquivo": ("x.png", b"PNG fake", "image/png")}).json()
    existe = lambda ev: cliente.get(f"/api/central/conferencia/evidencias/{ev['id']}").status_code == 200

    sem_mediacao = enviar(ids["C20"])
    decisao = conferencia.registrar(ids["C20"], {"produto_correto": True, "completo": True, "sem_uso": True, "revendavel": True, "erro_nosso": False})
    assert not decisao["contestar"] and not decisao["chamado_manual"]
    assert not existe(sem_mediacao)

    aberta, ganha = enviar(ids["C21"]), enviar(ids["C22"])
    conferencia.varrer_evidencias()
    assert existe(aberta) and not existe(ganha)


def test_envio_a_caminho():
    from app.central.operacao.regras import envio
    ml = lambda st: {"devolucao": {"status": st}}  # noqa: E731
    assert envio("mercado_livre", ml("label_generated")) == "aguardando_postagem"
    assert envio("mercado_livre", ml("shipped")) == "postado"
    sp = lambda st, rl=None: {"devolucao": {"status": st, "rastreio_reverso": rl and {"reverse_logistics_status": rl}}}  # noqa: E731
    assert envio("shopee", sp("PROCESSING")) == "aguardando_postagem"
    assert envio("shopee", sp("ACCEPTED", "LOGISTICS_PICKUP_DONE")) == "postado"
    assert envio("shopee", sp("ACCEPTED", "LOGISTICS_PENDING_ARRANGE")) == "aguardando_postagem"
    assert envio("shopee", sp("ACCEPTED")) == "sem_info"

    devolucoes.salvar([_registro(id_externo="C2", etapa="em_transito", rastreio="BR999999999BR", codigos=[],
                                 bruto={"devolucao": {"status": "shipped"}})])
    r = cliente.get("/api/central/operacao?status=a_caminho&envio=postado").json()
    assert r["a_caminho"]["mercado_livre"]["postado"] == 1 and [l["id_externo"] for l in r["itens"]] == ["C2"]


def test_busca_por_pedido():
    devolucoes.salvar([_registro(id_externo="C3", pedido="2000015866105565", rastreio=None, codigos=[]),
                       _registro(id_externo="C4", pedido="261101752WQJ5W", rastreio=None, codigos=[], plataforma="shopee")])
    ids = lambda q: [l["id_externo"] for l in cliente.get(f"/api/central/operacao?destino=&busca={q}&por_pagina=50").json()["itens"]]  # noqa: E731
    assert ids("105565") == ["C3"]  # últimos dígitos bastam
    assert ids("wqj5w") == ["C4"]  # sem diferenciar maiúscula
    assert ids("C3") == ["C3"]  # id da reclamação/mediação também acha
    assert ids("nada-disso") == []


def test_mercadoria_quebrada_bancada_e_motivo():
    """Duas origens: bancada (conferiu e não vende) e motivo (já veio como danificado/defeito).
    Revisão do ML não conta; conferência que diz 'voltou bom' derruba o motivo."""
    from app.central.bi import servico as bi
    base = {"etapa": "entregue", "motivo": "arrependimento", "plataforma": "mercado_livre", "conferencia": None,
            "condicao_produto": None, "itens": []}
    assert bi.perda({**base, "condicao_produto": "unsaleable"}) == (None, 0.0)  # revisão do ML sozinha: não conta
    assert bi.perda({**base, "motivo": "danificado"})[0] == "motivo"
    assert bi.perda({**base, "motivo": "defeito", "etapa": "cancelada"}) == (None, 0.0)
    assert bi.perda({**base, "motivo": "danificado", "conferencia": {"classe": "A", "perda_produto": 0.0}}) == (None, 0.0)
    assert bi.perda({**base, "conferencia": {"classe": "B", "perda_produto": 50.0}}) == ("bancada", 50.0)

    ls = [{**base, "conferencia": {"classe": "B", "perda_produto": 50.0}},
          {**base, "plataforma": "shopee", "motivo": "danificado"},
          {**base, "plataforma": "shopee", "motivo": "danificado"}]
    q = bi.quebrados(ls)
    seg = {(s["origem"], s["tipo"]): s for s in q["segmentos"]}
    assert seg[("bancada", "B")]["por_plataforma"]["mercado_livre"] == {"quantidade": 1, "valor": 50.0, "sem_custo": 0}
    assert seg[("motivo", "danificado")]["por_plataforma"]["shopee"]["quantidade"] == 2
    assert q["por_origem"]["bancada"]["quantidade"] == 1 and q["por_origem"]["motivo"]["quantidade"] == 2
    assert q["total"]["quantidade"] == 3


def test_garantia_tira_custo_do_produto_do_gasto_e_soma_na_aba(monkeypatch):
    """Avaria em garantia: o fornecedor cobre o produto. Sai do gasto com devoluções (o frete reverso continua),
    sai da aba Quebrados e entra na aba Garantia. Só avaria (classe B) pode ir; reconferir como A tira da garantia."""
    from app.central.bi import servico as bi
    monkeypatch.setattr(bi, "custo_na_data", lambda sku, quando: 30.0)
    base = {"etapa": "entregue", "motivo": "defeito", "plataforma": "mercado_livre", "custo_plataforma": 20.0,
            "resultado_mediacao": None, "aberta_em": datetime(2026, 9, 20), "itens": [{"sku": "SKU-G", "quantidade": 1}]}
    quebrada = {**base, "conferencia": {"classe": "B", "perda_produto": 30.0, "garantia": False}}
    garantia = {**base, "conferencia": {"classe": "B", "perda_produto": 30.0, "garantia": True}}
    assert bi.perda(garantia) == (None, 0.0)
    assert bi._dinheiro([quebrada])["custo_total"] == 50.0
    assert bi._dinheiro([garantia])["custo_total"] == 20.0  # só o frete reverso
    so_quebrados = bi.quebrados_por_sku([quebrada, garantia])
    assert len(so_quebrados) == 1 and so_quebrados[0]["quantidade"] == 1  # a da garantia não entra nos Quebrados
    so_garantia = bi.quebrados_por_sku([quebrada, garantia], garantia=True)
    assert len(so_garantia) == 1 and so_garantia[0]["quantidade"] == 1 and so_garantia[0]["valor"] == 30.0

    devolucoes.salvar([_registro(id_externo="C30", pedido="3000030", rastreio="BR300000030BR", codigos=["BR300000030BR"])])
    dev_id = next(d["id"] for d in cliente.get("/api/central/devolucoes").json() if d["id_externo"] == "C30")
    url = f"/api/central/conferencia/{dev_id}"
    assert cliente.post(f"{url}/garantia", json={"garantia": True}).status_code == 404  # sem conferência
    cliente.post(url, json={"produto_correto": True, "completo": True, "sem_uso": True, "revendavel": True, "erro_nosso": False})
    assert cliente.post(f"{url}/garantia", json={"garantia": True}).status_code == 422  # classe A não vai
    cliente.post(url, json={"produto_correto": True, "completo": True, "sem_uso": False, "revendavel": False, "erro_nosso": False})
    r = cliente.post(f"{url}/garantia", json={"garantia": True})
    assert r.status_code == 200 and r.json()["garantia"] is True
    assert cliente.get("/api/central/conferencia/BR300000030BR").json()[0]["conferencia"]["garantia"] is True
    cliente.post(url, json={"produto_correto": True, "completo": True, "sem_uso": True, "revendavel": True, "erro_nosso": False})
    assert cliente.get("/api/central/conferencia/BR300000030BR").json()[0]["conferencia"]["garantia"] is False


def test_quebra_sem_custo_na_conferencia_passa_a_contar_quando_o_custo_e_cadastrado(monkeypatch):
    """A conferência grava o prejuízo com o custo da hora. Sem custo naquela hora ficava 'sem custo' para sempre,
    mesmo depois de cadastrar o custo — e a aba Quebrados (que recalcula) não batia com o card do B.I."""
    from app.central.bi import servico as bi
    custos = {}
    monkeypatch.setattr(bi, "custo_na_data", lambda sku, quando: custos.get(sku))
    linha = {"etapa": "entregue", "motivo": "defeito", "plataforma": "mercado_livre", "custo_plataforma": 10.0,
             "resultado_mediacao": None, "aberta_em": datetime(2026, 9, 20), "itens": [{"sku": "SKU-X", "quantidade": 2}],
             "conferencia": {"classe": "B", "perda_produto": None, "conferida_em": datetime(2026, 9, 22)}}
    assert bi.perda(linha) == ("bancada", None)
    custos["SKU-X"] = 15.0
    assert bi.perda(linha) == ("bancada", 30.0)
    assert bi._dinheiro([linha])["custo_total"] == 40.0
    # enviado por engano que voltou estragado: conta o SKU que chegou
    engano = {**linha, "conferencia": {**linha["conferencia"], "erro_nosso": True, "sku_recebido": "SKU-Y"}}
    custos["SKU-Y"] = 4.0
    assert bi.perda(engano) == ("bancada", 8.0)


def test_401_do_ml_nao_forca_renovacao_do_token(monkeypatch):
    """O ML também responde 401 para recurso que a conta não enxerga. Renovar a cada 401 gastava o refresh_token
    de uso único (dezenas de renovações por hora em produção)."""
    from app.central.mercado_livre import client

    renovacoes = []
    monkeypatch.setattr(client._ml, "get_access_token", lambda invalidar=None: renovacoes.append(invalidar) or "tok")

    class Resposta:
        status_code, is_error, text, headers = 401, True, "unauthorized", {}

    monkeypatch.setattr(client._http, "get", lambda *a, **k: Resposta())
    with pytest.raises(RuntimeError, match="HTTP 401"):
        client.get("/post-purchase/v1/claims/1")
    assert all(inv is None for inv in renovacoes), "nenhuma chamada pode pedir renovação forçada"


def test_mediacao_perdida_de_produto_quebrado_pede_chamado_com_protocolo():
    import io
    from app.central.bi.servico import _recuperado
    from app.central.conferencia import servico as conferencia
    from app.central.devolucoes.modelo import Devolucao
    from app.central.db import Sessao
    from app.central.operacao.servico import linhas
    from datetime import timedelta, timezone
    perdeu = (datetime.now(timezone.utc) - timedelta(days=2)).replace(microsecond=0)
    devolucoes.salvar([_registro(id_externo="P1", pedido="3000001", rastreio=None, codigos=["P1"], resultado_mediacao="perdida",
                                 etapa="encerrada", bruto={"claim": {"resolution": {"date_created": perdeu.isoformat()}}}),
                       _registro(id_externo="P2", pedido="3000002", rastreio=None, codigos=["P2"], resultado_mediacao="perdida",
                                 etapa="encerrada")])
    with Sessao() as s:
        ids = {d.id_externo: d.id for d in s.query(Devolucao).filter(Devolucao.id_externo.in_(["P1", "P2"]))}
    # P1 voltou quebrada (classe B); P2 voltou perfeita (classe A): perdida, mas não há o que recuperar por chamado.
    assert cliente.post(f"/api/central/conferencia/{ids['P1']}", json={
        "produto_correto": True, "completo": True, "sem_uso": False, "revendavel": False}).status_code == 200
    assert cliente.post(f"/api/central/conferencia/{ids['P2']}", json={
        "produto_correto": True, "completo": True, "sem_uso": True, "revendavel": True}).status_code == 200
    conferencia.salvar_evidencia(ids["P1"], "video/mp4", io.BytesIO(b"x" * 1000))
    conferencia.salvar_evidencia(ids["P1"], "image/jpeg", io.BytesIO(b"y" * 10))

    pendentes = cliente.get("/api/central/operacao/chamados-pendentes").json()
    assert [p["id_externo"] for p in pendentes["abrir"]] == ["P1"] and pendentes["aguardando"] == []
    assert pendentes["abrir"][0]["perdida_em"] == perdeu.replace(tzinfo=None).isoformat()  # data da resolução do ML, em UTC
    p1 = next(l for l in linhas() if l["id"] == ids["P1"])
    assert conferencia.vencimento_provas(p1) == p1["perdida_em"] + timedelta(days=30)  # o vídeo espera o chamado, até o prazo
    assert cliente.get("/api/central/operacao/atencao").json()["chamados_manuais"] == 1  # o resumo conta igual ao alerta
    assert cliente.get("/api/central/operacao?por_pagina=1").json()["armazenamento"] == {"videos": 1, "bytes": 1000}

    url = f"/api/central/conferencia/{ids['P1']}/chamado-manual"
    assert cliente.post(f"{url}/aberto", json={}).status_code == 422  # sem protocolo não fecha
    r = cliente.post(f"{url}/aberto", json={"protocolo": "ML-778899"})
    assert r.status_code == 200 and r.json()["videos_apagados"] == 1
    assert cliente.get("/api/central/operacao?por_pagina=1").json()["armazenamento"]["videos"] == 0
    pendentes = cliente.get("/api/central/operacao/chamados-pendentes").json()
    assert pendentes["abrir"] == [] and [p["id_externo"] for p in pendentes["aguardando"]] == ["P1"]

    assert cliente.post(f"{url}/resultado", json={"recuperado": True, "valor": 150}).status_code == 200
    assert cliente.get("/api/central/operacao/chamados-pendentes").json()["aguardando"] == []
    p1 = next(l for l in linhas() if l["id"] == ids["P1"])
    assert _recuperado(p1) == 150.0  # entra no B.I. como recuperado

    assert cliente.post(f"{url}/resultado", json={"recuperado": False}).status_code == 200
    p1 = next(l for l in linhas() if l["id"] == ids["P1"])
    assert _recuperado(p1) == 0.0  # não recebeu: continua perda


def test_chamado_expira_em_30_dias():
    from datetime import timedelta, timezone
    from app.central.conferencia import servico as conferencia
    from app.central.conferencia.modelo import Conferencia
    from app.central.devolucoes.modelo import Devolucao
    from app.central.db import Sessao
    from app.central.operacao.servico import linhas
    perdeu = datetime.now(timezone.utc) - timedelta(days=31)
    devolucoes.salvar([_registro(id_externo="V1", pedido="4000001", rastreio=None, codigos=["V1"], resultado_mediacao="perdida",
                                 etapa="encerrada", bruto={"claim": {"resolution": {"date_created": perdeu.isoformat()}}})])
    with Sessao() as s:
        dev_id = s.query(Devolucao).filter_by(id_externo="V1").one().id
    assert cliente.post(f"/api/central/conferencia/{dev_id}", json={
        "produto_correto": False, "completo": True, "sem_uso": True, "revendavel": True}).status_code == 200
    # Perdeu há 31 dias: fora do alerta e a prova já venceu.
    assert dev_id not in [p["id"] for p in cliente.get("/api/central/operacao/chamados-pendentes").json()["abrir"]]
    v1 = next(l for l in linhas() if l["id"] == dev_id)
    assert conferencia.vencimento_provas(v1) < datetime.now(timezone.utc).replace(tzinfo=None)

    # Protocolo aberto há 31 dias sem resposta: a varredura dá como não recuperado.
    with Sessao.begin() as s:
        c = s.query(Conferencia).filter_by(devolucao_id=dev_id).one()
        c.chamado_manual, c.chamado_protocolo = True, "VELHO"
        c.chamado_aberto_em = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=31)
    assert dev_id not in [p["id"] for p in cliente.get("/api/central/operacao/chamados-pendentes").json()["aguardando"]]
    assert conferencia.expirar_chamados() >= 1
    with Sessao() as s:
        assert s.query(Conferencia).filter_by(devolucao_id=dev_id).one().chamado_resultado == "nao_recuperado"


def test_voltou_perfeito_com_comprador_culpando_a_novaes_pede_chamado():
    from datetime import timedelta, timezone
    from app.central.devolucoes.modelo import Devolucao
    from app.central.db import Sessao
    perdeu = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    devolucoes.salvar([
        _registro(id_externo="A1", pedido="5000001", rastreio=None, codigos=["A1"], resultado_mediacao="perdida", etapa="encerrada",
                  motivo="diferente", responsavel="vendedor", bruto={"claim": {"resolution": {"date_created": perdeu}}}),
        _registro(id_externo="A2", pedido="5000002", rastreio=None, codigos=["A2"], resultado_mediacao="perdida", etapa="encerrada",
                  motivo="arrependimento", responsavel="comprador", bruto={"claim": {"resolution": {"date_created": perdeu}}})])
    with Sessao() as s:
        ids = {d.id_externo: d.id for d in s.query(Devolucao).filter(Devolucao.id_externo.in_(["A1", "A2"]))}
    perfeito = {"produto_correto": True, "completo": True, "sem_uso": True, "revendavel": True}
    for i in ids.values():
        assert cliente.post(f"/api/central/conferencia/{i}", json=perfeito).status_code == 200
    abrir = [p["id_externo"] for p in cliente.get("/api/central/operacao/chamados-pendentes").json()["abrir"]]
    assert "A1" in abrir  # alegou diferente, voltou perfeito: vale chamado
    assert "A2" not in abrir  # arrependimento: o comprador não culpou a Novaes


def test_kit_custa_a_soma_dos_componentes(monkeypatch):
    """Kit da Olist vale a soma dos componentes × quantidade, mesmo com custo próprio cadastrado; componente sem
    custo deixa o kit sem custo. O B.I recalcula o kit mesmo que a conferência tenha gravado outro valor."""
    from datetime import datetime as dt
    from app.central.bi import servico as bi
    from app.central.financeiro import custos, kits
    simples = {"KIT-A": 99.0, "COMP-1": 10.0, "COMP-2": 2.5}
    monkeypatch.setattr(custos, "_custo_simples", lambda sku: simples.get((sku or "").strip()))
    monkeypatch.setattr(custos, "_historico", lambda: {})
    monkeypatch.setattr(kits, "composicoes", lambda: {"KIT-A": [("COMP-1", 1.0), ("COMP-2", 2.0)], "KIT-B": [("COMP-X", 1.0)]})
    assert custos.custo_do_sku("KIT-A") == 15.0
    assert custos.custo_na_data("KIT-A", dt(2026, 9, 1)) == 15.0
    assert custos.custo_do_sku("KIT-B") is None  # componente sem custo
    assert custos.custo_do_sku("COMP-1") == 10.0

    monkeypatch.setattr(bi, "custo_na_data", custos.custo_na_data)
    linha = {"etapa": "entregue", "motivo": "defeito", "plataforma": "mercado_livre", "custo_plataforma": 0.0,
             "resultado_mediacao": None, "aberta_em": dt(2026, 9, 20), "itens": [{"sku": "KIT-A", "quantidade": 1}],
             "conferencia": {"classe": "B", "perda_produto": 99.0, "conferida_em": dt(2026, 9, 22)}}
    assert bi.perda(linha) == ("bancada", 15.0)
    garantia = {**linha, "conferencia": {**linha["conferencia"], "garantia": True}}
    d = bi._dinheiro([linha, garantia])
    assert d["custo_total"] == 15.0 and d["perda_garantia"] == 15.0 and d["custo_com_garantia"] == 30.0
