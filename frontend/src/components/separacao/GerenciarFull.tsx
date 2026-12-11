import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { AbasSegmentadas } from '../../ui/primitivos'
import { Icone } from '../../ui/icones'
import { GestaoInbound } from '../GestaoInbound'
import { HistoricoFull } from '../HistoricoFull'
import './gerenciar.css'

type Secao = 'inbound' | 'historico' | 'divergencias'

type Props = {
  aberto: boolean
  onFechar: () => void
  secaoInicial?: Secao
  /** Conteúdo da aba Divergências; a função recebe o atalho "ir ao Histórico". */
  divergencias: ReactNode | ((irParaHistorico: () => void) => ReactNode)
  /** Contador da aba Divergências. */
  qtdDivergencias?: number
}

/** Back-office do FULL (subir inbound, histórico, divergências) em painel lateral sobre a separação. */
export function GerenciarFull({ aberto, onFechar, secaoInicial = 'inbound', divergencias, qtdDivergencias }: Props) {
  const reduzir = useReducedMotion()
  const d = reduzir ? 0 : 0.18
  return (
    <AnimatePresence>
      {aberto && (
        <motion.div
          key="gerenciar"
          className="nvs-ger-fundo"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: d }}
          onMouseDown={(e) => { if (e.target === e.currentTarget) onFechar() }}
        >
          <Painel onFechar={onFechar} secaoInicial={secaoInicial} divergencias={divergencias} qtd={qtdDivergencias} duracao={d} reduzir={!!reduzir} />
        </motion.div>
      )}
    </AnimatePresence>
  )
}

function Painel({ onFechar, secaoInicial, divergencias, qtd, duracao, reduzir }: {
  onFechar: () => void; secaoInicial: Secao; divergencias: Props['divergencias']; qtd?: number; duracao: number; reduzir: boolean
}) {
  const [secao, setSecao] = useState<Secao>(secaoInicial)
  const caixa = useRef<HTMLElement>(null)
  const idTitulo = useId()
  const fecharRef = useRef(onFechar)
  fecharRef.current = onFechar
  // Gatilho (botão Gerenciar) guardado no 1º render, antes do foco entrar no painel.
  const [gatilho] = useState(() => document.activeElement as HTMLElement | null)

  useEffect(() => {
    const el = caixa.current
    el?.focus()
    // Painel fora da árvore de rolagem do app: trava o scroll do fundo enquanto aberto.
    const overflowAntes = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const aoTeclar = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // Esc dentro de uma folha/diálogo interno fecha só ele.
        if (e.defaultPrevented) return
        e.stopPropagation()
        fecharRef.current()
        return
      }
      if (e.key !== 'Tab' || !el) return
      const focaveis = Array.from(el.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
      )).filter((n) => n.offsetParent !== null)
      if (focaveis.length === 0) { e.preventDefault(); el.focus(); return }
      const primeiro = focaveis[0]
      const ultimo = focaveis[focaveis.length - 1]
      const ativo = document.activeElement
      if (e.shiftKey && (ativo === primeiro || ativo === el)) { e.preventDefault(); ultimo.focus() }
      else if (!e.shiftKey && ativo === ultimo) { e.preventDefault(); primeiro.focus() }
    }
    document.addEventListener('keydown', aoTeclar)
    return () => {
      document.removeEventListener('keydown', aoTeclar)
      document.body.style.overflow = overflowAntes
      const alvo = gatilho && gatilho.isConnected ? gatilho : document.querySelector<HTMLElement>('.nvs-sep-gerenciar')
      alvo?.focus?.()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const irParaHistorico = () => setSecao('historico')

  return (
    <motion.aside
      ref={caixa}
      className="nvs-ger"
      role="dialog"
      aria-modal="true"
      aria-labelledby={idTitulo}
      tabIndex={-1}
      initial={reduzir ? false : { x: 48, opacity: 0.6 }}
      animate={{ x: 0, opacity: 1 }}
      exit={reduzir ? { opacity: 0 } : { x: 48, opacity: 0 }}
      transition={{ duration: duracao, ease: 'easeOut' }}
    >
      <header className="nvs-ger__topo">
        <h2 className="nvs-ger__titulo" id={idTitulo}>Gerenciar FULL</h2>
        <button type="button" className="nvs-ger__fechar" onClick={onFechar} aria-label="Fechar painel">
          <Icone.fechar tamanho={16} />
        </button>
      </header>
      <div className="nvs-ger__abas">
        <AbasSegmentadas<Secao>
          rotuloAria="Seções do painel"
          valor={secao}
          onChange={setSecao}
          opcoes={[
            { id: 'inbound', rotulo: 'Inbound' },
            { id: 'historico', rotulo: 'Histórico' },
            { id: 'divergencias', rotulo: 'Divergências', contador: qtd },
          ]}
        />
      </div>
      <div className="nvs-ger__corpo" role="region" aria-label="Conteúdo da seção">
        {secao === 'inbound' && <GestaoInbound />}
        {secao === 'historico' && <HistoricoFull />}
        {secao === 'divergencias' && (typeof divergencias === 'function' ? divergencias(irParaHistorico) : divergencias)}
      </div>
    </motion.aside>
  )
}
