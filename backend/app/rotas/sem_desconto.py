"""Rotas da aba Sem Promoção para Shopee e TikTok (o ML fica em rotas/mercado_livre.py)."""
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.rotas.comum import Route
from app.sem_desconto import sem_desconto


async def canal_sem_desconto(request: Request):
    """GET /api/{shopee|tiktok}/sem-desconto[?forcar=1] — anúncios ativos fora de qualquer desconto."""
    canal = request.url.path.split("/")[2]
    try:
        return JSONResponse(sem_desconto(canal, forcar=request.query_params.get("forcar") == "1"))
    except Exception as e:
        return JSONResponse({"erro": str(e)}, status_code=502)


rotas = [
    Route("/api/shopee/sem-desconto", canal_sem_desconto, methods=["GET"]),
    Route("/api/tiktok/sem-desconto", canal_sem_desconto, methods=["GET"]),
]
