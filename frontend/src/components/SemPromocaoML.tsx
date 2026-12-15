import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { PROMO_TIPOS_COM_PRECO } from './AnunciosMercadoLivre'
import { Icone } from '../ui/icones'
// Mesma casca da Lista de Compra (papel, barra, herói, estados); aqui só o que é desta tela.
import './compras/ListaCompraNova.css'
import './SemPromocaoML.css'

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000'

interface Candidata {
  id: string | null
  type: string
  name: string | null
  finish_date?: string | null
  price?: number | null
  original_price?: number | null
  suggested_discounted_price?: number | null
  min_discounted_price?: number | null
  max_discounted_price?: number | null
  meli_percentage?: number | null
}

interface ItemSemPromo {
  item_id: string
  titulo: string
  sku?: string | null
  thumbnail?: string | null
  permalink?: string | null
  preco_cheio: number
  sem_promocao_desde?: string | null
  ultima_promocao?: string | null
  erro?: string | null
  tarifa_pct?: number | null
  tarifa_fixo?: number | null
  frete_custo?: number | null
  custo: number | null
  candidatas: Candidata[]
}

interface Resposta {
  verificado_em: string | null
  total_ativos: number
  itens: ItemSemPromo[]
}

type Filtro = 'com' | 'sem' | 'todos'

const brl = (n: number) => n.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })

// Datas do backend vêm em UTC sem sufixo.
const parseUtc = (iso?: string | null): number | null => {
  if (!iso) return null
  const t = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z')
  return Number.isNaN(t) ? null : t
}

const haQuanto = (iso?: string | null): string => {
  const t = parseUtc(iso)
  if (t == null) return '--'
  const min = Math.max(0, Math.floor((Date.now() - t) / 60000))
  if (min < 1) return 'agora'
  if (min < 60) return `${min} min`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h} h`
  const d = Math.floor(h / 24)
  return `${d} ${d === 1 ? 'dia' : 'dias'}`
}

// "há 5 min" / "agora" (sem "há agora").
const ha = (iso?: string | null): string => {
  const q = haQuanto(iso)
  return q === 'agora' ? 'agora' : `há ${q}`
}

const ate = (iso?: string | null): string | null => {
  const t = parseUtc(iso)
  return t == null ? null : new Date(t).toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' })
}

const lerImposto = (): number => {
  const v = Number(localStorage.getItem('nvs_imposto_pct'))
  return localStorage.getItem('nvs_imposto_pct') != null && Number.isFinite(v) ? v : 9
}

function margem(preco: number, item: ItemSemPromo, bonus: number, imposto: number): number | null {
  if (item.custo == null || item.tarifa_pct == null || item.frete_custo == null) return null
  return preco - (preco * item.tarifa_pct / 100 + (item.tarifa_fixo ?? 0)) - item.frete_custo - item.custo - preco * imposto / 100 + bonus
}

const clamp = (v: number, min?: number | null, max?: number | null) => {
  let r = v
  if (min != null && r < min) r = min
  if (max != null && r > max) r = max
  return r
}

// ML manda price=0 nas candidatas: só vale valor positivo.
const pos = (v?: number | null): number | null => (v != null && v > 0 ? v : null)

const precoBase = (c: Candidata): number | null =>
  pos(c.suggested_discounted_price) ?? pos(c.price) ?? pos(c.max_discounted_price)

const precoPadrao = (c: Candidata): number | null => {
  const base = precoBase(c)
  return base == null ? null : clamp(base, c.min_discounted_price, c.max_discounted_price)
}

// Cupom não muda o preço do anúncio (o vendedor paga o cupom).
const ehCupom = (c: Candidata) => c.type === 'SELLER_COUPON_CAMPAIGN'

const chave = (c: Candidata, i: number) => (c.id ? `${c.type}:${c.id}` : `${c.type}#${i}`)

const parsePreco = (s: string): number => Number(String(s).replace(',', '.'))

const bonusDe = (c: Candidata) => ((c.original_price ?? 0) * (c.meli_percentage ?? 0)) / 100

const TIPOS: Record<string, string> = {
  DEAL: 'Campanha',
  MARKETPLACE_CAMPAIGN: 'Campanha do ML',
  SELLER_CAMPAIGN: 'Campanha própria',
  SMART: 'Co-participação',
  PRICE_MATCHING: 'Preço competitivo',
  PRICE_MATCHING_MELI_ALL: 'Preço competitivo',
  LIGHTNING: 'Relâmpago',
  DOD: 'Oferta do dia',
  SELLER_COUPON_CAMPAIGN: 'Cupom',
  UNHEALTHY_STOCK: 'Estoque parado',
  VOLUME: 'Desconto por volume',
  PRE_NEGOTIATED: 'Pré-negociada',
}

