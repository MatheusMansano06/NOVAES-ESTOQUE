import { useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { AbasSegmentadas, Botao, EstadoVazio } from '../../ui/primitivos'
import { Icone } from '../../ui/icones'
import { useSeparacaoFull } from './useSeparacaoFull'
import type { FiltroSeparacao } from './tipos'
import { CartaoItem, acaoPrincipalDe } from './CartaoItem'
import { FolhaEmEspera } from './FolhaEmEspera'
import { FolhaBalanco, FolhaBalancoKit, FolhaVincular } from './FolhasAcoes'
import './separacao.css'

const SetaEsq = Icone['seta-esq']
const SetaDir = Icone['seta-dir']

// 'YYYY-MM-DD' sem fuso (Date.parse jogaria pro dia anterior no Brasil).
function formatarData(d?: string | null): string {
  if (!d) return ''
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d)
  if (m) return `${m[3]}/${m[2]}`
  const t = new Date(d)
  return Number.isNaN(t.getTime()) ? '' : t.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' })
}

function venceLogo(d?: string | null): boolean {
  const m = d ? /^(\d{4})-(\d{2})-(\d{2})/.exec(d) : null
  if (!m) return false
  const limite = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).getTime()
  return limite - Date.now() < 2 * 86400000
}

/** Separação FULL: um item por vez. A lógica (e toda escrita na Olist) vem do useSeparacaoFull. */
export function SeparacaoFull({ divergencias, onGerenciar, pausado = false }: {
  divergencias: number
  onGerenciar: () => void
  /** Painel Gerenciar aberto por cima: teclado e ação principal ficam parados. */
  pausado?: boolean
}) {
  // Com o painel aberto quem sincroniza a lista é ele (evita duas chamadas a cada 20s).
  const s = useSeparacaoFull({ manterRevisaoAberta: true, sincronizarLista: !pausado })

  // O painel Gerenciar pode mudar o Vai pro FULL / em espera dos itens: ao fechar (por qualquer
  // caminho) relê a revisão no mesmo item. Da abertura do painel até a releitura chegar, nada de
  // baixa — senão ela sairia com a quantidade antiga.
  const [precisaReler, setPrecisaReler] = useState(false)
  const [relendo, setRelendo] = useState(false)
  const relerRef = useRef(s.recarregarRevisao)
  relerRef.current = s.recarregarRevisao
  const pausadoRef = useRef(pausado)
  pausadoRef.current = pausado
  // Cada abertura do painel é uma geração: releitura que começou antes dela não destrava.
  const geracao = useRef(0)
  const relendoRef = useRef(false)
  const reler = async (): Promise<void> => {
    if (relendoRef.current) return // uma releitura por vez (respostas em ordem)
    relendoRef.current = true
    setRelendo(true)
    const g = geracao.current
    let ok = false
    try {
      ok = await relerRef.current()
    } finally {
      relendoRef.current = false
      setRelendo(false)
    }
    if (!ok) return
    if (g === geracao.current) setPrecisaReler(false)
    else if (!pausadoRef.current) void reler()
  }
  useEffect(() => {
    if (!pausado) return
    geracao.current += 1
    setPrecisaReler(true)
  }, [pausado])
  useEffect(() => {
    if (!pausado && precisaReler) void reler()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pausado, precisaReler])
  const travado = pausado || precisaReler
  const reduzir = useReducedMotion()
  const [folhaEspera, setFolhaEspera] = useState<number | null>(null)
  const [editandoFull, setEditandoFull] = useState(false)

  // Abre sozinho o inbound que vence primeiro (uma vez; depois o operador escolhe no seletor).
  const autoAberto = useRef(false)
  const primeiroAtivo = s.inboundsAtivos[0]?.id
  useEffect(() => {
    if (autoAberto.current || s.inboundId !== null || s.carregando || primeiroAtivo === undefined) return
    autoAberto.current = true
    s.selecionarInbound(primeiroAtivo)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [primeiroAtivo, s.inboundId, s.carregando])

  // Lista já veio do servidor ao menos uma vez (evita piscar o estado vazio na abertura).
  const listaCarregada = useRef(false)
  if (s.loading) listaCarregada.current = true

  // Mensagem de sucesso some sozinha; erro fica até fechar.
  useEffect(() => {
    if (!s.mensagem || s.tomMensagem === 'erro') return
    const t = setTimeout(() => s.setMensagem(''), 6000)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s.mensagem, s.tomMensagem])

  const it = s.item
  // Depois de baixar, avança só se o operador ainda está no mesmo item.
  const itemAtual = useRef<number | null>(null)
  itemAtual.current = it?.item_id ?? null
  const proximoRef = useRef(s.proximo)
  proximoRef.current = s.proximo
  const acao = !it
    ? null
    : travado
      ? { rotulo: 'Atualizando…', desabilitada: true, enter: false }
      : acaoPrincipalDe(s, it, () => { if (itemAtual.current === it.item_id) proximoRef.current() }, () => setFolhaEspera(it.item_id), editandoFull)

  const folhaAberta = folhaEspera !== null || !!s.balanco.item || !!s.balanco.kit || !!s.vincular.item
  const navegacaoTravada = s.baixando || s.balanco.processandoId !== null

  // Teclado: ← → navegam; Enter = clique na ação principal (com a mesma confirmação).
  // Enter dispara no keyup, armado por um keydown (sem repetição) no MESMO item: segurar a
  // tecla não chega ao confirm(), e o Enter que aceita o confirm não arma outra baixa.
  const enterArmado = useRef<number | null>(null)
  const teclaRef = useRef<(e: KeyboardEvent) => void>(() => {})
  teclaRef.current = (e: KeyboardEvent) => {
    const desarmar = () => { if (e.key === 'Enter') enterArmado.current = null }
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || folhaAberta || travado) return desarmar()
    const alvo = e.target as HTMLElement | null
    if (alvo?.closest('input, textarea, select, [contenteditable="true"], [role="tablist"], [role="dialog"], [aria-modal="true"]')) return desarmar()
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      if (e.type !== 'keydown' || navegacaoTravada) return
      e.preventDefault()
      if (e.key === 'ArrowLeft') s.anterior()
      else s.proximo()
      return
    }
    if (e.key === 'Enter') {
      // Botão/link focado: o próprio navegador já clica nele.
      if (alvo?.closest('button, a, [role="button"]')) return desarmar()
      if (!it || !acao || !acao.enter || acao.desabilitada || acao.carregando || !acao.executar) return desarmar()
      e.preventDefault()
      if (e.type === 'keydown') {
        if (!e.repeat) enterArmado.current = it.item_id
        return
      }
      if (enterArmado.current !== it.item_id) return desarmar()
      enterArmado.current = null
      acao.executar()
    }
  }
  useEffect(() => {
    const ouvir = (e: KeyboardEvent) => teclaRef.current(e)
    window.addEventListener('keydown', ouvir)
    window.addEventListener('keyup', ouvir)
    return () => {
      window.removeEventListener('keydown', ouvir)
      window.removeEventListener('keyup', ouvir)
    }
  }, [])

  const listaPronta = listaCarregada.current && !s.loading
  const ativos = s.inboundsAtivos
  if (ativos.length === 0 && s.inboundId === null) {
    if (!listaPronta) return <div className="nvs-sep"><div className="nvs-sep-carregando">Carregando…</div></div>
    return (
      <div className="nvs-sep">
        <EstadoVazio
          icone={<Icone.caixa tamanho={28} />}
          titulo="Nada para separar agora"
          texto="Quando um inbound for enviado, ele aparece aqui pronto para separar."
          acao={<Botao variante="secundario" onClick={onGerenciar}><Icone.engrenagem tamanho={16} /> Gerenciar</Botao>}
        />
      </div>
    )
  }

  const inbound = s.inbounds.find((i) => i.id === s.inboundId) || null
  const nome = s.revisao?.nome_embalde || inbound?.nome_embalde || 'Inbound'
  const limite = formatarData(inbound?.data_limite)
  const todos = s.itens
  const resolvidos = todos.filter((x) => x.baixa_aplicada === 1 || !!s.itensBaixados[x.item_id] || !!s.emEspera.ids[x.item_id]).length
  const qtdEspera = todos.filter((x) => s.emEspera.ids[x.item_id]).length
  const qtdEditados = todos.filter((x) => x.tem_historico_full).length
  const total = s.itensVisiveis.length

  const verTodos = () => { s.setFiltro('todos'); s.setBusca('') }

  return (
    <div className="nvs-sep">
      <header className="nvs-sep-cab">
        <div className="nvs-sep-cab__inbound">
          {ativos.length > 1 ? (
            <select
              className="nvs-sep-cab__seletor"
              aria-label="Inbound em separação"
              value={s.inboundId ?? ''}
              disabled={navegacaoTravada}
              onChange={(e) => { setFolhaEspera(null); s.selecionarInbound(Number(e.target.value)) }}
            >
              {s.inboundId !== null && !ativos.some((a) => a.id === s.inboundId) && <option value={s.inboundId}>{nome}</option>}
              {ativos.map((a) => (
                <option key={a.id} value={a.id}>{a.nome_embalde}</option>
              ))}
            </select>
          ) : (
            <h1 className="nvs-sep-cab__nome" title={nome}>{nome}</h1>
          )}
          {limite && (
            <span className={`nvs-sep-cab__limite${venceLogo(inbound?.data_limite) ? ' is-vencendo' : ''}`}>
              <Icone.relogio tamanho={14} /> até {limite}
            </span>
          )}
        </div>
        {todos.length > 0 && (
          <div className="nvs-sep-cab__progresso" aria-label={`${resolvidos} de ${todos.length} itens resolvidos`}>
            <span><strong>{resolvidos}</strong> de {todos.length}</span>
            <span className="nvs-sep-barra" aria-hidden="true"><span style={{ width: `${Math.round((resolvidos / todos.length) * 100)}%` }} /></span>
          </div>
        )}
        <Botao variante="texto" className="nvs-sep-gerenciar" onClick={onGerenciar} aria-label={divergencias > 0 ? `Gerenciar (${divergencias} ${divergencias === 1 ? 'divergência' : 'divergências'})` : 'Gerenciar'}>
          <Icone.engrenagem tamanho={16} /> Gerenciar
          {divergencias > 0 && <span className="nvs-sep-ponto" aria-hidden="true">{divergencias}</span>}
        </Botao>
      </header>

      {s.revisao && (
        <div className="nvs-sep-ferramentas">
          <AbasSegmentadas<FiltroSeparacao>
            rotuloAria="Filtrar itens"
            valor={s.filtro}
            onChange={(f) => s.setFiltro(f)}
            opcoes={[
              { id: 'todos', rotulo: 'Todos' },
              { id: 'em_espera', rotulo: 'Em espera', contador: qtdEspera },
              { id: 'editados', rotulo: 'Editados', contador: qtdEditados },
            ]}
          />
          <label className="nvs-sep-busca">
            <Icone.busca tamanho={16} />
            <input type="search" placeholder="Buscar título ou SKU" aria-label="Buscar título ou SKU" value={s.busca} onChange={(e) => s.setBusca(e.target.value)} />
          </label>
        </div>
      )}

      {s.mensagem && (
        <div className={`nvs-sep-msg${s.tomMensagem === 'erro' ? ' is-erro' : ''}`} role={s.tomMensagem === 'erro' ? 'alert' : 'status'}>
          {s.tomMensagem === 'erro' ? <Icone.alerta tamanho={16} /> : <Icone.check tamanho={16} />}
          <span>{s.mensagem}</span>
          <button type="button" onClick={() => s.setMensagem('')} aria-label="Fechar mensagem"><Icone.fechar tamanho={14} /></button>
        </div>
      )}

      {s.carregando || (s.inboundId !== null && !s.revisao) ? (
        <div className="nvs-sep-carregando">Carregando itens…</div>
      ) : precisaReler && !pausado ? (
        // Painel fechou: o cartão só volta com os números relidos do servidor.
        relendo ? (
          <div className="nvs-sep-carregando">Atualizando itens…</div>
        ) : (
          <EstadoVazio
            icone={<Icone.alerta tamanho={28} />}
            titulo="Não foi possível atualizar os itens"
            texto="A baixa fica parada até os números virem do servidor."
            acao={<Botao variante="secundario" onClick={() => void reler()}>Tentar de novo</Botao>}
          />
        )
      ) : !s.revisao ? (
        <EstadoVazio
          icone={<Icone.alerta tamanho={28} />}
          titulo="Não foi possível abrir o inbound"
          acao={ativos[0] && <Botao variante="secundario" onClick={() => s.selecionarInbound(ativos[0].id)}>Tentar de novo</Botao>}
        />
      ) : todos.length === 0 ? (
        <EstadoVazio icone={<Icone.caixa tamanho={28} />} titulo="Este inbound não tem itens" acao={<Botao variante="secundario" onClick={onGerenciar}>Gerenciar</Botao>} />
      ) : !it || !acao ? (
        <EstadoVazio
          icone={<Icone.busca tamanho={28} />}
          titulo={s.busca.trim() ? 'Nada encontrado' : s.filtro === 'em_espera' ? 'Nenhum item em espera' : 'Nenhum item editado'}
          texto={s.busca.trim() ? `Nenhum item com "${s.busca.trim()}" neste filtro.` : undefined}
          acao={<Botao variante="secundario" onClick={verTodos}>Ver todos os itens</Botao>}
        />
      ) : (
        <>
          {/* Sem animação de saída: o cartão na tela é sempre o item que o Enter/botão vai usar. */}
          <motion.div
            key={`${s.inboundId}-${it.item_id}`}
            initial={reduzir ? false : { opacity: 0.4, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: reduzir ? 0 : 0.16, ease: 'easeOut' }}
          >
            <CartaoItem
              s={s}
              it={it}
              acao={acao}
              onEmEspera={() => setFolhaEspera(it.item_id)}
              onEditandoFull={setEditandoFull}
              onFaltouPeca={() => {
                const kit = s.kit.estado(it)
                if (kit && typeof kit === 'object') s.balanco.abrirKit(it, kit)
                else s.balanco.abrir(it)
              }}
            />
          </motion.div>

          <nav className="nvs-sep-nav" aria-label="Navegar entre itens">
            <Botao variante="secundario" onClick={s.anterior} disabled={s.indice === 0 || navegacaoTravada}>
              <SetaEsq tamanho={18} /> Anterior
            </Botao>
            <span className="nvs-sep-nav__indicador" aria-live="polite">
              Item <strong>{s.indice + 1}</strong> de {total}{s.filtro === 'em_espera' ? ' em espera' : s.filtro === 'editados' ? ' editados' : ''}
            </span>
            <Botao variante="secundario" onClick={s.proximo} disabled={s.indice >= total - 1 || navegacaoTravada}>
              Próximo <SetaDir tamanho={18} />
            </Botao>
          </nav>
        </>
      )}

      {folhaEspera !== null && (() => {
        const alvo = todos.find((x) => x.item_id === folhaEspera)
        if (!alvo) return null
        return (
          <FolhaEmEspera
            item={alvo}
            emEspera={!!s.emEspera.ids[alvo.item_id]}
            ocupado={s.emEspera.marcando === alvo.item_id}
            onMarcar={() => s.emEspera.marcar(alvo)}
            onDeclarar={(q) => s.emEspera.declararQtd(alvo, q)}
            onVoltar={() => s.emEspera.voltar(alvo)}
            onExcluir={() => s.emEspera.excluir(alvo)}
            onFechar={() => setFolhaEspera(null)}
          />
        )
      })()}
      <FolhaBalanco s={s} />
      <FolhaBalancoKit s={s} />
      <FolhaVincular s={s} />
    </div>
  )
}
