# Auditoria de estoque — 11/12/2026

**Pergunta do dono:** alguma coisa muda estoque (Olist, Mercado Livre, ML Full, Shopee, TikTok ou o banco local que alimenta esses números) sem o operador aprovar, ou com um número diferente do que ele viu/digitou?

Auditoria só de leitura do código na branch `claude/separacao-full-redesign` (commit `85ba5f4`). Nada foi executado contra a Olist, o ML ou o Railway.

---

## Resumo em linguagem simples

**Boa notícia: nada mexe no estoque da Olist, do ML, da Shopee ou do TikTok sozinho.** Não existe job agendado, webhook, retentativa em segundo plano ou tarefa de inicialização que escreva estoque nessas plataformas. Os webhooks do ML e da Shopee só gravam um registro. Os únicos automáticos (classe C) mexem em dado local:
- a baixa de **embalagens** por venda (estoque de caixas/inserts, que não alimenta marketplace nenhum);
- o **encerramento automático** de inbound vencido (de hora em hora). Ele não escreve estoque, mas muda o que a subida de NF segura e trava baixa/desfazer daquele inbound.

**Má notícia: há 4 problemas críticos.** Em todos, um clique do operador escreve na Olist um número que ele **não viu**, ou escreve onde ele não esperava:

1. **"Baixar TODOS pendentes na Olist"** (tela Gerenciar → Inbound) baixa também os itens marcados como **"não enviar"** e **"em espera"**, os que estão com falta e os kits ainda não detectados. A confirmação não mostra nenhuma quantidade.
2. Na **entrada de NF**, o botão **"É esse (já baixado)"** de um candidato do inbound diz que "não segura de novo". Na prática, se o item estava ligado a outro produto da Olist, ele **devolve o estoque ao produto antigo e tira do novo**, sem confirmação nenhuma.
3. O **balanço ("Faltou peça")** não recusa um item que já foi baixado. Com dois aparelhos, ou com a tela de um operador desatualizada, um segundo balanço deixa a Olist com o valor contado **sem descontar o FULL**. O saldo fica inflado pela quantidade que foi pro Full, e a tela mostra um número diferente do real.
4. **Todas as rotas que escrevem estoque podem ser chamadas por qualquer pessoa na internet** que tenha o endereço do app: sem login e sem PIN, por decisão sua. Ou seja, "aprovação do operador" hoje só vale dentro da tela, não no servidor.

Também há 9 problemas importantes, quase todos de **clique duplo, retentativa ou falha no meio do caminho que pode lançar duas vezes**.

---

## Tabela de todos os caminhos que escrevem estoque

Classes: **A** = clique na tela com confirmação que mostra o número · **B** = clique sem confirmação, ou com número que o operador não vê · **C** = automático · **D** = rota que dá pra chamar sem tela nenhuma (anônimo = operador).
**Todas as rotas abaixo também são D**, porque o servidor não exige identificação (ver Crítico 4). A coluna "Classe" mostra o gatilho normal pela tela.

