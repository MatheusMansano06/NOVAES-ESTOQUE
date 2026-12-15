# Separação FULL — redesign (design)

## Por quê
O Hub NVS (capa) ganhou a linguagem nova: clara, papel, estilo Apple, pouco
texto. Ao entrar numa ferramenta, a pessoa cai no layout antigo (menu lateral
azul-marinho, três títulos empilhados, emoji como ícone, estilos inline). O
dono quer as telas no mesmo nível, **por partes**; começa pela Separação FULL.
Devoluções e o miolo da tela de Notas ficam como estão.

## Quem usa
- **Operador** (Nathan, Ricardo, Luisa, Cristofer…): entra só para separar. A
  separação é o destaque absoluto ao entrar.
- **Matheus e Rafael**: sobem o inbound (PDF), mexem no Histórico e resolvem
  Divergências — bastidor que alimenta a separação.

## Objetivos
1. **Barra fina de topo** substitui o menu lateral escuro (`AppShell`) em
   Entrada de Produtos e Separação FULL: logo NVS pequeno (`/assets/nvs-tech-logo.png`,
   clique volta ao Hub aberto nos 3 cartões), as 3 ferramentas como abas,
   nome do operador à direita (clique = trocar, volta ao Hub). Status das
   integrações (ML/Olist/fluxo) vira um ponto discreto que só cresce para um
   aviso quando algo está fora. Contadores (badges) continuam nas abas.
2. **Separação FULL abre direto na separação** (sem abas internas nem títulos
   empilhados):
   - Cabeçalho: nome do inbound ativo + data limite, progresso "12 de 48" com
     barra; à direita, botão discreto **"Gerenciar"** com ponto vermelho +
     número quando há divergências.
   - **Um item por vez, grande**: foto (Olist; fallback atual), título, SKU;
     dois números em destaque: **Vai pro FULL** e **Estoque Olist**; **uma ação
     principal** "Baixar na Olist"; secundárias em texto: "Faltou peça"
     (= Balancear atual, com WhatsApp) e "Em espera".
   - Kit: o miolo vira a lista de componentes, cada um com seu baixar (regra
     atual de baixa por componentes).
   - Não vinculado: ação principal vira "Vincular na Olist" (busca atual).
   - Estado do item num **selo único** no canto (baixado, em espera,
     aguardando aprovação, falhou, qtd FULL alterada) — sem emoji.
   - Navegação: anterior/próximo + indicador; filtros em linha "Todos · Em
     espera (n) · Editados (n)" + busca por título/SKU; retoma de onde parou
     (comportamento atual `ultimo_item_separacao`).
   - Teclado: ← → navegam, Enter dispara a ação principal (não dentro de
     campos de texto).
   - Sem inbound ativo: estado vazio bonito "Nada para separar agora".
3. **"Gerenciar"** abre painel lateral (drawer) visível para **todos**, com as
   seções Inbound (subir PDF, lista de ativos/encerrados), Histórico e
   Divergências — **mesma lógica atual**, pele nova.
4. Linguagem visual única: tokens (cores, raio, sombra, tipografia, espaços)
   em CSS variables, com botões, abas segmentadas estilo iOS, cartões, selos e
   estados vazios reutilizáveis; ícones de linha SVG; sem emoji na UI nova.

## Não-objetivos
- Redesenhar Devoluções (fica como está, inclusive a barra própria dela).
- Redesenhar o miolo da tela de Notas (só ganha a barra nova em volta).
- Mudar regras de negócio, APIs ou backend.

## Anti-objetivos
- Perder qualquer comportamento atual da separação: kit por componentes,
  aprovação/aguardando, em espera (declarar qtd/voltar/excluir), balanço com
  WhatsApp, histórico de "Vai pro FULL", foto Olist, vincular na Olist,
  retomar de onde parou, saldo ao vivo.
- Equipe precisar reaprender o fluxo: mesmas ações, só mais claras.

## Restrições
- Em uso em produção agora; sobe junto com a auditoria, com conferência de
  dados (backup na volume + contagem antes/depois).
- `motion` já é dependência (usar com parcimônia: transições de item/drawer).
- Frontend sem testes automatizados: verificação por `tsc`, `build` e
  navegador. A lógica extraída deve ficar em hook puro o bastante para ser
  lida e conferida contra a original.
- `GestaoInbound.tsx` (≈2.300 linhas, estilos inline) é usado também no modo
  não-separação (Inbound) — o painel Gerenciar continua usando-o.

## Abordagens
- **A. Separar em peças novas reaproveitando a lógica** — escolhida: extrai a
  lógica da separação de `GestaoInbound` para um hook (`useSeparacaoFull`) sem
  mudar comportamento; tela nova `SeparacaoFull` em cima dele; Gerenciar
  reaproveita Inbound/Histórico/Divergências com pele nova; `TopBar` substitui
  o `AppShell`. Preserva as regras e divide o arquivo gigante.
- B. Repintar dentro do `GestaoInbound` — mais rápido, mas emaranha o arquivo
  mais difícil do projeto.
- C. Reescrever do zero falando com a API — alto risco de perder casos de
  borda usados todo dia.

## Decidido depois da checagem do construtor
- **Vários inbounds ativos acontecem** (dono): seletor pequeno no cabeçalho,
  ao lado do nome; abre no que vence primeiro (sem data = por último); com um
  só, o seletor some. Nunca uma tela de escolha no meio.
- *(minha decisão)* "Em espera" (ação secundária) abre uma folha pequena
  sobre o cartão com as opções atuais (marcar em espera; em item já em espera:
  declarar qtd, voltar, excluir) — mesma lógica.
- *(minha decisão)* "Vai pro FULL" continua editável no cartão (toque no
  número → campo), registrando no histórico como hoje; o histórico completo
  fica em Gerenciar → Histórico.
- *(minha decisão)* A UI de divergências que hoje está inline no `App.tsx`
  sai para um componente próprio usado pelo Gerenciar (mesma lógica/handlers).
- *(minha decisão)* A barra de topo substitui o `AppShell` em **todas** as
  páginas que hoje usam `renderComShell` (um shell só). A aba "Devoluções"
  leva à Central de Devoluções em tela cheia, que mantém a barra própria e o
  "Voltar" para o Hub.
- *(minha decisão)* Ponto de status: clique abre um popover com ML/Olist/fluxo
  e, quando algo está fora, o link de reconectar de hoje (ex.: Olist).
- *(minha decisão, segurança do estoque)* Enter faz exatamente o mesmo que
  clicar na ação principal, **inclusive a confirmação que já existe hoje**
  (`confirmandoBaixa`) — nunca pula etapa. Em kit, item já baixado ou não
  vinculado, Enter não faz nada. Ignorado dentro de campos de texto.

## Fica pro construtor
- Divisão exata dos arquivos novos (hook, tela, cartão do item, drawer, barra,
  tokens/primitivos) e nomes internos.
- Animações finas (troca de item, abertura do drawer), respeitando
  `prefers-reduced-motion`.
- Responsivo: funcionar em notebook 1366px; tablet/celular legível (cartão
  empilha).
