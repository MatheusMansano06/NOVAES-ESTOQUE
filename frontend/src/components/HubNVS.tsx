import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  AnimatePresence,
  animate,
  motion,
  useAnimate,
  useAnimationFrame,
  useIsPresent,
  useMotionValue,
  usePresence,
  useReducedMotion,
  useTransform,
  type HTMLMotionProps,
  type MotionValue,
  type Transition,
  type Variants,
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

// ── Curvas ────────────────────────────────────────────────────────────────
const FADE: Transition = { duration: 0.2, ease: 'easeOut' }
const MOLA_TELA: Transition = { type: 'spring', stiffness: 210, damping: 30 } // sem overshoot
const MOLA_CARTAO: Transition = { type: 'spring', stiffness: 420, damping: 26 } // ζ≈0,63: quique leve
const SAI: [number, number, number, number] = [0.55, 0, 0.8, 0.2] // acelera pra fora
const CHEGA: [number, number, number, number] = [0.16, 1, 0.3, 1] // freia ao voltar
const CHEIO = 'inset(0px 0px 0px 0px round 0px)'
const RAIO_CARTAO = 36

// ── Órbitas ───────────────────────────────────────────────────────────────
const ORBITAS = [
  { escala: 1, achatamento: 0.3, giro: -12, periodo: 40 },
  { escala: 0.74, achatamento: 0.44, giro: 16, periodo: 46 },
]
const ESPALHA = 1.8 // na explosão o raio vai a 1 + ESPALHA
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

