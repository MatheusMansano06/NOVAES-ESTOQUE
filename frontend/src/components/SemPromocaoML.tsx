import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { createPortal } from 'react-dom'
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
  start_date?: string | null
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

// Igual ao ML: começa no menor desconto permitido (preço máximo); sem faixa, vale o sugerido.
const precoPadrao = (c: Candidata): number | null => {
  const base = pos(c.max_discounted_price) ?? precoBase(c)
  return base == null ? null : clamp(base, c.min_discounted_price, c.max_discounted_price)
}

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
  UNHEALTHY_STOCK: 'Estoque parado',
  VOLUME: 'Desconto por volume',
  PRE_NEGOTIATED: 'Pré-negociada',
}

// "13 a 24/12" (ou só "até 24/12").
const periodo = (c: Candidata): string | null => {
  const ini = ate(c.start_date), fim = ate(c.finish_date)
  return ini && fim ? `${ini} a ${fim}` : fim ? `até ${fim}` : null
}

// Preço que o ML sugere para a campanha (respeitando mín/máx quando o preço é nosso).
const precoSugerido = (c: Candidata): number | null =>
  PROMO_TIPOS_COM_PRECO.has(c.type) ? precoPadrao(c) : precoBase(c)

function LinhaCampanha({ item, c, imposto, melhor, onParticipar }: {
  item: ItemSemPromo
  c: Candidata
  imposto: number
  melhor: boolean
  onParticipar: () => void
}) {
  const preco = precoSugerido(c)
  const m = preco != null ? margem(preco, item, bonusDe(c), imposto) : null
  const desc = preco != null && item.preco_cheio > 0 ? (1 - preco / item.preco_cheio) * 100 : 0
  const quando = periodo(c)
  const nome = c.name ?? TIPOS[c.type] ?? c.type
  return (
    <li className={`nvs-sp-camp${melhor ? ' nvs-sp-camp--melhor' : ''}`}>
      <div className="nvs-sp-camp__nome">
        <strong>{nome}</strong>
        <span>
          {TIPOS[c.type] ?? c.type}
          {quando && <> · {quando}</>}
          {pos(c.meli_percentage) != null && <> · ML banca {c.meli_percentage}%</>}
        </span>
        {melhor && <em className="nvs-sp-selo">Melhor margem</em>}
      </div>

      <div className="nvs-sp-camp__preco">
        <span className="nvs-sp-rotulo">Preço final</span>
        <b>{preco != null ? brl(preco) : '—'}</b>
        {PROMO_TIPOS_COM_PRECO.has(c.type) && <span className="nvs-sp-faixa">menor desconto · ajusta ao participar</span>}
      </div>

      <div className="nvs-sp-camp__desc">
        <span className="nvs-sp-rotulo">Desconto</span>
        <b>{desc > 0 ? `-${desc.toFixed(0)}%` : '—'}</b>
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
      </div>

      <button
        type="button" className="nvs-sp-aplicar"
        onClick={onParticipar} disabled={!c.id}
        title={!c.id ? 'Campanha sem id: não dá para inscrever por aqui' : undefined}
      >
        Participar
      </button>
    </li>
  )
}

const num2 = (n: number) => n.toFixed(2).replace('.', ',')

