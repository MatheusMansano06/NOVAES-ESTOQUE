# Sem Promoção ML — Plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Criar uma aba que lista todos os anúncios ML ativos sem promoção, há quanto tempo estão assim e as campanhas candidatas de cada um, com preço, margem e o botão Aplicar.

**Architecture:** Uma rotina horária consulta `/seller-promotions/items/{id}` de cada anúncio ativo, reaproveitando `agentes._buscar_promocoes_ml` e `agentes._tem_promocao`, e grava o resultado na tabela `ml_promocao_status`. A rota de leitura usa só a tabela e o cache. A tela calcula a margem por preço, para que um preço editado recalcule na hora.

**Tech Stack:** FastAPI/Starlette `Route` (via `app.rotas.comum`), SQLAlchemy/SQLite, APScheduler, React + TS.

**Spec:** `docs/superpowers/specs/2026-12-15-sem-promocao-ml-design.md`

## Global Constraints
- "Tem promoção" = algum item com status `started`/`pending` e tipo ≠ `PRICE_DISCOUNT`. Usar a regra de `agentes._tem_promocao`, sem copiá-la.
- Anúncio sem resposta do ML **nunca** vira "sem promoção": mantém o status anterior e grava `erro`.
- Não aplicar promoção automaticamente e não usar `PUT /items` para preço.
- Coluna ou tabela nova precisa funcionar no SQLite de produção (create_all para a tabela nova).
- Trabalhar na branch `claude/sem-promocao-ml`, criada a partir de `main`. **Não** commitar `Evidencias.tsx` nem `estilo.css`, que vêm da branch anterior.

## Review Focus
1. Uma consulta que falha, depois de o anúncio ter estado com promoção, não pode zerar o "sem desde" nem marcar o anúncio como "sem". Coberto em Task 1.
2. Anúncio que volta a ficar sem promoção deve receber um `sem_promocao_desde` novo, e não reaproveitar o antigo. Coberto em Task 1.
3. Anúncio que saiu de `active` (pausado) deve sumir da lista, mesmo que a linha antiga ainda exista. Coberto em Task 2.
4. SKU sem custo oficial: mostrar a margem como "—", e não um valor com custo 0 que parece lucro. Coberto em Task 3.
5. Inscrição rejeitada pelo ML (erro 400): a linha continua na lista e o erro aparece. Coberto em Task 3.

---

### Task 1: Status por anúncio (modelo + regra + rotina)

**Files:**
- Modify: `backend/app/models.py` (nova classe ao fim)
- Create: `backend/app/promocao_ml.py`
- Modify: `backend/app/jobs.py` (registrar job)
- Test: `backend/tests/test_promocao_ml.py`

**Interfaces:**
- Produces:
  - `MLPromocaoStatus` (`__tablename__ = "ml_promocao_status"`): `item_id: str PK`, `tem_promocao: bool`, `promocoes_json: Text`, `sem_promocao_desde: DateTime|None`, `ultima_promocao: String(255)|None` ("Nome (TIPO)"), `verificado_em: DateTime`, `erro: Text|None`.
  - `promocao_ml.registrar(db, item_id: str, resposta: Any|None, agora: datetime) -> MLPromocaoStatus`: aplica as transições.
  - `promocao_ml.candidatas(resposta) -> list[dict]`: devolve só os itens com status `candidate`, com as chaves `id, type, name, finish_date, price, original_price, suggested_discounted_price, min_discounted_price, max_discounted_price, meli_percentage`.
  - `promocao_ml.verificar_todos() -> dict {verificados:int, sem_promocao:int, erros:list[str]}`: percorre os anúncios `active` de `MercadoLivreItemCache` com 8 em paralelo, usando `agentes._buscar_promocoes_ml(mlb, token)`. Sem token, devolve `erros=["mercado_livre: sem autorização"]` e não grava nada.
  - `promocao_ml.verificar_item(item_id: str) -> MLPromocaoStatus|None`.

- [ ] **Step 1: Testes que falham**, com um banco de teste como os fixtures de `test_agentes.py`:
  - `test_primeira_vez_sem_promocao_marca_desde`: com `registrar(db,"MLBX",[],t0)`, espera `tem_promocao is False` e `sem_promocao_desde == t0`.
  - `test_com_promocao_limpa_desde_e_guarda_ultima`: com a resposta `[{"status":"started","type":"SMART","name":"Aumente"}]`, espera `tem_promocao`, `sem_promocao_desde is None` e `ultima_promocao == "Aumente (SMART)"`.
  - `test_saiu_da_promocao_reinicia_desde`: `started@t0`, depois `[]@t1`, espera `desde == t1`. Em seguida `[]@t2`, e `desde` continua `t1`.
  - `test_sem_resposta_mantem_estado`: `started@t0`, depois `None@t1`, espera `tem_promocao` ainda `True`, `erro` preenchido e `verificado_em == t0`.
  - `test_desconto_proprio_nao_conta`: com `[{"status":"started","type":"PRICE_DISCOUNT"}]`, espera `tem_promocao is False`.
  - `test_candidatas_filtra_status`: só os itens `candidate` voltam.
  - `test_verificar_todos_so_ativos`: usar monkeypatch em `ml.get_access_token` e `ml._get_raw`, como `test_so_consulta_anuncios_ativos`.
