"""Sincronização automática da Central (roda no scheduler do estoque, ver jobs.py)."""

import logging
import os
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app.central import progresso
from app.central.bi import fatura_ml, fechamento, logistica, mediacao_origem
from app.central.conferencia import servico as conferencia_servico
from app.central.mercado_livre.sincronizar import sincronizar as sincronizar_ml
from app.central.olist import servico as olist_servico
from app.central.db import UPLOADS
from app.central.financeiro import kits
from app.central.shopee.sincronizar import atualizar_abertas as atualizar_shopee
from app.central.shopee.sincronizar import reprocessar_salvas as reprocessar_shopee
from app.central.shopee.sincronizar import sincronizar as sincronizar_shopee
from app.central.shopee.sincronizar import sincronizar_falha_entrega
from app.central.tiktok import sincronizar as tiktok

log = logging.getLogger("central.agenda")

# Varredura do dia: 1x por dia, a partir desta hora (Brasília), relê toda reclamação aberta do ML (qualquer data) e os
# últimos 2 dias inteiros de ML e Shopee, para o dia fechar 100% apurado. Fora dela só o incremental leve (3 h).
# Antes era de 6 em 6 h e também a cada deploy (a memória zerava): a primeira rodada depois de subir travava.
VARREDURA_HORA = int(os.getenv("CENTRAL_VARREDURA_HORA", "23"))
VARREDURA_DIAS = 2
# Shopee: "falha na entrega" fecha o reembolso rápido, mas o pacote físico (RTS) volta bem mais devagar —
# 2 dias perde esse caso; 15 é o teto de uma chamada à API, e o sincronizar() já encadeia janelas maiores.
VARREDURA_DIAS_SHOPEE = 15
RELEITURA_SHOPEE_S = 30 * 60  # rastreio das devoluções abertas da Shopee (postado ou não)
CARGA_INICIAL_DIAS = 30
_varredura = {"agora": False}
_ultima_releitura_shopee = {"em": 0.0}


def _marca(nome: str):
    return UPLOADS.parent / f"central_carga_{nome}.ok"


def _dias(nome: str) -> float:
    """Banco novo (ou recriado) começa vazio: a primeira rodada BEM-SUCEDIDA de cada plataforma traz o histórico,
    depois só o incremental. Marca por plataforma: uma que falha não faz as outras repetirem a carga pesada."""
    return CARGA_INICIAL_DIAS if not _marca(nome).exists() else 0.125


def _concluida(nome: str, dias: float) -> None:
    if dias == CARGA_INICIAL_DIAS:
        _marca(nome).parent.mkdir(parents=True, exist_ok=True)
        _marca(nome).write_text("ok", encoding="utf-8")


def _hoje() -> str:
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()


def _varredura_pendente() -> bool:
    """Passou da hora e a varredura de hoje ainda não foi feita (marca em disco: sobrevive a deploy)."""
    marca = _marca("varredura_dia")
    feita = marca.read_text(encoding="utf-8") if marca.exists() else ""
    return datetime.now(ZoneInfo("America/Sao_Paulo")).hour >= VARREDURA_HORA and feita != _hoje()


def _com_carga(nome: str, sincronizar, varredura_dias: float = VARREDURA_DIAS):
    dias = _dias(nome)
    if _varredura["agora"] and dias < varredura_dias:
        dias = varredura_dias
    resultado = sincronizar(dias)
    _concluida(nome, dias)
    return resultado


def _ml_uma_vez():
    return _com_carga("mercado_livre", lambda dias: sincronizar_ml(dias=dias, todas_abertas=_varredura["agora"] or dias > VARREDURA_DIAS))


def _ml():
    try:
        return _ml_uma_vez()
    except RuntimeError as e:
        if "não conectado" not in str(e):
            raise
        time.sleep(90)  # logo depois do boot o token do ML já falhou uma vez sem motivo aparente; uma nova tentativa resolve
        return _ml_uma_vez()


def _shopee_reprocessar():
    """Uma vez só (marca em disco): aplica a regra nova da Shopee às devoluções já salvas.
    v5 (produto que não volta entra no custo) = custo pelo repasse líquido além da taxa Devolução Fácil (somada à parte no B.I.; v3 fechou meses com a taxa dobrada pelo WMS); os meses já fechados do B.I. caem e o B.I. regrava com o valor certo."""
    if _marca("shopee_custo_repasse_v5").exists():
        return None
    resultado = reprocessar_shopee()
    fechamento.apagar_todos()
    _marca("shopee_custo_repasse_v5").write_text("ok", encoding="utf-8")
    return resultado


def _shopee_rastreio():
    if time.time() - _ultima_releitura_shopee["em"] < RELEITURA_SHOPEE_S:
        return estado.get("shopee_rastreio", {}).get("resultado")
    resultado = atualizar_shopee()
    _ultima_releitura_shopee["em"] = time.time()
    return resultado


