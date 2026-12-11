"""Decisão da loja numa devolução do TikTok. Mesma interface de ML/Shopee (motivos, aceitar, contestar).
Quem diz qual decisão cabe agora é o TikTok (decision_eligibility), lido na hora do clique."""

from pathlib import Path

from . import client

# Ordem de preferência: depois do pacote chegar, antes de aprovar o retorno, reembolso sem retorno.
APROVAR = ("APPROVE_RECEIVED_PACKAGE", "APPROVE_RETURN", "APPROVE_REFUND")
RECUSAR = ("REJECT_RECEIVED_PACKAGE", "REJECT_RETURN", "REJECT_REFUND")
MAX_FOTOS = 6


def decisoes(return_id: str) -> dict[str, str | None]:
    """{decisão: None se liberada, senão o motivo do TikTok para não estar}."""
    r = client.chamar("GET", "/return_refund/202601/decision_eligibility", {"return_or_cancel_id": return_id})
    return {d["decision"]: None if d.get("eligible") else (d.get("ineligible_reason") or "não liberada")
            for d in r.get("decisions") or []}


def _escolher(return_id: str, opcoes: tuple[str, ...], verbo: str) -> str:
    liberadas = decisoes(return_id)
    escolha = next((o for o in opcoes if o in liberadas and liberadas[o] is None), None)
    if not escolha:
        porque = "; ".join(f"{o}: {liberadas[o]}" for o in opcoes if o in liberadas) or "nenhuma decisão pendente"
        raise RuntimeError(f"O TikTok não deixa {verbo} esta devolução agora ({porque}).")
    return escolha


def motivos_contestacao(return_id: str, produto_perfeito: bool) -> list[dict]:
    r = client.chamar("GET", "/return_refund/202309/reject_reasons", {"return_or_cancel_id": return_id, "locale": "pt-BR"})
    return [{"id": m["name"], "texto": m["text"], "exigencia": ""} for m in r.get("reasons") or []]


def aceitar(return_id: str) -> dict:
    """Aprova: o TikTok reembolsa o comprador. Irreversível, só por clique do operador."""
    decisao = _escolher(return_id, APROVAR, "aprovar")
    client.chamar("POST", f"/return_refund/202309/returns/{return_id}/approve", corpo={"decision": decisao}, escrita=True)
    return {"caminho": "aceite", "anexos": [], "aviso": None}


def contestar(return_id: str, motivo: str, texto: str, fotos: list[Path], videos: list[Path],
              produto_perfeito: bool) -> dict:
    if not motivo:
        raise RuntimeError("O TikTok exige um motivo da lista oficial para recusar.")
    decisao = _escolher(return_id, RECUSAR, "recusar")
    imagens = [client.enviar_imagem(str(f)) for f in fotos[:MAX_FOTOS]]
    corpo = {"decision": decisao, "reject_reason": motivo, "comment": texto[:500], "images": imagens}
    client.chamar("POST", f"/return_refund/202606/returns/{return_id}/reject", corpo=corpo, escrita=True)
    aviso = "Vídeo não vai pela API do TikTok: anexe pelo Seller Center se pedirem." if videos else None
    if len(fotos) > MAX_FOTOS:
        aviso = f"{(aviso + ' ') if aviso else ''}{len(fotos) - MAX_FOTOS} foto(s) além do máximo de {MAX_FOTOS} ficaram de fora."
    return {"caminho": "recusa", "anexos": [i["image_id"] for i in imagens], "aviso": aviso}
