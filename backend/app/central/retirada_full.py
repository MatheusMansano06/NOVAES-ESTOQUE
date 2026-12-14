"""Retirada do Full: produto que voltou do Full do ML. A etiqueta Full traz o inventory_id do anúncio;
bipou, identifica o SKU e dá entrada no orgânico (depósito vendável da Olist)."""

import json
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import Column, DateTime, Float, Integer, String, Text, select

from database import SessionLocal
from app.central.db import Base, Sessao
from app.central.conferencia.servico import Travada
from app.central.financeiro.custos import custo_do_sku
from app.central.olist import servico as olist
from app.central.olist.client import MSG_INCERTO, OlistIncerto, eh_incerto
from app.integracoes.mercado_livre import ml
from app.models import MercadoLivreItemCache

ETIQUETA = re.compile(r"^[A-Z]{4}\d{5}$")


class RetiradaFull(Base):
    """Cada bipe de retorno do Full que deu entrada no orgânico: o que voltou, quanto, quem e quando.
    Custo é o do dia (fica gravado: mudar o custo depois não reescreve o retorno)."""
    __tablename__ = "retiradas_full"

    id = Column(Integer, primary_key=True)
    codigo = Column(String(20), nullable=False, index=True)
    item_id = Column(String(40), index=True)
    titulo = Column(String(255))
    thumbnail = Column(String(500))
    sku = Column(String(150), index=True, nullable=False)
    quantidade = Column(Integer, nullable=False)
    custo_unitario = Column(Float)
    operador = Column(String(120))
    criado_em = Column(DateTime, nullable=False, index=True)
    # None = entrou tudo. "parcial" (kit pela metade) / "incerto" (Olist sem resposta): o bipe ficou
    # registrado com o que já entrou, fora dos totais, para o operador conferir antes de bipar de novo.
    situacao = Column(String(20))
    detalhe = Column(Text)


def _custo(sku: str) -> float | None:
    try:
        return custo_do_sku(sku)
    except RuntimeError:
        return None


def _sku_da_variacao(item_id: str, codigo: str) -> str:
    """O cache não guarda as variações: o SKU de cada uma vem ao vivo do ML."""
    token = ml.get_access_token()
    if not token:
        raise RuntimeError("Mercado Livre não autorizado: reconecte a conta para ler o SKU da variação")
    body = ml._get_raw(f"/items/{item_id}", {"include_attributes": "all"}, token) or {}
    for v in body.get("variations") or []:
        if str(v.get("inventory_id")) == codigo:
            attrs = {a.get("id"): a.get("value_name") for a in v.get("attributes") or []}
            return v.get("seller_custom_field") or attrs.get("SELLER_SKU") or ""
    return ""


def identificar(codigo: str) -> dict:
    codigo = codigo.strip().upper()
    if not ETIQUETA.match(codigo):
        raise ValueError(f"{codigo!r} não é uma etiqueta do Full (4 letras + 5 números).")
    db = SessionLocal()
    try:
        r = (db.query(MercadoLivreItemCache)
             .filter(MercadoLivreItemCache.inventory_ids_json.like(f'%"{codigo}"%')).first())
    finally:
        db.close()
    if not r:
        raise LookupError(f"Etiqueta {codigo} não bate com nenhum anúncio Full. "
                          "Sincronize os anúncios do ML e bipe de novo.")
    variacoes = len(json.loads(r.inventory_ids_json)) > 1
    sku = (None if variacoes else r.sku) or _sku_da_variacao(r.item_id, codigo)
    if not sku:
        raise ValueError(f"O anúncio {r.item_id} não tem SKU cadastrado no ML: cadastre para dar entrada.")
    produto_id = olist.produto_por_sku(sku)
    if not produto_id:
        raise LookupError(f"SKU {sku} (anúncio {r.item_id}) não existe na Olist.")
    return {"codigo": codigo, "item_id": r.item_id, "titulo": r.titulo, "thumbnail": r.thumbnail,
            "sku": sku, "produto_id": produto_id, "custo": _custo(sku)}


def previa(codigo: str) -> dict:
    """Produto da etiqueta + o que entra na Olist POR UNIDADE (kit aberto em componentes), para o confirm."""
    p = identificar(codigo)
    return {**p, "pecas": [{"sku": sku, "produto_id": pid, "quantidade": qtd}
                           for pid, sku, qtd in olist.pecas(p["produto_id"], p["sku"], 1)]}


def _chaves(pecas) -> list | None:
    try:
        return sorted((str(p["produto_id"]), round(float(p["quantidade"]), 6)) for p in pecas)
    except (TypeError, KeyError, ValueError):
        return None


