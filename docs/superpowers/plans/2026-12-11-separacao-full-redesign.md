# Separação FULL — Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Separação FULL abre direto numa separação de um item por vez na linguagem do Hub, com "Gerenciar" num painel lateral e uma barra fina de topo no lugar do menu escuro.

**Architecture:** Tokens/primitivos de UI compartilhados (`frontend/src/ui/`); `TopBar` substitui `AppShell` em `renderComShell`; a lógica da separação sai de `GestaoInbound` para o hook `useSeparacaoFull` sem mudar comportamento; tela nova `SeparacaoFull` usa o hook; `GerenciarFull` (drawer) reúne Inbound (`GestaoInbound` modo não-separação), `HistoricoFull` e `DivergenciasPainel` (extraído do `App.tsx`).

**Tech Stack:** React 18 + TS + Vite, CSS puro, `motion` (já instalado).

**Spec:** `docs/superpowers/specs/2026-12-11-separacao-full-redesign-design.md`

## Global Constraints
- Nenhuma mudança de backend/API nem de regra de negócio.
- Devoluções e o miolo da tela de Notas ficam como estão (Notas só ganha a barra).
- Comportamentos que não podem sumir: kit por componentes; aprovação/aguardando; em espera (marcar, declarar qtd, voltar, excluir); "Faltou peça" = Balancear com WhatsApp; editar "Vai pro FULL" com histórico; foto Olist; vincular na Olist; retomar de onde parou (`ultimo_item_separacao`); saldo ao vivo; confirmação de baixa existente (`confirmandoBaixa`).
- Enter = clique na ação principal, incluindo a confirmação; nada em kit / já baixado / não vinculado / dentro de campo de texto.
- Sem emoji na UI nova; ícones SVG de linha; `prefers-reduced-motion` respeitado.
- Logo: `/assets/nvs-tech-logo.png`.
- Verificação: `npx tsc --noEmit` + `npm run build` + navegador (repo sem ESLint config e sem testes de frontend).
- Massa de teste local: subir pelo fluxo atual de Inbound o PDF `backend/uploads/440ea7d0-5f33-4e0d-8c6f-cf100b662bd9_FBSINBR2026060900467.pdf` (só no banco local; nunca produção).

## Review Focus
- Baixa dupla: Enter repetido/duplo clique durante "Baixando…" não pode disparar duas baixas na Olist.
- Troca de inbound no seletor no meio da separação: índice/filtros não podem apontar item de outro inbound; retomada por inbound continua correta.
- Item que muda de estado (baixado, em espera) com filtro "Em espera"/"Editados" ativo: navegação não pula nem trava.
- Olist fora (sem token): cartão mostra estado claro e o popover de status oferece reconectar.
- Notebook 1366×768: cartão inteiro visível sem rolar; celular 375px legível.

---

### Task 1: Tokens e primitivos de UI
**Files:** Create `frontend/src/ui/tokens.css`, `frontend/src/ui/primitivos.tsx`, `frontend/src/ui/primitivos.css`, `frontend/src/ui/icones.tsx`
**Interfaces — Produces:**
```ts
export function Botao(p: { variante?: 'primario'|'secundario'|'texto'; carregando?: boolean } & React.ButtonHTMLAttributes<HTMLButtonElement>): JSX.Element
export function AbasSegmentadas<T extends string>(p: { opcoes: { id: T; rotulo: string; contador?: number }[]; valor: T; onChange: (v: T) => void; rotuloAria: string }): JSX.Element
export function Cartao(p: React.HTMLAttributes<HTMLDivElement>): JSX.Element
export function Selo(p: { tom: 'neutro'|'sucesso'|'aviso'|'erro'|'info'; children: React.ReactNode }): JSX.Element
export function EstadoVazio(p: { icone: React.ReactNode; titulo: string; texto?: string; acao?: React.ReactNode }): JSX.Element
export const Icone: Record<'caixa'|'devolucao'|'entrada'|'engrenagem'|'busca'|'seta-esq'|'seta-dir'|'check'|'relogio'|'alerta'|'kit'|'link'|'lapis'|'fechar', (p: { tamanho?: number }) => JSX.Element>
```
- [ ] Tokens em CSS variables com prefixo `--nvs-` (cores do Hub: fundo `#F5F5F7`, papel, azul NVS, texto, sombras suaves em camadas, raios, espaços, tipografia), importado uma vez em `main.tsx`.
- [ ] Primitivos acessíveis (foco visível, `aria-pressed`/`role="tablist"` nas abas segmentadas, `aria-busy` no botão carregando).
- [ ] `tsc` + `build` → ok. Commit `feat(ui): tokens e primitivos na linguagem do Hub`.