# Cada tarefa isolada: falha de uma plataforma (ex.: token Shopee vencido) não impede as outras.
TAREFAS = {
    "mercado_livre": _ml,
    "shopee": lambda: _com_carga("shopee", lambda dias: sincronizar_shopee(dias=dias), VARREDURA_DIAS_SHOPEE),
    "shopee_falha_entrega": lambda: _com_carga(
        "shopee_falha_entrega", lambda dias: sincronizar_falha_entrega(dias=dias), VARREDURA_DIAS_SHOPEE),
    "shopee_rastreio": _shopee_rastreio,
    "shopee_reprocessar": _shopee_reprocessar,
    # Carga inicial do TikTok vai a 60 dias: cobre o mês fechado anterior inteiro para o B.I. mensal.
    "tiktok": lambda: _com_carga("tiktok", lambda dias: tiktok.sincronizar(dias=60 if dias == CARGA_INICIAL_DIAS else dias),
                                 VARREDURA_DIAS_SHOPEE),
    "tiktok_abertas": tiktok.atualizar_abertas,
    "olist_notas_devolucao": lambda: _com_carga("olist", lambda dias: olist_servico.sincronizar_notas_devolucao(dias=CARGA_INICIAL_DIAS if dias > 1 else 1)),
    "olist_cache_pedidos": conferencia_servico.aquecer_cache,
    "kits_olist": kits.completar,  # composição dos kits: custo de kit = soma dos componentes
    "logistica_venda": logistica.completar,  # Full x orgânica das devoluções novas (BI)
    "fatura_ml": fatura_ml.sincronizar,  # tarifas de devolução da fatura do ML (BI mensal)
    "mediacao_origem": mediacao_origem.completar,  # quem abriu cada mediação (BI)
    "mediacao_atuacao": mediacao_origem.completar_atuacao,  # o que a Novaes fez em cada mediação (BI)
    "provas_vencidas": conferencia_servico.varrer_evidencias,  # vídeo e fotos que já não servem
    "chamados_expirados": conferencia_servico.expirar_chamados,  # protocolo sem resposta no prazo vira perda
}
estado: dict[str, dict] = {}


_trava = threading.Lock()  # uma leitura por vez: rodada automática ou releitura de mês


def rodar() -> None:
    if not _trava.acquire(blocking=False):
        return  # releitura de mês em andamento: esta rodada é pulada, a próxima vem em 10 min
    try:
        _rodar_rodada()
    finally:
        _trava.release()


def _rodar_rodada() -> None:
    _varredura["agora"] = _varredura_pendente()
    progresso.iniciar(list(TAREFAS), varredura=_varredura["agora"])
    try:
        _rodar()
        if _varredura["agora"] and estado.get("mercado_livre", {}).get("ok") and estado.get("shopee", {}).get("ok"):
            _marca("varredura_dia").write_text(_hoje(), encoding="utf-8")  # falhou? a próxima rodada tenta de novo
    finally:
        _varredura["agora"] = False
        progresso.terminar()


def _rodar() -> None:
    for i, (nome, tarefa) in enumerate(TAREFAS.items()):
        progresso.tarefa(nome, i)
        try:
            estado[nome] = {"ok": True, "resultado": tarefa()}
        except Exception as e:  # noqa: BLE001 — registrar e seguir para a próxima tarefa
            estado[nome] = {"ok": False, "erro": str(e)[:300]}
            log.warning("sincronização %s falhou: %s", nome, e)


def refazer_mes(chave: str) -> None:
    """Releitura pesada de um ciclo fechado da fatura: relê do ML e da Shopee as devoluções desde o início do ciclo,
    baixa de novo a fatura, completa Full x orgânica e mediações, e grava o fechamento de novo. Roda em thread."""
    from app.central.bi import servico
    from app.central.conferencia.servico import Travada

    ini, fim = fatura_ml.ciclo(chave)
    if fim >= datetime.now(ZoneInfo("America/Sao_Paulo")).date():
        raise ValueError("Esse ciclo da fatura ainda está aberto: ele já é lido ao vivo.")
    if not _trava.acquire(blocking=False):
        raise Travada("Já tem uma leitura rodando. Espere a barra chegar a 100% e tente de novo.")
    dias = (datetime.now(ZoneInfo("America/Sao_Paulo")).date() - ini).days + 1
    etapas = {
        "refazer_ml": lambda: sincronizar_ml(dias=dias),
        "refazer_shopee": lambda: sincronizar_shopee(dias=dias),
        "refazer_tiktok": lambda: tiktok.sincronizar(dias=dias),
        "refazer_fatura": lambda: fatura_ml.refazer(chave),
        "logistica_venda": lambda: logistica.completar(limite=5000),
        "mediacao_origem": lambda: mediacao_origem.completar(limite=5000),
        "mediacao_atuacao": lambda: mediacao_origem.completar_atuacao(limite=5000),
        "fechamento": lambda: servico.fechar_mes(chave),
    }

    def trabalhar():
        progresso.iniciar(list(etapas), refazendo=chave)
        try:
            for i, (nome, etapa) in enumerate(etapas.items()):
                progresso.tarefa(nome, i)
                try:
                    estado[nome] = {"ok": True, "resultado": etapa()}
                except Exception as e:  # noqa: BLE001 — registra e segue: o fechamento sai com o que deu
                    estado[nome] = {"ok": False, "erro": str(e)[:300]}
                    log.warning("releitura %s: %s falhou: %s", chave, nome, e)
        finally:
            progresso.terminar()
            _trava.release()

    threading.Thread(target=trabalhar, name=f"refazer-{chave}", daemon=True).start()
