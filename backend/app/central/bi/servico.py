"""Indicadores do período: volume, andamento e quanto as devoluções custaram. Só leitura."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from app.central.bi import devolucao_facil, fatura_ml, fechamento, logistica, mediacao_origem
from app.central.financeiro import kits
from app.central.financeiro.custos import custo_do_sku, custo_na_data
from app.central.mercado_livre import catalogo
from app.central.operacao.servico import a_caminho_por_plataforma, linhas

DECLARADO_QUEBRADO = {"danificado", "defeito"}  # motivo da devolução que já diz que o produto chegou quebrado
# Reembolso sem o produto voltar que a NOVAES deveria cobrar da plataforma: extravio na logística dela.
A_COBRAR = {"tiktok": {"package_lost"}, "shopee": {"NOT_RECEIPT", "SUSPICIOUS_PARCEL"}}
# Cada linha da tabela de mercadoria quebrada: (origem, tipo, nome). Tipo = classe da conferência ou motivo da devolução.
SEGMENTOS = (
    ("bancada", "B", "Conferido na bancada: avariado, sem condição de venda"),
    ("bancada", "C", "Conferido na bancada: voltou produto diferente do vendido"),
    ("motivo", "danificado", "Motivo da devolução: chegou danificado"),
    ("motivo", "defeito", "Motivo da devolução: produto com defeito"),
)
PLATAFORMAS = ("mercado_livre", "shopee", "tiktok")
RESOLVIDAS = {"resolvida", "finalizada"}


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _cmv(linha: dict, quando: datetime | None = None) -> float | None:
    """Custo do que voltou pelo SKU (custo oficial do estoque) vigente em `quando` (padrão: abertura).
    None = algum item sem custo cadastrado."""
    total = 0.0
    for i in linha["itens"]:
        try:
            custo = custo_na_data(i.get("sku"), quando or linha["aberta_em"]) if i.get("sku") else None
        except RuntimeError:
            custo = None
        if custo is None:
            return None
        total += custo * (i.get("quantidade") or 1)
    return round(total, 2) if linha["itens"] else None


def perda(linha: dict) -> tuple[str | None, float | None]:
    """De onde vem a mercadoria quebrada desta devolução e quanto custa. Só duas origens:
    bancada = a Novaes conferiu e não dá para vender · motivo = o motivo da devolução já diz que chegou quebrado.
    A conferência manda: se o operador conferiu, vale o que ele viu (voltou bom, classe A, não conta).
    A revisão do ML fica de fora de propósito: ela também reprova por embalagem riscada.
    Em garantia o fornecedor cobre o produto: não é gasto com devolução (soma na aba Garantia)."""
    conf = linha["conferencia"]
    if conf and conf.get("garantia"):
        return None, 0.0
    if conf:
        return ("bancada", _perda_bancada(linha)) if conf["classe"] != "A" else (None, 0.0)
    if linha["motivo"] in DECLARADO_QUEBRADO and linha["etapa"] != "cancelada":
        return "motivo", _cmv(linha)
    if (linha["plataforma"] in ("shopee", "tiktok") and linha["destino"] == "sem_retorno"
            and linha["etapa"] not in ("cancelada", "solicitada")):
        # Reembolsou o comprador e o produto não volta (reembolso sem devolução, extravio): perde o produto, menos o que
        # a plataforma pagou no pedido (Shopee às vezes indeniza o extravio). O ML cobre o low_cost dele (applied_coverage).
        cmv = _cmv(linha)
        pago = max(0.0, linha.get("repasse_plataforma") or 0.0)
        return "sem_retorno", None if cmv is None else round(max(0.0, cmv - pago), 2)
    return None, 0.0


def a_cobrar(linha: dict) -> bool:
    """Extravio que a plataforma não indenizou: a NOVAES não controla a entrega, então isso é para cobrar dela."""
    return (linha["motivo_plataforma"] in A_COBRAR.get(linha["plataforma"], ())
            and perda(linha)[0] == "sem_retorno" and (linha.get("repasse_plataforma") or 0) <= 0)


def _perda_bancada(linha: dict) -> float | None:
    """O prejuízo gravado na conferência; sem custo na hora da conferência, tenta de novo pelo custo de hoje na
    vigência do dia (custo cadastrado depois, em qualquer tela, passa a contar — antes ficava "sem custo" para sempre).
    Kit é sempre recalculado: o valor gravado pode ser o custo cadastrado no próprio kit, e kit vale a soma dos componentes."""
    conf = linha["conferencia"]
    engano = conf["classe"] == "B" and conf.get("erro_nosso") and conf.get("sku_recebido")
    perdidos = [conf["sku_recebido"]] if engano else [i.get("sku") for i in linha["itens"]]
    if conf.get("perda_produto") is not None and not any(kits.componentes(s) for s in perdidos):
        return conf["perda_produto"]
    quando = conf.get("conferida_em") or linha["aberta_em"]
    if engano:
        try:
            custo = custo_na_data(conf["sku_recebido"], quando)
        except RuntimeError:
            return None
        return None if custo is None else round(custo * (sum(i.get("quantidade") or 0 for i in linha["itens"]) or 1), 2)
    return _cmv(linha, quando)


def quebrados_por_sku(ls: list[dict], garantia: bool = False) -> list[dict]:
    """Unidades que a bancada conferiu como avariadas (classe B), por SKU e marketplace, com o prejuízo pelo custo
    vigente no dia da conferência. Produto enviado por engano que voltou estragado conta no SKU que chegou — é ele
    que vai para a avaria (conferencia/regras.lancamentos). `garantia`: só as que foram (ou não) para a garantia."""
    skus: dict = {}
    for l in ls:
        c = l["conferencia"]
        if not c or c["classe"] != "B" or bool(c.get("garantia")) != garantia:
            continue
        quando = c.get("conferida_em") or l["aberta_em"]
        if c.get("erro_nosso") and c.get("sku_recebido"):
            pecas = [(c["sku_recebido"], {}, sum(i.get("quantidade") or 0 for i in l["itens"]) or 1)]
        else:
            pecas = [(i.get("sku") or f"anúncio {i.get('item_id')}", i, i.get("quantidade") or 1) for i in l["itens"]]
        for sku, item, qtd in pecas:
            s = skus.setdefault(sku, {"sku": sku, "nome": None, "imagem": None, "item_id": None, "quantidade": 0, "valor": 0.0,
                                      "sem_custo": 0, **{p: {"quantidade": 0, "valor": 0.0} for p in PLATAFORMAS}})
            s["nome"] = s["nome"] or item.get("nome")
            s["imagem"] = s["imagem"] or item.get("imagem")
            if l["plataforma"] == "mercado_livre":
                s["item_id"] = s["item_id"] or item.get("item_id")
            custo = custo_na_data(sku, quando)
            p = s[l["plataforma"]]
            p["quantidade"] += qtd
            s["quantidade"] += qtd
            if custo is None:
                s["sem_custo"] += qtd
            else:
                p["valor"] = round(p["valor"] + custo * qtd, 2)
                s["valor"] = round(s["valor"] + custo * qtd, 2)
    return sorted(skus.values(), key=lambda s: (-s["quantidade"], -s["valor"]))


def _fotos_ml(skus: list[str], item_ids: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Foto do anúncio do ML no cache local (sem chamar a API): por SKU — serve até para SKU que só voltou pela
    Shopee — e por item_id, para SKU de variação, que o cache não guarda."""
    if not skus and not item_ids:
        return {}, {}
    from sqlalchemy import or_
    from database import SessionLocal
    from app.models import MercadoLivreItemCache as C
    db = SessionLocal()
    try:
        linhas = db.query(C.sku, C.item_id, C.thumbnail).filter(
            or_(C.sku.in_(skus), C.item_id.in_(item_ids)), C.thumbnail.isnot(None)).all()
    finally:
        db.close()
    grande = lambda t: t.replace("-I.jpg", "-O.jpg")  # noqa: E731 — -I é miniatura, -O a original
    return ({s: grande(t) for s, _, t in linhas if s}, {i: grande(t) for _, i, t in linhas})


