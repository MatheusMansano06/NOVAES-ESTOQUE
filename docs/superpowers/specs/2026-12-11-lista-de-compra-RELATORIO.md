# Lista de Compra (nova) — relatório de implementação

Branch: `worktree-agent-af0b5a4a741f5a0f5`, base `9100416` (claude/separacao-full-redesign).
O worktree nasceu em `3d3c857` (main); foi alinhado com `git reset --hard 9100416` antes de qualquer mudança.
O spec só existia sem commit no checkout principal e foi lido de lá.

## Commits
- `e719475` feat(compras): Lista de Compra vem pronta do WMS (proxy com cópia de 10 min)
- `0156b27` feat(compras): tela nova da Lista de Compra em cards
- `88dd3ca` feat(hub): 4º cartão "Lista de Compra"

## Arquivos
Backend
- `backend/app/rotas/compras.py`: `GET /api/lista-compra` vira o proxy do WMS (`{WMS_URL}/api/financeiro-ml/lista-compra?fresh=`,
  Bearer `FINANCEIRO_SHARED_READ_TOKEN`, httpx com timeout de 60 s). A cópia fica 10 min em memória. Com `?fresh=1` (também aceita `true`/`sim`) a cópia é ignorada.
  Se o WMS falhar, a rota devolve a última lista boa com `desatualizada: true` e um `erro` em PT. Sem lista guardada, devolve 503. Sem token, 503
  "Conexão com o sistema do Júlio não configurada". Uma resposta fora do formato (sem `linhas` em lista) conta como falha e não entra na cópia.
  Um lock serializa os pedidos ao WMS. O token não é logado nem devolvido.
  Saíram `atualizar-estoque`, `vincular-estoque-olist`, `parados` e `parados/iniciar`.
- `backend/app/utils/saldo_olist.py` (novo): a atualização em segundo plano do snapshot de saldo da Olist saiu de compras.py e veio para cá,
  junto com `saldos(db)`.
- `backend/monitor_estoque.py`: `saldos_olist()` lia `/api/lista-compra` antiga (campos `tem_estoque_olist` e `estoque_organico`).
  Agora lê o snapshot direto do banco via `saldo_olist.saldos`, que continua disparando o refresh quando o snapshot está velho (>12h).
- `backend/app/utils/lista_compra.py`: sai `calcular_lista_compra` e as funções ABC/prioridade que só ela usava. Ficam
  `registrar_snapshot_vendas`, `_snapshots_por_item` e `_velocidade_anuncio`, usadas pelo Radar Full e pelas rotas do ML.
- `backend/tests/test_lista_compra_wms.py` (novo, 7 testes): sucesso (o token vai no header e não aparece na resposta), cópia,
  fresh, falha com cópia, falha sem cópia, formato inválido, sem token.
- `backend/tests/fixtures/rotas_api.json`: retrato regenerado (4 rotas a menos).

Frontend
- `frontend/src/components/compras/ListaCompraNova.tsx` + `.css` (novos): cards no visual de `src/ui/`, agrupados por categoria.
  Usa `fetch` com `API_ORIGIN`, passando pelo wrapper do App (cookie + 401).
- `frontend/src/App.tsx`: import novo, item "Lista de Compra" (ícone `cart`) no menu lateral e página `lista-compra` com o componente novo.
- `frontend/src/components/AppShell.tsx`: ícone `cart`.
- `frontend/src/components/ListaCompra.tsx`: removido.
- `frontend/src/components/PlataformaSelecao.tsx`: sai o atalho `lista-compra` e o `IconeLista`. O componente já não é renderizado: o App só importa o tipo dele.
- `frontend/src/components/HubNVS.tsx/.css`: `DestinoHub` ganha `'lista-compra'` e um 4º cartão com ícone de carrinho em linha.
  A grade fica com 4 em linha acima de 1099 px, 2×2 entre 720 e 1099 px (cartão 228 px de altura) e em coluna abaixo de 720 px.
  As animações do Hub não mudaram. O App já chama `onAbrir` → `abrirDoHub` → `setPagina(destino)`, então o destino novo não pediu ligação extra.

## Decisões que tomei
- A rota nova ficou no mesmo caminho `/api/lista-compra`, no lugar da antiga, porque ela não tinha outro consumidor HTTP além da tela e do monitor, e o monitor foi migrado.
- O monitor de estoque dependia da rota antiga. Para ele não quebrar, o snapshot de saldo da Olist continua existindo e é lido direto do banco.
- Os métodos de integração `olist.listar_ativos_com_estoque_zero` e `shopee.listar_pausados_sem_estoque` ficaram sem uso (só os `parados` chamavam).
  Não os apaguei porque são capacidade de integração. Dá para remover depois.
- "Só o que precisa comprar" vem ligado por padrão.
- Grupos de categoria seguem a ordem do WMS: a categoria do produto mais importante aparece primeiro, e "Sem categoria" fica por último.
  O seletor de categoria fica em ordem alfabética.
- Cores da curva: A em azul (info), B em amarelo (aviso), C em neutro. Os cards com Comprar > 0 levam uma barra azul à esquerda.
- As abas de curva mostram "Todas / A / B / C", com o rótulo "Curva" ao lado, para caber em 375 px. A barra de filtros só fica fixa no topo com o container ≥ 640 px.
- O RadarFull mantém o botão que abre a Lista de Compra, mas o tooltip dele ("mesma inteligência") ficou impreciso e não foi alterado.
- Formatos lidos do WMS local (`nvs-wms-v2-main/backend/financeiro_ml/lista_compra.py`): `canais` = `{"Mercado Livre": n, "Shopee": n, "TikTok": n}`.
  As compras seguem o formato de `agentes.compras_por_sku`: fornecedor, nf_numero, data_emissao, quantidade, custo_unitario.
  A tela também aceita variações, como canal em objeto, `qtd`, `custo` e `data`.

## Verificação
- `python -m pytest tests/test_lista_compra_wms.py tests/test_rotas_registradas.py tests/test_compras_por_sku.py -q` → 15 passed.
- Suíte backend inteira `python -m pytest tests -q` → 187 passed. Não há venv no worktree; os testes rodaram no Python 3.14 do sistema.
- `import monitor_estoque, app.utils.saldo_olist, app.utils.radar_full` → ok.
- `npx tsc --noEmit` → exit 0 (conferido com `rtk proxy`). `npm run build` → built, só com o aviso de chunk > 500 kB, que é anterior a esta mudança.
- Checagem visual num harness temporário (já removido), com o fetch mockado e o Vite na porta 5181:
  - lista a 1100 e 1366 px;
  - lista a 375 px, sem overflow horizontal;
  - estados desatualizada, compras indisponíveis e erro 503;
  - Hub a 1366 (4 em linha), 900 (2×2) e 375 (coluna).
  - Console sem erros.
- Não houve nenhuma chamada real ao WMS nem à produção. As portas 5173 e 8000 não foram tocadas.

## Pendências
- `NOVAES_AGENTES_API_KEY` no nvs-wms-v2 (só o dono grava). Sem ela, `compras_disponivel=false` e a tela mostra o aviso.
- `FINANCEIRO_SHARED_READ_TOKEN` precisa estar no Railway deste serviço. O B.I. já usa, então deve estar lá.
