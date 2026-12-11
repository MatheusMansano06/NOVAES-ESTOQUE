"""Converte devolução / cancelamento pós-envio da TikTok Shop (+ extrato do pedido) no contrato da trilha de Devoluções.
Status e motivos conferidos na API real (nov/2026)."""

from datetime import datetime, timezone

ETAPA = {
    "RETURN_OR_REFUND_REQUEST_PENDING": "solicitada",
    "AWAITING_BUYER_SHIP": "em_transito",  # aprovada; envio diz se o comprador já postou
    "BUYER_SHIPPED_ITEM": "em_transito",
    "REJECT_RECEIVE_PACKAGE": "entregue",
    "RETURN_OR_REFUND_REQUEST_SUCCESS": "encerrada",
    "RETURN_OR_REFUND_REQUEST_COMPLETE": "encerrada",
    "REFUND_OR_RETURN_REQUEST_REJECT": "encerrada",
    "RETURN_OR_REFUND_REQUEST_CANCEL": "cancelada",
}
ABERTAS = ("RETURN_OR_REFUND_REQUEST_PENDING", "AWAITING_BUYER_SHIP", "BUYER_SHIPPED_ITEM", "REJECT_RECEIVE_PACKAGE")

# Pedaço do return_reason (ex.: ecom_order_delivered_refund_and_return_reason_no_need) → (motivo, responsável).
# Ordem importa: o primeiro pedaço que aparecer no código vence.
_MOTIVOS = (
    ("not_received", ("nao_recebido", "a_definir")),
    ("missing", ("incompleto", "vendedor")),
    ("wrong", ("diferente", "vendedor")),
    ("not_match", ("diferente", "vendedor")),
    ("defective", ("defeito", "vendedor")),
    ("damaged", ("danificado", "a_definir")),
    ("no_need", ("arrependimento", "comprador")),
    ("change_mind", ("arrependimento", "comprador")),
    ("not_fit", ("nao_serviu", "comprador")),
    ("size", ("nao_serviu", "comprador")),
)
FALHA_ENTREGA = {"early_refund_returned_to_shipper": "vendedor", "package_lost": "sem_retorno"}
_MEDIACAO = {"IN_PROGRESS": "em_andamento", "SUPPORT_SELLER": "ganha", "SUPPORT_BUYER": "perdida",
             "SUPPORT_SELLER_PARTIALLY": "parcial", "SUPPORT_BUYER_PARTIALLY": "parcial"}


def motivo(codigo: str) -> tuple[str, str]:
    c = (codigo or "").lower()
    return next((m for pedaco, m in _MOTIVOS if pedaco in c), ("outro", "a_definir"))


def _data(epoch) -> datetime | None:
    return datetime.fromtimestamp(int(epoch), timezone.utc) if epoch else None


def _dinheiro(v) -> float | None:
    return float(v) if v not in (None, "") else None


def custo(extrato: dict | None) -> float | None:
    """Pedido devolvido fica com receita 0 e o TikTok retém tarifa + frete de ida: o repasse negativo é o custo."""
    if not extrato or "settlement_amount" not in extrato:
        return None
    return round(max(0.0, -float(extrato["settlement_amount"] or 0)), 2)


def _itens(linhas: list[dict]) -> list[dict]:
    return [{"item_id": i.get("sku_id"), "model_id": i.get("order_line_item_id"), "sku": i.get("seller_sku"),
             "quantidade": 1, "nome": i.get("product_name"), "imagem": (i.get("product_image") or {}).get("url")}
            for i in linhas or []]  # o TikTok manda uma linha por unidade


def normalizar(dev: dict, extrato: dict | None, rastreios: list[str] | None = None) -> dict:
    status = dev["return_status"]
    mot, responsavel = motivo(dev.get("return_reason"))
    arbitragem = dev.get("arbitration_status")
    proximas = dev.get("seller_next_action_response") or []
    prazos = [a["deadline"] for a in proximas if a.get("deadline")]
    return {
        "plataforma": "tiktok",
        "id_externo": str(dev["return_id"]),
        "pedido": str(dev["order_id"]),
        "pacote": None,
        "rastreio": dev.get("return_tracking_number") or None,
        "etapa": ETAPA.get(status, "solicitada"),
        "status_plataforma": status,
        "em_mediacao": arbitragem == "IN_PROGRESS",
        "pode_contestar": bool(proximas),  # o TikTok espera uma decisão da loja agora
        "motivo": mot,
        "motivo_plataforma": (dev.get("return_reason") or "")[:60],
        "responsavel": responsavel,
        "destino": "sem_retorno" if dev.get("return_type") == "REFUND" else "vendedor",
        "valor_reembolso": _dinheiro((dev.get("refund_amount") or {}).get("refund_total")),
        "custo_plataforma": custo(extrato),
        "afeta_reputacao": None,
        "prazo_vendedor": _data(min(prazos)) if prazos else None,
        "condicao_produto": None,
        "resultado_mediacao": _MEDIACAO.get(arbitragem),
        "cobertura_aplicada": None,
        "itens": _itens(dev.get("return_line_items")),
        "aberta_em": _data(dev["create_time"]),
        "atualizada_em": _data(dev["update_time"]),
        "codigos": [dev["return_id"], dev["order_id"], dev.get("return_tracking_number"), *(rastreios or [])],
        "bruto": {"devolucao": dev, "financeiro": extrato},
    }


def normalizar_falha_entrega(canc: dict, extrato: dict | None, rastreios: list[str] | None = None) -> dict:
    """Pacote que a transportadora devolveu ou perdeu: no TikTok vira cancelamento, não devolução."""
    destino = FALHA_ENTREGA[canc["cancel_reason"]]
    reembolso = sum(float((i.get("refund_amount") or {}).get("refund_total") or 0) for i in canc.get("cancel_line_items") or [])
    return {
        "plataforma": "tiktok",
        "id_externo": f"CAN-{canc['cancel_id']}",  # prefixo: nunca colide com um return_id
        "pedido": str(canc["order_id"]),
        "pacote": None,
        "rastreio": (rastreios or [None])[0],
        # ponytail: sem rastreio reverso na API de cancelamento; volta = em trânsito até o bipe, perdido = encerrada.
        "etapa": "encerrada" if destino == "sem_retorno" else "em_transito",
        "status_plataforma": canc.get("cancel_status") or "",
        "em_mediacao": False,
        "pode_contestar": False,
        "motivo": "falha_entrega",
        "motivo_plataforma": canc["cancel_reason"][:60],
        "responsavel": "a_definir",  # transportadora
        "destino": destino,
        "valor_reembolso": round(reembolso, 2),
        "custo_plataforma": custo(extrato),
        "afeta_reputacao": None,
        "prazo_vendedor": None,
        "condicao_produto": None,
        "resultado_mediacao": None,
        "cobertura_aplicada": None,
        "itens": _itens(canc.get("cancel_line_items")),
        "aberta_em": _data(canc["create_time"]),
        "atualizada_em": _data(canc["update_time"]),
        "codigos": [canc["order_id"], *(rastreios or [])],
        "bruto": {"devolucao": canc, "financeiro": extrato},
    }
