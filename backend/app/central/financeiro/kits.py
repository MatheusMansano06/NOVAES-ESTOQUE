"""Composição dos kits da Olist: custo de kit = soma do custo dos componentes × quantidade no kit, mesmo que o kit
tenha custo próprio cadastrado. A Olist é consultada uma vez por SKU e a resposta fica aqui; a agenda completa em
segundo plano os SKUs que aparecem nas devoluções (o B.I nunca chama a Olist)."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy import JSON, Column, DateTime, String, select

from app.central.db import Base, Sessao

REVER_DIAS = 30  # kit muda pouco; SKU que hoje não é kit pode virar
POR_RODADA = 30  # cada SKU custa 3-4 chamadas à Olist (busca v3 + v2 + detalhe)


class KitOlist(Base):
    __tablename__ = "kits_olist"

    sku = Column(String(100), primary_key=True)
    componentes = Column(JSON, nullable=False)  # [{"sku", "quantidade"}]; [] = não é kit
    consultado_em = Column(DateTime, nullable=False)


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@lru_cache(maxsize=1)
def composicoes() -> dict[str, list[tuple[str, float]]]:
    """SKU do kit → [(SKU do componente, quantidade no kit)]. Só kits; SKU fora daqui é produto simples."""
    with Sessao() as s:
        return {k.sku: [(c["sku"], c["quantidade"]) for c in k.componentes]
                for k in s.scalars(select(KitOlist)) if k.componentes}


def componentes(sku: str | None) -> list[tuple[str, float]] | None:
    """Componentes do kit, ou None se o SKU não é kit (ou ainda não foi consultado)."""
    return composicoes().get((sku or "").strip())


def _consultar(sku: str) -> list[dict]:
    from app.integracoes.olist import olist
    detalhe, _ = olist.buscar_kit_por_codigo(sku)
    return [{"sku": ((c.get("produto") or {}).get("sku") or "").strip(), "quantidade": float(c.get("quantidade") or 1)}
            for c in (detalhe or {}).get("kit") or []]


def _skus_das_devolucoes() -> set[str]:
    from app.central.conferencia.modelo import Conferencia
    from app.central.devolucoes.modelo import Devolucao
    with Sessao() as s:
        skus = {(i.get("sku") or "").strip() for d in s.scalars(select(Devolucao)) for i in d.itens}
        skus |= {(r or "").strip() for r in s.scalars(select(Conferencia.sku_recebido))}
    return skus - {""}


def completar(limite: int = POR_RODADA) -> dict:
    """Consulta na Olist os SKUs das devoluções que ainda não sabemos se são kit (ou consultados há mais de REVER_DIAS)."""
    from app.integracoes.olist import olist
    from app.central.financeiro import custos
    if not olist.get_access_token():  # sem isso a busca volta vazia e todo SKU seria gravado como "não é kit"
        raise RuntimeError("Olist não conectada")
    limite_data = _agora() - timedelta(days=REVER_DIAS)
    with Sessao() as s:
        recentes = set(s.scalars(select(KitOlist.sku).where(KitOlist.consultado_em >= limite_data)))
    faltam = sorted(_skus_das_devolucoes() - recentes)
    kits = 0
    for sku in faltam[:limite]:
        comps = _consultar(sku)
        kits += bool(comps)
        with Sessao.begin() as s:
            s.merge(KitOlist(sku=sku, componentes=comps, consultado_em=_agora()))
    if faltam[:limite]:
        composicoes.cache_clear()
        custos.limpar_cache()
    return {"consultados": len(faltam[:limite]), "kits": kits, "faltam": max(len(faltam) - limite, 0)}