export function HubNVS({ autenticado, entrando, erro, onEntrar, onAbrir }: Props) {
  const reduzir = !!useReducedMotion()
  const hubRef = useRef<HTMLDivElement>(null)
  const pinRef = useRef<HTMLInputElement>(null)
  const [logo, animarLogo] = useAnimate<HTMLButtonElement>()
  const [campo, tremer] = useAnimate<HTMLDivElement>()
  const [aberto, setAberto] = useState(false)
  const [voltou, setVoltou] = useState(false) // já abriu e fechou: órbita volta "de fora"
  const [origem, setOrigem] = useState(CHEIO) // recorte do cartão do logo (início/fim da inundação)
  const [pin, setPin] = useState('')
  const abrindo = useRef(false)
  const cartao = useRef({ w: 0, h: 0 })

  const empilhado = useLargura() < 720

  const abrir = async () => {
    if (!autenticado) return pinRef.current?.focus()
    if (abrindo.current || !logo.current) return
    abrindo.current = true
    const botao = logo.current
    if (!reduzir) await animarLogo(botao, { scale: 0.94 }, { duration: 0.12, ease: [0.4, 0, 0.2, 1] })
    const r = botao.getBoundingClientRect()
    cartao.current = { w: botao.offsetWidth, h: botao.offsetHeight }
    setOrigem(recorte(hubRef.current!, r.width, r.height, (RAIO_CARTAO * r.width) / botao.offsetWidth))
    setAberto(true)
  }

  const fechar = useCallback(() => {
    if (hubRef.current) setOrigem(recorte(hubRef.current, cartao.current.w, cartao.current.h, RAIO_CARTAO))
    abrindo.current = false
    setVoltou(true)
    setAberto(false)
  }, [])

  useEffect(() => {
    if (!aberto) return
    const tecla = (e: KeyboardEvent) => e.key === 'Escape' && fechar()
    window.addEventListener('keydown', tecla)
    return () => window.removeEventListener('keydown', tecla)
  }, [aberto, fechar])

  // Entrou com o PIN: o campo some, o foco vai pro logo (não cai no <body>).
  const eraAutenticado = useRef(autenticado)
  useEffect(() => {
    if (autenticado && !eraAutenticado.current) logo.current?.focus()
    eraAutenticado.current = autenticado
  }, [autenticado, logo])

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

  const v = variantes(reduzir)

  return (
    <div className="hub" ref={hubRef}>
      {/* Tira o fundo branco do JPEG do logo: alfa = 2·(2,96 − R − G − B). */}
      <svg className="hub-defs" aria-hidden="true">
        <filter id="hub-sem-fundo" x="0" y="0" width="1" height="1" colorInterpolationFilters="sRGB">
          <feColorMatrix type="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  -2 -2 -2 0 5.92" />
        </filter>
      </svg>
      <AnimatePresence initial={false} custom={origem}>
        {!aberto ? (
          <Tela
            key="palco"
            className="hub-palco"
            initial={reduzir ? { opacity: 0 } : undefined}
            animate={reduzir ? { opacity: 1 } : undefined}
            exit={reduzir ? { opacity: 0 } : undefined}
            transition={FADE}
          >
            <Orbitas chegando={voltou} parado={reduzir} />

            <motion.div className="hub-centro" variants={v.centro} initial="fora" animate="repouso" exit="fora">
              <motion.div
                className="hub-respira"
                animate={reduzir ? undefined : { scale: [1, 1.02, 1] }}
                transition={{ duration: 4, repeat: Infinity, ease: 'easeInOut' }}
              >
                <button
                  ref={logo}
                  type="button"
                  className="hub-logo"
                  aria-label="Abrir NVS"
                  aria-disabled={!autenticado}
                  autoFocus={voltou && autenticado}
                  onClick={abrir}
                >
                  <img src="/assets/nvs-tech-logo.jpeg" alt="" draggable={false} />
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
          </Tela>
        ) : (
          <Tela key="aberto" className="hub-aberto" initial="fechado" animate="aberto" exit="fechado">
            <motion.div
              className="hub-inundacao"
              variants={v.inundacao}
              custom={origem}
              initial="inicio"
              animate="aberto"
              exit="fechado"
            />

            <motion.button type="button" className="hub-voltar" variants={v.voltar} onClick={fechar} aria-label="Voltar ao NVS">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M14.5 5.5 8 12l6.5 6.5" />
              </svg>
              <span>NVS</span>
            </motion.button>

            <motion.nav className="hub-cartoes" aria-label="Ferramentas" variants={v.cartoes}>
              {FERRAMENTAS.map((f, i) => (
                <motion.button
                  key={f.destino}
                  type="button"
                  className="hub-cartao"
                  variants={v.cartao(i, empilhado)}
                  whileHover={reduzir ? undefined : { y: -6 }}
                  whileTap={reduzir ? undefined : { scale: 0.97 }}
                  autoFocus={i === 0}
                  onClick={() => onAbrir(f.destino)}
                >
                  <span className="hub-cartao-icone">{f.icone}</span>
                  <span className="hub-cartao-titulo">{f.titulo}</span>
                  <span className="hub-cartao-seta" aria-hidden="true">
                    <svg viewBox="0 0 24 24">
                      <path d="M9.5 6.5 15 12l-5.5 5.5" />
                    </svg>
                  </span>
                </motion.button>
              ))}
            </motion.nav>
          </Tela>
        )}
      </AnimatePresence>
    </div>
  )
}

// Tela do AnimatePresence: enquanto sai, fica inerte (sem clique nem foco).
function Tela(props: HTMLMotionProps<'div'>) {
  const presente = useIsPresent()
  const saindo = presente ? {} : { inert: '', style: { ...props.style, pointerEvents: 'none' as const } }
  return <motion.div {...props} {...saindo} />
}