| # | Onde (rota → função) | Escreve em | Classe | Quem dispara | Confirmação? | Número postado = mostrado? | Veredito |
|---|---|---|---|---|---|---|---|
| 1 | `POST /api/embaldes/{id}/itens/{item}/baixa` → `_aplicar_baixa_item` (inbound.py:1134, 990) | Olist (saída S) | A | Operador, botão "Baixar na Olist" / Enter | Sim, "Baixar N un." | Sim, mas ignora o que a NF já segurou (Imp. 1) | RISCO |
| 2 | `POST /api/embaldes/{id}/confirmar-baixa` (inbound.py:1061) | Olist (S, vários itens) | **B** | Operador, "Baixar TODOS pendentes" no Gerenciar (GestaoInbound.tsx:1249) | Sim, mas **sem números** | **Não** | **RISCO CRÍTICO** |
| 3 | `POST .../balancear` (inbound.py:1434) | Olist (balanço B absoluto + S) | A | Operador, folha "Faltou peça" | Folha mostra "Olist vira X, desconta Y" | Sim, se o item ainda não foi baixado | **RISCO CRÍTICO** |
| 4 | `POST .../balancear-kit` (inbound.py:1743) | Olist (B + S por componente) | A | Operador, folha de kit | Campos digitados na folha | Sim; fração recusada no servidor | OK (Menor) |
| 5 | `POST .../baixar-kit` (inbound.py:1951) | Olist (S por componente) | A | Operador, "Baixar componentes" | Sim, com lista de qtd | Sim, mas a retentativa repete os componentes que já desceram | RISCO |
| 6a | `POST .../vincular` pela Separação (useSeparacaoFull.ts:715) | Olist (E no antigo + S no novo, se já baixado) | A | Operador, trocar vínculo | Sim, mostra `quantidade_full` | **Não**: posta `quantidade_baixada` | RISCO |
| 6b | `POST .../vincular` pela Entrada de NF (App.tsx:583, 3650) | Olist (E + S) | **B** | Operador, "É esse (já baixado)" | **Nenhuma** | **Não** (rótulo diz que nada acontece) | **RISCO CRÍTICO** |
| 7 | `POST .../desfazer` (inbound.py:2099) | Olist (E/S inverso, calculado pelo log) | **B** | Operador, "Desfazer baixa" | Sim, mas **sem números** | Não mostrado | RISCO |
| 8a | `POST /api/olist/atualizar-estoque` tipo E (olist.py:694) + reserva do inbound (comum.py:214) | Olist (E) + banco local (marca inbound como segurado/baixado) | A | Operador, subida da NF | Sim, com atual/NF/segura/sobe | Sim (calculado 2× com a mesma regra) | RISCO (sem trava de repetição; segura item "não enviar") |
| 8b | Mesma rota com `estoque_real` (balanço da NF) | Olist (B absoluto) | A | Operador, balanço da NF | Sim | Sim; "1.527" vira 2 e aparece no confirm | OK (Menor) |
| 9 | `POST /api/olist/vinculos/deletar` (olist.py:1010) | Olist (**S** de tudo que já subiu por aquele vínculo) | **D** (o botão sumiu da tela, App.tsx:671 não é chamado) | Qualquer chamada direta | Texto antigo dizia só "não será mais sugerido" | Não mostrado | RISCO |
| 10 | `POST /api/central/conferencia/{id}/lancar-estoque` → `lancar_estoque` (conferencia/servico.py:365) | Olist (E/S por depósito, kit por componente) | A/B | Operador, Central de Devoluções | Sim, mas a lista não mostra qtd nem SKU | Qtd = soma dos itens da devolução (não exibida no confirm) | RISCO (falha no meio pode repetir) |
| 11 | `POST /api/central/retirada-full/{codigo}/entrada` → `dar_entrada` (retirada_full.py:81) | Olist (E no depósito vendável) | A | Operador, bipe + quantidade | Botão explícito, sem diálogo | Sim (inteiro 1–999) | OK (Menor) |
| 12 | `POST /api/ml/anuncios/{id}/estoque` → `atualizar_quantidade` (mercado_livre.py:2290) | ML `available_quantity` (absoluto; Full bloqueado) | A | Operador, edição inline em Anúncios ML | Campo digitado + ✓/Enter | `parseInt("1.5")` = 1 | OK (Menor) |
| 13 | `POST /api/ml/anuncios/{id}/duplicar` (mercado_livre.py:2630) | ML (anúncio novo **pausado** com o estoque copiado) | A | Operador | Sim, sem qtd | Qtd copiada não aparece | OK (Menor) |
| 14 | `POST .../quantidade-full` (inbound.py:1344) — "Vai pro FULL" | Banco local (define a próxima baixa) | A | Operador | Campo digitado | Sim na Separação; arredonda calado no "Voltar pra separação" | OK (Menor) |
| 15 | `POST .../em-espera`, `.../nao-enviar` | Banco local (o que entra na baixa) | A | Operador | Sim (excluir) | n/a | OK; a baixa em massa ignora esses estados (Crítico 1) |
| 16 | Job `encerrar_inbounds_vencidos` (jobs.py:22, de hora em hora) | Banco local (status do inbound) | **C** | Automático | — | — | OK; informativo |
| 17 | Job `processar_baixas_embalagem` após cada sync do ML (jobs.py:209) + `POST /api/embalagens/processar-baixas` | Banco local (embalagens) | **C** | Automático | — | — | OK por desenho (Menor: corrida) |
| 18 | `POST /api/embalagens/compra`, `/ajuste` | Banco local (embalagens) | A | Operador | — | Sim | OK |
| 19 | `POST /api/confirmar-estoque`, `/api/registrar-divergencia` (notas_fiscais.py:609, 676) | Banco local (`quantidade_confirmada`) | A | Operador | — | Não alimenta a Olist (a subida usa `quantidade_nf`) | OK; informativo |