### Task 2: TopBar no lugar do AppShell
**Files:** Create `frontend/src/components/TopBar.tsx` (+ `.css`); Modify `frontend/src/App.tsx` (`renderComShell` ~1667, `navGroupsRaw`/`topStatuses`); Delete `frontend/src/components/AppShell.tsx` se ficar sem uso.
**Interfaces — Consumes:** Task 1. **Produces:**
```ts
export type AbaTopo = { id: 'central-devolucoes'|'notas-fiscais'|'full-operacoes'; rotulo: string; contador?: number; ativa: boolean; onClick: () => void }
export type StatusIntegracao = { nome: string; ok: boolean; texto: string; acao?: { rotulo: string; onClick: () => void } }
export function TopBar(p: { abas: AbaTopo[]; operadorNome: string; onTrocarOperador: () => void; onLogo: () => void; status: StatusIntegracao[]; children: React.ReactNode }): JSX.Element
```
- [ ] Barra fina: logo pequeno (clique → Hub aberto nos 3 cartões, mesma função do "Trocar" atual), abas com contador, ponto de status (verde se tudo ok; vira aviso com texto quando algum `ok=false`), clique no ponto abre popover com a lista e as `acao` (reconectar Olist etc., mesmas URLs/handlers de `topStatuses`), nome do operador à direita (clique → `trocarOperador`).
- [ ] `renderComShell(titulo, subtitulo, conteudo)` passa a usar `TopBar`; título/subtítulo só aparecem se a página não for `full-operacoes` (a separação não tem título).
- [ ] `tsc` + `build` + navegador (Notas e FULL com a barra; Devoluções intacta). Commit `feat(shell): barra fina de topo substitui o menu lateral`.

### Task 3: Extrair `useSeparacaoFull` sem mudar comportamento
**Files:** Create `frontend/src/components/separacao/useSeparacaoFull.ts`; Modify `frontend/src/components/GestaoInbound.tsx` (modo separação passa a consumir o hook).
**Interfaces — Produces:** o hook devolve **estado + ações** da separação de um inbound, cobrindo tudo das Global Constraints. Assinatura mínima:
```ts
export function useSeparacaoFull(): {
  inboundsAtivos: Inbound[]; inboundId: number | null; selecionarInbound: (id: number) => void
  itens: ItemRevisao[]; itensVisiveis: ItemRevisao[]; indice: number; irPara: (i: number) => void; proximo: () => void; anterior: () => void
  filtro: 'todos'|'em_espera'|'editados'; setFiltro: (f: 'todos'|'em_espera'|'editados') => void; busca: string; setBusca: (s: string) => void
  item: ItemRevisao | null; estadoItem: (it: ItemRevisao) => 'pendente'|'baixado'|'em_espera'|'aguardando'|'falhou'|'qtd_alterada'
  baixar: (it: ItemRevisao) => Promise<void>; baixando: boolean; confirmandoBaixa: boolean; confirmarBaixa: () => Promise<void>; cancelarBaixa: () => void
  salvarQtdFull: (it: ItemRevisao, qtd: number) => Promise<void>
  emEspera: { marcar: (it: ItemRevisao) => Promise<void>; declararQtd: (it: ItemRevisao, qtd: number) => Promise<void>; voltar: (it: ItemRevisao) => Promise<void>; excluir: (it: ItemRevisao) => Promise<void> }
  balancear: (it: ItemRevisao, qtdReal: number) => Promise<void>; kit: { componentes: (it: ItemRevisao) => Componente[]; baixarComponente: (it: ItemRevisao, c: Componente, qtd: number) => Promise<void> }
  vincular: { buscar: (termo: string) => Promise<ProdutoOlist[]>; vincular: (it: ItemRevisao, p: ProdutoOlist) => Promise<void> }
  saldoAoVivo: { itemId: number | null; em: number | null; carregando: boolean; erro?: boolean }
  carregando: boolean; erro: string
}
```
(nomes de tipos = os existentes em `GestaoInbound.tsx`; mover tipos compartilhados para `components/separacao/tipos.ts`). Ordem do seletor: vence primeiro; sem data por último.
- [ ] Mover a lógica (estados, efeitos, chamadas de API, guarda contra baixa dupla) para o hook **sem mudar** endpoints, payloads nem ordem de chamadas; `GestaoInbound modoSeparacao` renderiza igual a antes usando o hook.
- [ ] Massa local: subir o PDF da Global Constraints pelo Inbound local.
- [ ] Paridade no navegador: navegar, baixar (local), em espera, editar Vai pro FULL, filtro, retomar após F5 — idêntico ao antes. `tsc` + `build`. Commit `refactor(full): lógica da separação em useSeparacaoFull`.

