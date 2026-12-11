"""Saldo da Olist por SKU (estoque "orgânico"), guardado em olist_estoque_snapshot.

Ler direto da Olist custa 1 chamada por produto (throttle de 120/min), então o
saldo fica num snapshot atualizado em segundo plano. Quem lê é o monitor de estoque
(alertas de divergência Olist x ML). Veio da Lista de Compra antiga, que saiu.
"""
import re
import threading
from datetime import datetime, timedelta
from typing import Dict

from app.integracoes.olist import olist
from app.models import MercadoLivreItemCache, OlistEstoqueSnapshot
from database import SessionLocal

_lock = threading.Lock()
VALIDADE = timedelta(hours=12)


def _normalizar_sku(valor: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(valor or "").lower())


def refrescar() -> None:
    """Atualiza o snapshot do saldo da Olist p/ todos os SKUs ativos do ML.
    Roda em segundo plano: 1 chamada por SKU (throttled pela Olist)."""
    if not _lock.acquire(blocking=False):
        return
    db = SessionLocal()
    try:
        ativos = db.query(MercadoLivreItemCache.sku).filter(
            MercadoLivreItemCache.status == "active"
        ).all()
        skus = sorted({(s[0] or "").strip().upper() for s in ativos if s[0]})
        if not skus:
            return
        snapshots_existentes = db.query(OlistEstoqueSnapshot).filter(
            OlistEstoqueSnapshot.sku.is_not(None),
            OlistEstoqueSnapshot.produto_id.is_not(None),
        ).all()
        mapa_fixado = {}
        mapa_fixado_norm = {}
        for row in snapshots_existentes:
            sku_row = (row.sku or "").strip().upper()
            pid_row = str(row.produto_id or "").strip()
            sku_row_norm = _normalizar_sku(sku_row)
            if sku_row and pid_row and sku_row not in mapa_fixado:
                mapa_fixado[sku_row] = pid_row
            if sku_row_norm and pid_row and sku_row_norm not in mapa_fixado_norm:
                mapa_fixado_norm[sku_row_norm] = pid_row

        # Mapa SKU -> produto_id da Olist (1 carga em bulk do cache de produtos)
        try:
            produtos = olist.listar_todos_produtos(limite=5000)
        except Exception:
            produtos = []
        mapa = {}
        mapa_norm = {}
        for p in produtos:
            sk = (p.get("sku") or p.get("codigo_produto") or "").strip().upper()
            pid = str(p.get("id") or "").strip()
            sk_norm = _normalizar_sku(sk)
            if sk and pid and sk not in mapa:
                mapa[sk] = pid
            if sk_norm and pid and sk_norm not in mapa_norm:
                mapa_norm[sk_norm] = pid
        for sku in skus:
            sku_norm = _normalizar_sku(sku)
            pid = (
                mapa_fixado.get(sku)
                or (mapa_fixado_norm.get(sku_norm) if sku_norm else None)
                or mapa.get(sku)
                or (mapa_norm.get(sku_norm) if sku_norm else None)
            )
            if not pid and sku_norm:
                try:
                    candidatos = olist.buscar_produtos(sku, limite_resultados=10)
                except Exception:
                    candidatos = []
                for candidato in candidatos:
                    cand_sku = (candidato.get("sku") or candidato.get("codigo_produto") or "").strip()
                    if _normalizar_sku(cand_sku) == sku_norm:
                        pid = str(candidato.get("id") or "").strip()
                        break
            if not pid:
                continue
            try:
                est = olist.obter_estoque(pid)
            except Exception:
                est = None
            saldo = (est or {}).get("saldo")
            if saldo is None:
                continue
            row = db.query(OlistEstoqueSnapshot).filter(OlistEstoqueSnapshot.sku == sku).first()
            if not row:
                row = OlistEstoqueSnapshot(sku=sku)
                db.add(row)
            row.produto_id = pid
            row.saldo = float(saldo)
            row.atualizado_em = datetime.utcnow()
            db.commit()
    except Exception as e:
        print(f"[SALDO-OLIST] Erro ao refrescar estoque Olist: {e}")
        db.rollback()
    finally:
        db.close()
        _lock.release()


def saldos(db) -> Dict[str, float]:
    """{SKU: saldo} do snapshot. Vazio ou velho (>12h) dispara a atualização em
    segundo plano; a resposta usa o que já existe (SKU sem snapshot fica de fora)."""
    snaps = db.query(OlistEstoqueSnapshot).all()
    ultima = max((s.atualizado_em for s in snaps if s.atualizado_em), default=None)
    if (ultima is None or datetime.utcnow() - ultima > VALIDADE) and not _lock.locked():
        threading.Thread(target=refrescar, daemon=True).start()
    return {s.sku.strip().upper(): float(s.saldo or 0) for s in snaps if s.sku and s.sku.strip()}