def produtos_quebrados(dias: int = 30, fatura: str | None = None, garantia: bool = False) -> dict:
    """Aba Produtos quebrados (ou Garantia): mesmo período do B.I (abertura da devolução), com foto e custo atual editável."""
    ini, fim, _, _ = _periodo(dias, fatura)
    lista = quebrados_por_sku([l for l in linhas() if ini <= l["aberta_em"].date() <= fim], garantia)
    por_sku, por_item = _fotos_ml([s["sku"] for s in lista], [s["item_id"] for s in lista if s["item_id"]])
    for s in lista:
        s["imagem"] = por_sku.get(s["sku"]) or s["imagem"] or por_item.get(s["item_id"])
        s["custo_atual"] = custo_do_sku(s["sku"])
        s["kit"] = [{"sku": c, "quantidade": q, "custo": custo_do_sku(c)} for c, q in kits.componentes(s["sku"]) or []] or None
    # anúncio fora do cache local: busca no ML (mesmo caminho das fotos do B.I)
    sem_foto = [s for s in lista if s["item_id"] and not s["imagem"]]
    fotos_api = catalogo.imagens(s["item_id"] for s in sem_foto)
    for s in sem_foto:
        s["imagem"] = fotos_api.get(s["item_id"])
    return {
        "inicio": ini.isoformat(), "fim": fim.isoformat(), "produtos": lista,
        "total": {"quantidade": sum(s["quantidade"] for s in lista), "valor": round(sum(s["valor"] for s in lista), 2),
                  "sem_custo": sum(s["sem_custo"] for s in lista),
                  **{p: {"quantidade": sum(s[p]["quantidade"] for s in lista),
                         "valor": round(sum(s[p]["valor"] for s in lista), 2)} for p in PLATAFORMAS}},
    }


