import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  AnimatePresence,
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

export type DestinoHub = 'central-devolucoes' | 'notas-fiscais' | 'full-operacoes'

type Props = {
  autenticado: boolean
  entrando: boolean
  erro: string
  onEntrar: (pin: string) => void
  onAbrir: (destino: DestinoHub) => void
}

// repouso → abrindo (carta desdobra e vira folha) → aberto → fechando (reverso) → repouso
type Fase = 'repouso' | 'abrindo' | 'aberto' | 'fechando'

// ── Curvas ────────────────────────────────────────────────────────────────
const FADE: Transition = { duration: 0.2, ease: 'easeOut' }
const MOLA_ABRE_ABA: Transition = { type: 'spring', stiffness: 150, damping: 18, restDelta: 0.5 } // passa um tiquinho do plano: papel
const MOLA_DOBRA_ABA: Transition = { type: 'spring', stiffness: 170, damping: 26, restDelta: 0.5 } // sem overshoot: não atravessa o meio
const MOLA_FOLHA: Transition = { type: 'spring', stiffness: 260, damping: 32, restDelta: 0.5 }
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
]

const LOGO = '/assets/nvs-tech-logo.png' // recortado e com fundo transparente (gerado do .jpeg)
const espera = (ms: number) => new Promise((r) => setTimeout(r, ms))
const inerte = (sim: boolean) => (sim ? { inert: '' } : {})

export function HubNVS({ autenticado, entrando, erro, onEntrar, onAbrir }: Props) {
  const reduzir = !!useReducedMotion()
  const [escopo, animar] = useAnimate<HTMLDivElement>()
  const [campo, tremer] = useAnimate<HTMLDivElement>()
  const logoRef = useRef<HTMLButtonElement>(null)
  const pinRef = useRef<HTMLInputElement>(null)
  const [fase, setFase] = useState<Fase>('repouso')
  const [orbitaFora, setOrbitaFora] = useState(false)
  const [pin, setPin] = useState('')

  // Carta dobrada em três: aba de cima dobrada por cima (-180°), aba de baixo por baixo (180°).
  const giroCima = useMotionValue(-180)
  const giroBaixo = useMotionValue(180)
  const ergue = useMotionValue(0) // 0 → 1 durante o desdobrar (sobe e assenta)
  const inclina = useInclinacao(!reduzir)

  const abrir = async () => {
    if (!autenticado) return pinRef.current?.focus()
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

  // Sessão caiu com o Hub aberto: volta direto pra órbita (com o PIN).
  useEffect(() => {
    if (autenticado) return
    giroCima.jump(-180)
    giroBaixo.jump(180)
    ergue.jump(0)
    setOrbitaFora(false)
    setFase('repouso')
  }, [autenticado, giroCima, giroBaixo, ergue])

  useEffect(() => {
    if (fase !== 'aberto') return
    const tecla = (e: KeyboardEvent) => e.key === 'Escape' && setFase('fechando')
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

  // Entrou com o PIN: o campo some, o foco vai pro logo (não cai no <body>).
  const eraAutenticado = useRef(autenticado)
  useEffect(() => {
    if (autenticado && !eraAutenticado.current) logoRef.current?.focus()
    eraAutenticado.current = autenticado
  }, [autenticado])

  useEffect(() => {
    if (!erro) return
    setPin('')
    pinRef.current?.focus()
    if (!reduzir && campo.current) tremer(campo.current, { x: [0, -10, 9, -6, 4, 0] }, { duration: 0.4 })
  }, [erro, reduzir, campo, tremer])

  const entrar = (e: FormEvent) => {
    e.preventDefault()
    if (pin && !entrando) onEntrar(pin)
  }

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
                aria-disabled={!autenticado}
                onClick={abrir}
              >
                <img src={LOGO} alt="" draggable={false} />
              </button>
            </motion.div>
          </motion.div>

          <AnimatePresence initial={false}>
            {!autenticado && (
              <motion.form
                key="pin"
                className="hub-pin"
                onSubmit={entrar}
                initial={{ opacity: 0, y: reduzir ? 0 : 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: reduzir ? 0 : 8 }}
                transition={FADE}
              >
                <div ref={campo} className="hub-pin-campo">
                  <input
                    ref={pinRef}
                    type="password"
                    inputMode="numeric"
                    autoComplete="off"
                    autoFocus
                    placeholder="PIN"
                    aria-label="PIN de acesso"
                    aria-invalid={!!erro}
                    aria-describedby="hub-pin-erro"
                    aria-busy={entrando}
                    readOnly={entrando}
                    value={pin}
                    onChange={(e) => setPin(e.target.value)}
                  />
                  {entrando && <span className="hub-pin-girando" aria-hidden="true" />}
                </div>
                <p id="hub-pin-erro" className="hub-pin-erro" role="alert">
                  {erro}
                </p>
              </motion.form>
            )}
          </AnimatePresence>
        </motion.div>
      )}

      {fase !== 'repouso' && (
        <div className={`hub-aberto${reduzir ? ' hub-aberto--simples' : ''}`} {...inerte(fase !== 'aberto')}>
          {!reduzir && <Carta giroCima={giroCima} giroBaixo={giroBaixo} ergue={ergue} />}
          <div className="hub-folha hub-papel" />

          <button type="button" className="hub-voltar" onClick={fechar} aria-label="Voltar ao NVS">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M14.5 5.5 8 12l6.5 6.5" />
            </svg>
            <span>NVS</span>
          </button>

          <nav className="hub-cartoes" aria-label="Ferramentas">
            {FERRAMENTAS.map((f) => (
              <button key={f.destino} type="button" className="hub-cartao" onClick={() => onAbrir(f.destino)}>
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
        </div>
      )}
    </div>
  )
}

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
