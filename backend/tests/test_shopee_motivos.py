"""Shopee sem motivos de disputa = janela fechada (ex.: ACCEPTED por prazo vencido): mensagem diz o porquê."""
import pytest

from app.central.shopee import acoes


def test_lista_vazia_explica_que_a_disputa_fechou(monkeypatch):
    respostas = {"/api/v2/returns/get_return_dispute_reason": {}, "/api/v2/returns/get_return_detail": {"status": "ACCEPTED"}}
    monkeypatch.setattr(acoes.client, "get", lambda caminho, *_a, **_k: respostas[caminho])
    with pytest.raises(RuntimeError, match=r"não aceita mais disputa.*status ACCEPTED.*chamado manual"):
        acoes.motivos_contestacao("R1", False)


def test_motivos_da_lista_oficial(monkeypatch):
    monkeypatch.setattr(acoes.client, "get", lambda *_a, **_k: {"dispute_reason": [{"dispute_reason": 47}]})
    assert acoes.motivos_contestacao("R1", False)[0]["id"] == 47