def quebrados_lista(dias: int = 30, fatura: str | None = None) -> dict:
    """Devoluções que compõem o card Mercadoria quebrada (mesmo período e mesma regra de `perda`): soma bate com o card."""
    ini, fim, _, _ = _periodo(dias, fatura)
    saida = []
    for l in linhas():
        if not ini <= l["aberta_em"].date() <= fim:
            continue
        origem, valor = perda(l)
        if origem not in ("bancada", "motivo"):
            continue
        saida.append({"id": l["id"], "plataforma": l["plataforma"], "pedido": l["pedido"], "origem": origem, "motivo": l["motivo"],
                      "valor": valor, "aberta_em": l["aberta_em"].isoformat(),
                      "itens": [{"sku": i.get("sku"), "nome": i.get("nome"), "imagem": i.get("imagem"),
                                 "quantidade": i.get("quantidade") or 1} for i in l["itens"]]})
    saida.sort(key=lambda x: x["aberta_em"], reverse=True)
    return {"inicio": ini.isoformat(), "fim": fim.isoformat(), "devolucoes": saida}


def _recuperado(linha: dict) -> float:
    """Estimado: mediação ganha tira a cobrança do frete; com cobertura, o ML também paga o produto.
    Mediação perdida que virou chamado manual: o valor que o suporte devolveu (informado pelo operador)."""
    conf = linha.get("conferencia") or {}
    if conf.get("chamado_resultado") == "recuperado":
        return round(conf.get("chamado_valor_recuperado") or 0, 2)
    if linha.get("resultado_mediacao") != "ganha":
        return 0.0
    valor = linha["custo_plataforma"] or 0
    if linha.get("cobertura_aplicada"):
        valor += _cmv(linha) or 0
    return round(valor, 2)


