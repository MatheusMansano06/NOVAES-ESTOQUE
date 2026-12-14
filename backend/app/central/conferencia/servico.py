"""Orquestra a conferência: junta devolução + Olist + custo e registra o que o operador constatou.
É a única trilha que conhece as outras; nenhuma delas depende desta."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO

import httpx
from sqlalchemy import or_, select, update

from app.central.devolucoes import servico as devolucoes
from app.central.devolucoes.modelo import Devolucao
from app.central.devolucoes.servico import publico
from app.central.financeiro.custos import custo_do_sku, custo_na_data
from app.central.mercado_livre import acoes as ml_acoes
from app.central.olist import servico as olist
from app.central.olist.client import MSG_INCERTO, eh_incerto
from app.central.operacao.regras import FINAIS
from app.central.db import UPLOADS, Sessao

from .etiquetas import extrair
from .modelo import Conferencia, Evidencia
from .regras import EVIDENCIAS, decidir

PASTA = UPLOADS / "evidencias"
TIPOS = {  # content-type aceito → (tipo, extensão). Nome do arquivo do usuário nunca é usado.
    "image/jpeg": ("foto", ".jpg"), "image/png": ("foto", ".png"), "image/webp": ("foto", ".webp"),
    "video/mp4": ("video", ".mp4"), "video/webm": ("video", ".webm"), "video/quicktime": ("video", ".mov"),
}
LIMITE = {"foto": 15 * 2**20, "video": 200 * 2**20}
DIAS_GUARDA = 30  # conferida para contestar, mas ninguém agiu ainda
DIAS_APOS_MEDIACAO = 15  # depois do resultado: tempo para mandar a prova ao suporte
CAMPOS = ("sku_recebido", "produto_correto", "completo", "sem_uso", "revendavel", "erro_nosso", "observacao")


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _colunas(obj) -> dict:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


def _olist(d: Devolucao) -> dict:
    """Falha da Olist aparece na tela, mas não impede o operador de conferir."""
    try:
        pedidos = olist.pedidos_do_marketplace(d.pacote or d.pedido)
        if not pedidos and d.pacote:
            pedidos = olist.pedidos_do_marketplace(d.pedido)
    except RuntimeError as e:
        return {"erro": str(e), "pedidos": []}
    _indexar_notas(d.id, pedidos)
    for p in pedidos:
        for item in p["itens"]:
            try:
                item["custo"] = custo_do_sku(item["sku"])
            except RuntimeError:
                item["custo"] = None
    return {"erro": None, "pedidos": pedidos}


def aquecer_cache(limite: int = 60) -> int:
    """Deixa pronto na Olist o que vai ser conferido (a caminho ou entregue na Novaes): o bipe abre na hora."""
    with Sessao() as s:
        devs = s.scalars(select(Devolucao).where(
            Devolucao.destino == "vendedor", Devolucao.etapa.in_(("em_transito", "entregue"))
        ).order_by(Devolucao.atualizada_em.desc()).limit(limite)).all()
        chaves = [(d.id, d.pacote, d.pedido) for d in devs]
    for devolucao_id, pacote, pedido in chaves:
        pedidos = olist.pedidos_do_marketplace(pacote or pedido)
        if not pedidos and pacote:
            pedidos = olist.pedidos_do_marketplace(pedido)
        _indexar_notas(devolucao_id, pedidos)
    return len(chaves)


def _indexar_notas(devolucao_id: int, pedidos: list[dict]) -> None:
    """A DANFE vai colada no pacote: o código de barras dela (chave da NF de venda) também acha a devolução."""
    chaves = [p["nota"]["chave"] for p in pedidos if p.get("nota") and p["nota"].get("chave")]
    if chaves:
        devolucoes.adicionar_codigos(devolucao_id, chaves, "olist")


def resolver(bruto: str) -> list[int]:
    """Qualquer coisa bipada → devoluções. Primeiro o índice de códigos; se não achar, pergunta ao ML de que
    pedido é aquele número de envio e aprende o código para o próximo bipe."""
    candidatos = extrair(bruto)
    if ids := devolucoes.ids_por_codigos(candidatos):
        return ids
    for c in (c for c in candidatos if c.isdigit() and 10 <= len(c) <= 12):  # formato de id de envio do ML
        try:
            pedido = ml_acoes.pedido_do_envio(c)
        except RuntimeError:
            continue
        if pedido and (ids := devolucoes.ids_por_codigos([pedido])):
            for i in ids:
                devolucoes.adicionar_codigos(i, [c], "bipe", substituir=False)
            return ids
    return []


# ponytail: URLs do painel do vendedor montadas à mão (as APIs não devolvem link); se a plataforma mudar, é aqui.
LINK_PLATAFORMA = {
    "mercado_livre": lambda d: f"https://www.mercadolivre.com.br/vendas/{d.pacote or d.pedido}/detalhe",
    "shopee": lambda d: f"https://seller.shopee.com.br/portal/sale/return/{d.id_externo}",
    "tiktok": lambda d: f"https://seller-br.tiktok.com/order/detail?order_no={d.pedido}",
}


def _fotos_anuncio_ml(item_ids: list[str]) -> dict[str, str]:
    """Foto do anúncio do cache local do ML (sem chamada à API). -I.jpg é miniatura; -O.jpg é a original."""
    from database import SessionLocal
    from app.models import MercadoLivreItemCache
    db = SessionLocal()
    try:
        linhas = db.query(MercadoLivreItemCache.item_id, MercadoLivreItemCache.thumbnail)                    .filter(MercadoLivreItemCache.item_id.in_(item_ids)).all()
    finally:
        db.close()
    return {i: t.replace("-I.jpg", "-O.jpg") for i, t in linhas if t}


def _midia(d: Devolucao) -> dict:
    """Conferência visual: foto do anúncio vendido, link para a reclamação e o que o comprador anexou."""
    if d.plataforma == "mercado_livre":
        fotos = _fotos_anuncio_ml([str(i.get("item_id")) for i in d.itens if i.get("item_id")])
        anuncio = [{"nome": i.get("nome"), "imagem": fotos.get(str(i.get("item_id")))} for i in d.itens]
        comprador = {"fotos": [], "videos": []}  # no ML ficam na reclamação, atrás do login: vai pelo link
    else:
        anuncio = [{"nome": i.get("nome"), "imagem": i.get("imagem")} for i in d.itens]
        bruto = (d.bruto or {}).get("devolucao") or {}
        comprador = {"fotos": bruto.get("image") or [],
                     "videos": [v["video_url"] for v in bruto.get("buyer_videos") or [] if v.get("video_url")]}
    link = LINK_PLATAFORMA.get(d.plataforma)
    return {"anuncio": anuncio, "comprador": comprador, "link": link(d) if link else None}


def buscar(codigo: str, etiqueta: str | None = None) -> list[dict]:
    """O que o leitor de código de barras chama: etiqueta, QR, DANFE, rastreio, pedido — o que vier.
    `etiqueta`: código bipado que não foi achado (ex.: etiqueta de retorno do ML, que a API não expõe) e que o
    operador identificou digitando a venda — fica vinculado para o próximo bipe."""
    ids = resolver(codigo)
    if etiqueta and ids:
        for i in ids:
            devolucoes.adicionar_codigos(i, extrair(etiqueta), "bipe", substituir=False)
    with Sessao() as s:
        devs = s.scalars(select(Devolucao).where(Devolucao.id.in_(ids))).all() if ids else []
        resultado = []
        for d in devs:
            conf = s.scalar(select(Conferencia).filter_by(devolucao_id=d.id))
            evid = s.scalars(select(Evidencia).filter_by(devolucao_id=d.id)).all()
            resultado.append({
                "devolucao": publico(d),
                "olist": _olist(d),
                "midia": _midia(d),
                "conferencia": conf and {**_colunas(conf), "evidencias_exigidas":
                                         EVIDENCIAS.get(d.plataforma, ["foto"])
                                         if conf.contestar or conf.chamado_manual else []},
                "evidencias": [_colunas(e) for e in evid],
            })
    return resultado


class Travada(Exception):
    """Ação que já aconteceu na Olist e não pode ser refeita nem alterada."""


class LancamentoIncerto(Travada):
    """Um lançamento ficou sem resposta da Olist: só segue depois que o operador confere e diz se entrou."""

    def __init__(self, msg: str, movimento: str | None = None, marcador: str | None = None,
                 detalhe: dict | None = None):
        super().__init__(msg)
        self.detalhe = detalhe  # {produto_id, sku, quantidade, deposito, tipo} do movimento em dúvida
        self.movimento = movimento
        self.marcador = marcador  # quando a tentativa sem resposta começou: a resposta do operador volta com ele


PRAZO_LANCANDO = timedelta(minutes=10)  # reserva de um lançamento que morreu no meio vence depois disto


def _custo_seguro(sku: str | None) -> float | None:
    try:
        return custo_do_sku(sku) if sku else None
    except RuntimeError:
        return None  # estoque fora do ar: a conferência segue, o prejuízo fica "sem custo"


def _sku_vendido(d: Devolucao) -> str | None:
    """SKU que a plataforma diz que foi vendido; se ela não informar, o do pedido na Olist."""
    if sku := next((i.get("sku") for i in d.itens if i.get("sku")), None):
        return sku
    try:
        return _produto_vendido(d)[1]
    except (RuntimeError, ValueError):
        return None


def _triagem(bruto: dict | None) -> tuple[str | None, str | None, str | None]:
    """(destino, condição, data) segundo a triagem do CD do Full (revisão da devolução no ML)."""
    for r in ((bruto or {}).get("revisao") or {}).get("reviews") or []:
        for rr in r.get("resource_reviews") or []:
            if rr.get("product_destination"):
                return rr["product_destination"], rr.get("product_condition"), r.get("date_created")
    return None, None, None


def triagens_full(dias: int = 120) -> list[dict]:
    """Devoluções do Full que a triagem do ML mandou de volta para a Novaes e que ainda não foram conferidas.
    A etiqueta amarela traz só o id da triagem, que a API não expõe: o operador escolhe nesta lista curta pelo
    nº do pedido impresso na etiqueta, e o bipe fica vinculado."""
    desde = _agora() - timedelta(days=dias)
    with Sessao() as s:
        conferidas = set(s.scalars(select(Conferencia.devolucao_id)))
        devs = s.scalars(select(Devolucao).where(
            Devolucao.plataforma == "mercado_livre", Devolucao.destino == "cd_plataforma", Devolucao.aberta_em >= desde,
        ).order_by(Devolucao.aberta_em.desc())).all()
        linhas = []
        for d in devs:
            destino, condicao, triada_em = _triagem(d.bruto)
            # "seller" + vendável = volta pro estoque do Full; só o não vendável sai do CD e chega na bancada
            if d.id in conferidas or destino != "seller" or condicao == "saleable":
                continue
            linhas.append({"id": d.id, "pedido": d.pedido, "pacote": d.pacote, "condicao": condicao,
                           "triada_em": triada_em, "motivo": d.motivo,
                           "itens": [{"nome": i.get("nome"), "sku": i.get("sku"), "item_id": i.get("item_id"),
                                      "quantidade": i.get("quantidade")} for i in d.itens]})
    fotos = _fotos_anuncio_ml([str(i["item_id"]) for l in linhas for i in l["itens"] if i.get("item_id")])
    for l in linhas:
        l["imagem"] = next((fotos[str(i["item_id"])] for i in l["itens"] if fotos.get(str(i.get("item_id")))), None)
    return linhas


def reprecificar(sku: str, desde: datetime) -> int:
    """O custo do SKU mudou valendo a partir de `desde`: refaz o prejuízo gravado das conferências feitas desde então
    em que esse SKU é o que se perdeu (a mesma escolha de regras.perda_produto). As anteriores mantêm o custo da época,
    menos as que ficaram sem custo: essas não tinham custo nenhum e passam a usar o primeiro cadastrado."""
    feitas = 0
    with Sessao.begin() as s:
        pares = s.execute(select(Conferencia, Devolucao).join(Devolucao, Devolucao.id == Conferencia.devolucao_id)
                          .where(or_(Conferencia.conferida_em >= desde, Conferencia.perda_produto.is_(None)),
                                 Conferencia.classe.in_(("B", "C")))).all()
        for conf, d in pares:
            perdido = conf.sku_recebido if conf.classe == "B" and conf.erro_nosso else _sku_vendido(d)
            if (perdido or "").strip() != sku.strip():
                continue
            custo = custo_na_data(sku, conf.conferida_em)
            quantidade = sum(i.get("quantidade") or 0 for i in d.itens) or 1
            conf.perda_produto = None if custo is None else round(custo * quantidade, 2)
            feitas += 1
    return feitas


def enviar_para_chamado_manual(devolucao_id: int) -> None:
    """A contestação pela API falhou ou o operador decidiu: guarda para abrir o chamado à mão."""
    with Sessao.begin() as s:
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=devolucao_id))
        if not conf:
            raise LookupError(f"Devolução {devolucao_id} ainda não foi conferida")
        conf.chamado_manual, conf.contestar = True, False
        conf.motivo = "A contestação pela API não passou: fica na lista de chamados manuais com o prejuízo registrado."


def registrar_chamado_aberto(devolucao_id: int, protocolo: str | None, observacao: str | None) -> dict:
    with Sessao.begin() as s:
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=devolucao_id))
        # Mediação perdida que a conferência contradiz também vira chamado; aí o protocolo é obrigatório.
        perdida_recuperavel = conf is not None and not conf.erro_nosso
        if not conf or not (conf.chamado_manual or perdida_recuperavel):
            raise LookupError(f"Devolução {devolucao_id} não tem chamado manual pendente")
        if not conf.chamado_manual and not protocolo:
            raise ValueError("Informe o número do protocolo do chamado")
        conf.chamado_manual = True
        conf.chamado_aberto_em, conf.chamado_protocolo = _agora(), protocolo
        if observacao:
            conf.observacao = f"{conf.observacao or ''}\n[chamado] {observacao}".strip()
        resposta = {"chamado_aberto_em": conf.chamado_aberto_em, "chamado_protocolo": protocolo}
    # Com o protocolo aberto o vídeo já cumpriu o papel: sai do disco (as fotos, pequenas, seguem a regra normal).
    resposta["videos_apagados"] = limpar_evidencias(devolucao_id, tipo="video")
    return resposta


def expirar_chamados() -> int:
    """Protocolo aberto sem resposta do suporte no prazo: dá como não recuperado (segue como perda no B.I.)."""
    from app.central.operacao.servico import PRAZO_CHAMADO_DIAS
    limite = _agora() - timedelta(days=PRAZO_CHAMADO_DIAS)
    with Sessao.begin() as s:
        vencidos = s.scalars(select(Conferencia).where(
            Conferencia.chamado_aberto_em.is_not(None), Conferencia.chamado_aberto_em < limite,
            Conferencia.chamado_resultado.is_(None))).all()
        for c in vencidos:
            c.chamado_resultado, c.chamado_resultado_em = "nao_recuperado", _agora()
        return len(vencidos)


def registrar_resultado_chamado(devolucao_id: int, recuperado: bool, valor: float | None) -> dict:
    """Resposta do suporte. Recuperado sem valor informado = o prejuízo registrado na conferência inteiro."""
    with Sessao.begin() as s:
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=devolucao_id))
        if not conf or not conf.chamado_aberto_em:
            raise LookupError(f"Devolução {devolucao_id} não tem chamado aberto")
        if valor is not None and valor < 0:
            raise ValueError("Valor recuperado não pode ser negativo")
        if recuperado and valor is None:
            valor = round((conf.perda_produto or 0) + (conf.frete_reverso or 0), 2)
        conf.chamado_resultado = "recuperado" if recuperado else "nao_recuperado"
        conf.chamado_valor_recuperado = valor if recuperado else None
        conf.chamado_resultado_em = _agora()
        return {"chamado_resultado": conf.chamado_resultado, "chamado_valor_recuperado": conf.chamado_valor_recuperado}


def marcar_garantia(devolucao_id: int, garantia: bool) -> dict:
    """Avaria que vai para a garantia do fornecedor: o custo do produto deixa de ser gasto com devolução."""
    with Sessao.begin() as s:
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=devolucao_id))
        if not conf:
            raise LookupError(f"Devolução {devolucao_id} ainda não foi conferida")
        if conf.classe != "B":
            raise ValueError("Só produto conferido como avaria (quebrado, sem condição de venda) vai para a garantia")
        conf.garantia, conf.garantia_em = garantia, _agora() if garantia else None
        return {"garantia": conf.garantia, "garantia_em": conf.garantia_em}


def registrar(devolucao_id: int, dados: dict) -> dict:
    with Sessao.begin() as s:
        d = s.get(Devolucao, devolucao_id)
        if not d:
            raise LookupError(f"Devolução {devolucao_id} não existe")
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=d.id)) or Conferencia(devolucao_id=d.id)
        if conf.estoque_lancado_em or conf.estoque_resultado:
            raise Travada("Estoque já movimentado na Olist: a conferência não pode mais ser alterada.")
        quantidade = sum(i.get("quantidade") or 0 for i in d.itens) or 1
        decisao = decidir(publico(d), dados, _custo_seguro(_sku_vendido(d)), _custo_seguro(dados.get("sku_recebido")),
                          quantidade)
        for campo in CAMPOS:
            setattr(conf, campo, dados.get(campo))
        conf.classe, conf.lancamentos = decisao["classe"], decisao["lancamentos"]
        conf.contestar, conf.motivo = decisao["contestar"], decisao["motivo"]
        conf.chamado_manual = decisao["chamado_manual"]
        conf.perda_produto, conf.frete_reverso = decisao["perda_produto"], decisao["frete_reverso"]
        if decisao["classe"] != "B":  # reconferiu e deixou de ser avaria: não tem mais o que mandar para a garantia
            conf.garantia, conf.garantia_em = False, None
        conf.conferida_em = _agora()
        s.add(conf)
        for lanc in decisao["lancamentos"]:
            lanc["deposito_olist"] = olist.deposito_id(lanc["deposito"], d.plataforma)
        plataforma, pedido = d.plataforma, d.pedido
    if not decisao["contestar"] and not decisao["chamado_manual"]:
        limpar_evidencias(devolucao_id)  # sem mediação, a prova não serve a ninguém
    return {**decisao, "plataforma": plataforma, "pedido": pedido}


def _produto_vendido(d: Devolucao) -> tuple[int, str]:
    pedidos = _olist(d)
    if pedidos["erro"]:
        raise RuntimeError(pedidos["erro"])
    itens = [i for p in pedidos["pedidos"] for i in p["itens"]]
    skus = {i.get("sku") for i in d.itens}
    alvo = [i for i in itens if i["sku"] in skus] or itens
    if len(alvo) != 1:
        # ponytail: pedido com vários itens diferentes pede escolha do operador; tratar quando aparecer na prática.
        raise ValueError(f"Não consegui identificar qual item do pedido voltou ({len(alvo)} candidatos).")
    return alvo[0]["produto_id"], alvo[0]["sku"]


def _pedido_com_nota(d: Devolucao) -> dict:
    pedidos = [p for p in _olist(d)["pedidos"] if p.get("nota")]
    if len(pedidos) != 1:
        raise ValueError("Não achei uma única NF de venda na Olist para este pedido.")
    return pedidos[0]


def _movimentos(lanc: dict, via_olist: bool) -> list[tuple[str, str]]:
    """(depósito, tipo) de um lançamento. O "devolver produtos" da Olist já deu entrada do vendido no Geral:
    se ele era vendável, não falta nada; se era avaria, falta tirar do Geral e pôr na avaria."""
    if via_olist and lanc["sku"] == "vendido" and lanc["tipo"] == "E":
        return [] if lanc["deposito"] == "vendavel" else [("vendavel", "S"), (lanc["deposito"], "E")]
    return [(lanc["deposito"], lanc["tipo"])]


def _faltam(lanc: dict, pecas: list, via_olist: bool, feitos: list):
    """Movimentos que ainda vão para a Olist num lançamento, componente por componente. Olha `feitos` a cada
    passo (quem consome anota o que já fez): a prévia do confirm e o lançamento usam esta mesma lista."""
    for pid, sku, qtd in pecas:
        for deposito, tipo in _movimentos(lanc, via_olist):
            chave = f"{pid}:{deposito}:{tipo}"
            if chave in feitos or pid in feitos:  # pid solto = registro de antes da transferência
                continue
            yield {"chave": chave, "produto_id": pid, "sku": sku, "quantidade": qtd, "deposito": deposito, "tipo": tipo}


def _produtos(d: Devolucao, lancamentos: list[dict], sku_recebido: str | None) -> list[tuple[int, str]]:
    """(produto, SKU) na Olist de cada lançamento."""
    vendido = _produto_vendido(d) if any(l["sku"] == "vendido" for l in lancamentos) else None
    recebido = None
    if any(l["sku"] == "recebido" for l in lancamentos):
        pid = olist.produto_por_sku(sku_recebido)
        if not pid:
            raise ValueError(f"SKU recebido {sku_recebido!r} não existe na Olist.")
        recebido = (pid, sku_recebido)
    return [vendido if l["sku"] == "vendido" else recebido for l in lancamentos]


def _quantidade(d: Devolucao) -> float:
    return sum(i.get("quantidade") or 0 for i in d.itens) or 1


def _plano(lancamentos: list[dict], anteriores: list[dict], produtos: list, quantidade: float,
           via_olist: bool) -> tuple[list[dict], dict[int, list]]:
    """Tudo o que falta lançar (kit aberto em componentes) e as peças lidas de cada lançamento."""
    movimentos, pecas_de = [], {}
    for n, lanc in enumerate(lancamentos):
        anterior = anteriores[n] if n < len(anteriores) else {}
        if anterior.get("ok"):
            continue
        feitos = list(anterior.get("feitos") or [])
        try:
            pecas_de[n] = olist.pecas(*produtos[n], quantidade)
        except httpx.HTTPError as e:
            raise RuntimeError(f"Não consegui ler o produto na Olist: {e}") from e
        for m in _faltam(lanc, pecas_de[n], via_olist, feitos):
            feitos.append(m["chave"])
            movimentos.append(m)
    return movimentos, pecas_de


def _chaves(movimentos) -> list | None:
    """Comparável entre o que a tela confirmou e o que vai ser lançado. None = veio torto."""
    try:
        return sorted((str(m["chave"]), round(float(m["quantidade"]), 6)) for m in movimentos)
    except (TypeError, KeyError, ValueError):
        return None


def _limpar_incerto(r: dict) -> None:
    for campo in ("incerto", "incerto_em", "incerto_mov"):
        r.pop(campo, None)


def previa_lancamento(devolucao_id: int, via_olist: bool = False, incerto: str | None = None) -> dict:
    """SOMENTE LEITURA: os movimentos que o lançar_estoque vai postar agora, para o confirm mostrar.
    incerto: a resposta ("foi"/"nao_foi") que o operador está para dar ao movimento pendente."""
    with Sessao() as s:
        d = s.get(Devolucao, devolucao_id)
        conf = d and s.scalar(select(Conferencia).filter_by(devolucao_id=d.id))
        if not conf:
            raise LookupError(f"Devolução {devolucao_id} ainda não foi conferida")
        if conf.estoque_lancado_em:
            raise Travada(f"Estoque já lançado em {conf.estoque_lancado_em:%d/%m/%Y %H:%M}.")
        lancamentos = list(conf.lancamentos)
        anteriores = [dict(r) for r in (conf.estoque_resultado or [])]
        sku_recebido = conf.sku_recebido
        s.expunge(d)
    pendente = next((r for r in anteriores if r.get("incerto")), None)
    if pendente:
        if incerto not in ("foi", "nao_foi"):
            raise _sem_resposta(pendente)
        if incerto == "foi":
            pendente["feitos"] = list(pendente.get("feitos") or []) + [pendente["incerto"]]
    movimentos, _ = _plano(lancamentos, anteriores, _produtos(d, lancamentos, sku_recebido), _quantidade(d), via_olist)
    return {"movimentos": movimentos}


def _sem_resposta(pendente: dict, msg: str | None = None) -> LancamentoIncerto:
    return LancamentoIncerto(msg or f"{MSG_INCERTO} {_texto_mov(pendente)} ficou sem confirmação: diga se entrou "
                                    "na Olist antes de lançar de novo.",
                             pendente["incerto"], pendente.get("incerto_em"), pendente.get("incerto_mov"))


def _texto_mov(pendente: dict) -> str:
    m = pendente.get("incerto_mov")
    if not m:  # gravado antes de existir o detalhe
        return f"Movimento {pendente['incerto']}"
    return (f"{'Entrada' if m['tipo'] == 'E' else 'Saída'} de {m['quantidade']:g} un de "
            f"{m['sku'] or 'produto ' + str(m['produto_id'])} ({m['deposito']})")


def _salvar_resultado(devolucao_id: int, resultado: list[dict]) -> None:
    """Grava o progresso a cada movimento: se o próximo falhar (ou o processo cair), o feito não repete."""
    with Sessao.begin() as s:
        s.execute(update(Conferencia).where(Conferencia.devolucao_id == devolucao_id)
                  .values(estoque_resultado=[dict(r, feitos=list(r.get("feitos") or [])) for r in resultado]))


def _reservar_lancamento(devolucao_id: int, agora: datetime) -> bool:
    """UPDATE atômico: dois cliques (ou abas) nunca lançam ao mesmo tempo. True só para quem pegou."""
    with Sessao.begin() as s:
        return s.execute(update(Conferencia).where(
            Conferencia.devolucao_id == devolucao_id, Conferencia.estoque_lancado_em.is_(None),
            or_(Conferencia.estoque_lancando_em.is_(None), Conferencia.estoque_lancando_em < agora - PRAZO_LANCANDO),
        ).values(estoque_lancando_em=agora)).rowcount == 1


def lancar_estoque(devolucao_id: int, via_olist: bool = False, incerto: str | None = None,
                   movimento: str | None = None, marcador: str | None = None,
                   esperados: list | None = None) -> list[dict]:
    """Executa na Olist os lançamentos decididos na conferência. Só roda por clique do operador.
    via_olist: o operador já fez o "devolver produtos" da Olist (que devolve ao Geral e gera a NF).
    incerto: "foi" | "nao_foi" — resposta do operador a um lançamento que ficou sem resposta da Olist;
    movimento + marcador dizem a qual tentativa ele respondeu (tela velha não decide por outra).
    esperados: os movimentos da prévia que o operador confirmou; se mudaram, não lança nada."""
    agora = _agora()
    with Sessao.begin() as s:
        d = s.get(Devolucao, devolucao_id)
        conf = d and s.scalar(select(Conferencia).filter_by(devolucao_id=d.id))
        if not conf:
            raise LookupError(f"Devolução {devolucao_id} ainda não foi conferida")
        if conf.estoque_lancado_em:
            raise Travada(f"Estoque já lançado em {conf.estoque_lancado_em:%d/%m/%Y %H:%M}.")
    if not _reservar_lancamento(devolucao_id, agora):
        raise Travada("O estoque desta devolução está sendo lançado em outra tela. Aguarde e atualize.")
    try:
        return _lancar(devolucao_id, via_olist, incerto, movimento, marcador, esperados)
    finally:
        with Sessao.begin() as s:
            s.execute(update(Conferencia).where(Conferencia.devolucao_id == devolucao_id,
                                                Conferencia.estoque_lancando_em == agora)
                      .values(estoque_lancando_em=None))


def _lancar(devolucao_id: int, via_olist: bool, incerto: str | None,
            movimento: str | None = None, marcador: str | None = None, esperados: list | None = None) -> list[dict]:
    with Sessao() as s:
        d = s.get(Devolucao, devolucao_id)
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=d.id))
        lancamentos = list(conf.lancamentos)
        anteriores = [dict(r) for r in (conf.estoque_resultado or [])]
        classe, sku_recebido = conf.classe, conf.sku_recebido
        s.expunge(d)

    # Movimento que ficou sem resposta (ou em voo quando o processo caiu): o operador decide antes.
    pendente = next((r for r in anteriores if r.get("incerto")), None)
    if pendente:
        if incerto not in ("foi", "nao_foi"):
            raise _sem_resposta(pendente)
        # A resposta vale só para a tentativa que o operador viu: tela velha ("não foi" de uma tentativa
        # anterior) não reenvia um movimento que pode ter entrado na tentativa nova.
        if movimento != pendente["incerto"] or marcador != pendente.get("incerto_em"):
            raise _sem_resposta(pendente, "Esta resposta é de outra tentativa (a tela estava desatualizada). "
                                          "Atualize, confira a Olist e responda de novo.")
        if incerto == "foi":
            pendente["feitos"] = list(pendente.get("feitos") or []) + [pendente["incerto"]]
        _limpar_incerto(pendente)
        _salvar_resultado(devolucao_id, anteriores)

    if via_olist and not _pedido_com_nota(d).get("nota_devolucao"):
        olist.sincronizar_notas_devolucao(dias=2)  # o índice atualiza a cada 10 min; pode ter acabado de devolver
        if not _pedido_com_nota(d).get("nota_devolucao"):
            raise ValueError("A Olist ainda não mostra a NF de devolução desta venda. "
                             "Faça o \"devolver produtos\" na nota de venda e tente de novo.")
    quantidade = _quantidade(d)
    produtos = _produtos(d, lancamentos, sku_recebido)
    pecas_de: dict[int, list] = {}
    if esperados is not None:
        movimentos, pecas_de = _plano(lancamentos, anteriores, produtos, quantidade, via_olist)
        if _chaves(esperados) != _chaves(movimentos):
            raise Travada("Os movimentos mudaram desde que você confirmou. Nada foi lançado: atualize e confira de novo.")

    resultado = []
    for n, lanc in enumerate(lancamentos):
        if n < len(anteriores) and anteriores[n]["ok"]:
            resultado.append(anteriores[n])  # já feito numa tentativa anterior: não repetir
            continue
        produto_id, sku = produtos[n]
        item = {**lanc, "sku_olist": sku, "produto_id": produto_id, "quantidade": quantidade,
                "pela_olist": via_olist and lanc["sku"] == "vendido" and lanc["tipo"] == "E"}
        # Kit lança por componente; o que já foi feito numa tentativa anterior não repete.
        feitos = list(anteriores[n].get("feitos") or []) if n < len(anteriores) else []
        atual = {**item, "ok": False, "feitos": feitos}
        try:
            for m in _faltam(lanc, pecas_de.get(n) or olist.pecas(produto_id, sku, quantidade), via_olist, feitos):
                atual["incerto"] = m["chave"]  # em voo: se o processo cair aqui, o próximo clique pergunta
                atual["incerto_em"] = _agora().isoformat()  # marca desta tentativa (a resposta volta com ela)
                # O que está em dúvida de verdade (o componente do kit, não o kit): é o que a tela mostra.
                atual["incerto_mov"] = {k: m[k] for k in ("produto_id", "sku", "quantidade", "deposito", "tipo")}
                _salvar_resultado(devolucao_id, resultado + [atual])
                olist.movimentar(m["produto_id"], olist.deposito_id(m["deposito"], d.plataforma), m["tipo"],
                                 m["quantidade"], custo_do_sku(m["sku"]),
                                 f"Central de Devoluções: {d.plataforma} {d.id_externo} (classe {classe})")
                feitos.append(m["chave"])
                _limpar_incerto(atual)
                _salvar_resultado(devolucao_id, resultado + [atual])
            resultado.append({**atual, "ok": True})
        except (RuntimeError, httpx.HTTPError) as e:
            # Timeout/conexão caída: o movimento em voo pode ter entrado. Fica marcado e o operador confere.
            if not (atual.get("incerto") and eh_incerto(e)):
                _limpar_incerto(atual)
            resultado.append({**atual, "erro": str(e)})
            _salvar_resultado(devolucao_id, resultado)
            if atual.get("incerto"):
                raise _sem_resposta(atual, f"{MSG_INCERTO} Sem resposta: {_texto_mov(atual)}.") from e
            break
    with Sessao.begin() as s:
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=devolucao_id))
        conf.estoque_resultado = resultado
        if len(resultado) == len(lancamentos) and all(r["ok"] for r in resultado):
            conf.estoque_lancado_em = _agora()
    return resultado


def salvar_evidencia(devolucao_id: int, content_type: str, conteudo: BinaryIO) -> dict:
    if content_type not in TIPOS:
        raise ValueError(f"Tipo não aceito: {content_type}. Envie foto (jpg/png/webp) ou vídeo (mp4/webm/mov).")
    tipo, ext = TIPOS[content_type]
    with Sessao() as s:
        if not s.get(Devolucao, devolucao_id):
            raise LookupError(f"Devolução {devolucao_id} não existe")
    pasta = PASTA / str(devolucao_id)
    pasta.mkdir(parents=True, exist_ok=True)
    nome = uuid.uuid4().hex + ext
    destino, tamanho = pasta / nome, 0
    with destino.open("wb") as f:
        while bloco := conteudo.read(2**20):
            tamanho += len(bloco)
            if tamanho > LIMITE[tipo]:
                f.close()
                destino.unlink()
                raise ValueError(f"{tipo} maior que {LIMITE[tipo] // 2**20} MB")
            f.write(bloco)
    with Sessao.begin() as s:
        ev = Evidencia(devolucao_id=devolucao_id, tipo=tipo, arquivo=nome, tamanho=tamanho, enviada_em=_agora())
        s.add(ev)
        s.flush()
        resposta = _colunas(ev)
    return resposta


def vencimento_provas(l: dict) -> datetime | None:
    """Até quando guardar vídeo e fotos de uma devolução. None = mediação aberta; datetime.min = apagar já."""
    conf = l["conferencia"] or {}
    if l["status"] == "em_mediacao" or l["em_mediacao"] or l["mediacao"] == "em_andamento":
        return None
    if l["mediacao"] == "ganha":
        return datetime.min
    from app.central.operacao.servico import PRAZO_CHAMADO_DIAS, vale_chamado
    if vale_chamado(l) and not conf.get("chamado_aberto_em"):
        # Vai virar chamado manual: a prova fica até o protocolo ou até acabar o prazo de abrir o chamado.
        return (l.get("perdida_em") or l["atualizada_em"]) + timedelta(days=PRAZO_CHAMADO_DIAS)
    if l["mediacao"] in ("perdida", "parcial"):
        return l["atualizada_em"] + timedelta(days=DIAS_APOS_MEDIACAO)  # sem data do resultado: é a última mudança na plataforma
    if l["contestada"]:  # contestada sem resultado ainda: só o fim da devolução encerra a contagem
        return l["atualizada_em"] + timedelta(days=DIAS_APOS_MEDIACAO) if l["etapa"] in FINAIS else None
    if conf.get("chamado_aberto_em"):
        return conf["chamado_aberto_em"] + timedelta(days=DIAS_APOS_MEDIACAO)
    if conf.get("contestar") or conf.get("chamado_manual"):
        return conf["conferida_em"] + timedelta(days=DIAS_GUARDA)
    return datetime.min  # sem mediação: a prova não serve a ninguém


def varrer_evidencias() -> int:
    """Roda a cada sincronização. Sem nenhuma prova guardada, nem calcula a situação das devoluções."""
    with Sessao() as s:
        com_prova = set(s.scalars(select(Evidencia.devolucao_id)))
    if not com_prova:
        return 0
    from app.central.operacao.servico import linhas  # import tardio: operacao.servico depende do modelo daqui
    agora = _agora()
    vencidas = [l["id"] for l in linhas() if l["id"] in com_prova and (v := vencimento_provas(l)) and v <= agora]
    return sum(limpar_evidencias(i) for i in vencidas)


def limpar_evidencias(devolucao_id: int, tipo: str | None = None) -> int:
    """Apaga arquivo e linha. Com `tipo`, só esse (foto | video)."""
    with Sessao.begin() as s:
        q = select(Evidencia).filter_by(devolucao_id=devolucao_id)
        evs = s.scalars(q.filter_by(tipo=tipo) if tipo else q).all()
        for e in evs:
            (PASTA / str(e.devolucao_id) / e.arquivo).unlink(missing_ok=True)
            s.delete(e)
        return len(evs)


def excluir_evidencia(evidencia_id: int) -> dict:
    with Sessao.begin() as s:
        ev = s.get(Evidencia, evidencia_id)
        if not ev:
            raise LookupError(f"Evidência {evidencia_id} não existe")
        (PASTA / str(ev.devolucao_id) / ev.arquivo).unlink(missing_ok=True)
        s.delete(ev)
    return {"ok": True}


def arquivo_evidencia(evidencia_id: int) -> Path:
    with Sessao() as s:
        ev = s.get(Evidencia, evidencia_id)
        if not ev:
            raise LookupError(f"Evidência {evidencia_id} não existe")
        return PASTA / str(ev.devolucao_id) / ev.arquivo
