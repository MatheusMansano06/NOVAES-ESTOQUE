# Aba "Sem Promoção ML" — desenho (15/12/2026)

## Por quê
São muitos anúncios e ninguém consegue conferir um a um se estão em promoção. Sem promoção, o
preço fica acima do mercado e o anúncio passa dias sem vender sem ninguém notar. Há vários
motivos para sair: a campanha acabou, o ML tirou o anúncio pela experiência de compra e ele
voltou sem promoção, entre outros.

## Objetivo
Uma aba que mostra de uma vez **todos os anúncios ativos sem promoção**, há quanto tempo estão
assim e, para cada um, **as campanhas disponíveis com o preço final e a margem**, para a equipe
escolher a melhor e aplicar ali mesmo.

**Fora do escopo:** aplicação automática (a equipe escolhe; e o ML pune automação agressiva),
Shopee e alteração de preço via `PUT /items`.
**Falha mesmo funcionando:** marcar como "sem promoção" um anúncio que não respondeu, ou dizer
"sem campanha" quando a consulta falhou.

## Caminhos considerados
- **A) Aba própria + rotina horária gravando o status. ← escolhido.** É a única opção que sabe
  há quanto tempo o anúncio está sem promoção e não depende do cache velho.
- B) Selo e filtro em Anúncios ML: depende do `sale_price` do cache, que fica velho quando a
  promoção acaba, ou de consulta ao vivo lenta.
- C) Nova visão dentro do painel Central de Promoção: fica escondida atrás de um botão, e a ideia
  é bater o olho todo dia.

## Como fica
**O que já existe e é reaproveitado:**
- `agentes.py`: a regra de "tem promoção" (status `started`/`pending`; `PRICE_DISCOUNT` próprio
  não conta) e a consulta `/seller-promotions/items/{id}` com nova tentativa.
- `ml.inscrever_em_promocao` e `POST /api/ml/promocoes/itens/{id}/inscrever`.
- `ml._tarifa_para`, a tabela de custos oficiais e o imposto % do localStorage (mesma margem de
  Anúncios ML).

**Backend**
- Tabela nova `ml_promocao_status`, uma linha por anúncio, com: `item_id`, `tem_promocao`,
  `promocoes_json` (a resposta do ML), `sem_promocao_desde`, `ultima_promocao` (nome/tipo da
  última vista ativa), `verificado_em` e `erro`. Ela entra no `_garantir_colunas_sqlite` / create_all.
- Rotina horária no `jobs.py`: percorre os anúncios `active` do cache, com 8 consultas em paralelo.
  - **Passou de "com" para "sem":** grava `sem_promocao_desde = agora`.
  - **Voltou a ter promoção:** limpa o campo.
  - **Não respondeu:** mantém o status anterior e grava `erro`. Nunca vira "sem promoção".
  - **Primeira rodada:** o "desde" é a hora da verificação, e a tela mostra "visto sem promoção
    desde".
- `GET /api/ml/sem-promocao` lê só a tabela (não chama o ML) e traz para cada anúncio sem promoção:
  - título, foto, SKU, preço cheio e o "desde"/última promoção;
  - as **campanhas candidatas** que vieram na mesma resposta (`status=candidate`), com preço
    sugerido/mín/máx e, para cada preço, a tarifa e o frete do cache, mais o custo oficial do SKU.
- Depois de aplicar, o anúncio é reconsultado na hora (rota de atualizar um item), sem esperar a
  rotina.

**Tela (página nova no grupo do Mercado Livre)**
```
Sem Promoção ML   42 anúncios · verificado há 12 min  [Verificar agora]
[ Com campanha disponível (35) ] [ Nenhuma campanha disponível (7) ]
┌───────────────────────────────────────────────────────────────┐
│ [foto] Kit 3 Potes Hermético  SKU KP-03  R$ 89,90  sem promoção há 3 dias │
│        última: "Aumente suas vendas" (acabou)                  ▼ │
│   Campanha              Preço final  Desc.   Margem            │
│   Aumente suas vendas   R$ 79,90     -11%    R$ 14,20 (18%) [Aplicar]│
│   Oferta do dia         [R$ 74,90]   -17%    R$  9,80 (13%) [Aplicar]│
└───────────────────────────────────────────────────────────────┘
```
- A lista é ordenada por mais tempo sem promoção.
- As campanhas são ordenadas pela maior margem.
- Margem negativa aparece em vermelho.
- Nas campanhas com preço (DEAL, DOD etc.), o preço vem preenchido com o sugerido e dá para editar.

## Fica a critério de quem constrói
Nome exato no menu, estilo (seguir o de Anúncios ML), e se a rotina roda já no deploy ou espera a
primeira hora cheia.
