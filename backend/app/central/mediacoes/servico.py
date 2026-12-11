"""Contestação guiada: escolhe a plataforma, envia texto + evidências da conferência e guarda o histórico."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.central.conferencia.modelo import Conferencia, Evidencia
from app.central.conferencia.servico import PASTA, Travada, limpar_evidencias
from app.central.devolucoes.modelo import Devolucao
from app.central.devolucoes.servico import publico
from app.central.mercado_livre import acoes as mercado_livre
from app.central.shopee import acoes as shopee
from app.central.tiktok import acoes as tiktok
from app.central.db import Sessao

from .modelo import DECISIVA, Contestacao

PLATAFORMAS = {"mercado_livre": mercado_livre, "shopee": shopee, "tiktok": tiktok}


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _devolucao(s, devolucao_id: int) -> Devolucao:
    d = s.get(Devolucao, devolucao_id)
    if not d:
        raise LookupError(f"Devolução {devolucao_id} não existe")
    return d


def _produto_perfeito(s, devolucao_id: int) -> bool:
    """Classe A com contestação = produto voltou perfeito: a briga é contra a reclamação, não contra o produto."""
    conf = s.scalar(select(Conferencia).filter_by(devolucao_id=devolucao_id))
    return bool(conf and conf.classe == "A")


def motivos(devolucao_id: int) -> list[dict]:
    with Sessao() as s:
        d = _devolucao(s, devolucao_id)
        return PLATAFORMAS[d.plataforma].motivos_contestacao(d.id_externo, _produto_perfeito(s, d.id))


def contestar(devolucao_id: int, motivo: str, texto: str) -> dict:
    """Só por clique do operador, e só quando a conferência concluiu que vale contestar."""
    with Sessao() as s:
        d = _devolucao(s, devolucao_id)
        conf = s.scalar(select(Conferencia).filter_by(devolucao_id=d.id))
        if not conf:
            raise LookupError("Confira o produto antes de contestar.")
        if not conf.contestar:
            raise Travada(f"A conferência concluiu que não vale contestar: {conf.motivo}")
        if s.scalar(select(Contestacao).filter_by(devolucao_id=d.id, ok=True)):
            raise Travada("Esta devolução já foi contestada ou aceita.")
        evidencias = s.scalars(select(Evidencia).filter_by(devolucao_id=d.id)).all()
        fotos = [PASTA / str(d.id) / e.arquivo for e in evidencias if e.tipo == "foto"]
        videos = [PASTA / str(d.id) / e.arquivo for e in evidencias if e.tipo == "video"]
        plataforma, id_externo, perfeito = d.plataforma, d.id_externo, conf.classe == "A"
    if not fotos:
        raise ValueError("Anexe ao menos uma foto do produto e da embalagem antes de contestar.")
    modulo = PLATAFORMAS[plataforma]
    oficiais = {str(m["id"]): m["texto"] for m in modulo.motivos_contestacao(id_externo, perfeito)}
    if oficiais and str(motivo) not in oficiais:
        raise ValueError("Escolha um dos motivos oficiais da plataforma antes de contestar.")
    motivo_texto = oficiais.get(str(motivo), "")

    registro = Contestacao(devolucao_id=devolucao_id, motivo=str(motivo), texto=texto, anexos=[], enviada_em=_agora())
    try:
        extra = {"motivo_texto": motivo_texto} if plataforma == "mercado_livre" else {}
        r = modulo.contestar(id_externo, motivo, texto, fotos, videos, perfeito, **extra)
        registro.ok, registro.caminho, registro.anexos, registro.aviso = True, r["caminho"], r["anexos"], r.get("aviso")
    except RuntimeError as e:
        registro.ok, registro.erro = False, str(e)
    with Sessao.begin() as s:
        s.add(registro)
        s.flush()
        resposta = {c.name: getattr(registro, c.name) for c in Contestacao.__table__.columns}
    return resposta


def aceitar(devolucao_id: int) -> dict:
    """Aceita a devolução na plataforma (reembolso ao comprador). Fica no mesmo histórico, caminho 'aceite'."""
    with Sessao() as s:
        d = _devolucao(s, devolucao_id)
        if s.scalar(select(Contestacao).filter_by(devolucao_id=d.id, ok=True)):
            raise Travada("Esta devolução já foi contestada ou aceita.")
        plataforma, id_externo = d.plataforma, d.id_externo
    modulo = PLATAFORMAS[plataforma]
    if not hasattr(modulo, "aceitar"):
        raise ValueError("Aceite esta devolução pelo painel da plataforma.")
    registro = Contestacao(devolucao_id=devolucao_id, motivo="aceite", texto="Devolução aceita", anexos=[], enviada_em=_agora())
    try:
        r = modulo.aceitar(id_externo)
        registro.ok, registro.caminho, registro.anexos, registro.aviso = True, r["caminho"], r["anexos"], r.get("aviso")
    except RuntimeError as e:
        registro.ok, registro.erro = False, str(e)
    with Sessao.begin() as s:
        s.add(registro)
        s.flush()
        resposta = {c.name: getattr(registro, c.name) for c in Contestacao.__table__.columns}
    if resposta["ok"]:
        limpar_evidencias(devolucao_id)  # aceitou: não há mais disputa, a foto não serve a ninguém
    return resposta


def situacao(devolucao_id: int) -> dict | None:
    """Painel do ML: situação da reclamação e os botões liberados agora. Shopee segue o fluxo antigo (None)."""
    with Sessao() as s:
        d = _devolucao(s, devolucao_id)
        plataforma, id_externo = d.plataforma, d.id_externo
    if plataforma != "mercado_livre" or id_externo.startswith("envio-"):
        return None
    return mercado_livre.situacao(id_externo)


def executar(devolucao_id: int, acao: str, motivo: str, texto: str) -> dict:
    """Um botão do painel do ML. Quem decide o que está liberado é o ML, lido na hora; aqui só se exige o que
    a ação pede (motivo oficial, texto, foto) e se guarda o histórico, inclusive o que não passou."""
    nome, pede = mercado_livre.ACOES.get(acao, (acao, []))
    with Sessao() as s:
        d = _devolucao(s, devolucao_id)
        if d.plataforma != "mercado_livre":
            raise ValueError("Painel de ações só existe para o Mercado Livre.")
        id_externo = d.id_externo
        fotos = [PASTA / str(d.id) / e.arquivo
                 for e in s.scalars(select(Evidencia).filter_by(devolucao_id=d.id, tipo="foto"))] if "fotos" in pede else []
    if "texto" in pede and not 10 <= len(texto.strip()) <= 2000:
        raise ValueError("Escreva o que aconteceu (de 10 a 2000 letras): vai para o Mercado Livre.")
    if "fotos" in pede and not fotos:
        raise ValueError("Anexe ao menos uma foto do produto e da embalagem antes.")
    if "motivo" in pede:
        oficiais = {str(m["id"]) for m in mercado_livre.motivos_contestacao(id_externo, False)}
        if str(motivo) not in oficiais:
            raise ValueError("Escolha um dos motivos oficiais do Mercado Livre.")

    registro = Contestacao(devolucao_id=devolucao_id, motivo=(motivo or acao)[:20], texto=texto or nome, anexos=[], enviada_em=_agora())
    try:
        r = mercado_livre.executar(id_externo, acao, str(motivo), texto, fotos)
        registro.ok, registro.caminho, registro.anexos, registro.aviso = True, r["caminho"], r["anexos"], r.get("aviso")
    except RuntimeError as e:
        registro.ok, registro.erro = False, str(e)
    with Sessao.begin() as s:
        s.add(registro)
        s.flush()
        resposta = {c.name: getattr(registro, c.name) for c in Contestacao.__table__.columns}
    if resposta["ok"] and resposta["caminho"] in ("aceite", "reembolso"):
        limpar_evidencias(devolucao_id)  # comprador reembolsado: não há mais disputa, a foto não serve a ninguém
    return resposta


def historico(devolucao_id: int) -> list[dict]:
    with Sessao() as s:
        return [{c.name: getattr(x, c.name) for c in Contestacao.__table__.columns}
                for x in s.scalars(select(Contestacao).filter_by(devolucao_id=devolucao_id).order_by(Contestacao.id))]


def pendentes_revisao(ao_vivo: bool = False, dias: int = 30) -> list[dict]:
    """Conferidas aqui, mas com o "Já revisei" ainda aberto no ML e nada enviado pela Central.
    `ao_vivo`: pergunta ao ML reclamação por reclamação, em vez de confiar na última sincronização."""
    desde = _agora() - timedelta(days=dias)
    with Sessao() as s:
        feitas = set(s.scalars(select(Contestacao.devolucao_id).where(Contestacao.ok.is_(True), DECISIVA)))
        linhas = s.execute(select(Devolucao, Conferencia).join(Conferencia, Conferencia.devolucao_id == Devolucao.id)
                           .where(Devolucao.plataforma == "mercado_livre", Conferencia.conferida_em >= desde)).all()
        candidatos = [{"id": d.id, "id_externo": d.id_externo, "pedido": d.pedido, "classe": c.classe,
                       "contestar": c.contestar, "chamado_manual": c.chamado_manual, "motivo": c.motivo,
                       "prazo_vendedor": d.prazo_vendedor, "conferida_em": c.conferida_em,
                       "aguarda_revisao": publico(d)["aguarda_revisao"]}
                      for d, c in linhas if d.id not in feitas and not d.id_externo.startswith("envio-")]
    if not ao_vivo:
        return [x for x in candidatos if x.pop("aguarda_revisao")]

    def conferir(x: dict) -> dict:
        x.pop("aguarda_revisao")
        try:
            x["acoes"] = sorted(mercado_livre.acoes_vendedor(x["id_externo"]))
        except Exception as e:  # uma reclamação inacessível não derruba a varredura
            x["acoes"], x["erro"] = [], f"{type(e).__name__}: {e}"[:200]
        return x

    with ThreadPoolExecutor(6) as pool:
        vistos = list(pool.map(conferir, candidatos))
    return [x for x in vistos if x.get("erro") or set(x["acoes"]) & mercado_livre.REVISAO_OK]
