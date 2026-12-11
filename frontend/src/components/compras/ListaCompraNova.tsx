import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { API_ORIGIN } from '../../services/api'
import { AbasSegmentadas, Botao, Cartao, EstadoVazio, Selo } from '../../ui/primitivos'
import { Icone } from '../../ui/icones'
import './ListaCompraNova.css'

// A lista vem pronta do sistema do Júlio (WMS) via /api/lista-compra; aqui só se mostra.
// Todo campo é tratado como opcional: o formato é de outro sistema.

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

const SEM_CATEGORIA = 'Sem categoria'
const NOME_FONTE: Record<string, string> = { ml: 'Mercado Livre', shopee: 'Shopee', galpao: 'Galpão', tiktok: 'TikTok' }

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const qtd = (v: number | null | undefined) => (v == null ? '—' : v.toLocaleString('pt-BR', { maximumFractionDigits: 1 }))
const reais = (v: number | null | undefined) =>
  v == null ? '—' : v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 2 })
const normalizar = (t: string) => t.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

function dataHora(iso?: string | null) {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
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
const tomDaCurva = (c?: string | null) => (c === 'A' ? 'info' : c === 'B' ? 'aviso' : 'neutro') as 'info' | 'aviso' | 'neutro'

export function ListaCompraNova() {
  const [dados, setDados] = useState<Lista | null>(null)
  const [carregando, setCarregando] = useState(true)
  const [atualizando, setAtualizando] = useState(false)
  const [erro, setErro] = useState('') // erro sem lista nenhuma para mostrar
  const [avisoAtualizar, setAvisoAtualizar] = useState('') // falhou ao atualizar, mas há lista na tela

  const [curva, setCurva] = useState<Curva>('todas')
  const [categoria, setCategoria] = useState('')
  const [soComprar, setSoComprar] = useState(true)
  const [busca, setBusca] = useState('')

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

  // Curva A→B→C e, dentro dela, maior faturamento primeiro — não depende da ordem em que o WMS manda.
  const linhas = useMemo(
    () =>
      [...(dados?.linhas ?? [])].sort(
        (a, b) => ordemCurva(a.curva) - ordemCurva(b.curva) || (num(b.fat_30d) ?? 0) - (num(a.fat_30d) ?? 0),
      ),
    [dados],
  )

  // Grupos na ordem do produto mais importante de cada categoria;
  // no seletor, ordem alfabética. "Sem categoria" sempre por último.
  const categoriasPorPrioridade = useMemo(() => {
    const ordem = [...new Set(linhas.map((l) => l.categoria || SEM_CATEGORIA))]
    return [...ordem.filter((c) => c !== SEM_CATEGORIA), ...ordem.filter((c) => c === SEM_CATEGORIA)]
  }, [linhas])
  const categorias = useMemo(
    () => [...categoriasPorPrioridade].sort((a, b) => (a === SEM_CATEGORIA ? 1 : b === SEM_CATEGORIA ? -1 : a.localeCompare(b, 'pt-BR'))),
    [categoriasPorPrioridade],
  )

  // Filtros menos a curva: os contadores das abas mostram quanto cada curva tem com o resto aplicado.
  const semCurva = useMemo(() => {
    const termo = normalizar(busca.trim())
    return linhas.filter(
      (l) =>
        (!soComprar || (num(l.comprar) ?? 0) > 0) &&
        (!categoria || (l.categoria || SEM_CATEGORIA) === categoria) &&
        (!termo || normalizar(`${l.sku} ${l.nome || ''}`).includes(termo)),
    )
  }, [linhas, soComprar, categoria, busca])

  const visiveis = useMemo(() => (curva === 'todas' ? semCurva : semCurva.filter((l) => l.curva === curva)), [semCurva, curva])

  // Dentro de cada grupo vale a ordem de `linhas` (curva A→C, faturamento).
  const grupos = useMemo(() => {
    const mapa = new Map<string, Linha[]>()
    for (const c of categoriasPorPrioridade) mapa.set(c, [])
    for (const l of visiveis) mapa.get(l.categoria || SEM_CATEGORIA)?.push(l)
    return [...mapa].filter(([, ls]) => ls.length > 0)
  }, [categoriasPorPrioridade, visiveis])

  const totalComprar = visiveis.reduce((s, l) => s + Math.max(0, num(l.comprar) ?? 0), 0)
  const precisam = visiveis.filter((l) => (num(l.comprar) ?? 0) > 0).length
  const contaCurva = (c: Curva) => (c === 'todas' ? semCurva.length : semCurva.filter((l) => l.curva === c).length)

  if (carregando) {
    return (
      <div className="nvs-lc" aria-busy="true">
        <EstadoVazio icone={<Icone.relogio tamanho={26} />} titulo="Buscando a lista de compra" texto="Lendo vendas e estoque no sistema do Júlio." />
      </div>
    )
  }

  if (!dados) {
    return (
      <div className="nvs-lc">
        <Cartao className="nvs-lc__vazio-cartao">
          <EstadoVazio
            icone={<Icone.alerta tamanho={26} />}
            titulo="Lista de compra indisponível"
            texto={erro || 'Não consegui carregar a lista.'}
            acao={
              <Botao variante="secundario" onClick={() => carregar(true)} carregando={atualizando}>
                Tentar de novo
              </Botao>
            }
          />
        </Cartao>
      </div>
    )
  }

  const multiplicador = num(dados.multiplicador)
  const incompletos = linhas.filter((l) => l.incompleto).length
  const fontes = Object.entries(dados.fontes || {})
  const inicio = dia(dados.janela?.inicio, false)
  const fim = dia(dados.janela?.fim, false)

  return (
    <div className="nvs-lc">
      <header className="nvs-lc__topo">
        <div className="nvs-lc__resumo" aria-live="polite">
          <p className="nvs-lc__resumo-num">
            <strong>{precisam.toLocaleString('pt-BR')}</strong> {precisam === 1 ? 'produto para comprar' : 'produtos para comprar'}
            <span className="nvs-lc__resumo-sep" aria-hidden="true">·</span>
            <strong>{qtd(totalComprar)}</strong> unidades
          </p>
          <p className="nvs-lc__resumo-sub">
            {inicio && fim ? `Vendas de ${inicio} a ${fim}` : 'Vendas dos últimos 30 dias'}
            {multiplicador != null && ` × ${qtd(multiplicador)} (prazo de fatura)`}, menos o estoque e o que está em conferência.
            {dataHora(dados.gerado_em) && ` Lista de ${dataHora(dados.gerado_em)}.`}
          </p>
        </div>
        <Botao variante="secundario" onClick={() => carregar(true)} carregando={atualizando}>
          Atualizar
        </Botao>
      </header>

      <div className="nvs-lc__avisos">
        {(dados.desatualizada || avisoAtualizar) && (
          <p className="nvs-lc__aviso nvs-lc__aviso--erro" role="alert">
            <Icone.alerta tamanho={18} />
            <span>
              {avisoAtualizar || dados.erro || 'O sistema do Júlio não respondeu.'} Mostrando a última lista boa
              {dataHora(dados.gerado_em) ? `, de ${dataHora(dados.gerado_em)}` : ''}.
            </span>
          </p>
        )}
        {dados.compras_disponivel === false && (
          <p className="nvs-lc__aviso">
            <Icone.alerta tamanho={18} />
            <span>As compras anteriores (notas fiscais daqui) não chegaram ao sistema do Júlio: a última compra não aparece nos cards.</span>
          </p>
        )}
        {incompletos > 0 && (
          <p className="nvs-lc__aviso">
            <Icone.alerta tamanho={18} />
            <span>
              {incompletos === 1 ? '1 produto está' : `${incompletos} produtos estão`} sem leitura do estoque do Galpão: o "Comprar" deles
              pode estar maior do que o real.
            </span>
          </p>
        )}
        {fontes.length > 0 && (
          <p className="nvs-lc__fontes">
            <Icone.relogio tamanho={16} />
            <span>
              Leituras:{' '}
              {fontes.map(([k, v], i) => (
                <span key={k} className={v ? undefined : 'nvs-lc__fonte--sem'}>
                  {i > 0 && ' · '}
                  {NOME_FONTE[k] || k} {dataHora(v) || 'sem leitura'}
                </span>
              ))}
            </span>
          </p>
        )}
      </div>

      <div className="nvs-lc__filtros" role="search">
        <div className="nvs-lc__curva">
          <span className="nvs-lc__rotulo" aria-hidden="true">
            Curva
          </span>
          <AbasSegmentadas<Curva>
            rotuloAria="Curva ABC"
            valor={curva}
            onChange={setCurva}
            opcoes={(['todas', 'A', 'B', 'C'] as Curva[]).map((c) => ({
              id: c,
              rotulo: c === 'todas' ? 'Todas' : c,
              contador: contaCurva(c),
            }))}
          />
        </div>
        <label className="nvs-lc__campo">
          <span className="nvs-lc__sr">Categoria</span>
          <select value={categoria} onChange={(e) => setCategoria(e.target.value)}>
            <option value="">Todas as categorias</option>
            {categorias.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <label className="nvs-lc__campo nvs-lc__busca">
          <Icone.busca tamanho={18} />
          <span className="nvs-lc__sr">Buscar por SKU ou nome</span>
          <input type="search" value={busca} onChange={(e) => setBusca(e.target.value)} placeholder="SKU ou nome" />
        </label>
        <label className="nvs-lc__chave">
          <input type="checkbox" checked={soComprar} onChange={(e) => setSoComprar(e.target.checked)} />
          <span>Só o que precisa comprar</span>
        </label>
      </div>

      {grupos.length === 0 ? (
        <Cartao className="nvs-lc__vazio-cartao">
          <EstadoVazio
            icone={<Icone.check tamanho={26} />}
            titulo={linhas.length === 0 ? 'Nenhuma venda na janela' : 'Nada com esses filtros'}
            texto={
              linhas.length === 0
                ? 'O sistema do Júlio não encontrou vendas nos últimos 30 dias.'
                : soComprar
                  ? 'Nenhum produto precisa de compra com esses filtros.'
                  : 'Mude a curva, a categoria ou a busca.'
            }
          />
        </Cartao>
      ) : (
        grupos.map(([nome, itens], i) => (
          <section key={nome} className="nvs-lc__grupo" aria-labelledby={`${idBase}-cat-${i}`}>
            <h2 className="nvs-lc__grupo-titulo" id={`${idBase}-cat-${i}`}>
              {nome}
              <span className="nvs-lc__grupo-cont">
                {itens.length} {itens.length === 1 ? 'produto' : 'produtos'}
              </span>
            </h2>
            <div className="nvs-lc__lista">
              {itens.map((l) => (
                <CardProduto key={l.sku} linha={l} comprasDisponivel={dados.compras_disponivel !== false} multiplicador={multiplicador} />
              ))}
            </div>
          </section>
        ))
      )}
    </div>
  )
}

function CardProduto({ linha: l, comprasDisponivel, multiplicador }: { linha: Linha; comprasDisponivel: boolean; multiplicador: number | null }) {
  const [semFoto, setSemFoto] = useState(false)
  const comprar = Math.max(0, num(l.comprar) ?? 0)
  const canais = Object.entries(l.canais || {})
    .map(([k, v]) => [NOME_FONTE[k] || k, vendasDoCanal(v)] as const)
    .filter(([, v]) => v != null && v > 0)
  const est = l.estoque || {}
  const compras = Array.isArray(l.compras) ? l.compras : []
  const [ultima, ...anteriores] = compras
  const idTitulo = useId()
  const cobertura = num(l.cobertura_dias)

  return (
    <Cartao className={`nvs-lc-card${comprar > 0 ? ' nvs-lc-card--comprar' : ''}`} role="article" aria-labelledby={idTitulo}>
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
            {l.curva && <Selo tom={tomDaCurva(l.curva)}>Curva {l.curva}</Selo>}
            {l.incompleto && <Selo tom="aviso">Sem leitura do Galpão</Selo>}
          </div>
          <h3 className="nvs-lc-card__nome" id={idTitulo}>
            {l.nome || l.sku}
          </h3>
          <p className="nvs-lc-card__sku">{l.sku}</p>
          {num(l.fat_30d) != null && <p className="nvs-lc-card__fat">{reais(l.fat_30d)} em 30 dias</p>}
        </div>
      </div>

      <div className="nvs-lc-card__numeros">
        <div className="nvs-lc-card__comprar">
          {comprar > 0 ? (
            <>
              <span className="nvs-lc-card__comprar-rotulo">Comprar</span>
              <strong className="nvs-lc-card__comprar-num">{qtd(comprar)}</strong>
            </>
          ) : (
            <span className="nvs-lc-card__ok">
              <Icone.check tamanho={18} /> Estoque cobre
            </span>
          )}
          {num(l.necessidade) != null && (
            <span className="nvs-lc-card__meta">
              Meta {qtd(l.necessidade)}
              {multiplicador != null && ` (vendas × ${qtd(multiplicador)})`}
            </span>
          )}
        </div>

        <dl className="nvs-lc-card__dados">
          <div className="nvs-lc-card__dado nvs-lc-card__dado--largo">
            <dt>Vendas 30d</dt>
            <dd>
              <strong>{qtd(num(l.vendas_30d))}</strong>
              {canais.length > 0 && (
                <span className="nvs-lc-card__canais">
                  {canais.map(([nome, v]) => (
                    <span key={nome} className="nvs-lc-card__canal">
                      {nome} {qtd(v)}
                    </span>
                  ))}
                </span>
              )}
            </dd>
          </div>
          <Dado rotulo="Galpão" valor={num(est.galpao)} />
          <Dado rotulo="Full ML" valor={num(est.full_ml)} />
          <Dado rotulo="Full Shopee" valor={num(est.full_shopee)} />
          <Dado rotulo="Em conferência" valor={num(l.em_conferencia)} />
          <div className="nvs-lc-card__dado">
            <dt>Cobertura</dt>
            <dd>{cobertura == null ? 'sem venda' : `${qtd(cobertura)} ${cobertura === 1 ? 'dia' : 'dias'}`}</dd>
          </div>
        </dl>
      </div>

      <div className="nvs-lc-card__compras">
        <h4 className="nvs-lc-card__compras-titulo">Última compra</h4>
        {!comprasDisponivel ? (
          <p className="nvs-lc-card__compras-sem">Indisponível agora</p>
        ) : !ultima ? (
          <p className="nvs-lc-card__compras-sem">Nenhuma nota fiscal deste SKU</p>
        ) : (
          <>
            <CompraLinha c={ultima} destaque />
            {anteriores.length > 0 && (
              <details className="nvs-lc-card__anteriores">
                <summary>
                  {anteriores.length} {anteriores.length === 1 ? 'compra anterior' : 'compras anteriores'}
                </summary>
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
    </Cartao>
  )
}

function Dado({ rotulo, valor }: { rotulo: string; valor: number | null }) {
  return (
    <div className="nvs-lc-card__dado">
      <dt>{rotulo}</dt>
      <dd title={valor == null ? 'Sem leitura' : undefined}>{qtd(valor)}</dd>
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
        {quantidade != null && <span>{qtd(quantidade)} un</span>}
        {custo != null && <span>{reais(custo)}/un</span>}
        {quando && <span>{quando}</span>}
        {c.nf_numero && <span>NF {c.nf_numero}</span>}
      </span>
    </div>
  )
}

export default ListaCompraNova