def _dinheiro(ls: list[dict]) -> dict:
    d = defaultdict(float, recuperado=0.0, perda_garantia=0.0)  # período vazio ainda devolve as chaves (senão o B.I. dava 404)
    sem_custo = 0
    for l in ls:
        frete = l["custo_plataforma"] or 0
        d["frete_reverso"] += frete
        # em mediação = ainda pode cair; ganha = estornado; o resto já está sendo cobrado
        d[{"em_andamento": "frete_em_mediacao", "ganha": "frete_estornado"}.get(l.get("resultado_mediacao"), "frete_cobrado")] += frete
        origem, valor = perda(l)
        if origem and valor is None:
            sem_custo += 1
        elif origem:
            d[f"perda_{origem}"] += valor
        d["perda_garantia"] += _em_garantia(l)
        d["recuperado"] += _recuperado(l)
    # frete de mediação ganha não é pago: fica fora do custo (e fora do recuperado, senão desconta duas vezes)
    bruto = d["frete_reverso"] + d["perda_bancada"] + d["perda_motivo"] + d["perda_sem_retorno"]
    custo = bruto - d["frete_estornado"]
    # custo_total = sem a garantia (o fornecedor devolve); custo_com_garantia = o que saiu antes de levar para a garantia
    return {**{k: round(v, 2) for k, v in d.items()}, "custo_total": round(custo, 2),
            "custo_com_garantia": round(custo + d["perda_garantia"], 2),
            "prejuizo_liquido": round(custo - (d["recuperado"] - d["frete_estornado"]), 2),
            "taxa_recuperacao": round(100 * d["recuperado"] / bruto, 1) if bruto else 0.0, "sem_custo": sem_custo}


def _em_garantia(linha: dict) -> float:
    """Custo do produto que foi para a garantia: fica fora do custo, mas o B.I mostra o total com ele também."""
    conf = linha["conferencia"]
    return (_perda_bancada(linha) or 0.0) if conf and conf.get("garantia") else 0.0


def quebrados(ls: list[dict]) -> dict:
    """Mercadoria quebrada segmentada: de onde veio (bancada x motivo), de que tipo e em qual marketplace.
    Quantidade = devoluções. Valor = custo do produto; devolução sem custo cadastrado conta em `sem_custo`."""
    celulas: dict = defaultdict(lambda: defaultdict(lambda: {"quantidade": 0, "valor": 0.0, "sem_custo": 0}))
    for l in ls:
        origem, valor = perda(l)
        if origem not in ("bancada", "motivo"):
            continue
        tipo = l["conferencia"]["classe"] if origem == "bancada" else l["motivo"]
        c = celulas[(origem, tipo)][l["plataforma"]]
        c["quantidade"] += 1
        if valor is None:
            c["sem_custo"] += 1
        else:
            c["valor"] += valor

    def soma(cs) -> dict:
        cs = list(cs)
        return {"quantidade": sum(c["quantidade"] for c in cs), "valor": round(sum(c["valor"] for c in cs), 2),
                "sem_custo": sum(c["sem_custo"] for c in cs)}

    segmentos = []
    for origem, tipo, nome in SEGMENTOS:
        por = {p: celulas[(origem, tipo)].get(p, {"quantidade": 0, "valor": 0.0, "sem_custo": 0}) for p in PLATAFORMAS}
        segmentos.append({"origem": origem, "tipo": tipo, "nome": nome,
                          "por_plataforma": {p: {**c, "valor": round(c["valor"], 2)} for p, c in por.items()}, **soma(por.values())})
    return {
        "segmentos": segmentos,
        "por_origem": {o: soma(c for (og, _), ps in celulas.items() if og == o for c in ps.values()) for o in ("bancada", "motivo")},
        "total": soma(c for ps in celulas.values() for c in ps.values()),
    }


MOTIVOS_LOGISTICA = ("diferente", "defeito", "nao_serviu")


def por_logistica(ls: list[dict], full: dict[tuple[str, str], bool]) -> list[dict]:
    """Motivos que apontam o produto: quantos por marketplace vieram de venda Full x orgânica.
    sem_info = pedido ainda não consultado na plataforma (a agenda completa em segundo plano)."""
    total = len(ls) or 1
    saida = []
    for m in MOTIVOS_LOGISTICA:
        do_motivo = [l for l in ls if l["motivo"] == m]
        saida.append({"motivo": m, "quantidade": len(do_motivo), "pct": round(100 * len(do_motivo) / total, 1),
                      "por_plataforma": contar_logistica(do_motivo, full)})
    return saida


