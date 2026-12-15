import { forwardRef, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import {
  animate,
  motion,
  stagger,
  useAnimate,
  useAnimationFrame,
  useMotionValue,
  useReducedMotion,
  useSpring,
  useTransform,
  type MotionStyle,
  type MotionValue,
  type Transition,
} from 'motion/react'
import './HubNVS.css'

export type DestinoHub = 'central-devolucoes' | 'notas-fiscais' | 'full-operacoes' | 'lista-compra' | 'sem-promocao-ml'
export type OperadorHub = { id: number; nome: string }

// Sem PIN (adendo 2): o Hub sempre começa em repouso e o logo sempre abre.
type Props = {
  iniciarAberto?: boolean // voltando de uma ferramenta: já abre nos cartões, sem órbita nem desdobrar
  entrando: boolean // entrada do operador em andamento
  erro: string // falha ao entrar como operador (aparece na escolha)
  operadores: OperadorHub[]
  onAbrir: (destino: DestinoHub, operadorId: number) => void
}

// repouso → abrindo (carta desdobra e vira folha) → aberto → fechando (reverso) → repouso
type Fase = 'repouso' | 'abrindo' | 'aberto' | 'fechando'

// ── Curvas ────────────────────────────────────────────────────────────────
const FADE: Transition = { duration: 0.2, ease: 'easeOut' }
const MOLA_ABRE_ABA: Transition = { type: 'spring', stiffness: 150, damping: 18, restDelta: 0.5 } // passa um tiquinho do plano: papel
const MOLA_DOBRA_ABA: Transition = { type: 'spring', stiffness: 170, damping: 26, restDelta: 0.5 } // sem overshoot: não atravessa o meio
const MOLA_FOLHA: Transition = { type: 'spring', stiffness: 260, damping: 32, restDelta: 0.5 }
const MOLA_PAINEL: Transition = { type: 'spring', stiffness: 300, damping: 30, restDelta: 0.001 }
const MOLA_PAINEL_VOLTA: Transition = { type: 'spring', stiffness: 380, damping: 36, restDelta: 0.001 }
const SAI: [number, number, number, number] = [0.55, 0, 0.8, 0.2]
const CHEGA: [number, number, number, number] = [0.16, 1, 0.3, 1]
const TINTA: [number, number, number, number] = [0.22, 1, 0.36, 1]

// ── Órbitas 3D: anéis no plano horizontal, vistos de cima (elevação) e girados na tela (rolagem) ──
const ORBITAS = [
  { escala: 1, elevacao: 17, rolagem: -12, periodo: 40 },
  { escala: 0.74, elevacao: 27, rolagem: 16, periodo: 46 },
]
type Orbita = (typeof ORBITAS)[number]
const FOCO = 2000 // distância da câmera (px): perspectiva
const RAD = Math.PI / 180
const AMOSTRAS = 120
const ESPALHA = 1.8 // na abertura o raio vai a 1 + ESPALHA
const VEL_EXPLOSAO = 40
const raioBase = (largura: number) => Math.min(560, Math.max(190, largura * 0.36))

// Logos oficiais (public/assets/marcas), cada um num ícone de app.
const SELOS = [
  { id: 'ml', orbita: 0, fase: 0.5, logo: '/assets/marcas/mercado-livre-emblema.svg' },
  { id: 'tiktok', orbita: 0, fase: 0.5 + Math.PI, logo: '/assets/marcas/tiktok.svg' },
  { id: 'shopee', orbita: 1, fase: 2.4, logo: '/assets/marcas/shopee-sacola.svg' },
]

const FERRAMENTAS: { destino: DestinoHub; titulo: string; icone: ReactNode }[] = [
  { destino: 'central-devolucoes', titulo: 'Devoluções', icone: <IconeDevolucoes /> },
  { destino: 'notas-fiscais', titulo: 'Entrada de Produtos', icone: <IconeEntrada /> },
  { destino: 'full-operacoes', titulo: 'Separação FULL', icone: <IconeSeparacao /> },
  { destino: 'lista-compra', titulo: 'Lista de Compra', icone: <IconeListaCompra /> },
  { destino: 'sem-promocao-ml', titulo: 'Sem Promoção ML', icone: <IconeSemPromocao /> },
]

// Círculo de cada operador: tons suaves, fixos pelo id (o mesmo nome tem sempre a mesma cor).
const TONS = ['#e3edff/#1f4fd1', '#fff1d6/#a35c00', '#dff5e6/#1d7a43', '#ffe3e8/#b4233f', '#ece6ff/#5b3cc4', '#dcf3f5/#11707a']
const tom = (id: number) => {
  const [fundo, tinta] = TONS[Math.abs(id) % TONS.length].split('/')
  return { '--tom-fundo': fundo, '--tom-tinta': tinta } as CSSProperties
}
const inicial = (nome: string) => nome.trim().charAt(0).toLocaleUpperCase('pt-BR') || '?'

const LOGO = '/assets/nvs-tech-logo.png' // recortado e com fundo transparente (gerado do .jpeg)
const espera = (ms: number) => new Promise((r) => setTimeout(r, ms))
const inerte = (sim: boolean) => (sim ? { inert: '' } : {})

export function HubNVS({ iniciarAberto = false, entrando, erro, operadores, onAbrir }: Props) {
  const reduzir = !!useReducedMotion()
  const [escopo, animar] = useAnimate<HTMLDivElement>()
  const logoRef = useRef<HTMLButtonElement>(null)
  const [fase, setFase] = useState<Fase>(iniciarAberto ? 'aberto' : 'repouso')
  const [orbitaFora, setOrbitaFora] = useState(iniciarAberto)
  // Montou já aberto: folha e cartões aparecem prontos (classe tira o "invisível até animar").
  const [pronto, setPronto] = useState(iniciarAberto)
  // Ferramenta escolhida: o cartão vira um painel com os operadores (quem está usando?).
  const [escolhido, setEscolhido] = useState<DestinoHub | null>(null)
  const painelRef = useRef<HTMLDivElement>(null)
  const cartaoEscolhido = useRef<HTMLButtonElement | null>(null)
  const trocandoEscolha = useRef(false)

  // Carta dobrada em três: aba de cima dobrada por cima (-180°), aba de baixo por baixo (180°).
  const giroCima = useMotionValue(iniciarAberto ? 0 : -180)
  const giroBaixo = useMotionValue(iniciarAberto ? 0 : 180)
  const ergue = useMotionValue(iniciarAberto ? 1 : 0) // 0 → 1 durante o desdobrar (sobe e assenta)
  const inclina = useInclinacao(!reduzir)

  const abrir = async () => {
    if (fase !== 'repouso' || !logoRef.current) return
    if (!reduzir) await animate(logoRef.current, { scale: 0.96 }, { duration: 0.1, ease: [0.4, 0, 0.2, 1] })
    setFase('abrindo')
  }
  const fechar = () => setFase((f) => (f === 'aberto' ? 'fechando' : f))

  useEffect(() => {
    if (fase !== 'abrindo' && fase !== 'fechando') return
    // Fase mudou (ou desmontou) no meio: a sequência antiga para no próximo passo.
    let cancelada = false
    const vivo = () => !cancelada
    const hub = escopo.current
    const folha = hub.querySelector<HTMLElement>('.hub-folha')!
    const carta = hub.querySelector<HTMLElement>('.hub-carta')!

    const abrirSimples = () =>
      Promise.all([
        animar('.hub-palco', { opacity: 0 }, FADE),
        animar('.hub-folha, .hub-cartao, .hub-voltar', { opacity: 1 }, FADE),
      ])
    const fecharSimples = () =>
      Promise.all([animar('.hub-aberto', { opacity: 0 }, FADE), animar('.hub-palco', { opacity: 1 }, FADE)])

    const abrirCarta = async () => {
      setOrbitaFora(true)
      // O cartão de vidro vira a carta dobrada (o logo fica no mesmo lugar, no verso da aba).
      await Promise.all([
        animar('.hub-centro', { opacity: 0, scale: 0.985 }, { duration: 0.2, ease: 'easeOut' }),
        animar(carta, { opacity: 1 }, { duration: 0.14 }),
      ])
      if (!vivo()) return
      const cima = animate(giroCima, 0, MOLA_ABRE_ABA)
      animate(ergue, 1, { duration: 0.75, ease: 'easeInOut' })
      await espera(130)
      if (!vivo()) return
      const baixo = animate(giroBaixo, 0, MOLA_ABRE_ABA)
      await Promise.all([cima.finished, baixo.finished])
      if (!vivo()) return
      // Plana: troca pela folha única (igual, sem vincos) e ela cresce até cobrir a tela.
      animar(folha, { opacity: 1 }, { duration: 0 })
      animar(carta, { opacity: 0 }, { duration: 0 })
      const cresce = animar(folha, { width: hub.clientWidth, height: hub.clientHeight, borderRadius: 0 }, MOLA_FOLHA)
      await espera(200)
      if (!vivo()) return
      // Os cartões aparecem como tinta impressa na folha.
      const imprime = animar(
        '.hub-cartao',
        { opacity: [0, 1], filter: ['blur(6px)', 'blur(0px)'], y: [8, 0], scale: [0.985, 1] },
        { delay: stagger(0.08), duration: 0.5, ease: TINTA },
      )
      animar('.hub-voltar', { opacity: [0, 1], x: [-8, 0] }, { duration: 0.3, ease: CHEGA })
      await Promise.all([cresce, imprime])
      if (!vivo()) return
      folha.style.width = '100%'
      folha.style.height = '100%'
    }

    const fecharCarta = async () => {
      animar('.hub-voltar', { opacity: 0 }, { duration: 0.15 })
      await animar(
        '.hub-cartao',
        { opacity: 0, filter: 'blur(4px)', y: 4 },
        { delay: stagger(0.04, { from: 'last' }), duration: 0.2, ease: [0.4, 0, 1, 1] },
      )
      if (!vivo()) return
      await animar(folha, { width: folha.offsetWidth, height: folha.offsetHeight }, { duration: 0 })
      await animar(folha, { width: carta.offsetWidth, height: carta.offsetHeight * 3, borderRadius: 4 }, MOLA_FOLHA)
      if (!vivo()) return
      animar(carta, { opacity: 1 }, { duration: 0 })
      animar(folha, { opacity: 0 }, { duration: 0 })
      const baixo = animate(giroBaixo, 180, MOLA_DOBRA_ABA)
      animate(ergue, 0, { duration: 0.7, ease: 'easeInOut' })
      await espera(130)
      if (!vivo()) return
      const cima = animate(giroCima, -180, MOLA_DOBRA_ABA)
      await Promise.all([baixo.finished, cima.finished])
      if (!vivo()) return
      setOrbitaFora(false)
      await Promise.all([
        animar(carta, { opacity: 0 }, { duration: 0.22 }),
        animar('.hub-centro', { opacity: 1, scale: 1 }, { duration: 0.35, ease: CHEGA }),
      ])
    }

    const indo = fase === 'abrindo'
    const rodar = reduzir ? (indo ? abrirSimples : fecharSimples) : indo ? abrirCarta : fecharCarta
    rodar().then(() => vivo() && setFase(indo ? 'aberto' : 'repouso'))
    return () => {
      cancelada = true
    }
  }, [fase, reduzir, escopo, animar, giroCima, giroBaixo, ergue])

  // Cartão escolhido "levanta" e vira o painel (FLIP: o painel nasce do retângulo do cartão); os outros recuam.
  const distanciaAteCartao = () => {
    const a = cartaoEscolhido.current!.getBoundingClientRect()
    const b = painelRef.current!.getBoundingClientRect()
    return {
      x: a.left + a.width / 2 - (b.left + b.width / 2),
      y: a.top + a.height / 2 - (b.top + b.height / 2),
      scaleX: a.width / b.width,
      scaleY: a.height / b.height,
    }
  }
  const conteudoDoPainel = () => [...painelRef.current!.querySelectorAll<HTMLElement>('.hub-escolha-conteudo > *, .hub-pessoa')]

  useEffect(() => {
    const painel = painelRef.current
    const cartao = cartaoEscolhido.current
    if (!escolhido || !painel || !cartao) return
    let cancelada = false
    trocandoEscolha.current = true
    const outros = [...escopo.current.querySelectorAll<HTMLElement>('.hub-cartao')].filter((c) => c !== cartao)
    const focar = () =>
      (painel.querySelector<HTMLButtonElement>('.hub-pessoa') ?? painel.querySelector<HTMLButtonElement>('.hub-escolha-voltar'))?.focus()
    const rodar = async () => {
      animar('.hub-voltar', { opacity: 0 }, { duration: 0.15 })
      if (reduzir) {
        animar([...outros, cartao], { opacity: 0 }, FADE)
        animar(conteudoDoPainel(), { opacity: 1 }, FADE)
        await animar(painel, { opacity: [0, 1] }, FADE)
        return
      }
      const de = distanciaAteCartao()
      animar(outros, { scale: 0.92, opacity: 0.2, filter: 'blur(4px)' }, { duration: 0.4, ease: CHEGA })
      animar(cartao, { opacity: 0 }, { duration: 0.18, delay: 0.05 })
      animar(conteudoDoPainel(), { opacity: 0 }, { duration: 0 })
      // A cauda da mola é imperceptível: o conteúdo não espera ela assentar.
      const voo = animar(
        painel,
        { x: [de.x, 0], y: [de.y, 0], scaleX: [de.scaleX, 1], scaleY: [de.scaleY, 1], opacity: [1, 1] },
        MOLA_PAINEL,
      )
      await Promise.race([voo, espera(320)])
      if (cancelada) return
      // Conteúdo entra depois do painel no tamanho certo (escala não distorce texto); pessoas em stagger.
      animar([...painel.querySelectorAll('.hub-escolha-conteudo > *')], { opacity: [0, 1], y: [6, 0] }, { duration: 0.3, ease: TINTA })
      const pessoas = [...painel.querySelectorAll('.hub-pessoa')]
      if (pessoas.length)
        await animar(pessoas, { opacity: [0, 1], y: [10, 0], scale: [0.92, 1] }, { delay: stagger(0.05, { startDelay: 0.06 }), duration: 0.38, ease: TINTA })
    }
    rodar().then(() => {
      trocandoEscolha.current = false
      if (!cancelada) focar()
    })
    return () => {
      cancelada = true
      trocandoEscolha.current = false
    }
  }, [escolhido, reduzir, escopo, animar])

  const voltarAosCartoes = async () => {
    const painel = painelRef.current
    const cartao = cartaoEscolhido.current
    if (!escolhido || !painel || !cartao || trocandoEscolha.current) return
    trocandoEscolha.current = true
    const outros = [...escopo.current.querySelectorAll<HTMLElement>('.hub-cartao')].filter((c) => c !== cartao)
    if (reduzir) {
      animar(painel, { opacity: 0 }, FADE)
      await animar([...outros, cartao], { opacity: 1 }, FADE)
    } else {
      await animar(conteudoDoPainel(), { opacity: 0 }, { duration: 0.12 })
      await Promise.race([animar(painel, distanciaAteCartao(), MOLA_PAINEL_VOLTA), espera(300)])
      animar(cartao, { opacity: 1 }, { duration: 0.12 })
      animar(painel, { opacity: 0 }, { duration: 0.12 })
      await animar(outros, { scale: 1, opacity: 1, filter: 'blur(0px)' }, { duration: 0.3, ease: CHEGA })
    }
    animar('.hub-voltar', { opacity: 1 }, { duration: 0.2 })
    trocandoEscolha.current = false
    setEscolhido(null)
    requestAnimationFrame(() => cartao.focus()) // depois do render que tira o inert dos cartões
  }

  // Hub fechou (ou a sessão caiu): a próxima abertura começa dos cartões.
  useEffect(() => {
    if (fase !== 'repouso') return
    setEscolhido(null)
    setPronto(false)
  }, [fase])

  // Esc: com a escolha aberta volta aos cartões; senão fecha o Hub. Ref evita re-registrar a cada render.
  const aoEsc = useRef(() => {})
  aoEsc.current = () => (escolhido ? voltarAosCartoes() : setFase('fechando'))
  useEffect(() => {
    if (fase !== 'aberto') return
    const tecla = (e: KeyboardEvent) => e.key === 'Escape' && aoEsc.current()
    window.addEventListener('keydown', tecla)
    return () => window.removeEventListener('keydown', tecla)
  }, [fase])

  // Foco: abriu → primeiro cartão; fechou → logo.
  const faseAnterior = useRef(fase)
  useEffect(() => {
    const antes = faseAnterior.current
    faseAnterior.current = fase
    if (fase === 'aberto') escopo.current?.querySelector<HTMLButtonElement>('.hub-cartao')?.focus()
    if (fase === 'repouso' && antes === 'fechando') logoRef.current?.focus()
  }, [fase, escopo])

  const voltando = fase === 'fechando'

  return (
    <div className="hub" ref={escopo}>
      <svg className="hub-defs" aria-hidden="true">
        <filter id="hub-desfoque">
          <feGaussianBlur stdDeviation="0.7" />
        </filter>
      </svg>

      {fase !== 'aberto' && (
        <motion.div
          className="hub-palco"
          initial={voltando && reduzir ? { opacity: 0 } : false}
          {...inerte(fase !== 'repouso')}
        >
          <Orbitas fora={orbitaFora} parado={reduzir} inclina={inclina} />

          <motion.div className="hub-centro" initial={voltando && !reduzir ? { opacity: 0, scale: 0.985 } : false}>
            <motion.div
              className="hub-sombra-logo"
              aria-hidden="true"
              animate={reduzir ? undefined : { scale: [1, 0.9, 1], opacity: [1, 0.7, 1] }}
              transition={{ duration: 4, repeat: Infinity, ease: 'easeInOut' }}
            />
            <motion.div
              className="hub-respira"
              style={{ rotateX: inclina.x, rotateY: inclina.y, transformPerspective: 1100 }}
              animate={reduzir ? undefined : { scale: [1, 1.02, 1], y: [0, -4, 0] }}
              transition={{ duration: 4, repeat: Infinity, ease: 'easeInOut' }}
            >
              <button
                ref={logoRef}
                type="button"
                className="hub-logo"
                aria-label="Abrir NVS"
                onClick={abrir}
              >
                <img src={LOGO} alt="" draggable={false} />
              </button>
            </motion.div>
          </motion.div>
        </motion.div>
      )}

      {fase !== 'repouso' && (
        <div
          className={`hub-aberto${reduzir ? ' hub-aberto--simples' : ''}${pronto ? ' hub-aberto--pronto' : ''}`}
          {...inerte(fase !== 'aberto')}
        >
          {!reduzir && <Carta giroCima={giroCima} giroBaixo={giroBaixo} ergue={ergue} />}
          <div className="hub-folha hub-papel" />

          <button type="button" className="hub-voltar" onClick={fechar} aria-label="Voltar ao NVS" {...inerte(!!escolhido)}>
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M14.5 5.5 8 12l6.5 6.5" />
            </svg>
            <span>NVS</span>
          </button>

          <nav className="hub-cartoes" aria-label="Ferramentas" {...inerte(!!escolhido)}>
            {FERRAMENTAS.map((f) => (
              <button
                key={f.destino}
                type="button"
                className="hub-cartao"
                onClick={(e) => {
                  if (trocandoEscolha.current) return
                  cartaoEscolhido.current = e.currentTarget
                  setEscolhido(f.destino)
                }}
              >
                <span className="hub-cartao-icone">{f.icone}</span>
                <span className="hub-cartao-titulo">{f.titulo}</span>
                <span className="hub-cartao-seta" aria-hidden="true">
                  <svg viewBox="0 0 24 24">
                    <path d="M9.5 6.5 15 12l-5.5 5.5" />
                  </svg>
                </span>
              </button>
            ))}
          </nav>

          {escolhido && (
            <Escolha
              ref={painelRef}
              ferramenta={FERRAMENTAS.find((f) => f.destino === escolhido)!}
              operadores={operadores}
              entrando={entrando}
              erro={erro}
              onVoltar={voltarAosCartoes}
              onEscolher={(id) => !entrando && onAbrir(escolhido, id)}
            />
          )}
        </div>
      )}
    </div>
  )
}

// ── Quem está usando? Operadores ativos (só da API) como círculos com a inicial ──
type PropsEscolha = {
  ferramenta: (typeof FERRAMENTAS)[number]
  operadores: OperadorHub[]
  entrando: boolean
  erro: string
  onVoltar: () => void
  onEscolher: (operadorId: number) => void
}

const Escolha = forwardRef<HTMLDivElement, PropsEscolha>(function Escolha(p, ref) {
  return (
    <div ref={ref} className="hub-escolha" role="group" aria-labelledby="hub-escolha-titulo" aria-busy={p.entrando}>
      <div className="hub-escolha-conteudo">
        <div className="hub-escolha-topo">
          <button type="button" className="hub-escolha-voltar" onClick={p.onVoltar} aria-label="Voltar às ferramentas">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M14.5 5.5 8 12l6.5 6.5" />
            </svg>
          </button>
          <span className="hub-cartao-icone hub-escolha-icone">{p.ferramenta.icone}</span>
          <div className="hub-escolha-textos">
            <h2 id="hub-escolha-titulo">{p.ferramenta.titulo}</h2>
            <p>Quem está usando?</p>
          </div>
        </div>
        {p.operadores.length === 0 && <p className="hub-escolha-vazio">Nenhum operador ativo</p>}
        {p.erro && (
          <p className="hub-escolha-erro" role="alert">
            {p.erro}
          </p>
        )}
      </div>
      {p.operadores.length > 0 && (
        <ul className="hub-pessoas">
          {p.operadores.map((o) => (
            <li key={o.id}>
              <button type="button" className="hub-pessoa" style={tom(o.id)} onClick={() => p.onEscolher(o.id)}>
                <span className="hub-pessoa-inicial" aria-hidden="true">
                  {inicial(o.nome)}
                </span>
                <span className="hub-pessoa-nome">{o.nome}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
})

// ── Carta de papel: três painéis, as abas giram em 3D nas dobras ─────────
function Carta({ giroCima, giroBaixo, ergue }: { giroCima: MotionValue<number>; giroBaixo: MotionValue<number>; ergue: MotionValue<number> }) {
  // Dobrada, a aba de cima fica por cima da de baixo (z) — sem z-fighting.
  const zCima = useTransform(giroCima, [-180, 0], [2, 0])
  const zBaixo = useTransform(giroBaixo, [180, 0], [1, 0])
  // Luz: a face interna escurece enquanto está inclinada; os vincos somem quando a folha planifica.
  const sombraCima = useTransform(giroCima, [-180, -90, -40, 0], [0, 0.55, 0.3, 0])
  const sombraBaixo = useTransform(giroBaixo, [180, 90, 40, 0], [0, 0.55, 0.3, 0])
  const sombraVerso = useTransform(giroCima, [-180, -90], [0, 0.35])
  const vincoCima = useTransform(giroCima, [-180, 0], [1, 0])
  const vincoBaixo = useTransform(giroBaixo, [180, 0], [1, 0])
  // Sombra projetada: cobre o que está aberto, cresce enquanto a folha sobe.
  const topo = useTransform(giroCima, (g) => `${-100 * Math.max(0, Math.cos(g * RAD))}%`)
  const base = useTransform(giroBaixo, (g) => `${-100 * Math.max(0, Math.cos(g * RAD))}%`)
  const forca = useTransform(ergue, [0, 0.5, 1], [0.55, 1, 0.85])
  const desce = useTransform(ergue, [0, 0.5, 1], [2, 14, 6])
  const sobe = useTransform(ergue, [0, 0.5, 1], [1, 1.03, 1])

  return (
    <div className="hub-carta" aria-hidden="true">
      <motion.div className="hub-carta-sombra" style={{ top: topo, bottom: base, opacity: forca, y: desce }} />
      <motion.div className="hub-folha3d" style={{ scale: sobe }}>
        <div className="hub-face hub-face--meio hub-papel">
          <motion.span className="hub-vinco hub-vinco--cima" style={{ opacity: vincoCima }} />
          <motion.span className="hub-vinco hub-vinco--baixo" style={{ opacity: vincoBaixo }} />
        </div>
        <motion.div className="hub-aba hub-aba--baixo" style={{ rotateX: giroBaixo, z: zBaixo }}>
          <div className="hub-face hub-face--frente hub-papel">
            <motion.span className="hub-sombreado" style={{ opacity: sombraBaixo }} />
          </div>
          <div className="hub-face hub-face--verso hub-papel" />
        </motion.div>
        <motion.div className="hub-aba hub-aba--cima" style={{ rotateX: giroCima, z: zCima }}>
          <div className="hub-face hub-face--frente hub-papel">
            <motion.span className="hub-sombreado" style={{ opacity: sombraCima }} />
          </div>
          <div className="hub-face hub-face--verso hub-papel">
            <img src={LOGO} alt="" draggable={false} />
            <motion.span className="hub-sombreado hub-sombreado--verso" style={{ opacity: sombraVerso }} />
          </div>
        </motion.div>
      </motion.div>
    </div>
  )
}

// ── Parallax do mouse: a cena inclina poucos graus, com mola. Só com mouse de verdade. ──
type Inclinacao = { x: MotionValue<number>; y: MotionValue<number> }

function useInclinacao(ativo: boolean): Inclinacao {
  const x = useSpring(0, { stiffness: 60, damping: 18 })
  const y = useSpring(0, { stiffness: 60, damping: 18 })
  useEffect(() => {
    x.set(0)
    y.set(0)
    if (!ativo || !window.matchMedia('(hover: hover) and (pointer: fine)').matches) return
    const mover = (e: PointerEvent) => {
      y.set((e.clientX / window.innerWidth - 0.5) * 8)
      x.set(-(e.clientY / window.innerHeight - 0.5) * 6)
    }
    window.addEventListener('pointermove', mover)
    return () => window.removeEventListener('pointermove', mover)
  }, [ativo, x, y])
  return { x, y }
}

// Ponto do anel em 3D → tela. prof: -1 (atrás) … 1 (na frente).
function projetar(o: Orbita, a: number, largura: number, abre: number, ix: number, iy: number) {
  const r = raioBase(largura) * o.escala * (1 + abre * ESPALHA)
  const b = o.elevacao * RAD
  const g = o.rolagem * RAD
  const zc = r * Math.sin(a)
  let x = r * Math.cos(a)
  let y = zc * Math.sin(b)
  let z = zc * Math.cos(b)
  ;[x, y] = [x * Math.cos(g) - y * Math.sin(g), x * Math.sin(g) + y * Math.cos(g)]
  ;[x, z] = [x * Math.cos(iy * RAD) + z * Math.sin(iy * RAD), -x * Math.sin(iy * RAD) + z * Math.cos(iy * RAD)]
  ;[y, z] = [y * Math.cos(ix * RAD) - z * Math.sin(ix * RAD), y * Math.sin(ix * RAD) + z * Math.cos(ix * RAD)]
  const s = Math.min(2, FOCO / (FOCO - z))
  return { x: x * s, y: y * s, s, prof: Math.max(-1, Math.min(1, z / (r * Math.cos(b)))) }
}

// Anel em 4 faixas de profundidade (0 = fundo … 3 = frente): 0–1 ficam atrás do logo, 2–3 na frente.
function tracar(o: Orbita, largura: number, abre: number, ix: number, iy: number) {
  const faixas = ['', '', '', '']
  let anterior = -1
  let p0 = projetar(o, 0, largura, abre, ix, iy)
  for (let i = 1; i <= AMOSTRAS; i++) {
    const p1 = projetar(o, (i / AMOSTRAS) * 2 * Math.PI, largura, abre, ix, iy)
    const prof = (p0.prof + p1.prof) / 2
    const f = prof < -0.45 ? 0 : prof < 0 ? 1 : prof < 0.45 ? 2 : 3
    if (f !== anterior) faixas[f] += `M${p0.x.toFixed(1)} ${p0.y.toFixed(1)}`
    faixas[f] += `L${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`
    anterior = f
    p0 = p1
  }
  return faixas
}

type Cena = { largura: MotionValue<number>; abre: MotionValue<number>; inclina: Inclinacao }

// Selos e anéis decorativos: aria-hidden, sem clique, sem foco.
// `fora` espalha tudo pra longe com fade e acelera o giro (abertura); ao voltar, freia de volta.
function Orbitas({ fora, parado, inclina }: { fora: boolean; parado: boolean; inclina: Inclinacao }) {
  const longe = fora && !parado
  const vel = useMotionValue(longe ? VEL_EXPLOSAO : 1)
  const abre = useMotionValue(longe ? 1 : 0)
  const giro = useMotionValue(0) // segundos de órbita percorridos (já multiplicados por vel)
  const largura = useMotionValue(window.innerWidth)
  const opacidade = useTransform(abre, [0, 1], [1, 0])

  useEffect(() => {
    const medir = () => largura.set(window.innerWidth)
    window.addEventListener('resize', medir)
    return () => window.removeEventListener('resize', medir)
  }, [largura])

  useEffect(() => {
    if (parado) return
    const ida = fora
      ? [animate(vel, VEL_EXPLOSAO, { duration: 0.55, ease: SAI }), animate(abre, 1, { duration: 0.55, ease: SAI })]
      : [animate(vel, 1, { duration: 1.1, ease: CHEGA }), animate(abre, 0, { duration: 0.8, ease: CHEGA })]
    return () => ida.forEach((a) => a.stop())
  }, [fora, parado, vel, abre])

  const cena: Cena = { largura, abre, inclina }
  return (
    <>
      {!parado && <Motor giro={giro} vel={vel} />}
      <motion.svg className="hub-linhas hub-linhas--atras" aria-hidden="true" style={{ opacity: opacidade }}>
        {ORBITAS.map((o, i) => (
          <Trilho key={i} orbita={o} faixas={[0, 1]} cena={cena} />
        ))}
      </motion.svg>
      {SELOS.map((s) => (
        <Selo key={s.id} orbita={ORBITAS[s.orbita]} fase={s.fase} giro={giro} cena={cena}>
          <span className={`hub-app hub-app--${s.id}`}>
            <img src={s.logo} alt="" draggable={false} />
          </span>
        </Selo>
      ))}
      <motion.svg className="hub-linhas hub-linhas--frente" aria-hidden="true" style={{ opacity: opacidade }}>
        {ORBITAS.map((o, i) => (
          <Trilho key={i} orbita={o} faixas={[2, 3]} cena={cena} />
        ))}
      </motion.svg>
    </>
  )
}

// Único laço por quadro; só existe com a órbita em movimento (reduced motion = parada, sem laço).
function Motor({ giro, vel }: { giro: MotionValue<number>; vel: MotionValue<number> }) {
  useAnimationFrame((_, delta) => giro.set(giro.get() + (delta / 1000) * vel.get()))
  return null
}

function Trilho({ orbita, faixas, cena }: { orbita: Orbita; faixas: [number, number]; cena: Cena }) {
  const { largura, abre, inclina } = cena
  const caminhos = useTransform(() => tracar(orbita, largura.get(), abre.get(), inclina.x.get(), inclina.y.get()))
  const d0 = useTransform(caminhos, (c) => c[faixas[0]])
  const d1 = useTransform(caminhos, (c) => c[faixas[1]])
  return (
    <>
      <motion.path d={d0} className={`hub-trilho hub-trilho--${faixas[0]}`} />
      <motion.path d={d1} className={`hub-trilho hub-trilho--${faixas[1]}`} />
    </>
  )
}

function Selo(p: { orbita: Orbita; fase: number; giro: MotionValue<number>; cena: Cena; children: ReactNode }) {
  const { orbita, giro } = p
  const { largura, abre, inclina } = p.cena
  const ponto = useTransform(() =>
    projetar(
      orbita,
      p.fase + (giro.get() * 2 * Math.PI) / orbita.periodo,
      largura.get(),
      abre.get(),
      inclina.x.get(),
      inclina.y.get(),
    ),
  )
  // Atrás: menor (perspectiva), desfocado, mais apagado, sombra fraca. Na frente: maior, brilho especular.
  const x = useTransform(ponto, (v) => v.x)
  const y = useTransform(ponto, (v) => v.y)
  const scale = useTransform(() => ponto.get().s * (1 + abre.get() * 0.5))
  const opacity = useTransform(() => (0.5 + 0.5 * ((ponto.get().prof + 1) / 2)) * (1 - abre.get())) // nítido na frente
  const filter = useTransform(ponto, (v) => `blur(${(Math.max(0, -v.prof) * 2.2).toFixed(2)}px)`)
  const zIndex = useTransform(ponto, (v) => (v.prof < 0 ? 1 : 3))
  const frente = useTransform(ponto, (v) => Math.max(0, v.prof))

  return (
    <motion.div className="hub-selo" style={{ x, y, scale, opacity, filter, zIndex, '--frente': frente } as MotionStyle}>
      {p.children}
    </motion.div>
  )
}

// ── Ícones dos cartões (traço) ────────────────────────────────────────────
function IconeDevolucoes() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <path d="M7 15.5A2.5 2.5 0 0 1 9.5 13h29a2.5 2.5 0 0 1 2.5 2.5V20H7z" />
      <path d="M9.5 20v16.5A3.5 3.5 0 0 0 13 40h22a3.5 3.5 0 0 0 3.5-3.5V20" />
      <path d="M21.5 25.5 18 29l3.5 3.5M18 29h9.5a3.5 3.5 0 0 0 0-7H24" />
    </svg>
  )
}

function IconeEntrada() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <path d="M24 5v14M19 14l5 5 5-5" />
      <path d="M15 18l-7 3.5L24 29l16-7.5-7-3.5" />
      <path d="M8 21.5V34l16 8 16-8V21.5M24 29v13" />
    </svg>
  )
}

function IconeSeparacao() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <path d="M17 10h-3.5A3.5 3.5 0 0 0 10 13.5v25a3.5 3.5 0 0 0 3.5 3.5h21a3.5 3.5 0 0 0 3.5-3.5v-25A3.5 3.5 0 0 0 34.5 10H31" />
      <rect x="17" y="7" width="14" height="6" rx="2" />
      <path d="M16.5 22l2.5 2.5 4.5-4.5M27 22.5h5M16.5 32l2.5 2.5 4.5-4.5M27 32.5h5" />
    </svg>
  )
}

function IconeSemPromocao() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <path d="M7 24.5V9h15.5L41 27.5 25.5 43z" />
      <circle cx="15" cy="17" r="2.6" />
      <path d="M21 32l10-10M22.5 23.5h.01M29.5 30.5h.01" />
    </svg>
  )
}

function IconeListaCompra() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <path d="M5 8h5l4.5 21h20L39 15H12.5" />
      <path d="M17.5 20.5h17M19 25h12.5" />
      <circle cx="18" cy="37" r="2.8" />
      <circle cx="32" cy="37" r="2.8" />
    </svg>
  )
}