**Shopee e TikTok:** não existe nenhuma escrita de estoque (o único POST de produto da Shopee é `update_item` de NCM). **ML Full:** só leitura (`/inventories/.../stock/fulfillment`). **Webhooks** (`/api/ml/notificacoes`, `/api/shopee/webhook`): só registram e respondem 200.

**Contagem:** A = 12 · B = 4 (2, 6b, 7, e 10 em parte) · C = 2 (só banco local, nenhum na plataforma) · D só (sem tela) = 1 (`vinculos/deletar`). Além disso, todos os ~17 caminhos de escrita estão abertos como D.

---

## Achados

### Crítico

**C1 — "Baixar TODOS pendentes" baixa itens excluídos, em espera, com falta e kits, sem mostrar números**
- `backend/app/rotas/inbound.py:1085-1095`: o loop percorre `embale.itens` inteiro. A revisão esconde os "não enviar" (inbound.py:789), mas a baixa não.
- `inbound.py:996-1004`: `_aplicar_baixa_item` só checa `baixa_aplicada` e pedido pendente. Não checa `nao_enviar`, `em_espera`, `tem_falta`, nem se é kit.
- `frontend/src/components/separacao/useSeparacaoFull.ts:541`: a confirmação diz só "Confirmar a baixa EM MASSA…?".
- **Cenário:** o item X foi excluído da separação ("não vai pro FULL") e o Y está em espera porque o balanço achou 3 de 10. O operador abre Gerenciar → Inbound e clica "Baixar TODOS". A Olist recebe saída de 10 do X (que fica na prateleira) e de 10 do Y (que só tinha 3, então a Olist vai a −7 ou recusa). Um kit não detectado recebe saída direto no produto-kit.
- **Menor correção:** em `_aplicar_baixa_item`, devolver `status: "pulado"` para `nao_enviar == 1` ou `em_espera == 1`. Em `confirmar_baixa_embale`, exigir `somente_ids` e o front mandar só os itens visíveis, sem falta e não-kit, com a lista "SKU: qtd" no confirm. O mais simples é **remover o botão de massa** (a Separação nova já faz item por item).

**C2 — "É esse (já baixado)" na entrada de NF transfere baixa entre produtos sem confirmar**
- `frontend/src/App.tsx:3650-3663` (botão) → `App.tsx:583-602` (`confirmarCandidatoInbound`, sem `confirm`) → `inbound.py:1217-1259` (estorno E no produto antigo + S no novo).
- Os candidatos vêm por semelhança de título e incluem itens já baixados ligados a outro produto (`inbound.py:82-125`).
- **Cenário:** Copo Fumê já foi baixado (20 un). Ao subir a NF do Copo Cristal, o sistema sugere o item Fumê "parecido". O operador clica "É esse (já baixado)" achando que só confirma. A Olist recebe +20 no Fumê e −20 no Cristal, e o texto da tela diz "não segura de novo".
- **Menor correção:** não mostrar o botão (ou desabilitá-lo) quando `c.baixa_aplicada === 1 && c.ja_vinculado`. No mínimo, `window.confirm` com "vai DEVOLVER N ao produto A e BAIXAR N do produto B", igual à Separação (useSeparacaoFull.ts:721).

