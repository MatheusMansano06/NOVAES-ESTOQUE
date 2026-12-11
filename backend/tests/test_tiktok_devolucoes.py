"""Devoluções TikTok: formato real da API (returns/search 202602, cancellations, extrato 202501), valores fictícios."""
import os
import tempfile
from unittest.mock import patch

# Antes de importar a Central: o primeiro import fixa o banco, e nenhum teste pode tocar o real.
_tmp = tempfile.mkdtemp()
os.environ.setdefault("CENTRAL_DATABASE_URL", f"sqlite:///{_tmp}/central.db")
os.environ.setdefault("CENTRAL_UPLOADS_DIR", _tmp)

import pytest  # noqa: E402

from app.central.devolucoes.servico import validar
from app.central.operacao.regras import envio
from app.central.tiktok import acoes
from app.central.tiktok.normalizar import custo, motivo, normalizar, normalizar_falha_entrega

DEV = {
    "return_id": "4043149552837232259", "order_id": "586999214020855427", "return_status": "BUYER_SHIPPED_ITEM",
    "return_type": "RETURN_AND_REFUND", "return_reason": "ecom_order_delivered_refund_and_return_reason_no_need",
    "return_tracking_number": "BR123", "create_time": 1795130264, "update_time": 1795789389,
    "refund_amount": {"currency": "BRL", "refund_total": "45.12"}, "arbitration_status": None,
    "seller_next_action_response": [{"action": "SELLER_RESPOND_RECEIVE_PACKAGE", "deadline": 1796998973}],
    "return_line_items": [{"seller_sku": "VFW3", "product_name": "Viseira", "sku_id": "1", "order_line_item_id": "9",
                           "product_image": {"url": "http://img"}}],
}
EXTRATO = {"revenue_amount": "0", "fee_and_tax_amount": "-1.07", "shipping_cost_amount": "-9.72", "settlement_amount": "-10.79"}


def test_devolucao_vira_contrato():
    r = validar(normalizar(DEV, EXTRATO, ["TRK-IDA"]))
    assert (r["plataforma"], r["etapa"], r["motivo"], r["responsavel"], r["destino"]) == \
        ("tiktok", "em_transito", "arrependimento", "comprador", "vendedor")
    assert r["valor_reembolso"] == 45.12 and r["custo_plataforma"] == 10.79
    assert r["pode_contestar"] and r["prazo_vendedor"] is not None
    assert "TRK-IDA" in r["codigos"] and "BR123" in r["codigos"]
    assert r["itens"][0]["sku"] == "VFW3"


def test_so_reembolso_nao_volta_e_sem_extrato_fica_sem_custo():
    r = normalizar({**DEV, "return_type": "REFUND", "seller_next_action_response": None}, None)
    assert r["destino"] == "sem_retorno" and r["custo_plataforma"] is None and not r["pode_contestar"]


@pytest.mark.parametrize("codigo,esperado", [
    ("ecom_order_delivered_refund_reason_not_received", "nao_recebido"),
    ("ecom_order_delivered_refund_and_return_reason_missing_product", "incompleto"),
    ("ecom_order_delivered_refund_reason_wrong_product", "diferente"),
    ("ecom_order_delivered_refund_and_return_reason_otherstypedamaged_latam", "danificado"),
    ("buyer_return_and_refund_item_arrived_too_late", "outro"),
])
def test_motivos(codigo, esperado):
    assert motivo(codigo)[0] == esperado


def test_custo_so_quando_repasse_negativo():
    assert custo({"settlement_amount": "3.10"}) == 0.0
    assert custo({}) is None


def test_falha_entrega():
    canc = {"cancel_id": "77", "order_id": "55", "cancel_reason": "package_lost", "cancel_status": "CANCELLATION_REQUEST_COMPLETE",
            "create_time": 1795130264, "update_time": 1795130264,
            "cancel_line_items": [{"seller_sku": "A", "refund_amount": {"refund_total": "20.5"}}]}
    r = validar(normalizar_falha_entrega(canc, {"settlement_amount": "0"}, ["TRK"]))
    assert (r["id_externo"], r["motivo"], r["destino"], r["etapa"], r["valor_reembolso"]) == \
        ("CAN-77", "falha_entrega", "sem_retorno", "encerrada", 20.5)


