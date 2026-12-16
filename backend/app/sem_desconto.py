"""Sem Desconto (Shopee e TikTok): anúncios ativos fora de qualquer desconto em vigor.

Diferente do ML, lá não existe central de campanhas oferecidas: o desconto é a própria loja
que cria (Shopee "Minha Promoção"; TikTok "Product Discount"/"Flash Deal"). Então "sem desconto"
é o anúncio ativo que não está em nenhuma campanha em andamento. Calculado na hora, cache de 10 min.
"""
import threading
import time
from datetime import datetime, timezone

TTL = 600
_cache: dict = {}
_trava = threading.Lock()


def fora_do_desconto(ativos: list, com_desconto: set) -> list:
    """Ativos fora das campanhas; quem tem estoque primeiro (é onde o desconto vende)."""
    return sorted((a for a in ativos if a["id"] not in com_desconto),
                  key=lambda a: (-(a.get("estoque") or 0), a.get("nome") or ""))


def _shopee() -> dict:
    from app.integracoes.shopee import shopee
    promos = shopee.listar_promocoes("ongoing")
    if promos.get("erro"):
        raise RuntimeError(f"Shopee: {promos.get('mensagem') or promos['erro']}")
    com = set()
    for p in promos["promocoes"]:
        com |= shopee.itens_da_promocao(p["discount_id"])
    ativos = shopee.itens_ativos()
    return {"ativos": ativos, "com": com, "campanhas": len(promos["promocoes"])}


def _tiktok() -> dict:
    from app.central.tiktok import client as tt
    # Campanhas em andamento (desconto direto, preço fixo e flash deal) e os produtos de cada uma.
    atividades, token = [], None
    while True:
        corpo = {"status": "ONGOING", "page_size": 100, **({"page_token": token} if token else {})}
        d = tt.chamar("POST", "/promotion/202309/activities/search", corpo=corpo)
        atividades += d.get("activities") or []
        if not (token := d.get("next_page_token")):
            break
    com = set()
    for a in atividades:
        det = tt.chamar("GET", f"/promotion/202309/activities/{a['id']}")
        com.update(str(p.get("id")) for p in det.get("products") or [])

    ativos = []
    for p in tt.paginar("/product/202309/products/search", "products", {"status": "ACTIVATE"}, por_pagina=100):
        skus = p.get("skus") or []
        precos = [float(pr) for s in skus
                  if (pr := (s.get("price") or {}).get("sale_price") or (s.get("price") or {}).get("tax_exclusive_price"))]
        ativos.append({
            "id": str(p.get("id")),
            "nome": p.get("title") or "",
            "sku": ", ".join(s["seller_sku"] for s in skus if s.get("seller_sku")),
            "preco": min(precos) if precos else None,
            "estoque": sum(int(i.get("quantity") or 0) for s in skus for i in s.get("inventory") or []),
            "foto": None,
            "variacoes": len(skus) > 1,
            "link": None,
        })
    return {"ativos": ativos, "com": com, "campanhas": len(atividades)}


_FONTES = {"shopee": _shopee, "tiktok": _tiktok}


def sem_desconto(canal: str, forcar: bool = False) -> dict:
    with _trava:  # uma consulta por vez: dois cliques seguidos não dobram as chamadas à API
        c = _cache.get(canal)
        if c and not forcar and time.time() - c[0] < TTL:
            return c[1]
        bruto = _FONTES[canal]()
        dados = {
            "itens": fora_do_desconto(bruto["ativos"], bruto["com"]),
            "total_ativos": len(bruto["ativos"]),
            "campanhas": bruto["campanhas"],
            "verificado_em": datetime.now(timezone.utc).isoformat(),
        }
        _cache[canal] = (time.time(), dados)
        return dados