**C3 — Balanço de item já baixado deixa a Olist inflada pelo FULL**
- `inbound.py:1434-1556`: não existe `if item.baixa_aplicada == 1: recusa`, ao contrário do balanço de kit (inbound.py:1771). O balanço grava B = real (absoluto) e depois `_aplicar_baixa_item` responde `ja_baixado` sem descontar o FULL.
- Resposta (inbound.py:1561, 1603): diz "Olist: X → real−FULL", mas a Olist fica em **real**.
- **Cenário:** dois operadores (ou duas abas) no mesmo inbound. A tela só se atualiza a cada 20–30 s. A baixa o item (FULL 20). B, com a tela antiga, faz "Faltou peça" e digita 35. A Olist fica com 35 em vez de 15, ou seja, 20 unidades fantasmas e risco de vender sem ter.
- **Menor correção:** copiar a guarda da linha 1771 para o começo de `balancear_item_embale` (409 "já baixado: desfaça antes").

**C4 — Rotas de estoque abertas para qualquer um na internet**
- `backend/app/seguranca.py:196-211`: sem cookie, a requisição vira operador anônimo. `main.py:47-53`: o CORS não protege POST "simples", e `request.json()` lê o corpo mesmo com `text/plain`, então até uma página de terceiros aberta no navegador de alguém consegue disparar.
- Rotas que escrevem estoque e respondem a anônimo: `POST /api/embaldes/{id}/confirmar-baixa`, `…/itens/{item}/baixa`, `…/balancear`, `…/balancear-kit`, `…/baixar-kit`, `…/vincular`, `…/desfazer`, `…/quantidade-full`, `…/em-espera`, `…/nao-enviar`, `POST /api/olist/atualizar-estoque` (aceita `tipo` S/B do cliente), `POST /api/olist/vinculos/deletar`, `POST /api/central/conferencia/{id}/lancar-estoque`, `POST /api/central/retirada-full/{codigo}/entrada`, `POST /api/ml/anuncios/{id}/estoque`, `POST /api/ml/anuncios/{id}/duplicar`, `POST /api/embalagens/compra|ajuste|processar-baixas`, `DELETE /api/embaldes/{id}`.
- Isso foi **decisão sua** (11/12, sem PIN). O registro aqui é para ficar claro que a garantia "só com aprovação do operador" vale na tela, não no servidor.
- **Menor correção que respeita o "sem PIN":** exigir um cabeçalho fixo `X-NVS: 1` em todo POST/DELETE de `/api/*` (bloqueia o disparo por outra página, porque obriga preflight de CORS) e um token de dispositivo em variável de ambiente, gravado uma vez por navegador (ou allowlist de IP do escritório) só para as rotas da lista acima.

### Importante

**I1 — Baixa ignora a parte que a NF já segurou (desconta duas vezes)**
- A reserva da NF grava `quantidade_baixada` parcial com `baixa_aplicada=0` (comum.py:286-290). Depois, `_aplicar_baixa_item` dá saída do FULL **inteiro** e sobrescreve `quantidade_baixada` (inbound.py:1013-1017, 1044-1045). A revisão nem mostra o que já foi segurado (inbound.py:688-768).
- **Cenário:** FULL 20, NF chega com 10 → segura 10 e sobe 0. Na separação, "Baixar 20". A Olist perde 10 a mais do que deveria.
- **Correção:** em `_aplicar_baixa_item` sem override, baixar `planejado − quantidade_baixada` e mostrar isso no confirm (expor `ja_segurado` na revisão).

**I2 — Subida de NF segura unidades para item "não enviar"**
- `comum.py:243-257` (`_calcular_reserva_inbound`) não pula `nao_enviar`, ao contrário de `_itens_full_reduzidos` (comum.py:320).
- **Cenário:** um item excluído do FULL ainda "segura" a NF. As unidades nunca entram na Olist, e o item ainda pode ficar marcado como baixado.
- **Correção:** acrescentar `or (it.nao_enviar or 0) == 1` no `continue` da linha 248.

