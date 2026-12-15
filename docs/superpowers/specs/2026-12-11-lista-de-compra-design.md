# Lista de Compra (nova) — design

## Por quê
O Rafael só descobre que um produto está acabando ao fazer a projeção de envio Full
ou quando a Olist já mostra estoque zerado. Em 10/12 a Lista de Compra foi construída
no sistema do Júlio (nvs-wms-v2, `GET /api/financeiro-ml/lista-compra`, spec lá em
`docs/superpowers/specs/2026-12-10-lista-de-compra-design.md`). O dono quer a mesma
ideia aqui, com os **mesmos números**, e a Lista de Compra antiga deste projeto sai.

## O que o dono pediu (10/12 e 11/12)
- Conta do Rafael: vendas 30 dias somadas nas 3 plataformas × 3 (prazo de fatura).
- Estoque Galpão + Full; segmentar por categoria (Olist; sem categoria lá, ML).
- Prioridade por curva ABC.
- Última compra (fornecedor, quantidade, custo) como principal + compras anteriores
  (de notas fiscais deste projeto).
- Visual em cards: produto no card, informações na lateral, moderno e nítido — não planilha.
- Fonte das vendas: **o sistema do Júlio** (escolha B do dono).
- Botão próprio: **4º cartão no Hub** "LISTA DE COMPRA" + aba na barra de topo.

## Decisões
- **Dados:** o backend daqui busca a lista pronta no WMS
  (`{WMS_URL}/api/financeiro-ml/lista-compra`, `Authorization: Bearer
  FINANCEIRO_SHARED_READ_TOKEN` — mesma conexão do B.I.), guarda cópia em memória por
  10 min e entrega à tela. Nenhuma conta refeita aqui. Botão "Atualizar" pede `fresh`.
- **WMS fora / sem token:** a tela mostra a última lista boa com a hora dela e um aviso
  claro; sem nenhuma lista, estado vazio explicando o motivo.
- **Somente leitura:** a tela não escreve estoque nem nada em lugar nenhum.
- **Tela (linguagem do Hub, `frontend/src/ui/`):** cards agrupados por categoria e
  ordenados por curva A→B→C e faturamento; no card: foto, nome, SKU, selo da curva;
  na lateral: **"Comprar N"** em destaque, vendas 30d (por canal), estoque Galpão /
  Full ML / Full Shopee / em conferência, cobertura em dias, última compra (fornecedor,
  qtd, custo, data) e anteriores recolhidas. Filtros: curva, categoria, "só o que
  precisa comprar", busca por SKU/nome. Avisos dos campos `incompleto`,
  `compras_disponivel=false` e `fontes` (hora de cada leitura).
- **Antiga sai:** remover a página/rota/nav da Lista de Compra atual
  (`frontend/src/components/ListaCompra.tsx`, endpoints dela em
  `backend/app/rotas/compras.py` que só ela usa — conferir outros consumidores antes),
  regenerando o retrato de rotas.
- **Hub:** 4º cartão "LISTA DE COMPRA" com ícone de linha; o desenho do papel abre 4
  cartões (layout 2×2 ou linha de 4 conforme a largura).

## Não-objetivos
- Mudar o cálculo (fica no WMS). Gerar pedido de compra / mandar para fornecedor.

## Dependência externa
- `NOVAES_AGENTES_API_KEY` no serviço nvs-wms-v2 (pendente, só o dono grava): sem ela
  o WMS devolve `compras_disponivel=false` e as compras passadas não aparecem.

## Abordagens
- **Proxy da lista pronta do WMS** — escolhida: números idênticos, pouco código.
- Puxar só vendas do WMS e calcular aqui — duplica regra, números podem divergir.
- Pedidos da Olist copiados aqui (opção A) — descartada pelo dono.

## Revisão do visual (11/12, dono: "está feio", escolheu B)
- A tela sai da casca antiga (menu escuro + barra de topo): abre em **tela cheia no
  estilo da capa (Hub NVS)** — mesmo fundo, tipografia, cartões e movimento do Hub —
  como um aplicativo à parte. Botão discreto "voltar" ao Hub.
- Não recriar o layout atual com outra cor: composição nova. Dados, rota e regras
  ficam iguais (nada muda no backend).

## Revisão de 14/12/2026

- **Última compra e conferência:** quando o WMS responde `compras_disponivel: false`, `/api/lista-compra` completa as linhas com as notas daqui (Entrada de Produtos) e refaz `comprar = max(0, necessidade - estoque.total - em_conferencia)`.
- **Em conferência:** só conta item em quarentena que ainda não subiu para a Olist (`estoque_olist_atualizado_em` vazio). O que já subiu está no saldo do Galpão.
- **A caminho do Full ML:** `GET /api/lista-compra/a-caminho`, cópia de 30 min. É só observação no cartão e nunca entra na conta.