// Confirmação no estilo do Mercado Livre: desconto % e preço final andam juntos.
function ModalParticipar({ item, c, imposto, onFechar, onConfirmar }: {
  item: ItemSemPromo
  c: Candidata
  imposto: number
  onFechar: () => void
  onConfirmar: (deal_price?: number) => Promise<void>
}) {
  const editavel = PROMO_TIPOS_COM_PRECO.has(c.type)
  const cheio = item.preco_cheio
  const inicial = precoSugerido(c)
  const descDe = (p: number) => (cheio > 0 ? Math.round((1 - p / cheio) * 1000) / 10 : 0)
  const [precoTxt, setPrecoTxt] = useState(inicial != null ? num2(inicial) : '')
  const [descTxt, setDescTxt] = useState(inicial != null ? String(descDe(inicial)).replace('.', ',') : '')
  const [enviando, setEnviando] = useState(false)
  const [erro, setErro] = useState('')
  const nome = c.name ?? TIPOS[c.type] ?? c.type
  const quando = periodo(c)
  const sugerido = editavel ? pos(c.suggested_discounted_price) : null

  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !enviando) onFechar() }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [enviando, onFechar])

  const lido = parsePreco(precoTxt)
  const preco = editavel ? (Number.isFinite(lido) && lido > 0 ? lido : null) : inicial
  const bonus = bonusDe(c)
  const porSuaConta = preco != null ? Math.max(0, cheio - preco - bonus) : null
  const voceRecebe = preco != null && item.tarifa_pct != null && item.frete_custo != null
    ? preco - (preco * item.tarifa_pct / 100 + (item.tarifa_fixo ?? 0)) - item.frete_custo
    : null
  const m = preco != null ? margem(preco, item, bonus, imposto) : null
  const min = c.min_discounted_price, max = c.max_discounted_price
  const foraDaFaixa = preco != null && ((min != null && preco < min - 0.001) || (max != null && preco > max + 0.001))

  const mudarPreco = (v: string) => {
    setPrecoTxt(v); setErro('')
    const p = parsePreco(v)
    if (Number.isFinite(p) && p > 0) setDescTxt(String(descDe(p)).replace('.', ','))
  }
  const mudarDesc = (v: string) => {
    setDescTxt(v); setErro('')
    const d = parsePreco(v)
    if (Number.isFinite(d) && d >= 0 && d < 100) setPrecoTxt(num2(Math.round(cheio * (1 - d / 100) * 100) / 100))
  }

  const confirmar = async () => {
    if (editavel) {
      if (preco == null) { setErro('Informe um preço final válido.'); return }
      if (min != null && preco < min - 0.001) { setErro(`O preço mínimo desta campanha é ${brl(min)}.`); return }
      if (max != null && preco > max + 0.001) { setErro(`O preço máximo desta campanha é ${brl(max)}.`); return }
    }
    setEnviando(true); setErro('')
    try {
      await onConfirmar(editavel && preco != null ? Math.round(preco * 100) / 100 : undefined)
    } catch (e) {
      setErro(String(e instanceof Error ? e.message : e))
      setEnviando(false)
    }
  }

  // Portal: dentro da lista o modal ficava preso atrás dos cartões (transform cria contexto de empilhamento).
  return createPortal(
    <div className="nvs-sp-modal-fundo" onClick={() => { if (!enviando) onFechar() }}>
      <div className="nvs-sp-modal" role="dialog" aria-modal="true" aria-labelledby="nvs-sp-modal-titulo" onClick={e => e.stopPropagation()}>
        <h2 id="nvs-sp-modal-titulo">Confirme os detalhes da promoção</h2>

        <div className="nvs-sp-modal__produto">
          <span className="nvs-sp-foto">{item.thumbnail ? <img src={item.thumbnail} alt="" /> : null}</span>
          <span>
            <strong>{item.titulo}</strong>
            <small>{item.sku ? `SKU ${item.sku} · ` : ''}{item.item_id}</small>
          </span>
        </div>

        <dl className="nvs-sp-modal__info">
          <dt>Promoção</dt>
          <dd>{nome} <span className="nvs-sp-modal__tipo">{TIPOS[c.type] ?? c.type}</span>{quando && <small> · {quando}</small>}</dd>
          <dt>Preço original</dt>
          <dd><b>{brl(cheio)}</b></dd>
        </dl>

        <div className="nvs-sp-modal__quadro">
          <label className="nvs-sp-modal__linha">
            <span>Desconto</span>
            <span className={`nvs-sp-modal__campo${editavel ? '' : ' nvs-sp-modal__campo--fixo'}`}>
              <input type="text" inputMode="decimal" value={descTxt} readOnly={!editavel}
                onChange={e => mudarDesc(e.target.value)} aria-label="Desconto em porcentagem" />
              <em>%</em>
            </span>
          </label>

          <div className="nvs-sp-modal__linha nvs-sp-modal__linha--leve">
            <span>Por sua conta</span>
            <span>{porSuaConta != null ? `- ${brl(porSuaConta)}` : '—'}</span>
          </div>
          {bonus > 0 && (
            <div className="nvs-sp-modal__linha nvs-sp-modal__linha--leve">
              <span>Mercado Livre banca</span>
              <span>- {brl(bonus)}</span>
            </div>
          )}

          <label className="nvs-sp-modal__linha nvs-sp-modal__linha--forte">
            <span>Preço final</span>
            <span className={`nvs-sp-modal__campo${editavel ? '' : ' nvs-sp-modal__campo--fixo'}${foraDaFaixa ? ' nvs-sp-modal__campo--erro' : ''}`}>
              <em>R$</em>
              <input type="text" inputMode="decimal" value={precoTxt} readOnly={!editavel} autoFocus={editavel}
                onChange={e => mudarPreco(e.target.value)} aria-label="Preço final"
                onKeyDown={e => { if (e.key === 'Enter') confirmar() }} />
            </span>
          </label>
          {editavel && (min != null || max != null) && (
            <p className={`nvs-sp-modal__faixa${foraDaFaixa ? ' nvs-sp-neg' : ''}`}>
              Permitido pelo ML: {min != null ? `mín ${brl(min)}` : ''}{min != null && max != null ? ' · ' : ''}{max != null ? `máx ${brl(max)}` : ''}
              {sugerido != null && Math.abs(sugerido - (preco ?? 0)) > 0.004 && (
                <> · <button type="button" className="nvs-sp-modal__sugerido" onClick={() => mudarPreco(num2(sugerido))}>usar sugerido {brl(sugerido)}</button></>
              )}
            </p>
          )}

          <div className="nvs-sp-modal__linha nvs-sp-modal__linha--forte">
            <span>Você recebe</span>
            <span>{voceRecebe != null ? brl(voceRecebe) : '—'}</span>
          </div>
          <div className="nvs-sp-modal__linha">
            <span>Sua margem</span>
            {m != null && preco != null
              ? <b className={m < 0 ? 'nvs-sp-neg' : 'nvs-sp-posi'}>{brl(m)} <small>{((m / preco) * 100).toFixed(0)}%</small></b>
              : <span className="nvs-sp-nada">{item.custo == null ? 'sem custo cadastrado' : '—'}</span>}
          </div>
          <p className="nvs-sp-modal__nota">"Você recebe" já desconta tarifa e frete do ML; a margem ainda tira custo e imposto ({imposto}%).</p>
        </div>

        {erro && <p role="alert" className="nvs-sp-aviso">{erro}</p>}

        <div className="nvs-sp-modal__acoes">
          <button type="button" className="nvs-sp-aplicar nvs-sp-modal__confirmar" onClick={confirmar}
            disabled={enviando || (editavel && (preco == null || foraDaFaixa))} aria-busy={enviando || undefined}>
            {enviando ? 'Confirmando…' : 'Confirmar'}
          </button>
          <button type="button" className="nvs-sp-modal__cancelar" onClick={onFechar} disabled={enviando}>Cancelar</button>
        </div>
      </div>
    </div>,
    document.body,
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
  const [escolhida, setEscolhida] = useState<Candidata | null>(null)

  // Maior margem primeiro (sem margem calculável vai para o fim); a primeira ganha o selo.
  const ordenadas = useMemo(() => {
    const mg = (c: Candidata) => {
      const p = precoSugerido(c)
      return p == null ? null : margem(p, item, bonusDe(c), imposto)
    }
    return item.candidatas
      .map(c => ({ c, m: mg(c) }))
      .sort((a, b) => (a.m == null || b.m == null ? (a.m == null ? 1 : 0) - (b.m == null ? 1 : 0) : b.m - a.m))
  }, [item, imposto])
  const temMelhor = ordenadas.length > 1 && ordenadas[0].m != null

  // Erro sobe para o modal (ele mostra e continua aberto).
  const participar = async (c: Candidata, deal_price?: number) => {
    const r = await fetch(`${API_BASE}/api/ml/promocoes/itens/${encodeURIComponent(item.item_id)}/inscrever`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ promotion_id: c.id, promotion_type: c.type, ...(deal_price != null ? { deal_price } : {}) }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok || d.erro) throw new Error(d.erro || 'Falha ao inscrever na campanha')
    setEscolhida(null)
    onAplicado(item.item_id)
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
              {ordenadas.map(({ c }, i) => (
                <LinhaCampanha
                  key={chave(c, i)} item={item} c={c} imposto={imposto}
                  melhor={i === 0 && temMelhor}
                  onParticipar={() => setEscolhida(c)}
                />
              ))}
            </ul>
          )}
          {item.custo == null && ordenadas.length > 0 && (
            <p className="nvs-sp-nota">Sem custo cadastrado para este SKU: a margem não pode ser calculada.</p>
          )}
          {item.permalink && (
            <a className="nvs-sp-link" href={item.permalink} target="_blank" rel="noreferrer">Ver anúncio no Mercado Livre</a>
          )}
        </div>
      )}
      {escolhida && (
        <ModalParticipar
          item={item} c={escolhida} imposto={imposto}
          onFechar={() => setEscolhida(null)}
          onConfirmar={dp => participar(escolhida, dp)}
        />
      )}
    </article>
  )
}

