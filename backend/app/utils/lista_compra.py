"""
Velocidade de venda dos anúncios do ML, usada pelo Radar de Envio Full.

Foto diária do total vendido de cada anúncio ativo (sku_vendas_snapshot): a
velocidade começa por vendidos/idade do anúncio (date_created) e é refinada
pelo diff dos snapshots conforme eles acumulam. (O cálculo da Lista de Compra
antiga saiu daqui: a lista nova vem pronta do sistema do Júlio.)
"""

from datetime import datetime, timedelta
from typing import Dict

from app.models import MercadoLivreItemCache, SkuVendasSnapshot


def registrar_snapshot_vendas(db) -> int:
    """Grava uma foto do total vendido de cada anúncio ativo — no máximo 1x/dia.
    Retorna quantos registros gravou (0 se já tinha foto hoje)."""
    hoje = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    ja_tem = db.query(SkuVendasSnapshot).filter(SkuVendasSnapshot.criado_em >= hoje).first()
    if ja_tem:
        return 0
    rows = db.query(MercadoLivreItemCache).filter(MercadoLivreItemCache.status == "active").all()
    n = 0
    for r in rows:
        if not r.item_id:
            continue
        db.add(SkuVendasSnapshot(
            item_id=r.item_id,
            sku=(r.sku or "").strip().upper() or None,
            vendidos=int(r.vendidos or 0),
        ))
        n += 1
    if n:
        db.commit()
    return n


def _snapshots_por_item(db, dias: int = 90) -> Dict[str, list]:
    limite = datetime.utcnow() - timedelta(days=dias)
    out: Dict[str, list] = {}
    for s in db.query(SkuVendasSnapshot).filter(SkuVendasSnapshot.criado_em >= limite).all():
        out.setdefault(s.item_id, []).append(s)
    return out


def _velocidade_anuncio(item_id, vendidos, date_created, snaps_por_item, agora) -> float:
    """Velocidade diária do anúncio: recente (diff de snapshots) se houver janela
    confiável; senão, a média histórica (vendidos / idade)."""
    vendidos = int(vendidos or 0)
    snaps = snaps_por_item.get(item_id) or []
    if snaps:
        mais_antigo = min(snaps, key=lambda s: s.criado_em)
        dias = (agora - mais_antigo.criado_em).total_seconds() / 86400.0
        if dias >= 5:
            delta = vendidos - int(mais_antigo.vendidos or 0)
            if delta >= 0:
                return max(0.0, delta / dias)
    # bootstrap: média histórica desde a criação do anúncio
    if date_created and vendidos > 0:
        idade = (agora - date_created).total_seconds() / 86400.0
        if idade >= 1:
            return max(0.0, vendidos / idade)
    return 0.0
