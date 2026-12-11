# Correções da Auditoria de Estoque — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nenhuma escrita de estoque acontece sem aprovação explícita do operador, com exatamente o número que ele viu — garantido no servidor, não só na tela.

**Architecture:** Guardas no backend (recusa de estados inválidos, reserva atômica do item antes de falar com a Olist, proteção contra repetição, timeout tratado como "incerto" com releitura), um bloqueio de origem para POST/DELETE sem PIN, e ajustes nas confirmações do frontend para mostrarem o número que será gravado.

**Tech Stack:** FastAPI/Starlette + SQLAlchemy/SQLite (backend/app), pytest (backend/tests), React 18 + TS (frontend/src).

**Spec:** `docs/auditoria-estoque-2026-12-11.md` (achados C1–C4, I1–I9, Menor, Pendências). O dono pediu "corrige tudo".

## Global Constraints
- Toda escrita de estoque (Olist E/S/B, ML available_quantity, Central movimentar) só a partir de ação humana com confirmação que mostra o número que será gravado; o número postado = o número mostrado.
- Sem PIN/login (decisão do dono 11/12). A proteção do servidor não pode exigir senha nem cadastro de dispositivo.
- Quantidades de estoque são inteiras ≥ 0; fração é recusada (front e servidor), nunca arredondada calada.
- Recusas novas devolvem HTTP 409 (estado) ou 400 (entrada) com `{"erro": "<mensagem em português para o operador>"}`; o front mostra a mensagem.
- Testes backend: `cd backend && python -m pytest tests/<arquivo> -q`. `tests/test_central_devolucoes.py` já tem 6 falhas pré-existentes (iguais na main) — não contam como regressão, mas nenhuma nova.
- Testes nunca chamam Olist/ML de verdade: monkeypatch em `OlistAPI.atualizar_estoque` / `obter_estoque` / `central.olist.servico.movimentar`.
- Frontend: `npx tsc --noEmit` + `npm run build`; navegador local com Olist desconectada; confirms abertos só para ler o texto e cancelados.
- Rota criada/removida de propósito: `python -m tests.test_rotas_registradas` regenera o retrato.
- Coluna nova em model exige entrada em `_garantir_colunas_sqlite()` (senão produção dá 500).
- Nunca tocar produção.

## Review Focus
- Duas abas/dois aparelhos na mesma baixa/desfazer/vincular/lançar: exatamente uma escrita na Olist; a outra recebe 409 claro.
- Olist demora > timeout mas aplica: o sistema não diz "falhou" sem reler o saldo; retentativa do operador não duplica.
- Item "não enviar", "em espera", com falta ou kit dentro de "Baixar TODOS": nunca baixado; o confirm lista exatamente o que vai descer.
- Requisição POST vinda de outra página/site (sem o cabeçalho do NVS ou com Origin de fora): recusada; webhooks ML/Shopee e o script monitor_estoque continuam funcionando.
- Mesma NF subida duas vezes: a segunda é recusada (409) a menos que o operador force conscientemente.

---

### Task 1: Guardas da baixa/balanço/kit/vínculo/desfazer no inbound (C1 servidor, C3, I1, I3, I8 servidor, Menor kit/encerrado/fração/excluir)
**Files:** Modify `backend/app/rotas/inbound.py`, `backend/app/rotas/comum.py` (se o helper de reserva atômica morar lá), `backend/app/models.py` + `_garantir_colunas_sqlite()` só se precisar de coluna; Test: `backend/tests/test_guardas_estoque_inbound.py` (novo).
**Interfaces — Produces:**
- `_aplicar_baixa_item(...)` devolve `{"status": "pulado", "motivo": "nao_enviar"|"em_espera"|"tem_falta"|"kit"}` para esses itens (não chama Olist).
- Reserva atômica: `UPDATE item_embale SET baixa_aplicada=2 WHERE id=:id AND baixa_aplicada=0` (2 = "em andamento"); rowcount≠1 → 409 "Já está sendo baixado ou já foi baixado"; falha da Olist → volta para 0; sucesso → 1. Mesmo padrão (estado intermediário) em `desfazer` e `vincular`.
- Revisão expõe por item `ja_segurado: number` (o que a NF já segurou) e `quantidade_baixada: number`.
- Baixa sem override desce `planejado − ja_segurado`; o valor que a rota usará vai no campo `quantidade_a_baixar` da revisão (o front mostra esse no confirm).
**Tests (nomes e asserções):**
- `test_balancear_item_ja_baixado_recusa_409` — item baixa_aplicada=1 → 409, Olist não chamada.
- `test_baixa_em_massa_pula_nao_enviar_em_espera_falta_kit` — 4 itens + 1 normal → só o normal chama `atualizar_estoque`; resposta lista os 4 como pulados com motivo.
- `test_baixa_concorrente_so_uma_escrita` — duas chamadas de `_aplicar_baixa_item` no mesmo item (threads, Olist mock com sleep) → `atualizar_estoque` chamado 1 vez; a outra 409.
- `test_baixa_desconta_o_que_nf_ja_segurou` — FULL 20, quantidade_baixada 10 (reserva NF, baixa_aplicada=0) → S de 10.
- `test_vincular_kit_recusa_transferencia` — item de kit já baixado → 409 sem chamar Olist.
- `test_baixar_kit_inbound_encerrado_recusa`, `test_quantidade_full_fracao_recusa_400`, `test_balanco_kit_componente_invalido_nao_lanca_nenhum` (valida todos antes de lançar), `test_excluir_inbound_com_reserva_ou_baixa_recusa_409`, `test_desfazer_concorrente_so_uma_escrita`.
- [ ] Escrever os testes acima; rodar → falham.
- [ ] Implementar; rodar → passam; rodar `tests/test_desfazer_item_full.py tests/test_full_reduzido_nf.py tests/test_aprovacao_full.py tests/test_reenvio_inbound_com_progresso.py` → sem regressão.
- [ ] Commit `fix(estoque): guardas da baixa, balanço, kit, vínculo e desfazer no servidor`.

