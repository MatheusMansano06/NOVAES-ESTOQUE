"""Rotas de compras e custos: lista de compra (proxy do WMS), preços, custos, apelidos e calculadora TikTok."""
from starlette.responses import JSONResponse
from starlette.requests import Request
from database import SessionLocal
import asyncio
import logging
import os
import threading
import time
from datetime import datetime

import httpx

from app import agentes
from app.integracoes.mercado_livre import ml
from app.utils.radar_full import a_caminho_por_sku
from app.models import (
    ApelidoFornecedor,
    PrecoVendaProduto,
    CustoProduto,
    CalculoTikTok,
)
from app.central.financeiro.custos import limpar_cache as limpar_cache_custos, registrar_custo

from app.rotas.comum import (
    Route,
    _operador_contexto,
)


# Lista de Compra: vem pronta do sistema do Júlio (WMS), com os mesmos números de lá.
# Aqui só guardamos uma cópia por 10 min e a última boa, para quando o WMS cair.
_LISTA_TTL_SEGUNDOS = 600
_LISTA_ESPERA_FALHA = 30  # depois de uma falha, nem tenta o WMS por 30 s (não empilha pedidos de 20 s)
_LISTA_FRESH_MINIMO = 15  # "Atualizar" logo depois de uma busca boa só devolve a cópia
_LISTA_TIMEOUT = httpx.Timeout(20, connect=5)
_lista_lock = threading.Lock()
_lista_cache: dict = {"dados": None, "em": 0.0, "falha_em": None, "erro": None}


def _buscar_lista_wms(fresh: bool) -> tuple[dict | None, str | None]:
    """(lista, None) ou (None, motivo em português). O token nunca sai daqui."""
    url = os.environ.get("WMS_URL", "https://nvs-wms-v2-production.up.railway.app").rstrip("/")
    segredo = os.environ.get("FINANCEIRO_SHARED_READ_TOKEN", "").strip()
    try:
        r = httpx.get(f"{url}/api/financeiro-ml/lista-compra", timeout=_LISTA_TIMEOUT,
                      params={"fresh": "true" if fresh else "false"},
                      headers={"Authorization": f"Bearer {segredo}"})
    except httpx.HTTPError:
        return None, "O sistema do Júlio não respondeu."
    if r.status_code != 200:
        return None, f"O sistema do Júlio recusou o pedido (HTTP {r.status_code})."
    try:
        dados = r.json()
    except ValueError:
        dados = None
    if not isinstance(dados, dict) or not isinstance(dados.get("linhas"), list):
        return None, "O sistema do Júlio devolveu uma lista em formato inesperado."
    return dados, None


def _completar_compras(dados: dict) -> dict:
    """Sem a chave dos agentes o WMS não lê as notas: a última compra e a conferência vêm daqui
    (Entrada de Produtos), com a mesma conta de lá: necessidade - estoque - em conferência."""
    if dados.get("compras_disponivel") is not False:
        return dados
    db = SessionLocal()
    try:
        skus = agentes.compras_por_sku(db)["skus"]
    except Exception:  # a lista do WMS continua valendo sem as notas
        logging.getLogger(__name__).exception("[LISTA_COMPRA] notas fiscais indisponíveis")
        return dados
    finally:
        db.close()
    linhas = []
    for linha in dados["linhas"]:
        c = skus.get(str(linha.get("sku") or "").strip().upper())
        if c:
            linha = {**linha, "compras": c["compras"], "em_conferencia": c["em_conferencia"]}
            necessidade, total = linha.get("necessidade"), (linha.get("estoque") or {}).get("total")
            if necessidade is not None and total is not None:
                linha["comprar"] = max(0, round(necessidade - total - c["em_conferencia"]))
        linhas.append(linha)
    return {**dados, "linhas": linhas, "compras_disponivel": True}


# O que está a caminho do Full ML: só observação na tela, nunca entra na conta do "Comprar".
_CAMINHO_TTL_SEGUNDOS = 1800
_CAMINHO_ESPERA_FALHA = 60
_caminho_lock = threading.Lock()
_caminho_cache: dict = {"skus": None, "em": None}