def contar_logistica(ls: list[dict], full: dict[tuple[str, str], bool]) -> dict:
    por = {p: dict.fromkeys(("full", "organica", "sem_info"), 0) for p in PLATAFORMAS}
    for l in ls:
        chave = (l["plataforma"], l["pedido"])
        por[l["plataforma"]]["sem_info" if chave not in full else "full" if full[chave] else "organica"] += 1
    return por


def _imagens(skus: list[dict]) -> None:
    """Completa a foto dos produtos do ML (a Shopee já manda no próprio item)."""
    fotos = catalogo.imagens(p["item_id"] for p in skus if not p["imagem"] and p["plataforma"] == "mercado_livre")
    for p in skus:
        p["imagem"] = p["imagem"] or fotos.get(p["item_id"])


def _periodo(dias: int, fatura: str | None) -> tuple[date, date, date, date]:
    """(início, fim, início anterior, fim anterior) em datas. Fatura = ciclo do ML (13 ao 12)."""
    if fatura:
        ini, fim = fatura_ml.ciclo(fatura)
        ini_ant, fim_ant = fatura_ml.ciclo(fatura_ml.chave_do_dia(ini - timedelta(days=1)))
        return ini, fim, ini_ant, fim_ant
    fim = _agora().date()
    ini = fim - timedelta(days=dias - 1)
    return ini, fim, ini - timedelta(days=dias), ini - timedelta(days=1)