**I3 — Clique duplo ou dois aparelhos podem baixar duas vezes (sem trava no servidor)**
- `inbound.py:996` lê `baixa_aplicada` e só grava depois da chamada à Olist (1033-1046). Cada rota roda em thread própria (comum.py:28), sem lock. O mesmo vale para `desfazer` (2117→2134), `vincular` (1222→1232) e `lancar_estoque` (conferencia/servico.py:373→406).
- A tela tem trava (`emVoo`), mas ela só vale dentro da mesma aba.
- **Correção:** reservar o item de forma atômica antes de falar com a Olist: `UPDATE item_embale SET baixa_aplicada=2 WHERE id=? AND baixa_aplicada=0`, conferir se mexeu em uma linha, e voltar para 0 se a Olist falhar.

**I4 — Subida de NF não tem proteção contra repetição**
- `rotas/olist.py:694-781` não checa `estoque_olist_atualizado_em` do item. Se a mesma NF for enviada de novo (tela que não recarregou, clique em outra aba), a entrada E cai em dobro.
- **Correção:** recusar com 409 quando todos os `item_ids` já têm `estoque_olist_atualizado_em`, a não ser que venha `forcar: true`.

**I5 — Retentativa da baixa de kit repete os componentes que já desceram**
- `inbound.py:2024-2025`: em falha parcial dá rollback e não grava quais componentes foram. O front (useSeparacaoFull.ts:223-229) reenvia **todos**, e o confirm lista todos de novo. Zerar o que já desceu também não resolve, porque qtd 0 é "inválido" (inbound.py:1989) e o item nunca conclui.
- **Correção:** gravar os componentes com sucesso no item (como `lancar_estoque` faz com `feitos`) e pular esses na próxima tentativa.

**I6 — Falha de rede no meio da Central faz lançar de novo**
- `central/conferencia/servico.py:410` e `central/retirada_full.py:93` só capturam `RuntimeError`. Um timeout do `httpx` (`central/olist/client.py:44`) escapa, o `Sessao.begin()` desfaz tudo e `estoque_resultado`/`feitos` não são gravados. No clique seguinte, os movimentos já feitos se repetem.
- **Correção:** `except (RuntimeError, httpx.HTTPError)` nos dois pontos.

**I7 — Timeout da Olist vira "falhou", e o operador tenta de novo**
- `integracoes/olist.py:1029-1052`: timeout de 15 s ou conexão cortada depois que a Olist já aplicou → `False` → tela de erro → novo clique → E/S em dobro. Balanço (B) não sofre, porque é absoluto.
- **Correção:** em erro que não seja HTTP, reler o saldo (`obter_estoque(usar_cache=False)`) e comparar com o esperado antes de dizer que falhou. Ou devolver "resultado incerto, confira a Olist antes de repetir".

**I8 — Trocar vínculo pela Separação mostra uma quantidade e transfere outra**
- O confirm usa `quantidade_full` (useSeparacaoFull.ts:720-724), mas o servidor transfere `quantidade_baixada` (inbound.py:1221). Os dois diferem quando a baixa foi declarada, veio de reserva da NF, ou o FULL foi mudado. Em kit, o estorno E vai no **produto-kit**, não nos componentes.
- **Correção:** mostrar `it.quantidade_baixada` no confirm (expor na revisão) e recusar a transferência automática para item de kit.

**I9 — Apagar vínculo salvo tira estoque da Olist (rota viva, botão morto)**
- `rotas/olist.py:1027-1048` dá saída S da soma de tudo que já subiu por aquele vínculo. O confirm antigo (App.tsx:672) diz só "não será mais sugerido". O botão não é mais renderizado, mas a rota responde a anônimo.
- **Correção:** apagar só a memória de vínculo, sem mexer na Olist. Estorno, se fizer falta, em botão separado com o número.

### Menor

