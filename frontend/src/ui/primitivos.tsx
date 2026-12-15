import { useRef } from 'react'
import type { ButtonHTMLAttributes, HTMLAttributes, KeyboardEvent, ReactNode } from 'react'
import './primitivos.css'

export function Botao({
  variante = 'primario',
  carregando = false,
  className,
  disabled,
  children,
  type = 'button',
  ...resto
}: { variante?: 'primario' | 'secundario' | 'texto'; carregando?: boolean } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type={type}
      {...resto}
      className={`nvs-botao nvs-botao--${variante}${className ? ` ${className}` : ''}`}
      disabled={disabled || carregando}
      aria-busy={carregando || undefined}
    >
      {carregando && <span className="nvs-botao__spin" aria-hidden="true" />}
      {children}
    </button>
  )
}

export function AbasSegmentadas<T extends string>({
  opcoes,
  valor,
  onChange,
  rotuloAria,
}: {
  opcoes: { id: T; rotulo: string; contador?: number }[]
  valor: T
  onChange: (v: T) => void
  rotuloAria: string
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([])
  const aoTeclar = (e: KeyboardEvent, i: number) => {
    const n = opcoes.length
    const alvo =
      e.key === 'ArrowRight' ? (i + 1) % n : e.key === 'ArrowLeft' ? (i - 1 + n) % n : e.key === 'Home' ? 0 : e.key === 'End' ? n - 1 : -1
    if (alvo < 0) return
    e.preventDefault()
    onChange(opcoes[alvo].id)
    refs.current[alvo]?.focus()
  }
  return (
    <div className="nvs-abas" role="tablist" aria-label={rotuloAria}>
      {opcoes.map((o, i) => (
        <button
          key={o.id}
          ref={(el) => {
            refs.current[i] = el
          }}
          type="button"
          role="tab"
          aria-selected={o.id === valor}
          tabIndex={o.id === valor ? 0 : -1}
          onKeyDown={(e) => aoTeclar(e, i)}
          className="nvs-abas__aba"
          onClick={() => onChange(o.id)}
        >
          {o.rotulo}
          {o.contador !== undefined && <span className="nvs-abas__cont">{o.contador}</span>}
        </button>
      ))}
    </div>
  )
}

export function Cartao({ className, ...resto }: HTMLAttributes<HTMLDivElement>) {
  return <div {...resto} className={`nvs-cartao${className ? ` ${className}` : ''}`} />
}

export function Selo({ tom, children }: { tom: 'neutro' | 'sucesso' | 'aviso' | 'erro' | 'info'; children: ReactNode }) {
  return <span className={`nvs-selo nvs-selo--${tom}`}>{children}</span>
}

export function EstadoVazio({ icone, titulo, texto, acao }: { icone: ReactNode; titulo: string; texto?: string; acao?: ReactNode }) {
  return (
    <div className="nvs-vazio">
      <div className="nvs-vazio__icone">{icone}</div>
      <h3 className="nvs-vazio__titulo">{titulo}</h3>
      {texto && <p className="nvs-vazio__texto">{texto}</p>}
      {acao}
    </div>
  )
}
