import { type ReactNode, useEffect, useRef, useState } from 'react'
import { Icone } from '../ui/icones'
import './TopBar.css'

export type AbaTopo = {
  id: 'central-devolucoes' | 'notas-fiscais' | 'full-operacoes'
  rotulo: string
  contador?: number
  ativa: boolean
  onClick: () => void
}

export type StatusIntegracao = {
  nome: string
  ok: boolean
  texto: string
  acao?: { rotulo: string; onClick: () => void }
}

export function TopBar(p: {
  abas: AbaTopo[]
  operadorNome: string
  onTrocarOperador: () => void
  onLogo: () => void
  status: StatusIntegracao[]
  children: ReactNode
}) {
  const [aberto, setAberto] = useState(false)
  const areaStatus = useRef<HTMLDivElement>(null)
  const problemas = p.status.filter((s) => !s.ok)
  const tudoOk = problemas.length === 0

  // Fecha o popover ao clicar fora ou apertar Esc.
  useEffect(() => {
    if (!aberto) return
    const fora = (e: MouseEvent) => {
      if (!areaStatus.current?.contains(e.target as Node)) setAberto(false)
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setAberto(false)
    document.addEventListener('mousedown', fora)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', fora)
      document.removeEventListener('keydown', esc)
    }
  }, [aberto])

  return (
    <div className="nvs-topo-pagina">
      <header className="nvs-topo">
        <button type="button" className="nvs-topo__logo" onClick={p.onLogo} title="Voltar ao Hub" aria-label="Voltar ao Hub">
          <img src="/assets/nvs-tech-logo.png" alt="NVS Tech" />
        </button>

        <nav className="nvs-topo__abas" aria-label="Ferramentas">
          {p.abas.map((a) => (
            <button
              key={a.id}
              type="button"
              className={`nvs-topo__aba${a.ativa ? ' is-ativa' : ''}`}
              aria-current={a.ativa ? 'page' : undefined}
              onClick={a.onClick}
            >
              <span>{a.rotulo}</span>
              {a.contador != null && a.contador > 0 && <span className="nvs-topo__contador">{a.contador}</span>}
            </button>
          ))}
        </nav>

        <div className="nvs-topo__status" ref={areaStatus}>
          <button
            type="button"
            className={`nvs-topo__ponto${tudoOk ? ' is-ok' : ' is-aviso'}`}
            aria-expanded={aberto}
            aria-haspopup="dialog"
            onClick={() => setAberto((v) => !v)}
            title="Status das integrações"
          >
            <span className="nvs-topo__bolinha" aria-hidden="true" />
            {!tudoOk && (
              <span className="nvs-topo__aviso-texto">
                {problemas.length === 1 ? `${problemas[0].nome}: ${problemas[0].texto}` : `${problemas.length} integrações com aviso`}
              </span>
            )}
            <span className="nvs-topo__sr">{tudoOk ? 'Integrações ok' : 'Integrações com aviso'}</span>
          </button>
          {aberto && (
            <div className="nvs-topo__popover" role="dialog" aria-label="Status das integrações">
              <ul>
                {p.status.map((s) => (
                  <li key={s.nome}>
                    <span className={`nvs-topo__bolinha ${s.ok ? 'is-ok' : 'is-aviso'}`} aria-hidden="true" />
                    <span className="nvs-topo__pop-nome">{s.nome}</span>
                    <span className="nvs-topo__pop-texto">{s.texto}</span>
                    {s.acao && (
                      <button type="button" className="nvs-topo__pop-acao" onClick={s.acao.onClick}>
                        {s.acao.rotulo}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <button type="button" className="nvs-topo__operador" onClick={p.onTrocarOperador} title="Trocar operador">
          <Icone.devolucao tamanho={14} />
          <span>{p.operadorNome}</span>
        </button>
      </header>
      <main className="nvs-workspace">{p.children}</main>
    </div>
  )
}