function LinhaCampanha({ item, c, imposto, preco, melhor, onPreco, onAplicar, aplicando }: {
  item: ItemSemPromo
  c: Candidata
  imposto: number
  preco: number | null
  melhor: boolean
  onPreco?: (v: string) => void
  onAplicar: () => void
  aplicando: boolean
}) {
  const editavel = PROMO_TIPOS_COM_PRECO.has(c.type)
  const cupom = ehCupom(c)
  const m = preco != null ? margem(preco, item, bonusDe(c), imposto) : null
  const desc = preco != null && item.preco_cheio > 0 ? (1 - preco / item.preco_cheio) * 100 : 0
  const fim = ate(c.finish_date)
  const nome = c.name ?? TIPOS[c.type] ?? c.type
  return (
    <li className={`nvs-sp-camp${melhor ? ' nvs-sp-camp--melhor' : ''}`}>
      <div className="nvs-sp-camp__nome">
        <strong>{nome}</strong>
        <span>
          {TIPOS[c.type] ?? c.type}
          {fim && <> · até {fim}</>}
          {pos(c.meli_percentage) != null && <> · ML banca {c.meli_percentage}%</>}
        </span>
        {melhor && <em className="nvs-sp-selo">Melhor margem</em>}
      </div>

      <div className="nvs-sp-camp__preco">
        <span className="nvs-sp-rotulo">Preço final</span>
        {editavel && onPreco ? (
          <>
            <label className="nvs-sp-campo">
              <span aria-hidden="true">R$</span>
              <input
                type="text" inputMode="decimal" defaultValue={preco != null ? preco.toFixed(2) : ''}
                onChange={e => onPreco(e.target.value)}
                aria-label={`Preço na campanha ${nome}`}
              />
            </label>
            {(c.min_discounted_price != null || c.max_discounted_price != null) && (
              <span className="nvs-sp-faixa">
                {c.min_discounted_price != null ? `mín ${brl(c.min_discounted_price)}` : ''}
                {c.min_discounted_price != null && c.max_discounted_price != null ? ' · ' : ''}
                {c.max_discounted_price != null ? `máx ${brl(c.max_discounted_price)}` : ''}
              </span>
            )}
          </>
        ) : (
          <b>{preco != null ? brl(preco) : '—'}</b>
        )}
      </div>

      <div className="nvs-sp-camp__desc">
        <span className="nvs-sp-rotulo">Desconto</span>
        <b>{cupom ? 'cupom' : desc > 0 ? `-${desc.toFixed(0)}%` : '—'}</b>
      </div>

      <div className="nvs-sp-camp__margem">
        <span className="nvs-sp-rotulo">Margem</span>
        {m == null || preco == null ? (
          <b className="nvs-sp-nada">—</b>
        ) : (
          <b className={m < 0 ? 'nvs-sp-neg' : 'nvs-sp-posi'}>
            {brl(m)} <small>{((m / preco) * 100).toFixed(0)}%</small>
          </b>
        )}
        {cupom && m != null && <span className="nvs-sp-faixa">sem o desconto do cupom</span>}
      </div>

      <button
        type="button" className="nvs-sp-aplicar"
        onClick={onAplicar} disabled={aplicando || !c.id}
        aria-busy={aplicando || undefined}
        title={!c.id ? 'Campanha sem id: não dá para inscrever por aqui' : undefined}
      >
        {aplicando ? 'Aplicando…' : 'Aplicar'}
      </button>
    </li>
  )
}

// Chip que copia o valor; mostra "Copiado" por um instante.
function BotaoCopiar({ rotulo, valor, texto }: { rotulo: string; valor: string; texto: string }) {
  const [ok, setOk] = useState(false)
  const copiar = async (e: React.MouseEvent) => {
    e.stopPropagation()
    try {
      await navigator.clipboard.writeText(valor)
    } catch {
      // Sem permissão de área de transferência (http): cai no método antigo.
      const t = document.createElement('textarea')
      t.value = valor
      document.body.appendChild(t)
      t.select()
      document.execCommand('copy')
      t.remove()
    }
    setOk(true)
    window.setTimeout(() => setOk(false), 1400)
  }
  return (
    <button type="button" className={`nvs-sp-chip nvs-sp-copiar${ok ? ' nvs-sp-copiar--ok' : ''}`} onClick={copiar}
      title={`Copiar ${rotulo}`} aria-label={ok ? `${rotulo} copiado` : `Copiar ${rotulo} ${valor}`}>
      <span>{ok ? 'Copiado' : texto}</span>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        {ok ? <path d="m5 12.5 4.5 4.5L19 7.5" /> : <><rect x="8.5" y="8.5" width="11" height="11" rx="2.5" /><path d="M15.5 8.5V6.5a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2" /></>}
      </svg>
    </button>
  )
}