function variantes(reduzir: boolean) {
  if (reduzir) {
    const fade: Variants = { fora: { opacity: 0 }, repouso: { opacity: 1 }, fechado: { opacity: 0 }, aberto: { opacity: 1 } }
    return {
      centro: fade,
      inundacao: { inicio: { opacity: 0 }, aberto: { opacity: 1, transition: FADE }, fechado: { opacity: 0, transition: FADE } } as Variants,
      voltar: { fechado: { opacity: 0, transition: FADE }, aberto: { opacity: 1, transition: FADE } } as Variants,
      cartoes: {} as Variants,
      cartao: (): Variants => ({ fechado: { opacity: 0, transition: FADE }, aberto: { opacity: 1, transition: FADE } }),
    }
  }
  return {
    centro: {
      fora: { opacity: 0, scale: 1.14, transition: { duration: 0.3, ease: [0.4, 0, 1, 1] } },
      repouso: { opacity: 1, scale: 1, transition: { ...MOLA_TELA, delay: 0.12, opacity: { duration: 0.3, delay: 0.12 } } },
    } as Variants,
    // O branco nasce exatamente no cartão do logo e cresce até cobrir a tela (e volta pra ele).
    inundacao: {
      inicio: (o: string) => ({ clipPath: o, opacity: 1 }),
      aberto: { clipPath: CHEIO, opacity: 1, transition: MOLA_TELA },
      fechado: (o: string) => ({
        clipPath: o,
        opacity: 0,
        transition: { clipPath: MOLA_TELA, opacity: { delay: 0.32, duration: 0.25 } },
      }),
    } as Variants,
    voltar: {
      fechado: { opacity: 0, x: -8, transition: { duration: 0.15 } },
      aberto: { opacity: 1, x: 0, transition: { delay: 0.32, duration: 0.3, ease: CHEGA } },
    } as Variants,
    cartoes: {
      aberto: { transition: { staggerChildren: 0.08, delayChildren: 0.14 } },
      fechado: { transition: { staggerChildren: 0.05, staggerDirection: -1 } },
    } as Variants,
    // Cada cartão sai do centro da tela: desloca na direção do meio (na horizontal ou, empilhado, na vertical).
    cartao: (i: number, empilhado: boolean): Variants => {
      const rumo = `${(1 - i) * (empilhado ? 110 : 108)}%`
      return {
        fechado: {
          opacity: 0,
          scale: 0.5,
          x: empilhado ? '0%' : rumo,
          y: empilhado ? rumo : '0%',
          transition: { duration: 0.22, ease: [0.4, 0, 1, 1] },
        },
        aberto: { opacity: 1, scale: 1, x: '0%', y: '0%', transition: { ...MOLA_CARTAO, opacity: { duration: 0.2 } } },
      }
    },
  }
}

// Recorte (clip-path) do tamanho do cartão, centrado no hub.
function recorte(hub: HTMLElement, w: number, h: number, raio: number) {
  const t = (hub.clientHeight - h) / 2
  const l = (hub.clientWidth - w) / 2
  return `inset(${t}px ${l}px ${t}px ${l}px round ${raio}px)`
}

function useLargura() {
  const [largura, setLargura] = useState(() => window.innerWidth)
  useEffect(() => {
    const medir = () => setLargura(window.innerWidth)
    window.addEventListener('resize', medir)
    return () => window.removeEventListener('resize', medir)
  }, [])
  return largura
}

