import { useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import { animate, motion, useReducedMotion } from 'motion/react'
import { API_ORIGIN } from '../../services/api'
import { Icone } from '../../ui/icones'
import './ListaCompraNova.css'

// A lista vem pronta do sistema do Júlio (WMS) via /api/lista-compra; aqui só se mostra.
// Todo campo é tratado como opcional: o formato é de outro sistema.
// Tela cheia na linguagem do Hub NVS (papel, tinta, azul), fora da casca antiga.

type Compra = {
  fornecedor?: string | null
  quantidade?: number | null
  qtd?: number | null
  custo_unitario?: number | null
  custo?: number | null
  data_emissao?: string | null
  data?: string | null
  nf_numero?: string | null
}

type Linha = {
  sku: string
  nome?: string | null
  categoria?: string | null
  curva?: string | null
  fat_30d?: number | null
  vendas_30d?: number | null
  canais?: Record<string, unknown> | null
  estoque?: { galpao?: number | null; full_ml?: number | null; full_shopee?: number | null; total?: number | null } | null
  em_conferencia?: number | null
  necessidade?: number | null
  comprar?: number | null
  cobertura_dias?: number | null
  incompleto?: boolean
  compras?: Compra[] | null
  foto?: string | null
}

type Lista = {
  gerado_em?: string | null
  janela?: { inicio?: string | null; fim?: string | null } | null
  multiplicador?: number | null
  fontes?: Record<string, string | null> | null
  compras_disponivel?: boolean
  linhas: Linha[]
  desatualizada?: boolean
  erro?: string | null
}

type Curva = 'todas' | 'A' | 'B' | 'C'
const CURVAS: Curva[] = ['todas', 'A', 'B', 'C']

const SEM_CATEGORIA = 'Sem categoria'
const NOME_FONTE: Record<string, string> = { ml: 'Mercado Livre', shopee: 'Shopee', galpao: 'Galpão', tiktok: 'TikTok' }
// Canal → sigla curta e cor da faixa de vendas.
const CANAL: Record<string, { sigla: string; cor: string }> = {
  'mercado livre': { sigla: 'ML', cor: '#f2b705' },
  shopee: { sigla: 'Shopee', cor: '#ee4d2d' },
  tiktok: { sigla: 'TikTok', cor: '#22201c' },
}
const canalInfo = (nome: string) => CANAL[normalizar(nome)] ?? { sigla: nome, cor: '#8a8478' }

const TINTA: [number, number, number, number] = [0.22, 1, 0.36, 1]

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const qtd = (v: number | null | undefined) => (v == null ? '—' : v.toLocaleString('pt-BR', { maximumFractionDigits: 1 }))
const reais = (v: number | null | undefined) =>
  v == null ? '—' : v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 2 })
const reaisCurto = (v: number) =>
  v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL', notation: v >= 10000 ? 'compact' : 'standard', maximumFractionDigits: v >= 10000 ? 1 : 0 })
const normalizar = (t: string) => t.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
const plural = (n: number, um: string, varios: string) => `${n.toLocaleString('pt-BR')} ${n === 1 ? um : varios}`

function dataHora(iso?: string | null) {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function hora(iso?: string | null) {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  const hoje = new Date().toDateString() === d.toDateString()
  return hoje
    ? d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

// "2026-10-06" ou "2026-10-06T00:00:00" → 06/10/2026 sem passar por fuso (data pura vira o dia anterior em BRT).
function dia(iso?: string | null, comAno = true) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '')
  if (!m) return null
  return comAno ? `${m[3]}/${m[2]}/${m[1]}` : `${m[3]}/${m[2]}`
}

// Canal pode vir como número (unidades) ou objeto com as unidades dentro.
function vendasDoCanal(v: unknown): number | null {
  if (num(v) != null) return v as number
  if (v && typeof v === 'object') {
    const o = v as Record<string, unknown>
    for (const k of ['vendas', 'vendas_30d', 'un', 'unidades', 'quantidade', 'qtd']) if (num(o[k]) != null) return o[k] as number
  }
  return null
}