- **Desfazer não mostra o que vai lançar** (useSeparacaoFull.ts:256; inbound.py:2129-2143): o cálculo vem dos últimos 20 logs. Mostrar `movs` numa prévia (GET) antes de confirmar.
- **Conferência da Central:** a lista de lançamentos não mostra quantidade nem SKU/componentes (Veredito.tsx:59-66, 141).
- **Balanço de kit com um componente inválido:** os outros já levaram B+S antes do 502, e nada é registrado no log. Um "Desfazer" depois não restaura esses componentes (inbound.py:1798-1830, 1925-1926). Validar todos antes de lançar qualquer um.
- **Baixa de kit aceita fração** (`Number()` em useSeparacaoFull.ts:226; servidor aceita float em inbound.py:1986). A fração aparece no confirm, mas destoa da regra "só inteiro".
- **"Voltar pra separação" arredonda calado** (useSeparacaoFull.ts:865-867; HistoricoFull.tsx:147-149): "1.527" vira 2. O servidor aceita fração em `quantidade-full` (inbound.py:1354). Usar `inteiroNaoNegativo` e recusar fração no servidor.
- **ML estoque:** `parseInt("1.5")` = 1 (AnunciosMercadoLivre.tsx:1165; `int()` em mercado_livre.py:2293). O valor absoluto também apaga vendas que entraram entre abrir e salvar.
- **Balanço da NF:** `Math.round(Number("1.527"))` = 2 (App.tsx:1401). Aparece no confirm, mas é fácil passar despercebido.
- **Retirada do Full:** o campo de quantidade abre selecionado (RetiradaFullModal.tsx:40). Bipar a próxima etiqueta com o modal aberto digita os números da etiqueta e o Enter do leitor envia (só passa se der ≤ 999, ex.: `ABCD00012` → 12).
- **Duplicar anúncio ML** copia o estoque do original sem mostrar (mercado_livre.py:2692-2703). O anúncio novo nasce pausado.
- **`baixar-kit` não checa inbound encerrado** (inbound.py:1970-1979), ao contrário das outras rotas.
- **Excluir inbound** (inbound.py:2556-2576) apaga os itens. Unidades seguradas pela NF ficam órfãs e o "Desfazer" deixa de ser possível.
- **Encerramento automático** (jobs.py:22-46): reserva parcial de NF em inbound vencido nunca entra na Olist nem é baixada.
- **Embalagens:** o job e o `POST /api/embalagens/processar-baixas` rodando juntos podem descontar duas vezes (embalagens.py:96-155, sem lock). Só estoque de embalagem.

---

## Pendências da revisão da Separação nova (frontend/src/components/separacao/)

| Pendência | Situação |
|---|---|
| parseInt exibido x parseFloat postado no balanço | **Fechada**: `inteiroNaoNegativo` na folha e no envio (FolhasAcoes.tsx:13, useSeparacaoFull.ts:296); servidor recusa fração (inbound.py:1457) |
| `salvarQuantidadeFull` sem arredondar | **Fechada** (useSeparacaoFull.ts:626). Os caminhos irmãos "Voltar pra separação" e Histórico FULL ainda arredondam calados (ver Menor) |
| Enter segurado em botão + confirm nativo / Enter com foco no botão Baixar | **Aberta**: o Enter armado no keyup cobre a página, mas com foco no botão o navegador clica no keydown e a repetição da tecla pode aceitar o confirm (SeparacaoFull.tsx:139). Baixa só uma vez (`emVoo`) e com o número do cartão. Correção: `onKeyDown` no botão com `if (e.repeat) e.preventDefault()` |
| Balanço de kit com `todos_ok:false` em tom de sucesso | **Fechada** (useSeparacaoFull.ts:375-383 usa 'erro') |
| `recarregarAposAcao` puxa `sepIndex` de volta | **Aberta, por desenho** (useSeparacaoFull.ts:512). Risco baixo: o Enter exige keydown+keyup no mesmo item, e o item puxado de volta já está baixado |
| `navegacaoTravada` não cobre desfazer/vincular/em-espera | **Aberta** (SeparacaoFull.tsx:118). Só navegação, sem efeito em estoque |
| `salvarQtdFull` sem trava síncrona contra 2º save | **Aberta** (sem `emVoo` em useSeparacaoFull.ts:623). Impacto baixo: valor absoluto, o último vence e a baixa fica travada por `fullMudando` |
| Rótulo "Salvando…" com campo só aberto | **Por desenho** (CartaoItem.tsx:27 trava a baixa enquanto edita). Sem risco de estoque |
| Balanço de kit aceita fração (`Number(realTxt)`) | **Parcial**: o front ainda aceita (useSeparacaoFull.ts:352), o servidor recusa (inbound.py:1798), mas os outros componentes já foram lançados (ver Menor) |

