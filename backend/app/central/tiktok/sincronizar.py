import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.central.db import Sessao
from app.central.devolucoes import servico as devolucoes
from app.central.devolucoes.modelo import Devolucao

from . import client
from .normalizar import ABERTAS, FALHA_ENTREGA, normalizar, normalizar_falha_entrega


def extrato(pedido: str) -> dict | None:
    """Repasse do pedido (tarifa e frete retidos). Falha aqui não impede de gravar a devolução."""
    try:
        return client.chamar("GET", f"/finance/202501/orders/{pedido}/statement_transactions")
    except RuntimeError:
        return None


def rastreios(pedidos: list[str]) -> dict[str, list[str]]:
    """Código de rastreio da ida: é a etiqueta que está no pacote quando ele volta (bipe na conferência)."""
    saida: dict[str, list[str]] = {}
    for i in range(0, len(pedidos), 50):
        try:
            dados = client.chamar("GET", "/order/202309/orders", {"ids": ",".join(pedidos[i:i + 50])})
        except RuntimeError:
            continue
        for o in dados.get("orders") or []:
            saida[str(o["id"])] = sorted({li["tracking_number"] for li in o.get("line_items") or [] if li.get("tracking_number")})
    return saida


def _com_detalhes(lista: list[dict]) -> tuple[dict, dict]:
    pedidos = sorted({str(x["order_id"]) for x in lista})
    with ThreadPoolExecutor(4) as pool:
        extratos = dict(zip(pedidos, pool.map(extrato, pedidos)))
    return extratos, rastreios(pedidos)


def sincronizar(dias: float = 15) -> dict:
    """Devoluções e cancelamentos pós-envio atualizados nos últimos `dias`, no formato único."""
    janela = {"update_time_ge": int(time.time() - dias * 86400), "update_time_lt": int(time.time()) + 60}
    devs = list(client.paginar("/return_refund/202602/returns/search", "return_orders", janela))
    cancs = [c for c in client.paginar("/return_refund/202309/cancellations/search", "cancellations", janela)
             if c.get("cancel_reason") in FALHA_ENTREGA and c.get("cancel_status") == "CANCELLATION_REQUEST_COMPLETE"]
    extratos, rast = _com_detalhes(devs + cancs)
    registros = [normalizar(d, extratos.get(str(d["order_id"])), rast.get(str(d["order_id"]))) for d in devs]
    registros += [normalizar_falha_entrega(c, extratos.get(str(c["order_id"])), rast.get(str(c["order_id"]))) for c in cancs]
    return {"devolucoes_salvas": devolucoes.salvar(registros), "falha_entrega": len(cancs)}


def atualizar_abertas() -> dict:
    """Relê pelo id as abertas: postagem do comprador nem sempre mexe no update_time."""
    with Sessao() as s:
        ids = list(s.scalars(select(Devolucao.id_externo).where(
            Devolucao.plataforma == "tiktok", Devolucao.status_plataforma.in_(ABERTAS))))
    devs = [d for i in range(0, len(ids), 50)
            for d in client.paginar("/return_refund/202602/returns/search", "return_orders", {"return_ids": ids[i:i + 50]})]
    extratos, rast = _com_detalhes(devs)
    return {"relidas": devolucoes.salvar([normalizar(d, extratos.get(str(d["order_id"])), rast.get(str(d["order_id"])))
                                          for d in devs])}