async def lista_compra_a_caminho(request: Request):
    """GET /api/lista-compra/a-caminho: {disponivel, skus: {SKU: unidades}}. Lido ao vivo do ML, cópia de 30 min."""
    with _caminho_lock:
        cache = _caminho_cache
        validade = _CAMINHO_TTL_SEGUNDOS if cache["skus"] is not None else _CAMINHO_ESPERA_FALHA
        if cache["em"] is None or time.monotonic() - cache["em"] >= validade:
            db = SessionLocal()
            try:
                cache["skus"] = a_caminho_por_sku(ml, db)
            except Exception:
                logging.getLogger(__name__).exception("[LISTA_COMPRA] leitura do Full ML falhou")
                cache["skus"] = None
            finally:
                db.close()
            cache["em"] = time.monotonic()
        skus = cache["skus"]
    return JSONResponse({"disponivel": skus is not None, "skus": skus or {}}, headers={"Cache-Control": "no-store"})


async def lista_compra(request: Request):
    """GET /api/lista-compra[?fresh=1] — só leitura. Cópia de 10 min; fresh pula a cópia (se tiver 15 s ou mais).
    WMS fora: devolve a última lista boa com desatualizada=true, ou 503 se não houver; após uma falha
    espera 30 s antes de tentar o WMS de novo."""
    if not os.environ.get("FINANCEIRO_SHARED_READ_TOKEN", "").strip():
        return JSONResponse({"erro": "Conexão com o sistema do Júlio não configurada"}, status_code=503)
    fresh = (request.query_params.get("fresh") or "").lower() in ("1", "true", "sim")
    # Um pedido por vez ao WMS: quem chega junto espera e aproveita a cópia nova.
    with _lista_lock:
        cache = _lista_cache
        agora = time.monotonic()
        if cache["dados"] is not None:
            idade = agora - cache["em"]
            if idade < _LISTA_FRESH_MINIMO or (not fresh and idade < _LISTA_TTL_SEGUNDOS):
                return JSONResponse({**cache["dados"], "desatualizada": False}, headers={"Cache-Control": "no-store"})
        if cache["falha_em"] is not None and agora - cache["falha_em"] < _LISTA_ESPERA_FALHA:
            dados, erro = None, cache["erro"]
        else:
            dados, erro = _buscar_lista_wms(fresh)
            if dados is not None:
                dados = _completar_compras(dados)
                cache.update(dados=dados, em=time.monotonic(), falha_em=None, erro=None)
                return JSONResponse({**dados, "desatualizada": False}, headers={"Cache-Control": "no-store"})
            cache.update(falha_em=time.monotonic(), erro=erro)
        if cache["dados"] is not None:
            return JSONResponse({**cache["dados"], "desatualizada": True, "erro": erro},
                                headers={"Cache-Control": "no-store"})
        return JSONResponse({"erro": f"{erro} Ainda não há lista guardada para mostrar."}, status_code=503)