- [ ] **Step 2:** Rodar `cd backend && python -m pytest tests/test_promocao_ml.py -q` e conferir que FALHA (import).
- [ ] **Step 3:** Implementar o modelo e `promocao_ml.py`. Sucesso grava `erro=None` e `verificado_em=agora`.
- [ ] **Step 4:** Rodar o mesmo comando e conferir que PASSA. Depois rodar `python -m pytest tests/test_agentes.py -q`, que deve continuar passando.
- [ ] **Step 5:** Registrar o job no `jobs.py`, junto dos outros:
  - condição: `os.getenv("ML_SEM_PROMOCAO", "1") == "1"`;
  - `'interval', minutes=60, next_run_time=agora+5min, id='ml_sem_promocao', max_instances=1, coalesce=True, misfire_grace_time=3600`.
- [ ] **Step 6:** Commit `feat(promocao): status de promoção por anúncio ML, verificado de hora em hora`.

### Task 2: Rotas

**Files:**
- Modify: `backend/app/rotas/mercado_livre.py`
- Modify: `backend/tests/fixtures/rotas_api.json` (regenerar)
- Test: `backend/tests/test_promocao_ml.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `GET /api/ml/sem-promocao`, que devolve:
    - `{verificado_em: iso|None, total_ativos: int, itens: [...]}`;
    - cada item: `{item_id, titulo, sku, thumbnail, permalink, preco_cheio, sem_promocao_desde, ultima_promocao, erro, tarifa_pct, tarifa_fixo, frete_custo, custo: float|None, candidatas: [...candidatas()]}`.
    - Só entram as linhas `tem_promocao=False` cujo item está `active` no cache, ordenadas por `sem_promocao_desde` ascendente.
    - `custo` vem de `CustoProduto.produto_chave == sku`, e é `None` se não houver.
    - `preco_cheio = preco_original or preco`.
  - `POST /api/ml/sem-promocao/verificar`: dispara `verificar_todos` numa thread e responde `{"ok": true}` na hora.
  - `POST /api/ml/promocoes/itens/{id}/inscrever` (já existe): se der certo, chama também `promocao_ml.verificar_item(id)`.

- [ ] **Step 1: Testes que falham** (TestClient do `app.main`):
  - `test_lista_so_sem_promocao_e_ativos`: três linhas (sem promo e ativo, sem promo e pausado, com promo). Só a primeira volta.
  - `test_custo_ausente_vem_none`.
  - `test_ordem_mais_antigo_primeiro`.
- [ ] **Step 2:** Rodar `python -m pytest tests/test_promocao_ml.py -q` e conferir que FALHA (404).
- [ ] **Step 3:** Implementar as rotas com `Route` de `app.rotas.comum`.
- [ ] **Step 4:** Rodar `python -m pytest tests/test_promocao_ml.py -q` e conferir que PASSA. Depois rodar `python -m tests.test_rotas_registradas` para regenerar o retrato e `python -m pytest tests -q`, que deve passar inteiro.
- [ ] **Step 5:** Commit `feat(promocao): rota dos anúncios ML sem promoção`.

### Task 3: Tela

**Files:**
- Create: `frontend/src/components/SemPromocaoML.tsx`
- Modify: `frontend/src/App.tsx`:
  - incluir `'sem-promocao-ml'` em `Pagina`;
  - criar o bloco `renderComShell('Sem Promoção ML', 'Anúncios ativos fora de qualquer campanha — escolha a melhor e aplique.', <SemPromocaoML onTotal={setTotalSemPromo} />)`;
  - criar o item `{ key: 'sem-promo', label: 'Sem Promoção ML', icon: 'tag'?, badge: totalSemPromo }` em `navGroups`, usando um ícone que já exista no AppShell.

**Interfaces:**
- Consumes: Task 2 e `POST /api/ml/promocoes/itens/{id}/inscrever {promotion_id, promotion_type, deal_price?}`.
- Produces: `margem(preco, item, bonus) = preco − (preco*tarifa_pct/100 + tarifa_fixo) − frete_custo − custo − preco*imposto/100 + bonus`.
  - `imposto` vem de `localStorage 'nvs_imposto_pct'` (padrão 9).
  - `bonus = original_price*meli_percentage/100`.
  - Se `custo == null`, a margem é `null` e aparece "—".

- [ ] **Step 1:** Montar a tela seguindo a maquete do spec:
  - duas abas: "Com campanha disponível" (`candidatas.length>0`) e "Nenhuma campanha disponível";
  - cabeçalho com total, "verificado há X" e "Verificar agora" (chama o POST e recarrega em 30 s);
  - linha expansível com as candidatas ordenadas pela maior margem; margem < 0 em vermelho;
  - nos tipos de `PROMO_TIPOS_COM_PRECO` (exportar de `AnunciosMercadoLivre.tsx` em vez de duplicar), o input de preço vem com o sugerido e é limitado ao intervalo mín/máx.
  - **Aplicar** dá POST. Se der certo, remove a linha. Se der erro, mostra a mensagem na própria linha e a linha continua.
- [ ] **Step 2:** Rodar `cd frontend && npm run build`. Precisa passar sem erros de TS e deve ser conferido com `rtk proxy` (lição do tsc mascarado).
- [ ] **Step 3:** Abrir no navegador (dev server), conferir a lista com dados reais, o badge e um erro de aplicação. **Não** aplicar promoção real sem o OK do usuário.
- [ ] **Step 4:** Commit `feat(promocao): aba Sem Promoção ML com campanhas e margem`.