def resumo(dias: int = 30, fatura: str | None = None) -> dict:
    """Devoluções ABERTAS no período (antes era por atualização: a varredura de 6 em 6 h atualiza toda reclamação
    aberta, e reclamação antiga entrava de novo na conta)."""
    ini, fim_dia, ini_ant, fim_ant = _periodo(dias, fatura)
    todas = linhas()
    atual = [l for l in todas if ini <= l["aberta_em"].date() <= fim_dia]
    anterior = [l for l in todas if ini_ant <= l["aberta_em"].date() <= fim_ant]
    dias = (fim_dia - ini).days + 1
    fim = datetime.combine(min(fim_dia, _agora().date()), datetime.min.time())
    dias_serie = (fim.date() - ini).days + 1

    serie = {(fim.date() - timedelta(days=n)): dict.fromkeys(("total", "resolvidas", "em_aberto", "custo", "recuperado"), 0.0)
             for n in range(dias_serie - 1, -1, -1)}
    por_plataforma = defaultdict(list)
    motivos, produtos, mediacoes, origens = Counter(), {}, Counter(), Counter()
    mediacoes_plataforma = {p: Counter() for p in PLATAFORMAS}
    quem_abriu, atuacao, atuacoes = mediacao_origem.mapa(), mediacao_origem.atuou(), Counter()
    for l in atual:
        por_plataforma[l["plataforma"]].append(l)
        motivos[l["motivo"]] += 1
        resultado = l["mediacao"]
        if resultado:
            chave = (l["plataforma"], l["id_externo"])
            quem = "vendedor" if l["plataforma"] == "shopee" else quem_abriu.get(chave, "sem_info")
            origens[quem] += 1
            # O gráfico é das mediações em que a Novaes ATUOU (abriu, mandou prova ao mediador ou contestou a revisão):
            # no ML quem abre é quase sempre o comprador, e "abertas pela Novaes" ficava perto de zero.
            conf = l["conferencia"] or {}
            novaes = (l["plataforma"] == "shopee" or quem == "vendedor" or atuacao.get(chave)
                      or l.get("contestada") or conf.get("chamado_aberto_em"))  # contestou pela Central ou por chamado
            atuacoes["atuou" if novaes else "sem_info" if chave not in atuacao else "nao_atuou"] += 1
            if novaes:
                mediacoes[resultado] += 1
                mediacoes_plataforma[l["plataforma"]][resultado] += 1
        dia = l["aberta_em"].date()
        if dia in serie:
            p = serie[dia]
            p["total"] += 1
            p["resolvidas" if l["status"] in RESOLVIDAS else "em_aberto"] += 1
            origem, valor = perda(l)
            frete = 0 if l.get("resultado_mediacao") == "ganha" else (l["custo_plataforma"] or 0)  # igual ao card
            p["custo"] += frete + (valor or 0)
            p["recuperado"] += _recuperado(l)
        origem, valor = perda(l)
        chaves = {i.get("sku") or i.get("item_id") for i in l["itens"]} - {None, ""}
        parte = ((l["custo_plataforma"] or 0) + (valor or 0)) / (len(chaves) or 1)  # devolução com 2 produtos não conta em dobro
        vistos = set()
        for i in l["itens"]:
            chave = i.get("sku") or i.get("item_id")
            if not chave or chave in vistos:
                continue
            vistos.add(chave)
            item = produtos.setdefault((l["plataforma"], chave), {"sku": i.get("sku"), "nome": i.get("nome"), "imagem": i.get("imagem"),
                                               "item_id": i.get("item_id"), "plataforma": l["plataforma"],
                                               "quantidade": 0, "prejuizo": 0.0})
            item["quantidade"] += 1
            item["prejuizo"] = round(item["prejuizo"] + parte, 2)
            item["nome"] = item["nome"] or i.get("nome")
            item["imagem"] = item["imagem"] or i.get("imagem")

    total = len(atual) or 1
    top = {p: sorted((x for x in produtos.values() if x["plataforma"] == p), key=lambda x: (-x["quantidade"], -x["prejuizo"]))[:5]
           for p in PLATAFORMAS}
    _imagens([x for t in top.values() for x in t])
    return {
        "dias": dias, "inicio": ini.isoformat(), "fim": fim_dia.isoformat(),
        "total": len(atual),
        "total_anterior": len(anterior),
        "dinheiro": _dinheiro(atual),
        "dinheiro_anterior": _dinheiro(anterior),
        "quebrados": quebrados(atual),
        "por_logistica": por_logistica(atual, full := logistica.mapa()),
        "logistica_total": contar_logistica(atual, full),
        "a_caminho": a_caminho_por_plataforma(atual),
        "serie": [{"dia": d.isoformat(), **{k: round(v, 2) for k, v in p.items()}} for d, p in serie.items()],
        "por_plataforma": {k: {"devolucoes": len(v), **_dinheiro(v)} for k, v in por_plataforma.items()},
        "status": dict(Counter(l["status"] for l in atual)),
        "motivos": [{"motivo": m, "quantidade": q, "pct": round(100 * q / total, 1)} for m, q in motivos.most_common()],
        "produtos": {p: [{**x, "pct": round(100 * x["quantidade"] / (len(por_plataforma[p]) or 1), 1)} for x in t] for p, t in top.items()},
        "mediacoes": {**{k: mediacoes.get(k, 0) for k in ("ganha", "perdida", "parcial", "em_andamento")},
                      "recuperado": _dinheiro(atual)["recuperado"],
                      "abertas_por": {k: origens.get(k, 0) for k in ("vendedor", "comprador", "plataforma", "desconhecido", "sem_info")},
                      "atuacao": {k: atuacoes.get(k, 0) for k in ("atuou", "nao_atuou", "sem_info")},
                      "por_plataforma": {p: {k: n.get(k, 0) for k in ("ganha", "perdida", "parcial", "em_andamento")}
                                         for p, n in mediacoes_plataforma.items()}},
    }




CARENCIA_FECHAMENTO_DIAS = 7  # depois do dia 12 ainda chegam estornos e conferências daquele ciclo