async def apelidos_fornecedores(request: Request):
    db = SessionLocal()
    try:
        if request.method == "GET":
            rows = db.query(ApelidoFornecedor).all()
            ultimo_update = None
            if rows:
                ultimo_update = max((r.atualizado_em or r.criado_em or datetime.utcnow()).isoformat() for r in rows)
            return JSONResponse(
                {
                    "apelidos": {r.nome_fornecedor: r.apelido for r in rows},
                    "total": len(rows),
                    "updated_at": ultimo_update,
                },
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
            )

        body = await request.json()
        nome = (body.get("nome_fornecedor") or "").strip()
        apelido = (body.get("apelido") or "").strip()
        if not nome:
            return JSONResponse({"erro": "nome_fornecedor obrigatorio"}, status_code=400)

        row = db.query(ApelidoFornecedor).filter(ApelidoFornecedor.nome_fornecedor == nome).first()
        if not apelido:
            if row:
                db.delete(row)
                db.commit()
            return JSONResponse({"ok": True, "removido": True, "nome_fornecedor": nome}, headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"})

        if row:
            row.apelido = apelido
            row.atualizado_em = datetime.utcnow()
        else:
            db.add(ApelidoFornecedor(nome_fornecedor=nome, apelido=apelido))
        db.commit()
        return JSONResponse(
            {"ok": True, "nome_fornecedor": nome, "apelido": apelido, "updated_at": datetime.utcnow().isoformat()},
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )
    except Exception as e:
        db.rollback()
        return JSONResponse({"erro": str(e)}, status_code=500)
    finally:
        db.close()


async def precos_venda(request: Request):
    """
    GET  /api/precos-venda  -> {precos: {chave: preco}}
    POST /api/precos-venda  Body: {produto_chave, preco_venda} (upsert; preco 0/None remove)
    Chave = olist_sku quando vinculado, senão codigo_produto.
    """
    db = SessionLocal()
    try:
        if request.method == "GET":
            rows = db.query(PrecoVendaProduto).all()
            return JSONResponse(
                {"precos": {r.produto_chave: r.preco_venda for r in rows}},
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
            )

        body = await request.json()
        chave = (body.get("produto_chave") or "").strip()
        if not chave:
            return JSONResponse({"erro": "produto_chave obrigatório"}, status_code=400)
        try:
            preco = float(body.get("preco_venda") or 0)
        except (TypeError, ValueError):
            return JSONResponse({"erro": "preco_venda inválido"}, status_code=400)

        row = db.query(PrecoVendaProduto).filter(PrecoVendaProduto.produto_chave == chave).first()
        if preco <= 0:
            if row:
                db.delete(row)
                db.commit()
            return JSONResponse({"ok": True, "removido": True, "produto_chave": chave})

        if row:
            row.preco_venda = preco
            row.atualizado_em = datetime.utcnow()
        else:
            db.add(PrecoVendaProduto(produto_chave=chave, preco_venda=preco))
        db.commit()
        return JSONResponse({"ok": True, "produto_chave": chave, "preco_venda": preco})
    except Exception as e:
        db.rollback()
        return JSONResponse({"erro": str(e)}, status_code=500)
    finally:
        db.close()


async def custos_produto(request: Request):
    """
    GET  /api/custos  -> {custos: {SKU: {custo, imposto_pct, atualizado_em}}}
    POST /api/custos  Body: lote {custos:[{sku, custo, imposto_pct}]}  OU  item único {sku, custo, imposto_pct}
    Upsert por SKU. custo <= 0 e sem registro é ignorado; com registro, atualiza.
    Custo oficial/autoritário usado na margem dos anúncios do Mercado Livre.
    """
    db = SessionLocal()
    try:
        if request.method == "GET":
            rows = db.query(CustoProduto).all()
            return JSONResponse(
                {"custos": {
                    r.produto_chave: {
                        "custo": r.custo,
                        "imposto_pct": r.imposto_pct,
                        "atualizado_em": r.atualizado_em.isoformat() if r.atualizado_em else None,
                    } for r in rows
                }},
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
            )

        body = await request.json()
        # Normaliza: aceita lote {"custos":[...]} ou item único {sku,...}
        if isinstance(body, dict) and isinstance(body.get("custos"), list):
            itens = body["custos"]
        elif isinstance(body, dict):
            itens = [body]
        else:
            return JSONResponse({"erro": "corpo inválido"}, status_code=400)

        salvos = 0
        ignorados = 0
        for it in itens:
            if not isinstance(it, dict):
                ignorados += 1
                continue
            sku = (str(it.get("sku") or it.get("produto_chave") or "")).strip()
            if not sku:
                ignorados += 1
                continue
            try:
                custo = float(it.get("custo") or 0)
            except (TypeError, ValueError):
                ignorados += 1
                continue
            imposto_raw = it.get("imposto_pct")
            try:
                imposto = float(imposto_raw) if imposto_raw is not None else 9.0
            except (TypeError, ValueError):
                imposto = 9.0

            row = db.query(CustoProduto).filter(CustoProduto.produto_chave == sku).first()
            if custo <= 0 and not row:
                ignorados += 1
                continue
            if row and custo > 0 and custo != row.custo:
                # mudança de custo entra no histórico com vigência a partir de agora (o passado mantém o custo antigo)
                registrar_custo(db, sku, custo, datetime.utcnow(), _operador_contexto(request)["operador_nome"])
                row.imposto_pct = imposto
            elif row:
                row.custo = custo
                row.imposto_pct = imposto
                row.atualizado_em = datetime.utcnow()
            else:
                db.add(CustoProduto(produto_chave=sku, custo=custo, imposto_pct=imposto))
            salvos += 1

        db.commit()
        if salvos:
            limpar_cache_custos()
        return JSONResponse({"ok": True, "salvos": salvos, "ignorados": ignorados})
    except Exception as e:
        db.rollback()
        return JSONResponse({"erro": str(e)}, status_code=500)
    finally:
        db.close()


_CAMPOS_TIKTOK = ("preco_venda", "custo", "embalagem", "comissao_pct", "imposto_pct", "taxa_fixa",
                  "afiliado_pct", "frete", "ads_pct", "outros", "lucro", "margem_pct")


async def tiktok_calculos(request: Request):
    """GET /api/tiktok/calculos -> {calculos:[...]} (mais recentes primeiro). POST salva um cálculo."""
    db = SessionLocal()
    try:
        if request.method == "GET":
            rows = db.query(CalculoTikTok).order_by(CalculoTikTok.id.desc()).all()
            return JSONResponse({"calculos": [
                {"id": r.id, "sku": r.sku, "produto": r.produto, "classificacao": r.classificacao,
                 "criado_em": r.criado_em.isoformat() if r.criado_em else None,
                 **{c: getattr(r, c) for c in _CAMPOS_TIKTOK}} for r in rows
            ]}, headers={"Cache-Control": "no-store"})
        body = await request.json()
        sku = str(body.get("sku") or "").strip()
        if not sku:
            return JSONResponse({"erro": "SKU obrigatório"}, status_code=400)
        try:
            campos = {c: float(body.get(c) or 0) for c in _CAMPOS_TIKTOK}
        except (TypeError, ValueError):
            return JSONResponse({"erro": "valores numéricos inválidos"}, status_code=400)
        db.add(CalculoTikTok(sku=sku, produto=str(body.get("produto") or "").strip()[:300],
                             classificacao=str(body.get("classificacao") or "")[:30], **campos))
        db.commit()
        return JSONResponse({"ok": True})
    except Exception as e:
        db.rollback()
        return JSONResponse({"erro": str(e)}, status_code=500)
    finally:
        db.close()


async def comparativo_skus(request: Request):
    """GET /api/comparativo-skus?skus=A,B -> margem do mesmo SKU no ML, Shopee e TikTok."""
    skus = [s.strip() for s in (request.query_params.get("skus") or "").split(",") if s.strip()][:50]
    db = SessionLocal()
    try:
        from app.comparativo_sku import comparar
        dados = await asyncio.to_thread(comparar, db, skus)
        return JSONResponse({"itens": dados}, headers={"Cache-Control": "no-store"})
    except Exception as e:
        return JSONResponse({"erro": str(e)}, status_code=500)
    finally:
        db.close()


async def tiktok_calculo_excluir(request: Request):
    """DELETE /api/tiktok/calculos/{id} · PATCH edita custo (lucro/margem/classificação recalculados no front)."""
    db = SessionLocal()
    try:
        q = db.query(CalculoTikTok).filter(CalculoTikTok.id == int(request.path_params["calculo_id"]))
        if request.method == "PATCH":
            body = await request.json()
            row = q.first()
            if not row:
                return JSONResponse({"erro": "cálculo não encontrado"}, status_code=404)
            try:
                custo, lucro, margem = (float(body[k]) for k in ("custo", "lucro", "margem_pct"))
            except (KeyError, TypeError, ValueError):
                return JSONResponse({"erro": "custo, lucro e margem_pct numéricos obrigatórios"}, status_code=400)
            if custo < 0:
                return JSONResponse({"erro": "custo não pode ser negativo"}, status_code=400)
            row.custo, row.lucro, row.margem_pct = custo, lucro, margem
            row.classificacao = str(body.get("classificacao") or row.classificacao)[:30]
            # O custo editado aqui também vira o custo oficial do SKU (margem dos Anúncios ML), com histórico de vigência.
            oficial = db.query(CustoProduto).filter(CustoProduto.produto_chave == row.sku).first()
            mudou_oficial = custo > 0 and (not oficial or abs((oficial.custo or 0) - custo) > 0.009)
            if mudou_oficial:
                registrar_custo(db, row.sku, custo, datetime.utcnow(), _operador_contexto(request)["operador_nome"])
            db.commit()
            if mudou_oficial:
                limpar_cache_custos()
            return JSONResponse({"ok": True, "custo_oficial_atualizado": mudou_oficial})
        q.delete()
        db.commit()
        return JSONResponse({"ok": True})
    finally:
        db.close()


rotas = [
    Route("/api/apelidos-fornecedores", apelidos_fornecedores, methods=["GET", "POST"]),
    Route("/api/precos-venda", precos_venda, methods=["GET", "POST"]),
    Route("/api/custos", custos_produto, methods=["GET", "POST"]),
    Route("/api/tiktok/calculos", tiktok_calculos, methods=["GET", "POST"]),
    Route("/api/comparativo-skus", comparativo_skus, methods=["GET"]),
    Route("/api/tiktok/calculos/{calculo_id:int}", tiktok_calculo_excluir, methods=["DELETE", "PATCH"]),
    Route("/api/lista-compra", lista_compra, methods=["GET"]),
    Route("/api/lista-compra/a-caminho", lista_compra_a_caminho, methods=["GET"]),
]