### Task 4: Tela `SeparacaoFull`
**Files:** Create `frontend/src/components/separacao/SeparacaoFull.tsx`, `CartaoItem.tsx`, `FolhaEmEspera.tsx`, `separacao.css`; Modify `frontend/src/App.tsx` (bloco `pagina === 'full-operacoes'` ~3888: renderiza `SeparacaoFull` + botão Gerenciar, sem abas internas).
**Interfaces — Consumes:** Tasks 1–3. **Produces:** `export function SeparacaoFull(p: { divergencias: number; onGerenciar: () => void }): JSX.Element`
- [ ] Cabeçalho: nome do inbound + data limite; seletor (só se >1 ativo); progresso "N de M" + barra; à direita "Gerenciar" discreto com ponto vermelho + `divergencias` quando > 0.
- [ ] Cartão grande: foto, título, SKU, **Vai pro FULL** (toque → editar → `salvarQtdFull`) e **Estoque Olist** (saldo ao vivo); ação principal "Baixar na Olist" (com a confirmação existente); secundárias "Faltou peça" (fluxo de balancear atual, com WhatsApp) e "Em espera" (`FolhaEmEspera` com marcar / declarar qtd / voltar / excluir conforme o estado); kit → lista de componentes com baixar por componente; não vinculado → principal "Vincular na Olist" (busca atual); selo único de estado no canto.
- [ ] Navegação anterior/próximo + indicador; filtros "Todos · Em espera (n) · Editados (n)" (`AbasSegmentadas`) + busca; teclado ← → / Enter conforme Global Constraints; transição de item com `motion` (fade/slide curto; reduced-motion → sem movimento).
- [ ] Vazio: `EstadoVazio` "Nada para separar agora".
- [ ] Review Focus inteiro conferido no navegador. `tsc` + `build`. Commit `feat(full): separação em um item por vez na linguagem do Hub`.

### Task 5: Painel "Gerenciar"
**Files:** Create `frontend/src/components/separacao/GerenciarFull.tsx` (+ css), `frontend/src/components/DivergenciasPainel.tsx`; Modify `frontend/src/App.tsx` (tirar a UI inline de divergências ~3964+ para `DivergenciasPainel`, passando os mesmos dados/handlers), `GestaoInbound.tsx`/`HistoricoFull.tsx`/`DivergenciasFull.tsx` só no visual (tokens/primitivos no lugar de estilos inline onde for o container principal; sem mexer em lógica).
**Interfaces — Consumes:** Tasks 1, 4. **Produces:** `export function GerenciarFull(p: { aberto: boolean; onFechar: () => void; secaoInicial?: 'inbound'|'historico'|'divergencias'; divergencias: React.ReactNode }): JSX.Element`
- [ ] Drawer lateral direito (overlay, foco preso, Esc fecha, `motion`), `AbasSegmentadas` Inbound · Histórico · Divergências (contador), conteúdo = componentes existentes.
- [ ] Subir inbound pelo drawer faz o novo inbound aparecer no seletor da separação sem F5.
- [ ] `tsc` + `build` + navegador. Commit `feat(full): Gerenciar em painel lateral`.