### Task 2: Entrada de NF e vínculos (I2, I4, I9)
**Files:** Modify `backend/app/rotas/comum.py` (`_calcular_reserva_inbound`), `backend/app/rotas/olist.py` (subida de NF ~694-781, deletar vínculo ~1027-1048); Test: `backend/tests/test_guardas_estoque_nf.py`.
**Interfaces — Produces:** subida de NF aceita `forcar: bool` (default false); 409 `{"erro": "...", "ja_enviados": [item_ids]}` quando todos os itens já têm `estoque_olist_atualizado_em`. Deletar vínculo só apaga a memória (nenhuma chamada de estoque).
**Tests:** `test_reserva_nf_pula_item_nao_enviar`, `test_subir_nf_repetida_recusa_409`, `test_subir_nf_repetida_com_forcar_aceita`, `test_deletar_vinculo_nao_mexe_na_olist`.
- [ ] TDD como na Task 1. Commit `fix(estoque): NF não sobe duas vezes e apagar vínculo não mexe na Olist`.

### Task 3: Rede incerta e Central de Devoluções (I6, I7, I5, conferência concorrente)
**Files:** Modify `backend/app/integracoes/olist.py` (`atualizar_estoque` ~997-1052), `backend/app/central/conferencia/servico.py` (~373-410), `backend/app/central/retirada_full.py` (~91-93), `backend/app/central/olist/client.py`/`servico.py` se preciso, `backend/app/rotas/inbound.py` (baixar-kit ~1970-2025 grava componentes feitos); Test: `backend/tests/test_rede_incerta_estoque.py`.
**Interfaces — Produces:**
- `atualizar_estoque` em erro não-HTTP (timeout/conexão): relê `obter_estoque(usar_cache=False)`; se o saldo bate com o esperado → sucesso; senão devolve resultado "incerto" que as rotas transformam em 409 `{"erro": "A Olist não respondeu a tempo. Confira o saldo na Olist antes de repetir.", "incerto": true}` e NÃO marcam como falha retentável silenciosa.
- Central: `except (RuntimeError, httpx.HTTPError)` grava `feitos`/`estoque_resultado` antes de sair; `lancar_estoque` com reserva atômica (`estoque_lancado_em` / estado intermediário) contra 2 cliques.
- Baixa de kit grava componentes concluídos no item; nova tentativa pula esses e o confirm do front lista só os que faltam (campo `componentes_feitos` na revisão).
**Tests:** `test_timeout_olist_aplicado_relido_conta_como_sucesso`, `test_timeout_olist_nao_aplicado_vira_incerto_409`, `test_conferencia_timeout_grava_feitos_e_nao_repete`, `test_retirada_full_timeout_grava_resultado`, `test_lancar_estoque_concorrente_so_uma_vez`, `test_retentativa_kit_pula_componentes_feitos`.
- [ ] TDD. Rodar também `tests/test_central_devolucoes.py` (6 falhas pré-existentes, nenhuma nova). Commit `fix(estoque): rede incerta não duplica lançamento`.