function CartaoItem({ item, imposto, aberto, onToggle, onAplicado }: {
  item: ItemSemPromo
  imposto: number
  aberto: boolean
  onToggle: () => void
  onAplicado: (itemId: string) => void
}) {
  // Preço editado por campanha (só tipos com preço); sem edição vale o padrão.
  const [editados, setEditados] = useState<Record<string, string>>({})
  const [aplicandoId, setAplicandoId] = useState<string | null>(null)
  const [erro, setErro] = useState('')

  const precoDe = (c: Candidata, k: string): number | null => {
    if (ehCupom(c)) return item.preco_cheio
    if (PROMO_TIPOS_COM_PRECO.has(c.type)) {
      const e = editados[k]
      const v = e != null ? parsePreco(e) : NaN
      return Number.isFinite(v) && v > 0 ? v : precoPadrao(c)
    }
    return precoBase(c)
  }

  const ordenadas = useMemo(
    () => [...item.candidatas].sort((a, b) => {
      // Cupom vai para o fim: não muda o preço, então a margem dele parece sempre a maior.
      if (ehCupom(a) !== ehCupom(b)) return ehCupom(a) ? 1 : -1
      const preco = (c: Candidata) => (ehCupom(c) ? item.preco_cheio : PROMO_TIPOS_COM_PRECO.has(c.type) ? precoPadrao(c) : precoBase(c))
      const mg = (c: Candidata) => { const p = preco(c); return p == null ? null : margem(p, item, bonusDe(c), imposto) }
      const ma = mg(a), mb = mg(b)
      if (ma == null || mb == null) return ma == null && mb == null ? 0 : ma == null ? 1 : -1
      return mb - ma
    }),
    [item, imposto],
  )

  // "Melhor margem" só entre campanhas que mudam o preço (cupom não mexe no preço e sempre ganharia).
  const melhorKey = useMemo(() => {
    let melhor: { k: string; m: number } | null = null
    ordenadas.forEach((c, i) => {
      if (ehCupom(c)) return
      const p = PROMO_TIPOS_COM_PRECO.has(c.type) ? precoPadrao(c) : precoBase(c)
      const m = p == null ? null : margem(p, item, bonusDe(c), imposto)
      if (m != null && (melhor == null || m > melhor.m)) melhor = { k: chave(c, i), m }
    })
    return (melhor as { k: string } | null)?.k ?? null
  }, [ordenadas, item, imposto])

  const aplicar = async (c: Candidata, k: string) => {
    if (!c.id) return
    let deal_price: number | undefined
    if (PROMO_TIPOS_COM_PRECO.has(c.type)) {
      const v = precoDe(c, k)
      if (!v || v <= 0) { setErro('Informe um preço de oferta válido'); return }
      if (c.min_discounted_price != null && v < c.min_discounted_price) { setErro(`Preço abaixo do mínimo permitido (${brl(c.min_discounted_price)})`); return }
      if (c.max_discounted_price != null && v > c.max_discounted_price) { setErro(`Preço acima do máximo permitido (${brl(c.max_discounted_price)})`); return }
      deal_price = v
    }
    const txt = deal_price != null ? ` por ${brl(deal_price)}` : ''
    if (!window.confirm(`Adicionar "${item.titulo}" à campanha "${c.name ?? c.type}"${txt}?\n\nIsso altera o anúncio no Mercado Livre.`)) return
    setErro('')
    setAplicandoId(k)
    try {
      const r = await fetch(`${API_BASE}/api/ml/promocoes/itens/${encodeURIComponent(item.item_id)}/inscrever`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ promotion_id: c.id, promotion_type: c.type, ...(deal_price != null ? { deal_price } : {}) }),
      })
      const d = await r.json().catch(() => ({}))
      if (!r.ok || d.erro) throw new Error(d.erro || 'Falha ao inscrever na campanha')
      onAplicado(item.item_id)
    } catch (e) {
      setErro(String(e instanceof Error ? e.message : e))
    } finally {
      setAplicandoId(null)
    }
  }

  const n = item.candidatas.length

  return (
    <article className={`nvs-sp-item${aberto ? ' nvs-sp-item--aberto' : ''}`}>
      {/* O topo inteiro abre/fecha no clique; o botão da direita é o controle acessível. SKU e MLB copiam. */}
      <div className="nvs-sp-item__topo" onClick={onToggle}>
        <span className="nvs-sp-foto">
          {item.thumbnail ? <img src={item.thumbnail} alt="" loading="lazy" /> : <Icone.alerta tamanho={20} />}
        </span>
        <span className="nvs-sp-item__texto">
          <span className="nvs-sp-item__titulo">{item.titulo}</span>
          <span className="nvs-sp-item__meta">
            {item.sku && <BotaoCopiar rotulo="SKU" valor={item.sku} texto={`SKU ${item.sku}`} />}
            <BotaoCopiar rotulo="MLB" valor={item.item_id} texto={item.item_id} />
            <span className="nvs-sp-chip nvs-sp-chip--forte">{brl(item.preco_cheio)}</span>
            <span>
              {item.sem_promocao_desde ? `sem promoção ${ha(item.sem_promocao_desde)}` : 'sem promoção'}
              {item.ultima_promocao ? ` · saiu de "${item.ultima_promocao}"` : ''}
            </span>
          </span>
          {item.erro && <span className="nvs-sp-item__erro">Verificação falhou: {item.erro}</span>}
        </span>
        <button
          type="button" className="nvs-sp-abrir" aria-expanded={aberto}
          aria-label={`${aberto ? 'Fechar' : 'Ver'} campanhas de ${item.titulo}`}
          onClick={e => { e.stopPropagation(); onToggle() }}
        >
          <span className={`nvs-sp-contagem${n ? '' : ' nvs-sp-contagem--zero'}`}>
            {n ? `${n} ${n === 1 ? 'campanha' : 'campanhas'}` : 'sem campanha'}
          </span>
          <svg className="nvs-sp-seta" viewBox="0 0 24 24" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </button>
      </div>

      {aberto && (
        <div className="nvs-sp-item__corpo">
          {ordenadas.length === 0 ? (
            <p className="nvs-sp-nota">O Mercado Livre não ofereceu nenhuma campanha para este anúncio agora. A verificação de hora em hora avisa quando aparecer uma.</p>
          ) : (
            <ul className="nvs-sp-camps">
              {ordenadas.map((c, i) => {
                const k = chave(c, i)
                return (
                  <LinhaCampanha
                    key={k} item={item} c={c} imposto={imposto}
                    preco={precoDe(c, k)}
                    melhor={k === melhorKey && ordenadas.length > 1}
                    onPreco={PROMO_TIPOS_COM_PRECO.has(c.type) ? v => setEditados(p => ({ ...p, [k]: v })) : undefined}
                    onAplicar={() => aplicar(c, k)}
                    aplicando={aplicandoId === k}
                  />
                )
              })}
            </ul>
          )}
          {item.custo == null && ordenadas.length > 0 && (
            <p className="nvs-sp-nota">Sem custo cadastrado para este SKU: a margem não pode ser calculada.</p>
          )}
          {item.permalink && (
            <a className="nvs-sp-link" href={item.permalink} target="_blank" rel="noreferrer">Ver anúncio no Mercado Livre</a>
          )}
          {erro && <p role="alert" className="nvs-sp-aviso">{erro}</p>}
        </div>
      )}
    </article>
  )
}

