import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { PROMO_TIPOS_COM_PRECO } from './AnunciosMercadoLivre'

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

function LinhaCampanha({ item, c, imposto, preco, onPreco, onAplicar, aplicando }: {
  item: ItemSemPromo
  c: Candidata
  imposto: number
  preco: number | null
  onPreco?: (v: string) => void
  onAplicar: () => void
  aplicando: boolean
}) {
  const editavel = PROMO_TIPOS_COM_PRECO.has(c.type)
  const cupom = ehCupom(c)
  const m = preco != null ? margem(preco, item, bonusDe(c), imposto) : null
  const desc = preco != null && item.preco_cheio > 0 ? (1 - preco / item.preco_cheio) * 100 : 0
  return (
    <tr style={{ borderTop: '1px solid #f0f2f5' }}>
      <td style={{ padding: '.4rem .5rem', fontWeight: 600, color: '#1d2939' }}>{c.name ?? c.type}</td>
      <td style={{ padding: '.4rem .5rem' }}>
        {editavel && onPreco ? (
          <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 2 }}>
            <input
              type="text" inputMode="decimal" defaultValue={preco != null ? preco.toFixed(2) : ''}
              onChange={e => onPreco(e.target.value)}
              aria-label={`Preço na campanha ${c.name ?? c.type}`}
              style={{ width: 80, padding: '.3rem .45rem', border: '1px solid #cfd8dc', borderRadius: 6, fontWeight: 700, textAlign: 'right', fontSize: '.85rem' }}
            />
            {(c.min_discounted_price != null || c.max_discounted_price != null) && (
              <span style={{ fontSize: '.66rem', color: '#98a2b3' }}>
                {c.min_discounted_price != null ? `mín ${brl(c.min_discounted_price)}` : ''}
                {c.min_discounted_price != null && c.max_discounted_price != null ? ' · ' : ''}
                {c.max_discounted_price != null ? `máx ${brl(c.max_discounted_price)}` : ''}
              </span>
            )}
          </span>
        ) : preco != null ? brl(preco) : <span style={{ color: '#98a2b3' }}>—</span>}
      </td>
      <td style={{ padding: '.4rem .5rem', color: '#475467' }}>{cupom ? 'cupom' : desc > 0 ? `-${desc.toFixed(0)}%` : '--'}</td>
      <td style={{ padding: '.4rem .5rem', fontWeight: 700, color: m != null && m < 0 ? '#c62828' : '#067647' }}>
        {m == null || preco == null ? <span style={{ color: '#98a2b3' }}>—</span> : `${brl(m)} (${((m / preco) * 100).toFixed(0)}%)`}
        {cupom && m != null && <div style={{ fontWeight: 400, fontSize: '.66rem', color: '#98a2b3' }}>sem o desconto do cupom</div>}
      </td>
      <td style={{ padding: '.4rem .5rem', textAlign: 'right' }}>
        <button
          onClick={onAplicar} disabled={aplicando || !c.id}
          title={!c.id ? 'Campanha sem id: não dá para inscrever por aqui' : undefined}
          style={{ padding: '.35rem .8rem', background: aplicando || !c.id ? '#98a2b3' : '#3483fa', color: '#fff', border: 'none', borderRadius: 6, fontWeight: 700, fontSize: '.8rem', cursor: aplicando ? 'wait' : !c.id ? 'not-allowed' : 'pointer' }}
        >
          {aplicando ? 'Aplicando…' : 'Aplicar'}
        </button>
      </td>
    </tr>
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
      const preco = (c: Candidata) => (ehCupom(c) ? item.preco_cheio : PROMO_TIPOS_COM_PRECO.has(c.type) ? precoPadrao(c) : precoBase(c))
      const mg = (c: Candidata) => { const p = preco(c); return p == null ? null : margem(p, item, bonusDe(c), imposto) }
      const ma = mg(a), mb = mg(b)
      if (ma == null || mb == null) return ma == null && mb == null ? 0 : ma == null ? 1 : -1
      return mb - ma
    }),
    [item, imposto],
  )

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

  const desde = item.sem_promocao_desde ? `sem promoção há ${haQuanto(item.sem_promocao_desde)}` : 'sem promoção'

  return (
    <div style={{ border: '1px solid #e4e7ec', borderRadius: 10, background: '#fff', overflow: 'hidden' }}>
      <div
        onClick={onToggle} role="button" tabIndex={0} aria-expanded={aberto}
        onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onToggle() } }}
        style={{ display: 'flex', gap: '.75rem', alignItems: 'center', padding: '.7rem .85rem', cursor: 'pointer' }}
      >
        <div style={{ width: 48, height: 48, flexShrink: 0, borderRadius: 8, overflow: 'hidden', background: '#f5f5f5', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          {item.thumbnail ? <img src={item.thumbnail} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : <span style={{ color: '#ccc' }}>--</span>}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 600, fontSize: '.88rem', color: '#1d2939', lineHeight: 1.3 }}>{item.titulo}</div>
          <div style={{ fontSize: '.74rem', color: '#98a2b3', marginTop: 2 }}>
            {item.sku ? `SKU ${item.sku} · ` : ''}{item.item_id} · {brl(item.preco_cheio)} · {desde}
            {item.ultima_promocao ? ` · última: "${item.ultima_promocao}"` : ''}
          </div>
          {item.erro && <div style={{ fontSize: '.74rem', color: '#c62828', marginTop: 2 }}>Verificação falhou: {item.erro}</div>}
        </div>
        <span style={{ color: '#667085', fontSize: '.8rem' }} aria-hidden>{aberto ? '▲' : '▼'}</span>
      </div>
      {aberto && (
        <div style={{ padding: '0 .85rem .75rem' }}>
          {ordenadas.length === 0 ? (
            <div style={{ fontSize: '.82rem', color: '#98a2b3' }}>Nenhuma campanha disponível para este anúncio.</div>
          ) : (
            <div style={{ overflowX: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '.84rem' }}>
                <thead>
                  <tr style={{ textAlign: 'left', color: '#667085', fontSize: '.74rem' }}>
                    <th style={{ padding: '.3rem .5rem' }}>Campanha</th>
                    <th style={{ padding: '.3rem .5rem' }}>Preço final</th>
                    <th style={{ padding: '.3rem .5rem' }}>Desc.</th>
                    <th style={{ padding: '.3rem .5rem' }}>Margem</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {ordenadas.map((c, i) => {
                    const k = chave(c, i)
                    return (
                      <LinhaCampanha
                        key={k} item={item} c={c} imposto={imposto}
                        preco={precoDe(c, k)}
                        onPreco={PROMO_TIPOS_COM_PRECO.has(c.type) ? v => setEditados(p => ({ ...p, [k]: v })) : undefined}
                        onAplicar={() => aplicar(c, k)}
                        aplicando={aplicandoId === k}
                      />
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          {item.custo == null && ordenadas.length > 0 && (
            <div style={{ fontSize: '.72rem', color: '#98a2b3', marginTop: 4 }}>Sem custo cadastrado para este SKU: a margem não pode ser calculada.</div>
          )}
          {erro && (
            <div role="alert" style={{ marginTop: '.5rem', padding: '.5rem .75rem', background: '#ffebee', border: '1px solid #ef5350', borderRadius: 8, color: '#c62828', fontSize: '.82rem' }}>{erro}</div>
          )}
        </div>
      )}
    </div>
  )
}

export function SemPromocaoML({ onTotal }: { onTotal?: (n: number) => void }) {
  const [dados, setDados] = useState<Resposta | null>(null)
  const [carregando, setCarregando] = useState(true)
  const [erro, setErro] = useState('')
  const [aba, setAba] = useState<'com' | 'sem'>('com')
  const [aberto, setAberto] = useState<string | null>(null)
  const [verificando, setVerificando] = useState(false)
  const timer = useRef<number | null>(null)
  const imposto = useMemo(lerImposto, [])

  const carregar = useCallback(async () => {
    try {
      const r = await fetch(`${API_BASE}/api/ml/sem-promocao`, { cache: 'no-store' })
      const d = await r.json()
      if (!r.ok || d.erro) throw new Error(d.erro || `Erro ${r.status}`)
      setDados(d as Resposta)
      setErro('')
      return d as Resposta
    } catch (e) {
      setErro('Não foi possível carregar: ' + String(e instanceof Error ? e.message : e))
      return null
    } finally {
      setCarregando(false)
    }
  }, [])

  useEffect(() => {
    carregar()
    return () => { if (timer.current != null) window.clearTimeout(timer.current) }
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
  const lista = aba === 'com' ? comCampanha : semCampanha

  const abaBtn = (id: 'com' | 'sem', rotulo: string, n: number) => (
    <button
      onClick={() => setAba(id)}
      style={{ padding: '.5rem 1rem', borderRadius: 8, border: '1px solid ' + (aba === id ? '#3483fa' : '#e4e7ec'), background: aba === id ? '#eaf2ff' : '#fff', color: aba === id ? '#1d4ed8' : '#475467', fontWeight: 700, fontSize: '.85rem', cursor: 'pointer' }}
    >
      {rotulo} ({n})
    </button>
  )

  if (carregando) return <div style={{ padding: '2rem', textAlign: 'center', color: '#98a2b3' }}>Carregando…</div>

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '.85rem' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '.75rem', flexWrap: 'wrap' }}>
        <div style={{ fontWeight: 800, color: '#1d2939' }}>{itens.length} anúncios</div>
        <div style={{ fontSize: '.82rem', color: '#667085' }}>
          {dados?.verificado_em ? `verificado há ${haQuanto(dados.verificado_em)}` : 'ainda não verificado'}
          {dados ? ` · ${dados.total_ativos} ativos verificados` : ''}
        </div>
        <button
          onClick={verificarAgora} disabled={verificando}
          style={{ padding: '.4rem .9rem', background: '#f0f0f0', border: '1px solid #ddd', borderRadius: 6, fontWeight: 600, fontSize: '.82rem', cursor: verificando ? 'wait' : 'pointer' }}
        >
          {verificando ? 'Verificando…' : 'Verificar agora'}
        </button>
      </div>

      {erro && <div role="alert" style={{ padding: '.75rem 1rem', background: '#ffebee', border: '1px solid #ef5350', borderRadius: 8, color: '#c62828', fontSize: '.85rem' }}>{erro}</div>}

      <div style={{ display: 'flex', gap: '.5rem', flexWrap: 'wrap' }}>
        {abaBtn('com', 'Com campanha disponível', comCampanha.length)}
        {abaBtn('sem', 'Nenhuma campanha disponível', semCampanha.length)}
      </div>

      {lista.length === 0 ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#98a2b3' }}>
          {itens.length === 0 ? 'Nenhum anúncio sem promoção. 🎉' : 'Nenhum anúncio nesta aba.'}
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '.6rem' }}>
          {lista.map(i => (
            <CartaoItem
              key={i.item_id} item={i} imposto={imposto}
              aberto={aberto === i.item_id}
              onToggle={() => setAberto(a => (a === i.item_id ? null : i.item_id))}
              onAplicado={removerItem}
            />
          ))}
        </div>
      )}
    </div>
  )
}