---

## Apêndice técnico

### Escritores de estoque nas integrações
- **Olist v3** `OlistAPI.atualizar_estoque` (integracoes/olist.py:997): `POST /estoque/{id}` com tipo E/S/B. Retenta **só em 429** (seguro: 429 não processa). Timeout/erro de rede → `False` (ver I7). Chamadores: inbound.py:1033, 1232, 1242, 1489, 1812, 1850, 1993, 2134; rotas/olist.py:744, 775, 1040.
- **Olist v3 Central** `central/olist/servico.movimentar` (servico.py:148): `POST /estoque/{id}` com depósito. Retenta só em 429 (client.py:42-48). Chamadores: conferencia/servico.py:406, retirada_full.py:91.
- **Olist `_reenviar_produto`** (olist.py:1216): PUT do cadastro. O bloco `estoque` leva só configuração (controlar/mínimo/máximo/localização), **não quantidade**. Não é escrita de saldo.
- **ML** `atualizar_quantidade` (mercado_livre.py:2290): PUT `/items/{id}` `available_quantity`; recusa Full e finalizado. `_request_json` **não retenta** (mercado_livre.py:1076-1108). `duplicar_anuncio` (2630) cria item pausado com estoque copiado.
- **Shopee / TikTok:** nenhuma escrita de estoque (Shopee: só `update_item` de NCM em shopee.py:424; TikTok: só decisões de devolução, central/tiktok/acoes.py). Aceitar devolução nas plataformas pode fazer a **própria plataforma** repor o Full. Isso é comportamento delas, fora deste código.

### Tarefas automáticas (jobs.py:333+ e central/agenda.py)
`check_estoque_minimo` (8h, só notifica) · `encerrar_inbounds_vencidos` (1 h, status local) · `ml_sync_catalogo` (10 min, espelha o ML no cache local + baixa de **embalagens**) · `agenda_central.rodar` (sincroniza devoluções/notas/pedidos/kits/BI: só leitura nas plataformas, grava no banco da Central) · `ml_sync_vendas` (espelho de vendas) · `monitor_estoque` (só GETs + `POST /api/ml/margens`, que é cálculo) · `_compactar_banco`, `_devolver_memoria` · thread `warm-vendas` no boot (leitura). **Nenhum chama `atualizar_estoque`, `movimentar` ou `atualizar_quantidade`.**

### Webhooks
`POST /api/ml/notificacoes` (rotas/mercado_livre.py:561): grava `MLNotificacao`, não processa. `GET|POST /api/shopee/webhook` (rotas/shopee.py:434): só `print`.

### Por que a trava da tela não basta
`emVoo` (useSeparacaoFull.ts) e `disabled` evitam o clique duplo **na mesma aba**. Duas abas, dois aparelhos ou uma chamada direta passam. Hoje só a conferência da Central (`estoque_lancado_em`, mas com corrida) e a baixa simples sequencial (`baixa_aplicada`) têm guarda no servidor. Balanço simples e subida de NF não têm guarda nenhuma.

### Ordem sugerida de correção (todas pequenas)
1. C3: uma guarda de 2 linhas em `balancear_item_embale`.
2. C2: esconder o botão "É esse (já baixado)" ou pôr `confirm` nele.
3. C1: pular `nao_enviar`/`em_espera` em `_aplicar_baixa_item` e remover ou restringir a baixa em massa.
4. I2 (uma condição) e I6 (um `except`).
5. I1, I3, I4, I5, I8, I9.
6. C4: cabeçalho `X-NVS` + token de dispositivo, se quiser fechar o servidor sem voltar ao PIN.
