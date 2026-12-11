# Hub NVS (tela inicial em órbita) — design

## Por quê
Tela inicial mais limpa e direta, conceito Apple: quase sem texto, fácil de
entender visualmente. Escolha de operador sai agora (vai ser refeita depois).
Uso só nos computadores da operação.

## Objetivos
- Some a tela de login (escolha de operador / acesso master).
- Some a tela de seleção de plataforma; entra o **Hub NVS**:
  - repouso: logo oficial NVS TECH no centro (cartão de vidro branco,
    "respirando"); ML, Shopee e TikTok em duas órbitas elípticas finas ao
    fundo, girando devagar (~40s/volta), pequenos, meio apagados, menores e
    desfocados quando passam atrás do logo. Decorativos, não clicáveis.
  - clique no logo: "explosão" < 1s — logo afunda, cartão branco expande até
    cobrir a tela, órbitas aceleram e se espalham pras bordas.
  - aberto: 3 cartões entram do centro em sequência com leve quique:
    **Devoluções** → `central-devolucoes`, **Entrada de Produtos** →
    `notas-fiscais`, **Separação FULL** → `full-operacoes`. Ícone + título.
  - "‹ NVS" no canto ou Esc volta pra órbita (animação reversa).
  - `prefers-reduced-motion`: só fade.
- Dentro de cada ferramenta o menu lateral mostra só as 3 opções + "‹ NVS".

## Não-objetivos
- Nova escolha de operador (fase futura).
- Excluir as outras telas: ficam no código, sem link (convenção dos
  Arquivados — backend intacto; cuidado com o cast `as Pagina`).

## Anti-objetivos
- Tirar a tranca da API: `/api/*` continua exigindo a sessão assinada.

## Restrições
- App público no Railway; `seguranca.py` é a única tranca.
- Sessão hoje dura 12h (`SESSION_TTL_SECONDS`).
- Logo oficial: `frontend/public/assets/nvs-tech-logo.jpeg`.

## Abordagens
- A. CSS puro — leve, zero dependência, mas molas menos "físicas".
- **B. Componente novo `HubNVS` com Motion (Framer Motion)** — escolhida pelo
  usuário: prioridade é ficar bonito e profissional; molas reais, animação
  reversa e `layoutId` (logo → página) valem os ~50KB.
- C. three.js — pesado, foge do visual limpo.

## Decidido
- Testa local primeiro; produção (em uso, dados no volume /data) só depois.
- Acesso: sem cookie válido, o Hub mostra só um campo de PIN master sobre a
  órbita; ao entrar, sessão master de **90 dias** naquele aparelho. Com cookie,
  abre direto na órbita.
- Ícones das plataformas e cartões desenhados em SVG inline.

## Fica pro construtor
- Ícones exatos dos 3 cartões; curvas/tempos finos das animações.
- Como a sessão de 90 dias é emitida (parâmetro `validade` já existe em
  `criar_sessao`; cookie `max_age` precisa acompanhar).

## Adendo (11/12) — escolha de operador no Hub
- Ao clicar num dos 3 cartões, o cartão abre a lista de operadores ativos
  (hoje: Nathan, Ricardo, Rafael, Luisa, Cristofer) — inicial + nome, estilo
  do Hub. Um toque entra na ferramenta identificado. Sem PIN de operador.
- Pergunta toda vez que escolhe uma ferramenta.
- Segurança: `POST /api/sessao/entrar {operador_id}` só aceita quem já tem
  sessão válida no cookie (aparelho destravado pelo PIN master); a sessão do
  operador herda o vencimento da sessão atual (não encurta os 90 dias).
  Sem cookie válido → 401.
- Nomes não vão no código: lista vem de `/api/operadores` (ativos). Em
  produção, ajustar cadastro (desativar os que saíram, nunca apagar) no deploy.

## Adendo 2 (11/12) — sem PIN em lugar nenhum (decisão do usuário)
- Usuário decidiu, ciente do risco (app público no Railway, aberto a quem
  tiver o link): nenhum PIN, local e produção. Hub abre direto na órbita.
- Sem cookie de sessão, a API trata a requisição como sessão anônima com papel
  **operador** (nome "NVS") — não master: rotas só-master seguem fechadas.
- Escolher operador continua sem PIN e não exige sessão prévia; sessão do
  operador dura o mesmo que a do master (90 dias).
- Substitui: o campo de PIN do Hub e a regra "operador só com aparelho
  destravado" do adendo anterior.
