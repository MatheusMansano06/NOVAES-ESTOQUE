"""Sem PIN (decisão do dono, adendo 2): sem cookie a API trata como operador anônimo "NVS" — nunca master.
Identidade só vem de sessão assinada; header ou cookie adulterado não dão identidade nem acesso de master."""
import json
import time
import uuid

import pytest
from starlette.testclient import TestClient

from app import seguranca
from app.main import app
from app.models import Operador
from database import SessionLocal


@pytest.fixture(autouse=True)
def _zerar_tentativas():
    seguranca._falhas.clear()
    yield
    seguranca._falhas.clear()


def _cliente():
    return TestClient(app)


def _entrar_master(c):
    return c.post("/api/sessao/entrar", json={"master": True, "pin": seguranca.PIN_MASTER})


def test_sem_sessao_entra_como_operador_anonimo_e_nao_master():
    c = _cliente()
    assert c.get("/api/embaldes?limit=1").status_code == 200
    sessao = c.get("/api/sessao").json()
    assert (sessao["role"], sessao["operadorNome"], sessao["operadorId"]) == ("operador", "NVS", None)
    assert c.post("/api/operadores", json={"nome": "Invasor"}).status_code == 403  # rota só-master


def test_header_master_forjado_nao_vira_master():
    c = _cliente()
    falso = {"x-operator-role": "master", "x-operator-name": "MASTER"}
    assert c.get("/api/sessao", headers=falso).json()["role"] == "operador"
    assert c.post("/api/operadores", json={"nome": "Invasor"}, headers=falso).status_code == 403


def test_cookie_master_adulterado_vale_como_anonimo():
    token = seguranca.criar_sessao(None, "MASTER", "master", validade=3600)
    dados, assinatura = token.rsplit(".", 1)
    c = _cliente()
    c.cookies.set(seguranca.COOKIE, dados + "." + assinatura[:-2] + "xx")
    assert c.get("/api/sessao").json()["operadorNome"] == "NVS"
    assert c.post("/api/operadores", json={"nome": "Invasor"}).status_code == 403


def test_cookie_antigo_com_trocar_pin_nao_trava_o_hub():
    """Cookie emitido antes do adendo 2 (operador com PIN inicial, trocar=True) segue valendo normalmente."""
    db = SessionLocal()
    try:
        operador = db.query(Operador).filter(Operador.ativo == 1).first()
        operador_id, nome = operador.id, operador.nome
    finally:
        db.close()
    dados = {"id": operador_id, "nome": nome, "papel": "operador", "trocar": True, "exp": time.time() + 3600}
    dados_b64 = seguranca._b64e(json.dumps(dados, separators=(",", ":")).encode())
    c = _cliente()
    c.cookies.set(seguranca.COOKIE, f"{dados_b64}.{seguranca._assinar(dados_b64)}")
    assert c.get("/api/operadores").status_code == 200
    assert c.get("/api/embaldes?limit=1").status_code == 200
    assert c.get("/api/sessao").json()["operadorNome"] == nome


def test_rotas_publicas_continuam_abertas():
    c = _cliente()
    assert c.get("/api/health").status_code == 200
    for metodo, caminho in [("POST", "/api/ml/notificacoes"), ("GET", "/api/ml/callback"),
                            ("POST", "/api/shopee/webhook"), ("GET", "/api/imagem-quadrada/ABC.jpg")]:
        assert seguranca.rota_publica(metodo, caminho), caminho
    assert not seguranca.rota_publica("GET", "/api/ml/notificacoes")  # lista interna


def test_sessao_master_dura_90_dias():
    c = _cliente()
    r = _entrar_master(c)
    assert r.status_code == 200
    assert "Max-Age=7776000" in r.headers["set-cookie"]
    sessao = seguranca.ler_sessao(c.cookies.get(seguranca.COOKIE))
    assert sessao["exp"] - time.time() > 89 * 86400


def test_login_master_grava_cookie_e_libera_api():
    c = _cliente()
    r = _entrar_master(c)
    assert r.status_code == 200 and r.json()["role"] == "master"
    assert seguranca.COOKIE in r.cookies
    assert c.get("/api/sessao").json()["role"] == "master"
    assert c.get("/api/embaldes?limit=1").status_code == 200
    c.post("/api/sessao/sair")
    c.cookies.clear()
    assert c.get("/api/sessao").json()["role"] == "operador"  # saiu: volta a ser o anônimo
    assert c.post("/api/operadores", json={"nome": "Invasor"}).status_code == 403


def test_pin_errado_nao_entra_e_forca_bruta_bloqueia():
    c = _cliente()
    for _ in range(5):
        assert c.post("/api/sessao/entrar", json={"master": True, "pin": "000000"}).status_code == 401
    assert _entrar_master(c).status_code == 429  # bloqueado mesmo com o PIN certo


@pytest.fixture
def operador_temp():
    db = SessionLocal()
    op = Operador(nome=f"teste-{uuid.uuid4().hex[:8]}", ativo=1)
    db.add(op)
    db.commit()
    oid = op.id
    db.close()
    yield oid
    db = SessionLocal()
    db.query(Operador).filter(Operador.id == oid).delete()
    db.commit()
    db.close()


def test_token_adulterado_ou_vencido_e_recusado():
    token = seguranca.criar_sessao(1, "Ana", "operador")
    assert seguranca.ler_sessao(token)["nome"] == "Ana"
    dados, assinatura = token.rsplit(".", 1)
    assert seguranca.ler_sessao(dados.replace("A", "B", 1) + "." + assinatura) is None
    assert seguranca.ler_sessao(token[:-2] + "xx") is None
    assert seguranca.ler_sessao(seguranca.criar_sessao(1, "Ana", "operador", validade=-1)) is None


def test_master_exclui_operador_e_sessao_dele_cai(operador_temp):
    op = _cliente()
    assert op.post("/api/sessao/entrar", json={"operador_id": operador_temp}).status_code == 200
    assert op.get("/api/sessao").status_code == 200
    assert op.delete(f"/api/operadores/{operador_temp}").status_code == 403  # operador não exclui

    m = _cliente()
    _entrar_master(m)
    assert m.delete(f"/api/operadores/{operador_temp}").status_code == 200
    assert operador_temp not in [o["id"] for o in m.get("/api/operadores").json()["operadores"]]
    assert op.get("/api/sessao").json()["operadorNome"] == "NVS"  # sessão dele caiu: virou anônimo
    assert op.post("/api/sessao/entrar", json={"operador_id": operador_temp}).status_code == 401


# --- Hub: operador escolhe o nome, sem PIN e sem sessão prévia ------------------
def test_operador_entra_sem_sessao_previa_e_dura_90_dias(operador_temp):
    c = _cliente()
    r = c.post("/api/sessao/entrar", json={"operador_id": operador_temp})
    assert r.status_code == 200
    sessao = seguranca.ler_sessao(c.cookies.get(seguranca.COOKIE))
    assert (sessao["papel"], sessao["id"]) == ("operador", operador_temp)
    assert sessao["exp"] - time.time() > 89 * 86400
    assert "Max-Age=7776000" in r.headers["set-cookie"]


def test_lista_operadores_abre_sem_cookie():
    r = _cliente().get("/api/operadores")
    assert r.status_code == 200 and "operadores" in r.json()