const ICONE_ETIQUETA = (
  <svg viewBox="0 0 48 48">
    <path d="M7 24.5V9h15.5L41 27.5 25.5 43z" />
    <circle cx="15" cy="17" r="2.6" />
    <path d="M21 32l10-10M22.5 23.5h.01M29.5 30.5h.01" />
  </svg>
)

export function SemPromocaoML({ onVoltar, onTotal }: { onVoltar: () => void; onTotal?: (n: number) => void }) {
  const [dados, setDados] = useState<Resposta | null>(null)
  const [carregando, setCarregando] = useState(true)
  const [erro, setErro] = useState('')
  const [filtro, setFiltro] = useState<Filtro>('com')
  const [aberto, setAberto] = useState<string | null>(null)
  const [verificando, setVerificando] = useState(false)
  const timer = useRef<number | null>(null)
  const montado = useRef(true)
  const imposto = useMemo(lerImposto, [])
  const reduzir = useReducedMotion()

  const carregar = useCallback(async () => {
    try {
      const r = await fetch(`${API_BASE}/api/ml/sem-promocao`, { cache: 'no-store' })
      const d = await r.json()
      if (!r.ok || d.erro) throw new Error(d.erro || `Erro ${r.status}`)
      if (montado.current) { setDados(d as Resposta); setErro('') }
      return d as Resposta
    } catch (e) {
      if (montado.current) setErro('Não foi possível carregar: ' + String(e instanceof Error ? e.message : e))
      return null
    } finally {
      if (montado.current) setCarregando(false)
    }
  }, [])

  useEffect(() => {
    montado.current = true
    carregar()
    return () => {
      montado.current = false
      if (timer.current != null) window.clearTimeout(timer.current)
    }
  }, [carregar])

  const verificarAgora = async () => {
    setVerificando(true)
    const antes = dados?.verificado_em ?? null
    try {
      const r = await fetch(`${API_BASE}/api/ml/sem-promocao/verificar`, { method: 'POST' })
      if (!r.ok) throw new Error(`Erro ${r.status}`)
      // Roda em segundo plano no backend (mais de 1 min): consulta a cada 10 s até o verificado_em mudar, no máximo ~3 min.
      let tentativas = 0
      const checar = async () => {
        const d = await carregar()
        if (!montado.current) return
        tentativas += 1
        if (d && d.verificado_em !== antes) { setVerificando(false); return }
        if (tentativas >= 18) {
          setErro('A verificação ainda não terminou (ou falhou), tente recarregar em alguns minutos.')
          setVerificando(false)
          return
        }
        timer.current = window.setTimeout(checar, 10000)
      }
      timer.current = window.setTimeout(checar, 10000)
    } catch (e) {
      setErro('Falha ao iniciar a verificação: ' + String(e instanceof Error ? e.message : e))
      setVerificando(false)
    }
  }

  const removerItem = (itemId: string) => {
    setDados(prev => (prev ? { ...prev, itens: prev.itens.filter(i => i.item_id !== itemId) } : prev))
  }

  // Único ponto que avisa o pai (badge), fora de qualquer updater.
  const totalItens = dados?.itens.length
  useEffect(() => {
    if (totalItens != null) onTotal?.(totalItens)
  }, [totalItens, onTotal])

  const itens = dados?.itens ?? []
  const comCampanha = itens.filter(i => i.candidatas.length > 0)
  const semCampanha = itens.filter(i => i.candidatas.length === 0)
  const lista = filtro === 'com' ? comCampanha : filtro === 'sem' ? semCampanha : itens
  const maior = Math.max(1, itens.length)

  const barra = (
    <header className="nvs-lc-barra">
      <button type="button" className="nvs-lc-voltar" onClick={onVoltar} aria-label="Voltar ao NVS">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M14.5 5.5 8 12l6.5 6.5" />
        </svg>
        <span>NVS</span>
      </button>
      <div className="nvs-lc-marca">
        <span className="nvs-lc-marca__icone" aria-hidden="true">{ICONE_ETIQUETA}</span>
        <h1>Sem Promoção ML</h1>
      </div>
      {dados && (
        <div className="nvs-lc-barra__fim">
          <span className="nvs-lc-barra__hora">
            {dados.verificado_em ? `Verificado ${ha(dados.verificado_em)}` : 'Ainda não verificado'}
          </span>
          <button type="button" className="nvs-lc-atualizar" onClick={verificarAgora}
            disabled={verificando}
            aria-busy={verificando || undefined}
            aria-label={verificando ? 'Verificando os anúncios' : 'Verificar agora'}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true" className={verificando ? 'nvs-lc-gira' : undefined}>
              <path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" />
              <path d="M4 3.5V8h4.5" />
              <path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" />
              <path d="M20 20.5V16h-4.5" />
            </svg>
            <span>{verificando ? 'Verificando' : 'Verificar agora'}</span>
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
                <h2>Procurando anúncios sem promoção</h2>
                <p>Lendo a última verificação do Mercado Livre.</p>
              </>
            ) : (
              <>
                <span className="nvs-lc-estado__icone nvs-lc-estado__icone--erro" aria-hidden="true">
                  <Icone.alerta tamanho={28} />
                </span>
                <h2>Tela indisponível</h2>
                <p role="alert">{erro || 'Não consegui carregar os anúncios.'}</p>
                <button type="button" className="nvs-lc-atualizar" onClick={() => { setCarregando(true); carregar() }}>
                  Tentar de novo
                </button>
              </>
            )}
          </motion.div>
        </main>
      </div>
    )
  }

  const entra = (atraso: number) =>
    reduzir
      ? {}
      : {
          initial: { opacity: 0, y: 14 },
          animate: { opacity: 1, y: 0 },
          transition: { type: 'spring' as const, stiffness: 260, damping: 32, delay: atraso },
        }

  const FILTROS: { id: Filtro; nome: string; n: number; tom: string; dica: string }[] = [
    { id: 'com', nome: 'Com campanha', n: comCampanha.length, tom: 'A', dica: 'dá para aplicar já' },
    { id: 'sem', nome: 'Sem campanha', n: semCampanha.length, tom: 'C', dica: 'ML não ofereceu nada' },
    { id: 'todos', nome: 'Todos', n: itens.length, tom: 'todas', dica: 'fora de promoção' },
  ]

  return (
    <div className="nvs-lc">
      {barra}

      <main className="nvs-lc-pagina">
        <motion.section className="nvs-lc-hero" aria-labelledby="nvs-sp-hero" {...entra(0)}>
          <div>
            <h2 className="nvs-lc-hero__rotulo" id="nvs-sp-hero">Fora de promoção</h2>
            <p className="nvs-lc-hero__num">
              {itens.length.toLocaleString('pt-BR')}
              <span className="nvs-lc-hero__un">{itens.length === 1 ? 'anúncio' : 'anúncios'}</span>
            </p>
            <p className="nvs-lc-hero__sub">
              de <strong>{dados.total_ativos.toLocaleString('pt-BR')} ativos</strong> no Mercado Livre
            </p>
            <p className="nvs-lc-hero__conta">
              Conferido sozinho de hora em hora. Abra o anúncio, compare a margem de cada campanha e aplique a melhor.
            </p>
          </div>

          <div className="nvs-lc-curvas">
            <div className="nvs-lc-curvas__faixa" aria-hidden="true">
              {comCampanha.length > 0 && <span className="nvs-lc-curvas__seg nvs-lc-tom--A" style={{ flexGrow: comCampanha.length / maior }} />}
              {semCampanha.length > 0 && <span className="nvs-lc-curvas__seg nvs-lc-tom--C" style={{ flexGrow: semCampanha.length / maior }} />}
            </div>
            <div className="nvs-lc-curvas__botoes nvs-sp-filtros" role="group" aria-label="Filtrar anúncios">
              {FILTROS.map(f => (
                <button
                  key={f.id} type="button"
                  className={`nvs-lc-curva-btn nvs-lc-tom--${f.tom}`}
                  aria-pressed={filtro === f.id}
                  onClick={() => setFiltro(f.id)}
                >
                  <span className="nvs-lc-curva-btn__nome">{f.nome}</span>
                  <span className="nvs-lc-curva-btn__n">{f.n.toLocaleString('pt-BR')}</span>
                  <span className="nvs-lc-curva-btn__un">{f.dica}</span>
                </button>
              ))}
            </div>
          </div>
        </motion.section>

        {erro && <p role="alert" className="nvs-sp-aviso nvs-sp-aviso--topo">{erro}</p>}

        {lista.length === 0 ? (
          <motion.div className="nvs-lc-vazio" {...entra(0.08)}>
            <span className="nvs-lc-estado__icone" aria-hidden="true">{ICONE_ETIQUETA}</span>
            <h2>{!dados.verificado_em ? 'Ainda não verificado' : itens.length === 0 ? 'Tudo em promoção' : 'Nada neste filtro'}</h2>
            <p>
              {!dados.verificado_em
                ? 'A primeira verificação roda sozinha alguns minutos depois que o sistema sobe. Para ver agora, clique em Verificar agora.'
                : itens.length === 0
                ? 'Todos os anúncios ativos estão em alguma campanha.'
                : filtro === 'com'
                  ? 'Nenhum anúncio fora de promoção tem campanha disponível agora.'
                  : 'Todos os anúncios fora de promoção têm campanha disponível.'}
            </p>
          </motion.div>
        ) : (
          <motion.div className="nvs-sp-lista" {...entra(0.08)}>
            {lista.map(i => (
              <CartaoItem
                key={i.item_id} item={i} imposto={imposto}
                aberto={aberto === i.item_id}
                onToggle={() => setAberto(a => (a === i.item_id ? null : i.item_id))}
                onAplicado={removerItem}
              />
            ))}
          </motion.div>
        )}
      </main>
    </div>
  )
}