const ordemCurva = (c?: string | null) => ({ A: 0, B: 1, C: 2 })[c as 'A' | 'B' | 'C'] ?? 3
const aComprar = (l: Linha) => Math.max(0, num(l.comprar) ?? 0)
const somaComprar = (ls: Linha[]) => ls.reduce((s, l) => s + aComprar(l), 0)

// Número que corre até o valor novo (some com movimento reduzido).
function NumeroCorrido({ valor, reduzir }: { valor: number; reduzir: boolean }) {
  const ref = useRef<HTMLSpanElement>(null)
  const anterior = useRef(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const fmt = (v: number) => Math.round(v).toLocaleString('pt-BR')
    if (reduzir) {
      el.textContent = fmt(valor)
      anterior.current = valor
      return
    }
    const controle = animate(anterior.current, valor, {
      duration: 0.9,
      ease: TINTA,
      onUpdate: (v) => {
        el.textContent = fmt(v)
      },
    })
    anterior.current = valor
    return () => controle.stop()
  }, [valor, reduzir])
  return <span ref={ref} aria-hidden="true" />
}

export function ListaCompraNova({ onVoltar }: { onVoltar: () => void }) {
  const reduzir = !!useReducedMotion()
  const [dados, setDados] = useState<Lista | null>(null)
  const [carregando, setCarregando] = useState(true)
  const [atualizando, setAtualizando] = useState(false)
  const [erro, setErro] = useState('') // erro sem lista nenhuma para mostrar
  const [avisoAtualizar, setAvisoAtualizar] = useState('') // falhou ao atualizar, mas há lista na tela

  const [curva, setCurva] = useState<Curva>('todas')
  const [categoria, setCategoria] = useState('')
  const [soComprar, setSoComprar] = useState(true)
  const [busca, setBusca] = useState('')
  const [ordenar, setOrdenar] = useState<'curva' | 'quantidade'>('curva')

  const idBase = useId()
  const temLista = useRef(false)
  const carregar = useCallback(async (fresh: boolean) => {
    if (fresh) setAtualizando(true)
    setAvisoAtualizar('')
    const falhou = (msg: string) => (temLista.current ? setAvisoAtualizar(msg) : setErro(msg))
    try {
      const r = await fetch(`${API_ORIGIN}/api/lista-compra${fresh ? '?fresh=1' : ''}`, { cache: 'no-store' })
      const corpo = await r.json().catch(() => null)
      if (r.ok && corpo && Array.isArray(corpo.linhas)) {
        temLista.current = true
        setDados(corpo as Lista)
        setErro('')
        return
      }
      falhou((corpo && typeof corpo.erro === 'string' && corpo.erro) || `Não consegui carregar a lista (HTTP ${r.status}).`)
    } catch {
      falhou('Sem conexão com o servidor.')
    } finally {
      setCarregando(false)
      setAtualizando(false)
    }
  }, [])

  useEffect(() => {
    carregar(false)
  }, [carregar])

  // Observação dos cartões, à parte: a leitura no ML demora e não pode segurar a lista.
  const [aCaminho, setACaminho] = useState<Record<string, number>>({})
  useEffect(() => {
    let vivo = true
    fetch(`${API_ORIGIN}/api/lista-compra/a-caminho`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((c) => vivo && c?.disponivel && setACaminho(c.skus ?? {}))
      .catch(() => {})
    return () => {
      vivo = false
    }
  }, [])

  // Curva A→B→C e, dentro dela, maior faturamento primeiro — não depende da ordem em que o WMS manda.
  const linhas = useMemo(
    () =>
      [...(dados?.linhas ?? [])].sort(
        (a, b) => ordemCurva(a.curva) - ordemCurva(b.curva) || (num(b.fat_30d) ?? 0) - (num(a.fat_30d) ?? 0),
      ),
    [dados],
  )

  // Categorias na ordem do produto mais importante de cada uma; "Sem categoria" sempre por último.
  const categoriasPorPrioridade = useMemo(() => {
    const ordem = [...new Set(linhas.map((l) => l.categoria || SEM_CATEGORIA))]
    return [...ordem.filter((c) => c !== SEM_CATEGORIA), ...ordem.filter((c) => c === SEM_CATEGORIA)]
  }, [linhas])

  // Busca + "só comprar" valem para tudo; curva e categoria se cruzam:
  // os contadores de cada um mostram quanto há com o outro aplicado.
  const base = useMemo(() => {
    const termo = normalizar(busca.trim())
    return linhas.filter(
      (l) => (!soComprar || aComprar(l) > 0) && (!termo || normalizar(`${l.sku} ${l.nome || ''}`).includes(termo)),
    )
  }, [linhas, soComprar, busca])
  const daCategoria = useMemo(() => (categoria ? base.filter((l) => (l.categoria || SEM_CATEGORIA) === categoria) : base), [base, categoria])
  const daCurva = useMemo(() => (curva === 'todas' ? base : base.filter((l) => l.curva === curva)), [base, curva])
  const visiveis = useMemo(() => (curva === 'todas' ? daCategoria : daCategoria.filter((l) => l.curva === curva)), [daCategoria, curva])

  const porCurva = useMemo(() => {
    const r = { todas: { n: 0, un: 0 }, A: { n: 0, un: 0 }, B: { n: 0, un: 0 }, C: { n: 0, un: 0 } } as Record<Curva, { n: number; un: number }>
    for (const l of daCategoria) {
      r.todas.n++
      r.todas.un += aComprar(l)
      const c = l.curva as Curva
      if (c in r && c !== 'todas') {
        r[c].n++
        r[c].un += aComprar(l)
      }
    }
    return r
  }, [daCategoria])

  const porCategoria = useMemo(() => {
    const m = new Map<string, number>()
    for (const l of daCurva) m.set(l.categoria || SEM_CATEGORIA, (m.get(l.categoria || SEM_CATEGORIA) ?? 0) + 1)
    return m
  }, [daCurva])

  // Dentro de cada grupo vale a ordem de `linhas` (curva A→C, faturamento).
  // "Mais precisa primeiro" junta tudo numa lista só, da maior quantidade a comprar para a menor.
  const grupos = useMemo((): [string, Linha[]][] => {
    if (ordenar === 'quantidade') {
      const ls = [...visiveis].sort((a, b) => aComprar(b) - aComprar(a))
      return ls.length ? [['Do que mais precisa ao que menos precisa', ls]] : []
    }
    const mapa = new Map<string, Linha[]>()
    for (const c of categoriasPorPrioridade) mapa.set(c, [])
    for (const l of visiveis) mapa.get(l.categoria || SEM_CATEGORIA)?.push(l)
    return [...mapa].filter(([, ls]) => ls.length > 0)
  }, [categoriasPorPrioridade, visiveis, ordenar])

  const totalComprar = somaComprar(visiveis)
  const precisam = visiveis.filter((l) => aComprar(l) > 0).length
  const filtrando = curva !== 'todas' || !!categoria || !!busca.trim() || !soComprar
  const limparFiltros = () => {
    setCurva('todas')
    setCategoria('')
    setBusca('')
    setSoComprar(true)
  }

  const barra = (
    <header className="nvs-lc-barra">
      <button type="button" className="nvs-lc-voltar" onClick={onVoltar} aria-label="Voltar ao NVS">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M14.5 5.5 8 12l6.5 6.5" />
        </svg>
        <span>NVS</span>
      </button>
      <div className="nvs-lc-marca">
        <span className="nvs-lc-marca__icone" aria-hidden="true">
          <svg viewBox="0 0 48 48">
            <path d="M5 8h5l4.5 21h20L39 15H12.5" />
            <path d="M17.5 20.5h17M19 25h12.5" />
            <circle cx="18" cy="37" r="2.8" />
            <circle cx="32" cy="37" r="2.8" />
          </svg>
        </span>
        <h1>Lista de Compra</h1>
      </div>
      {dados && (
        <div className="nvs-lc-barra__fim">
          {dataHora(dados.gerado_em) && <span className="nvs-lc-barra__hora">Lista de {dataHora(dados.gerado_em)}</span>}
          <button type="button" className="nvs-lc-atualizar" onClick={() => carregar(true)}
            disabled={atualizando}
            aria-busy={atualizando || undefined}
            aria-label={atualizando ? 'Atualizando a lista' : 'Atualizar a lista'}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true" className={atualizando ? 'nvs-lc-gira' : undefined}>
              <path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" />
              <path d="M4 3.5V8h4.5" />
              <path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" />
              <path d="M20 20.5V16h-4.5" />
            </svg>
            <span>{atualizando ? 'Atualizando' : 'Atualizar'}</span>
          </button>
        </div>
      )}
    </header>
  )

  if (carregando || !dados) {
    return (
      <div className="nvs-lc">
        {barra}
        <main className="nvs-lc-estado" aria-busy={carregando}>
          <motion.div
            className="nvs-lc-estado__cartao"
            initial={reduzir ? false : { opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ type: 'spring', stiffness: 260, damping: 32 }}
          >
            {carregando ? (
              <>
                <span className="nvs-lc-estado__pulso" aria-hidden="true" />
                <h2>Montando a lista de compra</h2>
                <p>Lendo vendas e estoque no sistema do Júlio.</p>
              </>
            ) : (
              <>
                <span className="nvs-lc-estado__icone nvs-lc-estado__icone--erro" aria-hidden="true">
                  <Icone.alerta tamanho={28} />
                </span>
                <h2>Lista de compra indisponível</h2>
                <p role="alert">{erro || 'Não consegui carregar a lista.'}</p>
                <button type="button" className="nvs-lc-atualizar" onClick={() => carregar(true)} disabled={atualizando}>
                  {atualizando ? 'Tentando' : 'Tentar de novo'}
                </button>
              </>
            )}
          </motion.div>
        </main>
      </div>
    )
  }

  const multiplicador = num(dados.multiplicador)
  const incompletos = linhas.filter((l) => l.incompleto).length
  const fontes = Object.entries(dados.fontes || {})
  const inicio = dia(dados.janela?.inicio, false)
  const fim = dia(dados.janela?.fim, false)
  const comprasDisponivel = dados.compras_disponivel !== false
  const maiorCurva = Math.max(1, porCurva.A.un + porCurva.B.un + porCurva.C.un)

  const entra = (atraso: number) =>
    reduzir
      ? {}
      : {
          initial: { opacity: 0, y: 14 },
          animate: { opacity: 1, y: 0 },
          transition: { type: 'spring' as const, stiffness: 260, damping: 32, delay: atraso },
        }

  return (
    <div className="nvs-lc">
      {barra}

      <main className="nvs-lc-pagina">
        <motion.section className="nvs-lc-hero" aria-labelledby={`${idBase}-hero`} {...entra(0)}>
          <div className="nvs-lc-hero__total">
            <h2 className="nvs-lc-hero__rotulo" id={`${idBase}-hero`}>
              Comprar
            </h2>
            <p className="nvs-lc-hero__num">
              <NumeroCorrido valor={totalComprar} reduzir={reduzir} />
              <span className="nvs-lc-hero__un">un.</span>
            </p>
            <p className="nvs-lc-sr" aria-live="polite">
              Comprar {qtd(totalComprar)} unidades em {plural(precisam, 'produto', 'produtos')}.
            </p>
            <p className="nvs-lc-hero__sub">
              em <strong>{plural(precisam, 'produto', 'produtos')}</strong>
              {visiveis.length !== precisam && <> de {visiveis.length.toLocaleString('pt-BR')} na tela</>}
            </p>
            <p className="nvs-lc-hero__conta">
              {inicio && fim ? `Vendas de ${inicio} a ${fim}` : 'Vendas dos últimos 30 dias'}
              {multiplicador != null && <> × {qtd(multiplicador)} (prazo de fatura)</>}, menos o estoque e o que está em conferência.
            </p>
          </div>

          <div className="nvs-lc-curvas">
            <div className="nvs-lc-curvas__faixa" aria-hidden="true">
              {(['A', 'B', 'C'] as const).map((c) =>
                porCurva[c].un > 0 ? (
                  <span key={c} className={`nvs-lc-curvas__seg nvs-lc-tom--${c}`} style={{ flexGrow: porCurva[c].un / maiorCurva }} />
                ) : null,
              )}
            </div>
            <div className="nvs-lc-curvas__botoes" role="group" aria-label="Filtrar por curva ABC">
              {CURVAS.map((c) => (
                <button
                  key={c}
                  type="button"
                  className={`nvs-lc-curva-btn nvs-lc-tom--${c}`}
                  aria-pressed={curva === c}
                  onClick={() => setCurva(c)}
                >
                  <span className="nvs-lc-curva-btn__nome">
                    {c === 'todas' ? (
                      'Todas'
                    ) : (
                      <>
                        <span className="nvs-lc-letra" aria-hidden="true">
                          {c}
                        </span>
                        <span className="nvs-lc-sr">Curva {c}</span>
                        <span aria-hidden="true">Curva</span>
                      </>
                    )}
                  </span>
                  <span className="nvs-lc-curva-btn__n">{porCurva[c].n.toLocaleString('pt-BR')}</span>
                  <span className="nvs-lc-curva-btn__un">{qtd(porCurva[c].un)} un.</span>
                </button>
              ))}
            </div>
          </div>
        </motion.section>

        <motion.div className="nvs-lc-sinais" {...entra(0.06)}>
          {fontes.length > 0 && (
            <ul className="nvs-lc-fontes" aria-label="Hora de cada leitura">
              {fontes.map(([k, v]) => (
                <li key={k} className={v ? undefined : 'nvs-lc-fontes--sem'}>
                  <span className="nvs-lc-fontes__ponto" aria-hidden="true" />
                  {NOME_FONTE[k] || k} <span className="nvs-lc-fontes__hora">{hora(v) || 'sem leitura'}</span>
                </li>
              ))}
            </ul>
          )}
          {(dados.desatualizada || avisoAtualizar) && (
            <p className="nvs-lc-aviso nvs-lc-aviso--erro" role="alert">
              <Icone.alerta tamanho={18} />
              <span>
                {avisoAtualizar || dados.erro || 'O sistema do Júlio não respondeu.'} Mostrando a última lista boa
                {dataHora(dados.gerado_em) ? `, de ${dataHora(dados.gerado_em)}` : ''}.
              </span>
            </p>
          )}
          {!comprasDisponivel && (
            <p className="nvs-lc-aviso">
              <Icone.link tamanho={18} />
              <span>Não consegui ler as notas fiscais da Entrada de Produtos: a última compra fica em espera nos cartões.</span>
            </p>
          )}
          {incompletos > 0 && (
            <p className="nvs-lc-aviso">
              <Icone.alerta tamanho={18} />
              <span>
                {incompletos === 1 ? '1 produto está' : `${incompletos} produtos estão`} sem leitura do estoque do Galpão: o "Comprar" deles
                pode estar maior do que o real.
              </span>
            </p>
          )}
        </motion.div>

        <div className="nvs-lc-corpo">
          <nav className="nvs-lc-indice" aria-label="Categorias">
            <p className="nvs-lc-indice__titulo">Categorias</p>
            <ul>
              <li>
                <button type="button" className="nvs-lc-indice__item" aria-pressed={!categoria} onClick={() => setCategoria('')}>
                  <span>Todas</span>
                  <span className="nvs-lc-indice__n">{daCurva.length}</span>
                </button>
              </li>
              {categoriasPorPrioridade.map((c) => {
                const n = porCategoria.get(c) ?? 0
                if (n === 0 && categoria !== c) return null
                return (
                  <li key={c}>
                    <button type="button" className="nvs-lc-indice__item" aria-pressed={categoria === c} onClick={() => setCategoria(categoria === c ? '' : c)}>
                      <span>{c}</span>
                      <span className="nvs-lc-indice__n">{n}</span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </nav>

          <div className="nvs-lc-conteudo">
            <div className="nvs-lc-ferramentas" role="search">
              <label className="nvs-lc-busca">
                <Icone.busca tamanho={18} />
                <span className="nvs-lc-sr">Buscar por SKU ou nome</span>
                <input type="search" value={busca} onChange={(e) => setBusca(e.target.value)} placeholder="Buscar SKU ou nome" />
              </label>
              <label className="nvs-lc-categoria">
                <span className="nvs-lc-sr">Categoria</span>
                <select value={categoria} onChange={(e) => setCategoria(e.target.value)}>
                  <option value="">Todas as categorias</option>
                  {[...categoriasPorPrioridade]
                    .sort((a, b) => (a === SEM_CATEGORIA ? 1 : b === SEM_CATEGORIA ? -1 : a.localeCompare(b, 'pt-BR')))
                    .map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                </select>
              </label>
              <label className="nvs-lc-ordem">
                <span className="nvs-lc-sr">Ordem da lista</span>
                <select value={ordenar} onChange={(e) => setOrdenar(e.target.value as 'curva' | 'quantidade')}>
                  <option value="curva">Ordem: curva e faturamento</option>
                  <option value="quantidade">Ordem: mais precisa primeiro</option>
                </select>
              </label>
              <label className="nvs-lc-chave">
                <input type="checkbox" role="switch" checked={soComprar} onChange={(e) => setSoComprar(e.target.checked)} />
                <span className="nvs-lc-chave__trilho" aria-hidden="true" />
                <span>Só o que precisa comprar</span>
              </label>
            </div>

            {grupos.length === 0 ? (
              <div className="nvs-lc-vazio">
                <span className="nvs-lc-estado__icone" aria-hidden="true">
                  <Icone.check tamanho={28} />
                </span>
                <h2>{linhas.length === 0 ? 'Nenhuma venda na janela' : 'Nada com esses filtros'}</h2>
                <p>
                  {linhas.length === 0
                    ? 'O sistema do Júlio não encontrou vendas nos últimos 30 dias.'
                    : soComprar
                      ? 'Nenhum produto precisa de compra com esses filtros.'
                      : 'Mude a curva, a categoria ou a busca.'}
                </p>
                {filtrando && linhas.length > 0 && (
                  <button type="button" className="nvs-lc-atualizar" onClick={limparFiltros}>
                    Limpar filtros
                  </button>
                )}
              </div>
            ) : (
              grupos.map(([nome, itens], i) => {
                const un = somaComprar(itens)
                return (
                  <section key={nome} className="nvs-lc-grupo" aria-labelledby={`${idBase}-cat-${i}`}>
                    <header className="nvs-lc-grupo__topo">
                      <h2 id={`${idBase}-cat-${i}`}>{nome}</h2>
                      <p>
                        {plural(itens.length, 'produto', 'produtos')}
                        {un > 0 && <> · <strong>{qtd(un)} un.</strong> a comprar</>}
                      </p>
                    </header>
                    <div className="nvs-lc-grupo__lista">
                      {itens.map((l, j) => (
                        <CardProduto
                          key={l.sku}
                          linha={l}
                          ordem={j}
                          comprasDisponivel={comprasDisponivel}
                          multiplicador={multiplicador}
                          aCaminho={aCaminho[l.sku.trim().toUpperCase()] ?? 0}
                        />
                      ))}
                    </div>
                  </section>
                )
              })
            )}
          </div>
        </div>
      </main>
    </div>
  )
}

function CardProduto({
  linha: l,
  ordem,
  comprasDisponivel,
  multiplicador,
  aCaminho,
}: {
  linha: Linha
  ordem: number
  comprasDisponivel: boolean
  multiplicador: number | null
  aCaminho: number
}) {
  const [semFoto, setSemFoto] = useState(false)
  const idTitulo = useId()
  const comprar = aComprar(l)
  const canais = Object.entries(l.canais || {})
    .map(([k, v]) => [NOME_FONTE[k] || k, vendasDoCanal(v)] as const)
    .filter((c): c is readonly [string, number] => c[1] != null && c[1] > 0)
  const somaCanais = canais.reduce((s, [, v]) => s + v, 0)
  const est = l.estoque || {}
  const compras = Array.isArray(l.compras) ? l.compras : []
  const [ultima, ...anteriores] = compras
  const cobertura = num(l.cobertura_dias)
  const necessidade = num(l.necessidade)
  const temNoEstoque = (num(est.total) ?? (num(est.galpao) ?? 0) + (num(est.full_ml) ?? 0) + (num(est.full_shopee) ?? 0)) + (num(l.em_conferencia) ?? 0)
  const cobre = necessidade && necessidade > 0 ? Math.min(1, Math.max(0, temNoEstoque / necessidade)) : null
  const curva = l.curva === 'A' || l.curva === 'B' || l.curva === 'C' ? l.curva : null

  return (
    <article
      className={`nvs-lc-card${comprar > 0 ? '' : ' nvs-lc-card--ok'}`}
      aria-labelledby={idTitulo}
      style={{ '--i': Math.min(ordem, 8) } as CSSProperties}
    >
      <div className="nvs-lc-card__produto">
        <div className="nvs-lc-card__foto">
          {l.foto && !semFoto ? (
            <img src={l.foto} alt="" loading="lazy" decoding="async" onError={() => setSemFoto(true)} />
          ) : (
            <Icone.caixa tamanho={30} />
          )}
        </div>
        <div className="nvs-lc-card__ident">
          <div className="nvs-lc-card__selos">
            {curva && (
              <span className={`nvs-lc-card__curva nvs-lc-tom--${curva}`}>
                <span className="nvs-lc-letra" aria-hidden="true">
                  {curva}
                </span>
                Curva {curva}
              </span>
            )}
            {l.incompleto && <span className="nvs-lc-card__tag">Sem leitura do Galpão</span>}
          </div>
          <h3 className="nvs-lc-card__nome" id={idTitulo}>
            {l.nome || l.sku}
          </h3>
          <p className="nvs-lc-card__sku">
            <span>{l.sku}</span>
            {num(l.fat_30d) != null && <span title={reais(l.fat_30d)}>{reaisCurto(l.fat_30d as number)} em 30 dias</span>}
          </p>
        </div>

        <dl className="nvs-lc-card__dados">
          <div className="nvs-lc-dado nvs-lc-dado--vendas">
            <dt>Vendas 30d</dt>
            <dd>
              <strong>{qtd(num(l.vendas_30d))}</strong>
              {canais.length > 0 && (
                <>
                  <span className="nvs-lc-canais__faixa" aria-hidden="true">
                    {canais.map(([nome, v]) => (
                      <span key={nome} style={{ flexGrow: v / somaCanais, background: canalInfo(nome).cor }} />
                    ))}
                  </span>
                  <span className="nvs-lc-canais">
                    {canais.map(([nome, v]) => (
                      <span key={nome}>
                        <span className="nvs-lc-canais__ponto" style={{ background: canalInfo(nome).cor }} aria-hidden="true" />
                        <span className="nvs-lc-sr">{nome}</span>
                        <span aria-hidden="true">{canalInfo(nome).sigla}</span> {qtd(v)}
                      </span>
                    ))}
                  </span>
                </>
              )}
            </dd>
          </div>
          <Dado rotulo="Galpão" valor={num(est.galpao)} />
          <Dado rotulo="Full ML" valor={num(est.full_ml)} />
          <Dado rotulo="Full Shopee" valor={num(est.full_shopee)} />
          <Dado rotulo="Conferência" valor={num(l.em_conferencia)} />
          <div className="nvs-lc-dado">
            <dt>Cobertura</dt>
            <dd>{cobertura == null ? <span className="nvs-lc-dado__sem">sem venda</span> : `${qtd(cobertura)} ${cobertura === 1 ? 'dia' : 'dias'}`}</dd>
          </div>
        </dl>
      </div>

      <div className="nvs-lc-card__lado">
        <div className="nvs-lc-decisao">
          {comprar > 0 ? (
            <p className="nvs-lc-decisao__comprar">
              <span className="nvs-lc-decisao__rotulo">Comprar</span>
              <strong>{qtd(comprar)}</strong>
              <span className="nvs-lc-decisao__un">un.</span>
            </p>
          ) : (
            <p className="nvs-lc-decisao__ok">
              <Icone.check tamanho={20} /> Estoque cobre
            </p>
          )}
          {cobre != null && (
            <div className="nvs-lc-medidor">
              <span className="nvs-lc-medidor__trilho" aria-hidden="true">
                <span style={{ width: `${Math.max(2, cobre * 100)}%` }} />
              </span>
              <span className="nvs-lc-medidor__texto">
                Estoque cobre {Math.round(cobre * 100)}% da meta de {qtd(necessidade)}
                {multiplicador != null && <span className="nvs-lc-medidor__nota"> (vendas × {qtd(multiplicador)})</span>}
              </span>
            </div>
          )}
          {aCaminho > 0 && (
            <p className="nvs-lc-caminho">
              Obs.: <strong>{qtd(aCaminho)} un.</strong> a caminho do Full ML, fora desta conta
            </p>
          )}
        </div>

        <div className="nvs-lc-ticket">
          <h4 className="nvs-lc-ticket__titulo">Última compra</h4>
          {!comprasDisponivel ? (
            <p className="nvs-lc-ticket__espera">
              <Icone.link tamanho={16} />
              <span>Aguardando as notas fiscais</span>
            </p>
          ) : !ultima ? (
            <p className="nvs-lc-ticket__espera">
              <span>Nenhuma nota fiscal deste SKU</span>
            </p>
          ) : (
            <>
              <CompraLinha c={ultima} destaque />
              {anteriores.length > 0 && (
                <details className="nvs-lc-ticket__anteriores">
                  <summary>{plural(anteriores.length, 'compra anterior', 'compras anteriores')}</summary>
                  <ul>
                    {anteriores.map((c, i) => (
                      <li key={i}>
                        <CompraLinha c={c} />
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </div>
      </div>
    </article>
  )
}

function Dado({ rotulo, valor }: { rotulo: string; valor: number | null }) {
  return (
    <div className="nvs-lc-dado">
      <dt>{rotulo}</dt>
      <dd>{valor == null ? <span className="nvs-lc-dado__sem" title="Sem leitura">—</span> : qtd(valor)}</dd>
    </div>
  )
}

function CompraLinha({ c, destaque = false }: { c: Compra; destaque?: boolean }) {
  const quantidade = num(c.quantidade) ?? num(c.qtd)
  const custo = num(c.custo_unitario) ?? num(c.custo)
  const quando = dia(c.data_emissao ?? c.data)
  return (
    <div className={`nvs-lc-compra${destaque ? ' nvs-lc-compra--destaque' : ''}`}>
      <span className="nvs-lc-compra__forn">{c.fornecedor || 'Fornecedor não informado'}</span>
      <span className="nvs-lc-compra__info">
        {quantidade != null && <span>{qtd(quantidade)} un.</span>}
        {custo != null && <span>{reais(custo)}/un.</span>}
        {quando && <span>{quando}</span>}
        {c.nf_numero && <span>NF {c.nf_numero}</span>}
      </span>
    </div>
  )
}

export default ListaCompraNova
