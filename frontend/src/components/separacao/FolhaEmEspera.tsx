import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Botao } from '../../ui/primitivos'
import { Icone } from '../../ui/icones'
import type { ItemRevisao } from './tipos'

/** Diálogo pequeno sobre o cartão: Esc/fundo fecham, foco entra e volta ao gatilho. */
export function Folha({ titulo, sub, larga, onFechar, children }: {
  titulo: string; sub?: ReactNode; larga?: boolean; onFechar: () => void; children: ReactNode
}) {
  const caixa = useRef<HTMLDivElement>(null)
  const idTitulo = useId()
  const fecharRef = useRef(onFechar)
  fecharRef.current = onFechar
  // Gatilho guardado no 1º render (antes do autoFocus do campo) para devolver o foco ao fechar.
  const [gatilho] = useState(() => document.activeElement as HTMLElement | null)

  useEffect(() => {
    const el = caixa.current
    const alvo = el?.querySelector<HTMLElement>('[autofocus], input, button:not(.nvs-folha__fechar)') || el
    alvo?.focus()
    const aoTeclar = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); fecharRef.current() }
      if (e.key !== 'Tab' || !el) return
      const focaveis = el.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), a[href], select, [tabindex]:not([tabindex="-1"])')
      if (focaveis.length === 0) return
      const primeiro = focaveis[0]
      const ultimo = focaveis[focaveis.length - 1]
      if (e.shiftKey && document.activeElement === primeiro) { e.preventDefault(); ultimo.focus() }
      else if (!e.shiftKey && document.activeElement === ultimo) { e.preventDefault(); primeiro.focus() }
    }
    document.addEventListener('keydown', aoTeclar)
    return () => {
      document.removeEventListener('keydown', aoTeclar)
      gatilho?.focus?.()
    }
  }, [])

  return (
    <div className="nvs-folha-fundo" onMouseDown={(e) => { if (e.target === e.currentTarget) onFechar() }}>
      <div ref={caixa} className={`nvs-folha${larga ? ' nvs-folha--larga' : ''}`} role="dialog" aria-modal="true" aria-labelledby={idTitulo} tabIndex={-1}>
        <div className="nvs-folha__topo">
          <div>
            <h2 className="nvs-folha__titulo" id={idTitulo}>{titulo}</h2>
            {sub && <p className="nvs-folha__sub">{sub}</p>}
          </div>
          <button type="button" className="nvs-folha__fechar" onClick={onFechar} aria-label="Fechar"><Icone.fechar tamanho={16} /></button>
        </div>
        <div className="nvs-folha__corpo">{children}</div>
      </div>
    </div>
  )
}

/**
 * "Em espera": marcar (item livre) ou, com o item já em espera, declarar qtd / voltar / excluir.
 * Mesma lógica do checkbox da separação e do Histórico FULL (via hook).
 */
export function FolhaEmEspera({ item, emEspera, ocupado, onMarcar, onDeclarar, onVoltar, onExcluir, onFechar }: {
  item: ItemRevisao
  emEspera: boolean
  ocupado: boolean
  onMarcar: () => Promise<boolean>
  onDeclarar: (qtd: string) => Promise<boolean>
  onVoltar: () => Promise<boolean>
  onExcluir: () => Promise<void>
  onFechar: () => void
}) {
  const [qtd, setQtd] = useState(String(Math.round(item.quantidade_full || 0)))
  const fecharSeOk = async (acao: () => Promise<boolean>) => { if (await acao()) onFechar() }

  if (!emEspera) {
    return (
      <Folha titulo="Deixar em espera" sub={item.titulo_anuncio} onFechar={onFechar}>
        <p>O item fica bloqueado (sem baixa nem balanço) até voltar pra separação. Use quando algo de fora impede o envio agora.</p>
        <div className="nvs-folha__acoes">
          <Botao variante="secundario" onClick={onFechar}>Cancelar</Botao>
          <Botao carregando={ocupado} onClick={() => fecharSeOk(onMarcar)}>Deixar em espera</Botao>
        </div>
      </Folha>
    )
  }

  return (
    <Folha titulo="Item em espera" sub={item.titulo_anuncio} onFechar={onFechar}>
      <label className="nvs-folha__rotulo">
        Quantidade que vai pro FULL
        <input
          className="nvs-sep-campo nvs-sep-campo--grande"
          type="number" min="0" step="1" inputMode="numeric"
          value={qtd}
          onChange={(e) => setQtd(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !ocupado) fecharSeOk(() => onDeclarar(qtd)) }}
          autoFocus
        />
      </label>
      <p>Voltar com esta quantidade grava o novo "Vai pro FULL" e devolve o item à separação.</p>
      <div className="nvs-folha__acoes">
        <Botao carregando={ocupado} onClick={() => fecharSeOk(() => onDeclarar(qtd))}>Voltar com esta quantidade</Botao>
        <Botao variante="secundario" disabled={ocupado} onClick={() => fecharSeOk(onVoltar)}>Voltar sem mudar</Botao>
      </div>
      <div className="nvs-folha__acoes">
        <Botao
          variante="texto"
          className="is-perigo"
          disabled={ocupado}
          onClick={async () => {
            if (!window.confirm(`Excluir "${item.titulo_anuncio}" da separação? Ele não vai pro FULL neste inbound (dá pra trazer de volta no Histórico).`)) return
            await onExcluir()
            onFechar()
          }}
        >
          Excluir da separação
        </Botao>
      </div>
    </Folha>
  )
}