### Task 4: Bloqueio de origem sem PIN (C4)
**Files:** Modify `backend/app/seguranca.py` (middleware), `backend/app/main.py` se preciso, `frontend/src/App.tsx` (wrapper de `window.fetch` ~434), `frontend/src/services/api.ts` (axios), `backend/monitor_estoque.py` (`_req`); Test: `backend/tests/test_seguranca.py` (acrescentar).
**Interfaces — Produces:** para todo método ≠ GET/HEAD/OPTIONS em `/api/*`: exigir cabeçalho `X-NVS: 1` E (`Origin` ausente ou igual ao host da requisição / localhost:5173 em dev; `Sec-Fetch-Site` ausente ou `same-origin`/`none`). Falha → 403 `{"erro": "Requisição recusada: origem desconhecida"}`. Isentos (lista explícita): `POST /api/ml/notificacoes`, `GET|POST /api/shopee/webhook`, callbacks OAuth. O front envia `X-NVS: 1` em todo fetch/axios; `monitor_estoque.py` também.
**Tests:** `test_post_sem_cabecalho_nvs_recusa_403`, `test_post_com_origin_de_fora_recusa_403`, `test_post_com_cabecalho_e_mesma_origem_passa`, `test_webhook_ml_isento`, `test_get_nao_exige_cabecalho`.
- [ ] TDD backend. Frontend: wrapper + axios + Central (verificar que `src/central/shared/api.ts` passa pelo wrapper ou adicionar o cabeçalho lá). Navegador: telas principais salvam normalmente (uma ação local inofensiva, ex.: editar nome de inbound de teste). Commit `fix(seguranca): POST só das telas do NVS, sem PIN`.

### Task 5: Confirmações do frontend mostram o número gravado (C1 front, C2, I8 front, I5 front, Menor front, pendências da Separação)
**Files:** Modify `frontend/src/components/separacao/useSeparacaoFull.ts`, `SeparacaoFull.tsx`, `CartaoItem.tsx`, `FolhasAcoes.tsx`; `frontend/src/components/HistoricoFull.tsx`; `frontend/src/App.tsx` (~583-602 confirmarCandidatoInbound, ~3650 botão "É esse", ~1401 balanço NF); `frontend/src/components/AnunciosMercadoLivre.tsx` (~1165); `frontend/src/central/...Veredito.tsx` (~59-66,141) e `RetiradaFullModal.tsx` (~40); backend: rota GET de prévia do desfazer em `inbound.py` (~2117-2143) devolvendo `movs`; duplicar ML (`mercado_livre.py` ~2692) expõe o estoque que será copiado para o confirm; `backend/app/rotas/embalagens.py` (~96-155) com `threading.Lock` no processamento de baixas; `backend/app/jobs.py` (~22-46) não encerra inbound com reserva parcial pendente.
**Interfaces — Consumes:** Task 1 (`quantidade_a_baixar`, `ja_segurado`, `quantidade_baixada`, `pulado`), Task 3 (`componentes_feitos`, `incerto`), Task 2 (`forcar`, 409 de NF repetida).
- [ ] "Baixar TODOS": confirm lista "SKU: qtd" só dos elegíveis (exclui não enviar/em espera/falta/kit), envia `somente_ids`; servidor (Task 1) também pula.
- [ ] "É esse (já baixado)": oculto quando `baixa_aplicada===1 && ja_vinculado`; nos demais casos confirm "vai DEVOLVER N ao produto A e BAIXAR N do produto B" com N = `quantidade_baixada`.
- [ ] Trocar vínculo na Separação: confirm usa `quantidade_baixada`; kit → mensagem de recusa do servidor.
- [ ] Baixa: confirm mostra `quantidade_a_baixar` (e "já segurado pela NF: X" quando >0).
- [ ] Desfazer: busca prévia (GET) e mostra os movimentos no confirm.
- [ ] Kit: só inteiros (`inteiroNaoNegativo`); retentativa lista só componentes que faltam.
- [ ] "Voltar pra separação"/HistoricoFull e balanço da NF: recusar fração (sem arredondar calado).
- [ ] ML estoque: inteiro validado (sem `parseInt` silencioso).
- [ ] Veredito (Central): lista de lançamentos mostra SKU e quantidade.
- [ ] RetiradaFullModal: campo não abre selecionado; Enter do leitor com valor não numérico/fora do esperado não envia.
- [ ] Duplicar anúncio ML: confirm mostra o estoque que será copiado.
- [ ] Botão Baixar: `onKeyDown` com `e.repeat` → `preventDefault`; `salvarQtdFull` com trava síncrona (`emVoo`).
- [ ] Resposta `incerto` da Olist: tela mostra o aviso "confira a Olist antes de repetir" (tom aviso), sem botão de repetir imediato.
- [ ] tsc + build + navegador (confirms lidos e cancelados). Commit(s) `fix(estoque): confirmações mostram o número que será gravado`.