type Canal = 'ml' | 'shopee' | 'tiktok'
const CANAIS: { id: Canal; nome: string }[] = [
  { id: 'ml', nome: 'Mercado Livre' },
  { id: 'shopee', nome: 'Shopee' },
  { id: 'tiktok', nome: 'TikTok Shop' },
]

interface ItemCanal {
  id: string
  nome: string
  sku: string
  preco: number | null
  estoque: number | null
  foto: string | null
  variacoes: boolean
  link: string | null
}

interface RespostaCanal {
  verificado_em: string
  total_ativos: number
  campanhas: number
  itens: ItemCanal[]
}

// Shopee e TikTok não têm central de campanhas oferecidas como o ML: o desconto é a loja que cria.
// Então a lista é só quem está ativo e fora de toda campanha de desconto em andamento.
function SemDescontoCanal({ canal, barra }: { canal: Exclude<Canal, 'ml'>; barra: (direita: React.ReactNode) => React.ReactNode }) {
  const [dados, setDados] = useState<RespostaCanal | null>(null)
  const [carregando, setCarregando] = useState(true)
  const [erro, setErro] = useState('')
  const [soEstoque, setSoEstoque] = useState(true)
  const reduzir = useReducedMotion()
  const nome = CANAIS.find(c => c.id === canal)!.nome

  const carregar = useCallback(async (forcar = false) => {
    setCarregando(true)
    try {
      const r = await fetch(`${API_BASE}/api/${canal}/sem-desconto${forcar ? '?forcar=1' : ''}`, { cache: 'no-store' })
      const d = await r.json().catch(() => ({}))
      if (!r.ok || d.erro) throw new Error(d.erro || `Erro ${r.status}`)
      setDados(d as RespostaCanal)
      setErro('')
    } catch (e) {
      setErro('Não foi possível consultar: ' + String(e instanceof Error ? e.message : e))
    } finally {
      setCarregando(false)
    }
  }, [canal])

  useEffect(() => { carregar() }, [carregar])

  const direita = (
    <div className="nvs-lc-barra__fim">
      {dados && <span className="nvs-lc-barra__hora">Consultado {ha(dados.verificado_em)}</span>}
      <button type="button" className="nvs-lc-atualizar" onClick={() => carregar(true)}
        disabled={carregando} aria-busy={carregando || undefined}>
        <svg viewBox="0 0 24 24" aria-hidden="true" className={carregando ? 'nvs-lc-gira' : undefined}>
          <path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" />
          <path d="M4 3.5V8h4.5" />
          <path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" />
          <path d="M20 20.5V16h-4.5" />
        </svg>
        <span>{carregando ? 'Consultando' : 'Consultar agora'}</span>
      </button>
    </div>
  )

  if (!dados) {
    return (
      <div className="nvs-lc">
        {barra(direita)}
        <main className="nvs-lc-estado" aria-busy={carregando}>
          <div className="nvs-lc-estado__cartao">
            {carregando ? (
              <>
                <span className="nvs-lc-estado__pulso" aria-hidden="true" />
                <h2>Procurando anúncios sem desconto</h2>
                <p>Consultando as campanhas e os anúncios ativos na {nome}. Leva alguns segundos.</p>
              </>
            ) : (
              <>
                <span className="nvs-lc-estado__icone nvs-lc-estado__icone--erro" aria-hidden="true">
                  <Icone.alerta tamanho={28} />
                </span>
                <h2>{nome} indisponível</h2>
                <p role="alert">{erro}</p>
                <button type="button" className="nvs-lc-atualizar" onClick={() => carregar(true)}>Tentar de novo</button>
              </>
            )}
          </div>
        </main>
      </div>
    )
  }

  const itens = dados.itens
  const comEstoque = itens.filter(i => (i.estoque ?? 0) > 0)
  const lista = soEstoque ? comEstoque : itens
  const entra = reduzir ? {} : {
    initial: { opacity: 0, y: 14 }, animate: { opacity: 1, y: 0 },
    transition: { type: 'spring' as const, stiffness: 260, damping: 32 },
  }

  return (
    <div className="nvs-lc">
      {barra(direita)}
      <main className="nvs-lc-pagina">
        <motion.section className="nvs-lc-hero" aria-labelledby="nvs-sd-hero" {...entra}>
          <div>
            <h2 className="nvs-lc-hero__rotulo" id="nvs-sd-hero">Sem desconto</h2>
            <p className="nvs-lc-hero__num">
              {itens.length.toLocaleString('pt-BR')}
              <span className="nvs-lc-hero__un">{itens.length === 1 ? 'anúncio' : 'anúncios'}</span>
            </p>
            <p className="nvs-lc-hero__sub">
              de <strong>{dados.total_ativos.toLocaleString('pt-BR')} ativos</strong> na {nome}
            </p>
            <p className="nvs-lc-hero__conta">
              Fora de todas as {dados.campanhas} {dados.campanhas === 1 ? 'campanha' : 'campanhas'} de desconto em andamento.
              Aqui não há campanha oferecida como no ML: o desconto é a loja que cria, no painel da {nome}.
            </p>
          </div>
          <div className="nvs-lc-curvas">
            <div className="nvs-lc-curvas__botoes nvs-sp-filtros" role="group" aria-label="Filtrar anúncios">
              {[
                { on: true, nome: 'Com estoque', n: comEstoque.length, tom: 'A', dica: 'dá para vender já' },
                { on: false, nome: 'Todos', n: itens.length, tom: 'todas', dica: 'sem desconto' },
              ].map(f => (
                <button key={f.nome} type="button" className={`nvs-lc-curva-btn nvs-lc-tom--${f.tom}`}
                  aria-pressed={soEstoque === f.on} onClick={() => setSoEstoque(f.on)}>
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
          <div className="nvs-lc-vazio">
            <span className="nvs-lc-estado__icone" aria-hidden="true">{ICONE_ETIQUETA}</span>
            <h2>{itens.length === 0 ? 'Tudo com desconto' : 'Nada neste filtro'}</h2>
            <p>{itens.length === 0 ? `Todos os anúncios ativos na ${nome} estão em alguma campanha.` : 'Os anúncios sem desconto estão sem estoque.'}</p>
          </div>
        ) : (
          <div className="nvs-sp-lista">
            {lista.map(i => (
              <article key={i.id} className="nvs-sp-item">
                <div className="nvs-sp-item__topo nvs-sp-item__topo--fixo">
                  <span className="nvs-sp-foto">
                    {i.foto && <img src={i.foto} alt="" loading="lazy" />}
                  </span>
                  <span className="nvs-sp-item__texto">
                    <span className="nvs-sp-item__titulo">{i.nome}</span>
                    <span className="nvs-sp-item__meta">
                      {i.sku && <BotaoCopiar rotulo="SKU" valor={i.sku} texto={`SKU ${i.sku}`} />}
                      <BotaoCopiar rotulo="ID" valor={i.id} texto={i.id} />
                      {i.preco != null && <span className="nvs-sp-chip nvs-sp-chip--forte">{i.variacoes ? 'a partir de ' : ''}{brl(i.preco)}</span>}
                      {i.preco == null && i.variacoes && <span className="nvs-sp-chip">com variações</span>}
                      <span>{i.estoque == null ? 'estoque --' : `${i.estoque.toLocaleString('pt-BR')} em estoque`}</span>
                    </span>
                  </span>
                  {i.link && <a className="nvs-sp-link" href={i.link} target="_blank" rel="noreferrer">Abrir na {nome}</a>}
                </div>
              </article>
            ))}
          </div>
        )}
      </main>
    </div>
  )
}

function SeletorCanal({ canal, onCanal }: { canal: Canal; onCanal: (c: Canal) => void }) {
  return (
    <div className="nvs-sp-canais" role="group" aria-label="Marketplace">
      {CANAIS.map(c => (
        <button key={c.id} type="button" aria-pressed={canal === c.id} onClick={() => onCanal(c.id)}>{c.nome}</button>
      ))}
    </div>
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
  const [canal, setCanal] = useState<Canal>('ml')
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

  const montarBarra = (direita: React.ReactNode) => (
    <header className="nvs-lc-barra">
      <button type="button" className="nvs-lc-voltar" onClick={onVoltar} aria-label="Voltar ao NVS">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M14.5 5.5 8 12l6.5 6.5" />
        </svg>
        <span>NVS</span>
      </button>
      <div className="nvs-lc-marca">
        <span className="nvs-lc-marca__icone" aria-hidden="true">{ICONE_ETIQUETA}</span>
        <h1>Sem Promoção</h1>
      </div>
      <SeletorCanal canal={canal} onCanal={setCanal} />
      {direita}
    </header>
  )

  if (canal !== 'ml') return <SemDescontoCanal key={canal} canal={canal} barra={montarBarra} />

  const itens = dados?.itens ?? []
  const comCampanha = itens.filter(i => i.candidatas.length > 0)
  const semCampanha = itens.filter(i => i.candidatas.length === 0)
  const lista = filtro === 'com' ? comCampanha : filtro === 'sem' ? semCampanha : itens
  const maior = Math.max(1, itens.length)

  const barra = montarBarra(
    dados && (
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
    )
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