def dar_entrada(codigo: str, quantidade, operador: str | None = None, pecas_esperadas: list | None = None) -> dict:
    """Clique do operador. Kit entra por componente (a Olist não aceita lançamento em kit).
    pecas_esperadas: produto e quantidade que o confirm mostrou; se o kit mudou no meio, não lança nada.
    Só registra na aba Retorno do Full se tudo entrou (kit pela metade já avisa pra lançar o resto à mão)."""
    if isinstance(quantidade, bool) or not isinstance(quantidade, int) or not 1 <= quantidade <= 999:
        raise ValueError("Quantidade deve ser um número inteiro entre 1 e 999.")
    p = identificar(codigo)
    deposito = olist.deposito_id("vendavel", "mercado_livre")
    pecas = olist.pecas(p["produto_id"], p["sku"], quantidade)
    if pecas_esperadas is not None and _chaves(pecas_esperadas) != _chaves(
            [{"produto_id": pid, "quantidade": qtd} for pid, _, qtd in pecas]):
        raise Travada("O que vai entrar na Olist mudou desde que você confirmou. Nada foi lançado: feche e bipe de novo.")
    feitos = []
    for pid, sku, qtd in pecas:
        try:
            olist.movimentar(pid, deposito, "E", qtd, _custo(sku),
                             f"Retirada do Full: etiqueta {p['codigo']} (anúncio {p['item_id']})")
        except (RuntimeError, httpx.HTTPError) as e:
            # Kit com parte lançada ou Olist sem resposta: grava o bipe com o que já entrou antes de sair,
            # para o operador saber e não lançar de novo.
            ja = ", ".join(f"{f['quantidade']:g}x {f['sku']}" for f in feitos)
            incerto = eh_incerto(e)
            if incerto or feitos:
                detalhe = (f"Já lançado na Olist: {ja or 'nada'}."
                           + (f" Sem resposta da Olist em {qtd:g}x {sku}: confira o saldo." if incerto else
                              f" Falhou {qtd:g}x {sku}: lance o resto à mão."))
                _registrar(p, quantidade, operador, "incerto" if incerto else "parcial", detalhe)
            if incerto:
                raise OlistIncerto(f"{MSG_INCERTO} {detalhe}") from e
            raise RuntimeError(f"{e}" + (f" — já lançado na Olist: {ja}. Lance o resto à mão." if ja else "")) from e
        feitos.append({"sku": sku, "quantidade": qtd})
    _registrar(p, quantidade, operador)
    return {**p, "quantidade": quantidade, "lancados": feitos}


def _registrar(p: dict, quantidade: int, operador: str | None, situacao: str | None = None,
               detalhe: str | None = None) -> None:
    with Sessao.begin() as s:
        s.add(RetiradaFull(codigo=p["codigo"], item_id=p["item_id"], titulo=p["titulo"], thumbnail=p["thumbnail"],
                           sku=p["sku"], quantidade=quantidade, custo_unitario=p["custo"], operador=operador,
                           criado_em=datetime.now(timezone.utc).replace(tzinfo=None), situacao=situacao, detalhe=detalhe))


def historico(dias: int = 30, fatura: str | None = None) -> dict:
    """Aba Retorno do Full: o que voltou no período (dia de Brasília), por produto e bipe a bipe."""
    from zoneinfo import ZoneInfo
    from app.central.bi.servico import _periodo
    ini, fim, _, _ = _periodo(dias, fatura)
    brt, utc = ZoneInfo("America/Sao_Paulo"), ZoneInfo("UTC")
    de = datetime.combine(ini, datetime.min.time(), brt).astimezone(utc).replace(tzinfo=None)
    ate = datetime.combine(fim, datetime.max.time(), brt).astimezone(utc).replace(tzinfo=None)
    with Sessao() as s:
        linhas = s.scalars(select(RetiradaFull).where(RetiradaFull.criado_em >= de, RetiradaFull.criado_em <= ate)
                           .order_by(RetiradaFull.criado_em.desc())).all()
        bipes = [{"codigo": r.codigo, "item_id": r.item_id, "titulo": r.titulo, "thumbnail": r.thumbnail, "sku": r.sku,
                  "quantidade": r.quantidade, "custo_unitario": r.custo_unitario, "operador": r.operador,
                  "criado_em": r.criado_em, "situacao": r.situacao, "detalhe": r.detalhe} for r in linhas]
    produtos: dict = {}
    for b in bipes:  # mais recente primeiro: o primeiro de cada SKU é o último retorno
        if b["situacao"]:
            continue  # parcial/incerto: aparece no bipe a bipe, fora dos totais até o operador conferir
        p = produtos.setdefault(b["sku"], {"sku": b["sku"], "titulo": b["titulo"], "thumbnail": b["thumbnail"], "item_id": b["item_id"],
                                           "quantidade": 0, "bipes": 0, "valor": 0.0, "sem_custo": 0, "ultimo": b["criado_em"]})
        p["quantidade"] += b["quantidade"]
        p["bipes"] += 1
        if b["custo_unitario"] is None:
            p["sem_custo"] += b["quantidade"]
        else:
            p["valor"] = round(p["valor"] + b["custo_unitario"] * b["quantidade"], 2)
    lista = sorted(produtos.values(), key=lambda p: (-p["quantidade"], -p["valor"]))
    return {"inicio": ini.isoformat(), "fim": fim.isoformat(), "produtos": lista, "bipes": bipes[:200],
            "total": {"quantidade": sum(p["quantidade"] for p in lista), "bipes": sum(1 for b in bipes if not b["situacao"]),
                      "valor": round(sum(p["valor"] for p in lista), 2), "skus": len(lista)}}
