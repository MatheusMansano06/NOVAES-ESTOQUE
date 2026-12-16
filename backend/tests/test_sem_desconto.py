from app import sem_desconto as sd


def test_fora_do_desconto_tira_quem_esta_em_campanha_e_poe_estoque_primeiro():
    ativos = [
        {"id": "1", "nome": "B", "estoque": 0},
        {"id": "2", "nome": "A", "estoque": 5},
        {"id": "3", "nome": "C", "estoque": 9},
        {"id": "4", "nome": "D", "estoque": None},
    ]
    assert [a["id"] for a in sd.fora_do_desconto(ativos, {"3"})] == ["2", "1", "4"]


def test_cache_nao_repete_consulta_e_forcar_refaz(monkeypatch):
    chamadas = []
    monkeypatch.setitem(sd._FONTES, "shopee", lambda: chamadas.append(1) or {
        "ativos": [{"id": "1", "nome": "X", "estoque": 2}], "com": set(), "campanhas": 0})
    sd._cache.clear()
    d = sd.sem_desconto("shopee")
    sd.sem_desconto("shopee")
    assert len(chamadas) == 1 and d["total_ativos"] == 1 and len(d["itens"]) == 1
    sd.sem_desconto("shopee", forcar=True)
    assert len(chamadas) == 2
