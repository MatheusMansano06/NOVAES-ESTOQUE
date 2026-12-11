"""Taxa do programa Devolução Fácil da Shopee: R$ 0,49 por pedido vendido, volte ou não. É o custo fixo das
devoluções Shopee; a Central só conhece os pedidos que voltaram, então o total vem do financeiro do WMS,
que guarda o extrato de todo pedido."""

import os
from datetime import date

import httpx


def taxa(ini: date, fim: date) -> dict | None:
    """{pedidos, pedidos_com_taxa, taxa_total} do ciclo, ou None se o WMS não responder (o mês não fecha sem isso)."""
    url = os.environ.get("WMS_URL", "https://nvs-wms-v2-production.up.railway.app").rstrip("/")
    segredo = os.environ.get("FINANCEIRO_SHARED_READ_TOKEN", "").strip()
    if not segredo:
        return None
    try:
        r = httpx.get(f"{url}/api/financeiro-ml/shopee/devolucao-facil", timeout=30,
                      params={"date_from": ini.isoformat(), "date_to": fim.isoformat()},
                      headers={"Authorization": f"Bearer {segredo}"})
        return r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