// Selos de ML/Shopee/TikTok correndo nas elipses. Decorativo: aria-hidden e sem clique.
// `abre` (0→1) espalha tudo pra fora com fade; `vel` multiplica a velocidade angular.
function Orbitas({ chegando, parado }: { chegando: boolean; parado: boolean }) {
  const [presente, liberar] = usePresence()
  const explodido = chegando && !parado
  const vel = useMotionValue(explodido ? VEL_EXPLOSAO : 1)
  const giro = useMotionValue(0) // segundos de órbita percorridos (já multiplicados por vel)
  const abre = useMotionValue(explodido ? 1 : 0)
  const largura = useMotionValue(window.innerWidth)
  const escala = useTransform(abre, [0, 1], [1, 1 + ESPALHA])
  const opacidade = useTransform(abre, [0, 1], [1, 0])

  useEffect(() => {
    const medir = () => largura.set(window.innerWidth)
    window.addEventListener('resize', medir)
    return () => window.removeEventListener('resize', medir)
  }, [largura])

  useEffect(() => {
    if (parado) {
      if (!presente) liberar?.()
      return
    }
    const ida = presente
      ? [animate(vel, 1, { duration: 1.1, ease: CHEGA }), animate(abre, 0, { duration: 0.7, ease: CHEGA })]
      : [animate(vel, VEL_EXPLOSAO, { duration: 0.55, ease: SAI }), animate(abre, 1, { duration: 0.55, ease: SAI })]
    let vivo = true
    if (!presente) Promise.all(ida.map((a) => a.finished)).then(() => vivo && liberar?.())
    return () => {
      vivo = false
      ida.forEach((a) => a.stop())
    }
  }, [presente, parado, vel, abre, liberar])

  return (
    <div className="hub-orbitas" aria-hidden="true">
      {!parado && <Motor giro={giro} vel={vel} />}
      <motion.svg className="hub-elipses" style={{ scale: escala, opacity: opacidade }}>
        <defs>
          <linearGradient id="hub-traco" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#1D1D1F" stopOpacity="0.05" />
            <stop offset="1" stopColor="#1D1D1F" stopOpacity="0.17" />
          </linearGradient>
        </defs>
        {ORBITAS.map((o, i) => (
          <Elipse key={i} orbita={o} largura={largura} />
        ))}
      </motion.svg>
      {SELOS.map((s) => (
        <Selo key={s.id} orbita={ORBITAS[s.orbita]} fase={s.fase} largura={largura} giro={giro} abre={abre}>
          <span className={`hub-app hub-app--${s.id}`}>
            <img src={s.logo} alt="" draggable={false} />
          </span>
        </Selo>
      ))}
    </div>
  )
}

type Orbita = (typeof ORBITAS)[number]

function Elipse({ orbita, largura }: { orbita: Orbita; largura: MotionValue<number> }) {
  const rx = useTransform(() => raioBase(largura.get()) * orbita.escala)
  const ry = useTransform(() => raioBase(largura.get()) * orbita.escala * orbita.achatamento)
  return <motion.ellipse cx="50%" cy="50%" rx={rx} ry={ry} style={{ rotate: orbita.giro }} stroke="url(#hub-traco)" />
}

// Único laço por quadro; só existe com a órbita em movimento (reduced motion = órbita parada, sem laço).
function Motor({ giro, vel }: { giro: MotionValue<number>; vel: MotionValue<number> }) {
  useAnimationFrame((_, delta) => giro.set(giro.get() + (delta / 1000) * vel.get()))
  return null
}

function Selo(p: {
  orbita: Orbita
  fase: number
  largura: MotionValue<number>
  giro: MotionValue<number>
  abre: MotionValue<number>
  children: ReactNode
}) {
  const { orbita, largura, giro, abre } = p

  // Ponto na elipse inclinada; seno < 0 = metade de cima = atrás do logo (menor, desfocado, abaixo do cartão).
  const ponto = () => {
    const a = p.fase + (giro.get() * 2 * Math.PI) / orbita.periodo
    const k = 1 + abre.get() * ESPALHA
    const rx = raioBase(largura.get()) * orbita.escala * k
    const px = rx * Math.cos(a)
    const py = rx * orbita.achatamento * Math.sin(a)
    const g = (orbita.giro * Math.PI) / 180
    return { x: px * Math.cos(g) - py * Math.sin(g), y: px * Math.sin(g) + py * Math.cos(g), sen: Math.sin(a) }
  }
  const x = useTransform(() => ponto().x)
  const y = useTransform(() => ponto().y)
  const scale = useTransform(() => (0.8 + 0.2 * ponto().sen) * (1 + abre.get() * 0.6))
  const opacity = useTransform(() => (0.42 + 0.08 * ponto().sen) * (1 - abre.get()))
  const filter = useTransform(() => `blur(${Math.max(0, -ponto().sen) * 3}px)`)
  const zIndex = useTransform(() => (ponto().sen < 0 ? 1 : 3))

  return (
    <motion.div className="hub-selo" style={{ x, y, scale, opacity, filter, zIndex }}>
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