def test_envio():
    assert envio("tiktok", {"devolucao": DEV}) == "postado"
    assert envio("tiktok", {"devolucao": {"return_status": "AWAITING_BUYER_SHIP"}}) == "aguardando_postagem"


def test_aceitar_usa_a_decisao_liberada():
    elig = {"decisions": [{"decision": "APPROVE_RECEIVED_PACKAGE", "eligible": True},
                          {"decision": "APPROVE_RETURN", "eligible": False, "ineligible_reason": "x"}]}
    with patch.object(acoes.client, "chamar", side_effect=[elig, {}]) as chamar:
        assert acoes.aceitar("R1")["caminho"] == "aceite"
    assert chamar.call_args.kwargs == {"corpo": {"decision": "APPROVE_RECEIVED_PACKAGE"}, "escrita": True}


def test_recusar_bloqueada_explica_o_motivo_do_tiktok():
    elig = {"decisions": [{"decision": "REJECT_RECEIVED_PACKAGE", "eligible": False,
                           "ineligible_reason": "speedy refund"}]}
    with patch.object(acoes.client, "chamar", return_value=elig), pytest.raises(RuntimeError, match="speedy refund"):
        acoes.contestar("R1", "reverse_reject_return_parcel_reason_5", "quebrado", [], [], False)


def test_shopee_custo_e_o_repasse_liquido_alem_da_taxa_devolucao_facil():
    """Formato real (produção, out/2026): o frete de ida aparece mas é compensado; sai só a taxa de R$ 0,49,
    que o B.I. soma à parte para todo pedido — aqui fica só o que passa dela."""
    from app.central.shopee.normalizar import _custo
    aceita = {"seller_return_refund": -149.99, "final_shipping_fee": -34.8, "shipping_seller_protection_fee_amount": 0.49,
              "escrow_amount": -0.49, "escrow_amount_after_adjustment": -0.49}
    assert _custo(aceita) == 0.0
    assert _custo({"reverse_shipping_fee": 15, "escrow_amount_after_adjustment": -15}) == 15.0  # antes do programa
    # venda já paga e tomada de volta depois do reembolso: vale o líquido depois do ajuste
    assert _custo({"escrow_amount": 140.28, "total_adjustment_amount": -144.99, "escrow_amount_after_adjustment": -4.71,
                   "shipping_seller_protection_fee_amount": 0.49}) == 4.22
    assert _custo({"escrow_amount": 94.9, "escrow_amount_after_adjustment": 94.9}) == 0.0  # devolução fechada, venda ficou
    assert _custo({}) is None


def test_produto_que_nao_volta_e_perda_menos_o_que_a_plataforma_pagou(monkeypatch):
    """Reembolso sem devolução e extravio: perde o produto, menos o que a plataforma pagou; extravio sem indenização
    vai para a lista a cobrar. ML low_cost fica de fora (o ML cobre)."""
    from datetime import datetime

    from app.central.bi import servico as bi

    monkeypatch.setattr(bi, "custo_na_data", lambda sku, quando: 30.0)
    base = {"plataforma": "tiktok", "destino": "sem_retorno", "etapa": "encerrada", "motivo": "outro", "conferencia": None,
            "motivo_plataforma": "package_lost", "repasse_plataforma": 0.0, "aberta_em": datetime(2026, 11, 20),
            "itens": [{"sku": "X", "quantidade": 2}]}
    assert bi.perda(base) == ("sem_retorno", 60.0) and bi.a_cobrar(base)
    indenizado = {**base, "plataforma": "shopee", "motivo_plataforma": "NOT_RECEIPT", "repasse_plataforma": 56.69}
    assert bi.perda(indenizado) == ("sem_retorno", 3.31) and not bi.a_cobrar(indenizado)
    assert bi.perda({**base, "repasse_plataforma": 80.0}) == ("sem_retorno", 0.0)
    assert bi.perda({**base, "etapa": "solicitada"}) == (None, 0.0)  # ainda não reembolsou
    assert bi.perda({**base, "plataforma": "mercado_livre"}) == (None, 0.0)  # low_cost: o ML cobre
    assert bi.perda({**base, "conferencia": {"classe": "A"}}) == (None, 0.0)  # voltou e a bancada viu: vale a bancada
