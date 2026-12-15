"""Status de promoção por anúncio do Mercado Livre: transições, candidatas e rotina horária."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.agentes import ENVIOS_EM_PARALELO, TIPOS_QUE_NAO_SAO_PROMOCAO, _buscar_promocoes_ml, _tem_promocao
from app.integracoes.mercado_livre import ml
from app.models import MercadoLivreItemCache, MLPromocaoStatus
from database import SessionLocal

CAMPOS_CANDIDATA = ("id", "type", "name", "start_date", "finish_date", "price", "original_price",
                    "suggested_discounted_price", "min_discounted_price", "max_discounted_price",
                    "meli_percentage")


_rodando = threading.Lock()  # uma verificação em massa por vez (agendada ou manual)


def _lista(resposta: Any) -> List[dict]:
    itens = resposta if isinstance(resposta, list) else (resposta or {}).get("results") or []
    return [p for p in itens if isinstance(p, dict)]


def _validas(resposta: Any) -> List[dict]:
    return [p for p in _lista(resposta) if _tem_promocao([p])]


# Cupom vem como "candidate", mas não se aplica por anúncio: no ML aparece com cadeado.
TIPOS_NAO_APLICAVEIS = {"SELLER_COUPON_CAMPAIGN"}


def candidatas(resposta: Any) -> List[dict]:
    """Só as campanhas que dá para aplicar neste anúncio."""
    return [{campo: p.get(campo) for campo in CAMPOS_CANDIDATA}
            for p in _lista(resposta)
            if str(p.get("status") or "").lower() == "candidate"
            and str(p.get("type") or "").upper() not in TIPOS_QUE_NAO_SAO_PROMOCAO | TIPOS_NAO_APLICAVEIS]


def registrar(db, item_id: str, resposta: Optional[Any], agora: datetime) -> MLPromocaoStatus:
    """Aplica as transições. Sem resposta não é o mesmo que sem promoção: mantém o estado e grava o erro."""
    status = db.get(MLPromocaoStatus, item_id)
    if status is None:
        status = MLPromocaoStatus(item_id=item_id, tem_promocao=False, verificado_em=None)
        db.add(status)
    if resposta is None:
        status.erro = "sem resposta do Mercado Livre"
    else:
        validas = _validas(resposta)
        if validas:
            status.sem_promocao_desde = None
            p = validas[0]
            status.ultima_promocao = f"{p.get('name') or p.get('id') or '?'} ({str(p.get('type') or '?').upper()})"
        elif status.sem_promocao_desde is None:
            status.sem_promocao_desde = agora
        status.tem_promocao = bool(validas)
        status.promocoes_json = json.dumps(_lista(resposta), ensure_ascii=False)
        status.verificado_em = agora
        status.erro = None
    db.commit()
    return status


def verificar_todos() -> Dict[str, Any]:
    if not _rodando.acquire(blocking=False):
        return {"verificados": 0, "sem_promocao": 0, "erros": ["verificação já em andamento"]}
    try:
        return _verificar_todos()
    finally:
        _rodando.release()


def _verificar_todos() -> Dict[str, Any]:
    token = ml.get_access_token()
    if not token:
        return {"verificados": 0, "sem_promocao": 0, "erros": ["mercado_livre: sem autorização"]}
    db = SessionLocal()
    try:
        ids = [i for (i,) in db.query(MercadoLivreItemCache.item_id).filter(MercadoLivreItemCache.status == "active")]
        with ThreadPoolExecutor(max_workers=ENVIOS_EM_PARALELO) as grupo:
            respostas = list(grupo.map(lambda mlb: _buscar_promocoes_ml(mlb, token), ids))
        agora = datetime.utcnow()
        sem_resposta = sem_promocao = 0
        for mlb, resposta in respostas:
            s = registrar(db, mlb, resposta, agora)
            sem_resposta += resposta is None
            sem_promocao += not s.tem_promocao
        erros = [f"mercado_livre: {sem_resposta} anúncio(s) sem resposta"] if sem_resposta else []
        return {"verificados": len(ids), "sem_promocao": sem_promocao, "erros": erros}
    finally:
        db.close()


def verificar_item(item_id: str) -> Optional[MLPromocaoStatus]:
    token = ml.get_access_token()
    if not token:
        return None
    mlb, resposta = _buscar_promocoes_ml(item_id, token)
    db = SessionLocal()
    try:
        s = registrar(db, mlb, resposta, datetime.utcnow())
        db.refresh(s)
        db.expunge(s)
        return s
    finally:
        db.close()