def _calcular_mes(chave: str, todas: list[dict], faturas: dict) -> dict:
    ini, fim = fatura_ml.ciclo(chave)
    do_ciclo = [l for l in todas if ini <= l["aberta_em"].date() <= fim]
    valores = defaultdict(float)
    sem_custo = 0
    pedidos_contados = set()
    cobrar = []
    for l in do_ciclo:
        # ML vem da fatura; estas, do repasse do pedido. O repasse é do pedido: duas devoluções do mesmo pedido
        # (uma cancelada, outra aceita) carregam o mesmo valor e só contam uma vez.
        if l["plataforma"] in ("shopee", "tiktok") and (l["plataforma"], l["pedido"]) not in pedidos_contados:
            pedidos_contados.add((l["plataforma"], l["pedido"]))
            valores[f"frete_{l['plataforma']}"] += l["custo_plataforma"] or 0
        origem, valor = perda(l)
        if origem and valor is None:
            sem_custo += 1
        elif origem:
            valores[f"quebrado_{origem}"] += valor
        if a_cobrar(l):
            cobrar.append({"plataforma": l["plataforma"], "pedido": l["pedido"], "aberta_em": l["aberta_em"].date().isoformat(),
                           "motivo": l["motivo_plataforma"], "reembolso": l["valor_reembolso"], "custo": valor})
        valores["garantia"] += _em_garantia(l)
    ml = faturas.get(chave, {"cobrado": 0.0, "estornado": 0.0, "liquido": 0.0, "por_tipo": []})
    df = devolucao_facil.taxa(ini, fim)
    taxa_df = (df or {}).get("taxa_total") or 0.0
    total = (ml["liquido"] + taxa_df + valores["frete_shopee"] + valores["frete_tiktok"]
             + valores["quebrado_bancada"] + valores["quebrado_motivo"] + valores["quebrado_sem_retorno"])
    return {
        "fatura": chave, "inicio": ini.isoformat(), "fim": fim.isoformat(), "aberto": fim >= _agora().date(),
        "frete_ml": ml, "fatura_lida": chave in faturas,
        "devolucao_facil": df, "taxa_devolucao_facil": round(taxa_df, 2),
        **{k: round(valores[k], 2) for k in ("frete_shopee", "frete_tiktok", "quebrado_bancada", "quebrado_motivo",
                                             "quebrado_sem_retorno", "garantia")},
        "a_cobrar": sorted(cobrar, key=lambda c: c["aberta_em"]),
        "sem_custo": sem_custo, "total": round(total, 2), "total_com_garantia": round(total + valores["garantia"], 2),
        "devolucoes": {p: sum(1 for l in do_ciclo if l["plataforma"] == p) for p in PLATAFORMAS},
    }


def fechar_mes(chave: str) -> dict:
    """Recalcula o ciclo com o que está na base agora e regrava o fechamento (fim da releitura pesada)."""
    mes = _calcular_mes(chave, linhas(), fatura_ml.por_fatura())
    fechamento.gravar(chave, mes)
    return {"total": mes["total"], "frete_ml": mes["frete_ml"]["liquido"]}


def mensal(meses: int = 3) -> dict:
    """Quanto as devoluções custaram por ciclo da fatura do ML (dia 13 ao 12). Frete do ML = o que está na fatura;
    frete da Shopee = o que a plataforma informa na devolução; quebrado = conferência da bancada quando houve,
    senão estimado pelo motivo (custo do produto). Devolução entra no ciclo pela data de abertura.
    Ciclo fechado há mais de CARENCIA_FECHAMENTO_DIAS vira fechamento gravado e é lido de lá (não recalcula)."""
    hoje = _agora().date()
    chaves, d = [], hoje
    for _ in range(meses):
        chaves.append(fatura_ml.chave_do_dia(d))
        d = fatura_ml.ciclo(chaves[-1])[0].replace(day=1)
    saida, todas, faturas = [], None, None
    for chave in reversed(chaves):
        if gravado := fechamento.ler(chave):
            saida.append({**gravado, "fechado": True})
            continue
        if todas is None:  # só lê a base se algum mês precisar ser calculado
            todas, faturas = linhas(), fatura_ml.por_fatura()
        mes = _calcular_mes(chave, todas, faturas)
        pode_fechar = mes["fatura_lida"] and mes["devolucao_facil"] is not None and (hoje - fatura_ml.ciclo(chave)[1]).days > CARENCIA_FECHAMENTO_DIAS
        if pode_fechar:
            fechamento.gravar(chave, mes)
        saida.append({**mes, "fechado": pode_fechar})
    return {"meses": saida}
