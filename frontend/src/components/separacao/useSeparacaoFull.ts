import { useState, useEffect, useRef } from 'react'
import api from '../../services/api'
import type {
  EstadoItem, FiltroSeparacao, Inbound, ItemRevisao, KitBalanceModal, KitComponente, KitEstado,
  KitInfo, ProdutoOlist, Revisao,
} from './tipos'

const SHARED_SYNC_INTERVAL_MS = 20000
const NUMERO_WHATSAPP = '5519978149245'

/** Quantidade digitada → inteiro ≥ 0, ou null (vazio, fração, texto). Uma só regra p/ mostrar e enviar. */
export function inteiroNaoNegativo(txt: string | number | null | undefined): number | null {
  const t = String(txt ?? '').trim()
  return /^\d+$/.test(t) ? Number(t) : null
}

export interface OpcoesSeparacaoFull {
  /** Liga foto do ML, detecção de kit e saldo ao vivo. Padrão: true. */
  modoSeparacao?: boolean
  /** Ressincroniza a lista de inbounds (20s, foco e volta da aba). Padrão: true. */
  sincronizarLista?: boolean
  /** Chamado ao abrir uma revisão (GestaoInbound fecha os detalhes e zera o filtro da tabela). */
  aoAbrirRevisao?: () => void
  /**
   * Tela nova: depois de balanço, desfazer, vincular e pedido de FULL pendente, recarrega a
   * revisão SEM fechá-la e fica no mesmo item. Padrão (GestaoInbound): false = toggle herdado.
   */
  manterRevisaoAberta?: boolean
}

/**
 * Estado + ações da separação FULL de um inbound. Extraído de GestaoInbound sem
 * mudar endpoints, payloads nem ordem de chamadas. Única adição de comportamento:
 * guarda contra baixa/balanço duplo do mesmo item enquanto a chamada está em voo.
 */
export function useSeparacaoFull({ modoSeparacao = true, sincronizarLista = true, aoAbrirRevisao, manterRevisaoAberta = false }: OpcoesSeparacaoFull = {}) {
  const [inbounds, setInbounds] = useState<Inbound[]>([])
  const [loading, setLoading] = useState(false)
  const [message, setMessageBruta] = useState('')
  // Tom explícito da mensagem: a tela não adivinha erro pelo texto.
  const [tomMensagem, setTomMensagem] = useState<'ok' | 'erro'>('ok')
  const setMessage = (m: string, tom: 'ok' | 'erro' = 'ok') => { setMessageBruta(m); setTomMensagem(tom) }
  const [revisao, setRevisao] = useState<Revisao | null>(null)
  const [revisandoId, setRevisandoId] = useState<number | null>(null)
  const [carregandoRevisao, setCarregandoRevisao] = useState(false)
  const [declaracoes, setDeclaracoes] = useState<Record<number, number>>({})
  const [confirmandoBaixa, setConfirmandoBaixa] = useState(false)
  const [baixandoItemId, setBaixandoItemId] = useState<number | null>(null)
  const [itensBaixados, setItensBaixados] = useState<Record<number, number>>({})
  const [quantidadesFull, setQuantidadesFull] = useState<Record<number, string>>({})
  const [salvandoQuantidadeId, setSalvandoQuantidadeId] = useState<number | null>(null)
  // Itens com mudança do Vai pro FULL ainda não refletida (declarar qtd + releitura em voo).
  const [fullAtualizando, setFullAtualizando] = useState<Record<number, boolean>>({})
  // Histórico de alterações da quantidade do FULL
  const [historicoFull, setHistoricoFull] = useState<any[]>([])
  const [mostrarHistorico, setMostrarHistorico] = useState(false)
  // Vínculo manual de item "não achado"
  const [vinculandoItem, setVinculandoItem] = useState<ItemRevisao | null>(null)
  const [buscaTermo, setBuscaTermo] = useState('')
  const [buscaResultados, setBuscaResultados] = useState<ProdutoOlist[]>([])
  const [buscandoOlist, setBuscandoOlist] = useState(false)
  const [buscaNaoAutorizado, setBuscaNaoAutorizado] = useState<{ url?: string } | null>(null)
  const [vinculandoProduto, setVinculandoProduto] = useState(false)
  // Balanço de estoque
  const [balanceandoItem, setBalanceandoItem] = useState<ItemRevisao | null>(null)
  const [balanceandoKit, setBalanceandoKit] = useState<KitBalanceModal | null>(null)
  const [qtdRealConferida, setQtdRealConferida] = useState('')
  const [balanceandoId, setBalanceandoId] = useState<number | null>(null)
  // Itens em espera (bloqueados por fatores externos)
  const [itensEmEspera, setItensEmEspera] = useState<Record<number, boolean>>({})
  const [marcandoEmEspera, setMarcandoEmEspera] = useState<number | null>(null)
  // Modo "Lista de separação": um produto por vez, em tela cheia
  const [sepIndex, setSepIndex] = useState(0)
  // Contador da leitura ao vivo do estoque Olist (item exibido na separação).
  const [saldoLive, setSaldoLive] = useState<{ itemId: number | null; em: number | null; carregando: boolean; erro?: boolean }>({ itemId: null, em: null, carregando: false })
  const [agora, setAgora] = useState(Date.now())
  const [skuImg, setSkuImg] = useState<Record<string, string>>({})
  // Filtro do picker: mostrar só os itens que tiveram a qtd do FULL alterada
  const [soEditados, setSoEditados] = useState(false)
  const [soEmEspera, setSoEmEspera] = useState(false)
  const [ordemQtd, setOrdemQtd] = useState<'' | 'desc' | 'asc'>('')
  // Busca do picker por título/SKU (vazia = sem filtro; GestaoInbound não a usa)
  const [busca, setBuscaBruta] = useState('')
  // Kit por item (cache da detecção), quantidade por componente e estado da baixa
  const [kitPorItem, setKitPorItem] = useState<Record<number, KitEstado>>({})
  const [kitQtds, setKitQtds] = useState<Record<string, string>>({})
  const [kitRealQtds, setKitRealQtds] = useState<Record<string, string>>({})
  const [baixandoKit, setBaixandoKit] = useState(false)
  const [kitResultado, setKitResultado] = useState<Record<number, any[]>>({})
  // Desfazer baixa/balanço na Olist
  const [desfazendoId, setDesfazendoId] = useState<number | null>(null)
  // Guarda contra escrita dupla (dois Enter / duplo clique antes do re-render desabilitar o botão).
  const emVoo = useRef(new Set<string>())
  // Sobe a cada recarga sem fechar (manterRevisaoAberta): reexecuta kit/saldo do item exibido.
  const [versaoRevisao, setVersaoRevisao] = useState(0)
  const revisandoIdRef = useRef<number | null>(null)
  revisandoIdRef.current = revisandoId

  // Mapa SKU -> imagem do anúncio (ML), usado só no modo separação p/ mostrar a foto.
  useEffect(() => {
    if (!modoSeparacao) return
    let cancelado = false
    ;(async () => {
      try {
        // Endpoint dedicado: mapa SKU->imagem de TODO o cache do ML (sem o teto de 50
        // da listagem paginada de anúncios, que fazia a maioria das fotos sumir).
        const r = await api.get('/ml/imagens')
        const mapa: Record<string, string> = {}
        for (const [sku, img] of Object.entries(r.data?.imagens || {})) {
          if (sku && img) mapa[String(sku).trim().toUpperCase()] = String(img)
        }
        if (!cancelado) setSkuImg(mapa)
      } catch { /* foto é opcional — não trava as ações */ }
    })()
    return () => { cancelado = true }
  }, [modoSeparacao])

  useEffect(() => {
    carregarInbounds()
  }, [])

  useEffect(() => {
    if (!sincronizarLista) return
    const sincronizar = async () => {
      await carregarInbounds()
    }
    const recarregarAoVoltar = () => {
      if (document.visibilityState === 'visible') sincronizar()
    }
    const id = setInterval(sincronizar, SHARED_SYNC_INTERVAL_MS)
    window.addEventListener('focus', sincronizar)
    document.addEventListener('visibilitychange', recarregarAoVoltar)
    return () => {
      clearInterval(id)
      window.removeEventListener('focus', sincronizar)
      document.removeEventListener('visibilitychange', recarregarAoVoltar)
    }
  }, [sincronizarLista])

  // Lista do picker (busca + filtro + ordem). Única fonte: a tela e a detecção de kit
  // precisam apontar pro MESMO item no sepIndex.
  const listaSeparacao = (todos: ItemRevisao[]): ItemRevisao[] => {
    const termo = busca.trim().toLowerCase()
    const buscados = termo
      ? todos.filter((x) => `${x.titulo_anuncio || ''} ${x.sku_inbound || ''}`.toLowerCase().includes(termo))
      : todos
    const filtrados = soEditados
      ? buscados.filter((x) => x.tem_historico_full)
      : soEmEspera
        ? buscados.filter((x) => itensEmEspera[x.item_id])
        : buscados
    // Ordena pela qtd "Vai pro FULL" salva (não a digitada, senão o item pula enquanto edita).
    if (!ordemQtd) return filtrados
    const sinal = ordemQtd === 'desc' ? -1 : 1
    return [...filtrados].sort((a, b) => sinal * ((a.quantidade_full || 0) - (b.quantidade_full || 0)))
  }

  // Auto-detecção de kit: ao exibir um item no picker, verifica se é kit na Olist
  // (cacheado por item). Se for, o picker mostra os componentes p/ baixar cada um.
  useEffect(() => {
    if (!modoSeparacao || !revisao) return
    const lista = listaSeparacao(revisao.itens)
    if (lista.length === 0) return
    const it = lista[Math.min(sepIndex, lista.length - 1)]
    if (!it) return
    const jaBaixado = it.baixa_aplicada === 1 || !!itensBaixados[it.item_id]
    const vinc = it.vinculado === 1 || !!it.olist_produto_id
    if (jaBaixado || !vinc) return
    if (kitPorItem[it.item_id] !== undefined) return // já checado/carregando
    setKitPorItem((prev) => ({ ...prev, [it.item_id]: 'carregando' }))
    api.get(`/embaldes/${revisao.embale_id}/itens/${it.item_id}/kit`)
      .then((r) => {
        const d = r.data
        if (d && d.eh_kit) {
          setKitPorItem((prev) => ({ ...prev, [it.item_id]: d as KitInfo }))
          setKitQtds((prev) => {
            const novo = { ...prev }
            for (const c of (d.componentes || [])) {
              if (novo[c.produto_id] === undefined) novo[c.produto_id] = String(c.quantidade_sugerida ?? 0)
            }
            return novo
          })
        } else {
          setKitPorItem((prev) => ({ ...prev, [it.item_id]: 'nao' }))
        }
      })
      .catch(() => setKitPorItem((prev) => ({ ...prev, [it.item_id]: 'nao' })))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modoSeparacao, revisao?.embale_id, sepIndex, soEditados, soEmEspera, ordemQtd, busca, versaoRevisao])

  // Saldo ao vivo: a revisão salva guarda o estoque da 1ª abertura; o item exibido
  // relê a Olist ao aparecer e a cada 30s enquanto fica na tela.
  useEffect(() => {
    if (!modoSeparacao || !revisao) return
    const lista = listaSeparacao(revisao.itens)
    const it = lista[Math.min(sepIndex, lista.length - 1)]
    if (!it || !it.olist_produto_id || it.baixa_aplicada === 1 || itensBaixados[it.item_id]) return
    const embaleId = revisao.embale_id
    const atualizar = () => {
      setSaldoLive((s) => ({ itemId: it.item_id, em: s.itemId === it.item_id ? s.em : null, carregando: true }))
      api.get(`/embaldes/${embaleId}/itens/${it.item_id}/saldo`)
        .then((r) => {
          setRevisao((prev) => prev && prev.embale_id === embaleId
            ? { ...prev, itens: prev.itens.map((x) => (x.item_id === it.item_id ? { ...x, ...r.data } : x)) }
            : prev)
          setSaldoLive({ itemId: it.item_id, em: Date.now(), carregando: false })
        })
        .catch(() => setSaldoLive({ itemId: it.item_id, em: Date.now(), carregando: false, erro: true }))
    }
    atualizar()
    const t = setInterval(atualizar, 30000)
    const tick = setInterval(() => setAgora(Date.now()), 1000)
    return () => { clearInterval(t); clearInterval(tick) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modoSeparacao, revisao?.embale_id, sepIndex, soEditados, soEmEspera, ordemQtd, busca, versaoRevisao])

  // Baixa os componentes do kit na Olist (cada um vira uma saída). Retorna true se todos OK.
  const baixarKitComponentes = async (it: ItemRevisao, kit: KitInfo): Promise<boolean> => {
    if (!revisao) return false
    // Mesma chave da baixa normal: baixa e baixa de kit do mesmo item se excluem.
    const chave = `baixa:${it.item_id}`
    if (emVoo.current.has(chave)) return false
    const componentes = kit.componentes.map((c) => ({
      produto_id: c.produto_id,
      sku: c.sku,
      quantidade: Math.max(0, Number(kitQtds[c.produto_id] ?? c.quantidade_sugerida) || 0),
    }))
    const resumo = componentes.map((c) => `• ${c.sku || c.produto_id}: ${c.quantidade}`).join('\n')
    if (!confirm(`Baixar os componentes do kit "${it.titulo_anuncio}" na Olist?\n\n${resumo}\n\nNão há volta.`)) return false
    emVoo.current.add(chave)
    try {
      setBaixandoKit(true)
      const r = await api.post(`/embaldes/${revisao.embale_id}/itens/${it.item_id}/baixar-kit`, { componentes })
      const d = r.data
      setKitResultado((prev) => ({ ...prev, [it.item_id]: d.resultados || [] }))
      if (d.todos_ok) {
        setItensBaixados((prev) => ({ ...prev, [it.item_id]: 1 }))
        setMessage(d.mensagem || 'Componentes do kit baixados na Olist')
        return true
      }
      setMessage(d.mensagem || 'Alguns componentes do kit falharam', 'erro')
      return false
    } catch (erro: any) {
      const dados = erro.response?.data || {}
      setMessage('Erro: ' + (dados.erro || dados.error || String(erro)) + (dados.detalhe ? ` — ${dados.detalhe}` : ''), 'erro')
      return false
    } finally {
      emVoo.current.delete(chave)
      setBaixandoKit(false)
    }
  }

  // Desfaz na Olist a baixa/balanço do item (pela diferença) e o devolve para pendente, para refazer.
  const desfazerItem = async (it: ItemRevisao) => {
    if (!revisao) return
    if (!confirm(`Desfazer a baixa/balanço de "${it.titulo_anuncio}"?

O estoque na Olist volta ao que era antes (vendas que caíram no meio são mantidas) e o item fica pendente para refazer.`)) return
    try {
      setDesfazendoId(it.item_id)
      const r = await api.post(`/embaldes/${revisao.embale_id}/itens/${it.item_id}/desfazer`)
      setItensBaixados((prev) => { const n = { ...prev }; delete n[it.item_id]; return n })
      setKitResultado((prev) => { const n = { ...prev }; delete n[it.item_id]; return n })
      setMessage(r.data?.mensagem || 'Desfeito na Olist')
      await recarregarAposAcao(revisao.embale_id, it.item_id)
    } catch (erro: any) {
      const dados = erro.response?.data || {}
      setMessage('Erro: ' + (dados.erro || String(erro)) + (dados.detalhe ? ` — ${dados.detalhe}` : ''), 'erro')
    } finally {
      setDesfazendoId(null)
    }
  }

  const carregarInbounds = async () => {
    try {
      setLoading(true)
      const resposta = await api.get('/embaldes?limit=200')
      setInbounds(resposta.data.items)
    } catch (erro) {
      setMessage('Erro ao carregar inbounds: ' + String(erro), 'erro')
    } finally {
      setLoading(false)
    }
  }

  // qtdTexto: padrão = o digitado no modal de balanço (qtdRealConferida).
  const balancearItem = async (item: ItemRevisao, embaleId: number, qtdTexto: string = qtdRealConferida) => {
    if (!qtdTexto || qtdTexto === '') {
      setMessage('Digite a quantidade conferida no físico', 'erro')
      return
    }
    const chave = `balanco:${item.item_id}`
    if (emVoo.current.has(chave)) return

    // Abre a aba do WhatsApp AINDA no clique (evita bloqueio de pop-up).
    const real = inteiroNaoNegativo(qtdTexto)
    if (real === null) {
      setMessage('Digite a quantidade conferida no físico (número inteiro)', 'erro')
      return
    }
    const vaiPraoFull = Math.round(item.quantidade_full || 0)
    const haveraDivergencia = real < vaiPraoFull
    let janelaWhats: Window | null = null
    if (haveraDivergencia) janelaWhats = window.open('', '_blank')

    emVoo.current.add(chave)
    try {
      setBalanceandoId(item.item_id)
      const resultado = await api.post(`/embaldes/${embaleId}/itens/${item.item_id}/balancear`, {
        quantidade_real: real
      })

      setMessage(`Balanço realizado! ${resultado.data.mensagem}`)

      // Divergência: notifica no WhatsApp (produto, qtd real e qtd que vai pro FULL)
      if (resultado.data.tem_divergencia) {
        const falta = Math.max(0, vaiPraoFull - real)
        const mensagem =
          `⚠️ DIVERGÊNCIA NO INBOUND (FULL)\n\n` +
          `Produto: ${item.titulo_anuncio}\n` +
          (item.sku_inbound ? `SKU: ${item.sku_inbound}\n` : '') +
          `Quantidade real conferida: ${real}\n` +
          `Quantidade que vai pro FULL: ${vaiPraoFull}\n` +
          `Falta: ${falta}`
        const url = `https://wa.me/${NUMERO_WHATSAPP}?text=${encodeURIComponent(mensagem)}`
        if (janelaWhats) janelaWhats.location.href = url
        else window.open(url, '_blank')
      } else if (janelaWhats) {
        janelaWhats.close()
      }

      fecharBalanceamentos()
      await recarregarAposAcao(embaleId, item.item_id)
    } catch (erro: any) {
      if (janelaWhats) janelaWhats.close()
      const dados = erro.response?.data || {}
      const base = dados.erro || dados.error || String(erro)
      setMessage('Erro: ' + base + (dados.detalhe ? ` — ${dados.detalhe}` : ''), 'erro')
    } finally {
      emVoo.current.delete(chave)
      setBalanceandoId(null)
    }
  }

  const balancearKit = async (item: ItemRevisao, kit: KitInfo, embaleId: number): Promise<boolean> => {
    const componentes = kit.componentes.map((c) => {
      const realTxt = kitRealQtds[c.produto_id]
      return {
        produto_id: c.produto_id,
        sku: c.sku,
        quantidade_no_kit: c.quantidade_no_kit,
        quantidade_real: realTxt === '' ? NaN : Number(realTxt),
        quantidade_baixar: Math.max(0, Number(kitQtds[c.produto_id] ?? c.quantidade_sugerida) || 0),
        descricao: c.descricao,
      }
    })
    const invalido = componentes.find((c) => !Number.isFinite(c.quantidade_real) || c.quantidade_real < 0)
    if (invalido) {
      setMessage(`Informe a quantidade real conferida para todos os componentes do kit.`, 'erro')
      return false
    }
    const chave = `balanco:${item.item_id}`
    if (emVoo.current.has(chave)) return false

    let janelaWhats: Window | null = null
    const haveraDivergencia = componentes.some((c) => c.quantidade_real < c.quantidade_baixar)
    if (haveraDivergencia) janelaWhats = window.open('', '_blank')

    emVoo.current.add(chave)
    try {
      setBalanceandoId(item.item_id)
      const resultado = await api.post(`/embaldes/${embaleId}/itens/${item.item_id}/balancear-kit`, { componentes })
      const dados = resultado.data || {}
      setKitResultado((prev) => ({ ...prev, [item.item_id]: dados.resultados || [] }))
      if (dados.todos_ok) {
        setMessage(dados.mensagem || 'Balanço dos componentes concluído')
      } else {
        const falhas = (dados.resultados || [])
          .filter((r: any) => r && r.sucesso === false)
          .map((r: any) => `${r.sku || r.produto_id}: ${r.detalhe || r.status}`)
          .join(' | ')
        setMessage((dados.mensagem || 'Nem todos os componentes foram concluídos') + (falhas ? ` — ${falhas}` : ''), 'erro')
      }

      if (dados.tem_divergencia) {
        const faltas = (dados.resultados || [])
          .filter((r: any) => r.status === 'divergencia')
          .map((r: any) => `- ${r.sku || r.produto_id}: faltam ${r.falta}`)
          .join('\n')
        const mensagem =
          `⚠️ DIVERGÊNCIA NO INBOUND (KIT)\n\n` +
          `Produto: ${item.titulo_anuncio}\n` +
          (item.sku_inbound ? `SKU: ${item.sku_inbound}\n` : '') +
          `Qtd FULL planejada: ${Math.round(item.quantidade_full || 0)} kit(s)\n\n` +
          `Componentes com falta:\n${faltas || '- conferir manualmente'}`
        const url = `https://wa.me/${NUMERO_WHATSAPP}?text=${encodeURIComponent(mensagem)}`
        if (janelaWhats) janelaWhats.location.href = url
        else window.open(url, '_blank')
      } else if (janelaWhats) {
        janelaWhats.close()
      }

      if (dados.todos_ok) {
        setItensBaixados((prev) => ({ ...prev, [item.item_id]: Math.round(item.quantidade_full || 0) }))
      }

      fecharBalanceamentos()
      await recarregarAposAcao(embaleId, item.item_id)
      return !!dados.todos_ok
    } catch (erro: any) {
      if (janelaWhats) janelaWhats.close()
      const dados = erro.response?.data || {}
      if (Array.isArray(dados.resultados)) {
        // 502 parcial: mostra o que deu certo/errado por componente em vez de só "502"
        setKitResultado((prev) => ({ ...prev, [item.item_id]: dados.resultados }))
        const falhas = dados.resultados
          .filter((r: any) => r.sucesso === false && r.detalhe)
          .map((r: any) => `${r.sku || r.produto_id}: ${r.detalhe}`)
          .join(' | ')
        setMessage('Erro: ' + (dados.mensagem || 'falha no balanço do kit') + (falhas ? ` — ${falhas}` : ''), 'erro')
        return false
      }
      const base = dados.erro || dados.error || String(erro)
      setMessage('Erro: ' + base + (dados.detalhe ? ` — ${dados.detalhe}` : ''), 'erro')
      return false
    } finally {
      emVoo.current.delete(chave)
      setBalanceandoId(null)
    }
  }

  const carregarHistoricoFull = async (embaleId: number) => {
    try {
      const resposta = await api.get(`/embaldes/${embaleId}/historico-full`)
      setHistoricoFull(resposta.data.itens || [])
      setMostrarHistorico(true)
    } catch (erro: any) {
      setMessage('Erro ao carregar histórico: ' + (erro.response?.data?.erro || String(erro)), 'erro')
    }
  }

  // ATENÇÃO (comportamento herdado): chamada com o id já aberto, FECHA a revisão
  // (toggle). Balanço, desfazer, vincular e pedido de FULL pendente chamam com o id
  // aberto, então a revisão fecha depois deles.
  // opts.posicaoSemFiltro (tela nova, troca de inbound): retoma pelo item salvo na lista
  // inteira, já que os filtros são zerados junto (o estado do filtro ainda é o do inbound anterior).
  const carregarRevisao = async (id: number, opts: { posicaoSemFiltro?: boolean } = {}) => {
    if (revisandoId === id) {
      // Toggle: fecha
      setRevisandoId(null)
      setRevisao(null)
      setDeclaracoes({})
      setQuantidadesFull({})
      return
    }
    try {
      setCarregandoRevisao(true)
      // Visões mutuamente exclusivas: abrir a revisão fecha a lista de itens.
      aoAbrirRevisao?.()
      setRevisandoId(id)
      setRevisao(null)
      setDeclaracoes({})
      setItensBaixados({})
      setQuantidadesFull({})
      const resposta = await api.get(`/embaldes/${id}/revisao`)
      // Trocou de inbound enquanto carregava: a resposta antiga não pode sobrescrever a nova.
      if (revisandoIdRef.current !== id) return
      setRevisao(resposta.data)
      // Retoma de onde parou: posiciona no item salvo no banco (se ainda existir).
      const itensRev = opts.posicaoSemFiltro ? (resposta.data.itens || []) as ItemRevisao[] : listaSeparacao(resposta.data.itens || [])
      const ultimoId = resposta.data.ultimo_item_separacao
      const idxSalvo = ultimoId != null ? itensRev.findIndex((it) => it.item_id === ultimoId) : -1
      setSepIndex(idxSalvo >= 0 ? idxSalvo : 0)
      const planejadas: Record<number, string> = {}
      for (const it of resposta.data.itens || []) {
        planejadas[it.item_id] = String(Math.round(it.quantidade_full ?? 0))
      }
      setQuantidadesFull(planejadas)
      // Marca os que já foram baixados antes
      const jaBaixados: Record<number, number> = {}
      for (const it of resposta.data.itens || []) {
        if (it.baixa_aplicada === 1) jaBaixados[it.item_id] = 1
      }
      setItensBaixados(jaBaixados)
      // Recupera o estado "em espera" salvo no banco
      const emEspera: Record<number, boolean> = {}
      for (const it of resposta.data.itens || []) {
        if (it.em_espera === 1) emEspera[it.item_id] = true
      }
      setItensEmEspera(emEspera)
    } catch (erro: any) {
      if (revisandoIdRef.current !== id) return
      setMessage('Erro ao revisar: ' + (erro.response?.data?.erro || String(erro)), 'erro')
      setRevisandoId(null)
    } finally {
      if (revisandoIdRef.current === id) setCarregandoRevisao(false)
    }
  }

  // Recarga depois de uma ação no item. Padrão: comportamento herdado (toggle fecha a revisão).
  // manterRevisaoAberta: relê a revisão sem fechar e continua no mesmo item (itemId).
  // Retorna false se a releitura falhou (a tela não pode confiar no item exibido).
  const recarregarAposAcao = async (embaleId: number, itemId: number): Promise<boolean> => {
    if (!manterRevisaoAberta) { await carregarRevisao(embaleId); return true }
    try {
      const resposta = await api.get(`/embaldes/${embaleId}/revisao`)
      const d: Revisao = resposta.data
      if (revisandoIdRef.current !== embaleId) return true // operador trocou de inbound no meio
      setRevisao(d)
      const novaLista = listaSeparacao(d.itens || [])
      const idx = novaLista.findIndex((x) => x.item_id === itemId)
      if (idx >= 0) setSepIndex(idx)
      const planejadas: Record<number, string> = {}
      const jaBaixados: Record<number, number> = {}
      const emEspera: Record<number, boolean> = {}
      for (const x of d.itens || []) {
        planejadas[x.item_id] = String(Math.round(x.quantidade_full ?? 0))
        if (x.baixa_aplicada === 1) jaBaixados[x.item_id] = 1
        if (x.em_espera === 1) emEspera[x.item_id] = true
      }
      setQuantidadesFull(planejadas)
      setItensBaixados(jaBaixados)
      setItensEmEspera(emEspera)
      setVersaoRevisao((v) => v + 1)
      return true
    } catch (erro: any) {
      setMessage('Erro ao recarregar a revisão: ' + (erro.response?.data?.erro || String(erro)), 'erro')
      return false
    }
  }

  // Salva no banco o produto onde a separação parou (retomar de onde parou).
  // Fire-and-forget: não trava a navegação se a rede falhar.
  const salvarPosicaoSeparacao = (embaleId: number, itemId: number) => {
    api.post(`/embaldes/${embaleId}/posicao-separacao`, { item_id: itemId }).catch(() => { /* posição é best-effort */ })
  }

  const confirmarBaixa = async () => {
    if (!revisao) return
    if (emVoo.current.has('massa')) return
    if (!confirm('Confirmar a baixa EM MASSA na Olist? Isso escreve no estoque real e não há volta.')) return
    emVoo.current.add('massa')
    try {
      setConfirmandoBaixa(true)
      const resposta = await api.post(`/embaldes/${revisao.embale_id}/confirmar-baixa`, {
        itens: declaracoes
      })
      setMessage(`Sucesso! ${resposta.data.mensagem}`)
      // Marca os itens baixados localmente
      const novos: Record<number, number> = { ...itensBaixados }
      for (const r of resposta.data.resultados || []) {
        if (r.status === 'ok' || r.status === 'ja_baixado') novos[r.item_id] = r.quantidade_baixada || 0
      }
      setItensBaixados(novos)
    } catch (erro: any) {
      setMessage('Erro ao confirmar: ' + (erro.response?.data?.erro || String(erro)), 'erro')
    } finally {
      emVoo.current.delete('massa')
      setConfirmandoBaixa(false)
    }
  }

  const baixarItem = async (it: ItemRevisao): Promise<boolean> => {
    if (!revisao) return false
    const chave = `baixa:${it.item_id}`
    if (emVoo.current.has(chave)) return false
    const qtd = Math.round(it.quantidade_full)
    if (!confirm(`Baixar ${qtd} un. de "${it.titulo_anuncio}" na Olist? Não há volta.`)) return false
    emVoo.current.add(chave)
    try {
      setBaixandoItemId(it.item_id)
      const resposta = await api.post(`/embaldes/${revisao.embale_id}/itens/${it.item_id}/baixa`, {
        quantidade: qtd
      })
      const r = resposta.data
      if (r.status === 'ok' || r.status === 'ja_baixado' || r.status === 'zerado') {
        // FULL = 0 volta 'zerado' com 0 baixado: ainda assim conta como concluído (o valor é só marcador)
        setItensBaixados({ ...itensBaixados, [it.item_id]: r.quantidade_baixada || qtd || 1 })
        setMessage(r.mensagem || 'Baixa aplicada')
        return true
      } else {
        const base = r.mensagem || r.erro || 'Não foi possível baixar'
        setMessage(base + (r.detalhe ? ` — ${r.detalhe}` : ''), 'erro')
        return false
      }
    } catch (erro: any) {
      const dados = erro.response?.data || {}
      const base = dados.erro || dados.error || String(erro)
      setMessage('Erro: ' + base + (dados.detalhe ? ` — ${dados.detalhe}` : ''), 'erro')
      return false
    } finally {
      emVoo.current.delete(chave)
      setBaixandoItemId(null)
    }
  }

  const abrirBalanceamento = (it: ItemRevisao) => {
    setBalanceandoItem(it)
    setBalanceandoKit(null)
    setQtdRealConferida('')
  }

  const abrirBalanceamentoKit = (it: ItemRevisao, kit: KitInfo) => {
    setBalanceandoItem(null)
    setQtdRealConferida('')
    setBalanceandoKit({ item: it, kit })
    setKitRealQtds((prev) => {
      const next = { ...prev }
      for (const c of kit.componentes) {
        if (next[c.produto_id] === undefined) next[c.produto_id] = ''
      }
      return next
    })
  }

  const fecharBalanceamentos = () => {
    setBalanceandoItem(null)
    setBalanceandoKit(null)
    setQtdRealConferida('')
  }

  // bruto: padrão = o digitado no campo (quantidadesFull). Retorna false se inválido ou se a API falhou.
  const salvarQuantidadeFull = async (it: ItemRevisao, bruto: string | undefined = quantidadesFull[it.item_id]): Promise<boolean> => {
    if (!revisao) return false
    // Só inteiro: o número enviado é exatamente o que o campo mostra.
    const quantidade = inteiroNaoNegativo(bruto)
    if (quantidade === null) {
      setQuantidadesFull((anterior) => ({ ...anterior, [it.item_id]: String(Math.round(it.quantidade_full || 0)) }))
      setMessage('Vai pro FULL aceita só número inteiro (0 ou mais). Nada foi salvo.', 'erro')
      return false
    }

    const atual = Number(it.quantidade_full || 0)
    if (Math.abs(atual - quantidade) < 0.0001) return true

    try {
      setSalvandoQuantidadeId(it.item_id)
      const resposta = await api.post(`/embaldes/${revisao.embale_id}/itens/${it.item_id}/quantidade-full`, {
        quantidade_full: quantidade,
      })
      if (resposta.data.pendente !== undefined) {
        // Operador: virou pedido para o administrador; o FULL continua o de antes.
        setMessage(resposta.data.mensagem || 'Pedido enviado ao administrador')
        setQuantidadesFull((anterior) => ({ ...anterior, [it.item_id]: String(Math.round(it.quantidade_full || 0)) }))
        await recarregarAposAcao(revisao.embale_id, it.item_id)
        return true
      }
      const snapshot: ItemRevisao | undefined = resposta.data.snapshot
      if (snapshot) {
        // Só chegamos aqui quando a qtd mudou de fato (gera registro no histórico),
        // então marca tem_historico_full p/ o filtro "Qtd FULL alterada" refletir na hora.
        const snapshotMarcado: ItemRevisao = { ...snapshot, tem_historico_full: true }
        setRevisao((anterior) => anterior ? {
          ...anterior,
          resumo: {
            ...anterior.resumo,
            com_falta: anterior.itens
              .map((itemAtual) => itemAtual.item_id === snapshotMarcado.item_id ? snapshotMarcado : itemAtual)
              .filter((itemAtual) => itemAtual.tem_falta).length,
          },
          itens: anterior.itens.map((itemAtual) => itemAtual.item_id === snapshotMarcado.item_id ? snapshotMarcado : itemAtual),
        } : anterior)
        setQuantidadesFull((anterior) => ({ ...anterior, [it.item_id]: String(Math.round(snapshot.quantidade_full || 0)) }))
        if (!snapshot.tem_falta) {
          setDeclaracoes((anterior) => {
            const novo = { ...anterior }
            delete novo[it.item_id]
            return novo
          })
        }
      }
      await carregarInbounds()
      return true
    } catch (erro: any) {
      setQuantidadesFull((anterior) => ({ ...anterior, [it.item_id]: String(Math.round(it.quantidade_full || 0)) }))
      setMessage('Erro ao ajustar quantidade do FULL: ' + (erro.response?.data?.erro || String(erro)), 'erro')
      return false
    } finally {
      setSalvandoQuantidadeId(null)
    }
  }

  const abrirVinculo = (it: ItemRevisao) => {
    setVinculandoItem(it)
    const termo = it.sku_inbound || it.titulo_anuncio || ''
    setBuscaTermo(termo)
    setBuscaResultados([])
    setBuscaNaoAutorizado(null)
    if (termo) buscarOlist(termo)
  }

  const fecharVinculo = () => { setVinculandoItem(null); setBuscaResultados([]) }

  const buscarOlist = async (termo: string): Promise<ProdutoOlist[]> => {
    if (!termo || termo.trim().length < 1) return []
    try {
      setBuscandoOlist(true)
      setBuscaNaoAutorizado(null)
      const resposta = await api.get('/olist/produtos', { params: { q: termo.trim() } })
      const produtos: ProdutoOlist[] = resposta.data.produtos || []
      setBuscaResultados(produtos)
      if (resposta.data.nao_autorizado) {
        setBuscaNaoAutorizado({ url: resposta.data.url_autorizacao })
      }
      return produtos
    } catch (erro: any) {
      setMessage('Erro na busca: ' + (erro.response?.data?.erro || String(erro)), 'erro')
      return []
    } finally {
      setBuscandoOlist(false)
    }
  }

  // item: padrão = o item aberto no modal de vínculo (vinculandoItem).
  const vincularAnuncio = async (produto: ProdutoOlist, item: ItemRevisao | null = vinculandoItem) => {
    if (!item || !revisao) return
    // Se o item já foi baixado, trocar o vínculo transfere a baixa: estorna no
    // produto antigo e baixa no novo. Confirma antes (mexe no estoque da Olist).
    const jaBaixado = item.baixa_aplicada === 1 || !!itensBaixados[item.item_id]
    const qtd = Math.round(Number(item.quantidade_full || 0))
    if (jaBaixado) {
      const ok = window.confirm(
        `Este item já foi baixado.\n\nTrocar o vínculo vai DEVOLVER ${qtd} un ao produto atual ` +
        `(${item.olist_nome || 'produto antigo'}) e BAIXAR ${qtd} un em "${produto.nome || produto.descricao}".\n\nConfirmar?`
      )
      if (!ok) return
    }
    try {
      setVinculandoProduto(true)
      const resp = await api.post(`/embaldes/${revisao.embale_id}/itens/${item.item_id}/vincular`, {
        olist_produto_id: produto.id,
        olist_sku: produto.sku || produto.codigo_produto || '',
        olist_nome: produto.nome || produto.descricao || '',
        olist_preco: produto.preco || 0,
      })
      setMessage(resp.data?.mensagem || `Vinculado: ${produto.nome || produto.descricao}`)
      setVinculandoItem(null)
      setBuscaResultados([])
      // Recarrega a revisão (agora o item será achado e terá estoque)
      const id = revisao.embale_id
      if (manterRevisaoAberta) {
        await recarregarAposAcao(id, item.item_id)
      } else {
        setRevisandoId(null)
        await carregarRevisao(id)
      }
    } catch (erro: any) {
      setMessage('Erro ao vincular: ' + (erro.response?.data?.erro || String(erro)), 'erro')
    } finally {
      setVinculandoProduto(false)
    }
  }

  // Em espera: mesmo efeito do checkbox "Deixar em espera" (otimista + POST).
  const marcarEmEspera = (it: ItemRevisao, valor: boolean): Promise<unknown> => {
    if (!revisao) return Promise.resolve()
    const novo = { ...itensEmEspera, [it.item_id]: valor }
    setItensEmEspera(novo)
    setMarcandoEmEspera(it.item_id)
    return api.post(`/embaldes/${revisao.embale_id}/itens/${it.item_id}/em-espera`, { em_espera: valor ? 1 : 0 }).finally(() => setMarcandoEmEspera(null))
  }

  // ---- Superfície para a tela nova (Task 4); GestaoInbound usa os nomes originais acima ----

  const ehAtivo = (status: string) => status !== 'encerrado'
  // Vence primeiro; sem data por último.
  const inboundsAtivos = inbounds
    .filter((i) => ehAtivo(i.status))
    .sort((a, b) => {
      const dataOuNull = (d?: string | null) => { const t = d ? Date.parse(d) : NaN; return Number.isNaN(t) ? null : t }
      const da = dataOuNull(a.data_limite)
      const db = dataOuNull(b.data_limite)
      if (da === null || db === null) return da === db ? 0 : da === null ? 1 : -1
      return da - db
    })

  const itensVisiveis = revisao ? listaSeparacao(revisao.itens) : []
  const total = itensVisiveis.length
  const indice = total > 0 ? Math.min(sepIndex, total - 1) : 0
  const item = total > 0 ? itensVisiveis[indice] : null

  const irPara = (novoIdx: number) => {
    const alvo = itensVisiveis[novoIdx]
    if (alvo && revisao) salvarPosicaoSeparacao(revisao.embale_id, alvo.item_id)
    setSepIndex(novoIdx)
  }
  const proximo = () => { if (total > 0) irPara(Math.min(indice + 1, total - 1)) }
  const anterior = () => { if (total > 0) irPara(Math.max(indice - 1, 0)) }

  const filtro: FiltroSeparacao = soEditados ? 'editados' : soEmEspera ? 'em_espera' : 'todos'
  const setFiltro = (f: FiltroSeparacao) => { setSoEditados(f === 'editados'); setSoEmEspera(f === 'em_espera'); setSepIndex(0) }
  const setBusca = (s: string) => { setBuscaBruta(s); setSepIndex(0) }

  const jaBaixadoItem = (it: ItemRevisao) => it.baixa_aplicada === 1 || !!itensBaixados[it.item_id]
  // Mesma precedência da área de ações do cartão: espera > aguardando > baixado.
  const estadoItem = (it: ItemRevisao): EstadoItem => {
    const jaBaixado = jaBaixadoItem(it)
    if (itensEmEspera[it.item_id]) return 'em_espera'
    if (it.full_pendente && !jaBaixado) return 'aguardando'
    if (jaBaixado) return 'baixado'
    if ((kitResultado[it.item_id] || []).some((r) => r && r.sucesso === false)) return 'falhou'
    if (it.tem_historico_full) return 'qtd_alterada'
    return 'pendente'
  }
  // Foto: Olist (primária, vem no item) com o cache do ML como reserva.
  const imagemDe = (it: ItemRevisao): string | undefined =>
    it.imagem || skuImg[String(it.sku_inbound || '').trim().toUpperCase()]

  // Troca de inbound: zera filtro/busca (contadores e índice eram do inbound anterior) e
  // retoma pelo item salvo deste inbound.
  const selecionarInbound = (id: number) => {
    if (revisandoId === id) return
    setSoEditados(false); setSoEmEspera(false); setBuscaBruta('')
    carregarRevisao(id, { posicaoSemFiltro: true })
  }

  const salvarQtdFull = (it: ItemRevisao, qtd: number): Promise<boolean> => {
    const txt = String(qtd)
    setQuantidadesFull((anterior) => ({ ...anterior, [it.item_id]: txt }))
    return salvarQuantidadeFull(it, txt)
  }

  const excluirDaSeparacao = async (it: ItemRevisao) => {
    if (!revisao) return
    const embaleId = revisao.embale_id
    setMarcandoEmEspera(it.item_id)
    try {
      // Mesmo endpoint/payload do Histórico FULL ("Excluir da separação"). A revisão já
      // não devolve itens nao_enviar, então tirar da lista local = o que um recarregar mostraria.
      await api.post(`/embaldes/${embaleId}/itens/${it.item_id}/nao-enviar`, { nao_enviar: 1 })
      setRevisao((prev) => prev && prev.embale_id === embaleId
        ? { ...prev, itens: prev.itens.filter((x) => x.item_id !== it.item_id) }
        : prev)
    } catch (erro: any) {
      setMessage('Erro ao excluir da separação: ' + (erro.response?.data?.erro || String(erro)), 'erro')
    } finally {
      setMarcandoEmEspera(null)
    }
  }

  const kitComponentes = (it: ItemRevisao): KitComponente[] => {
    const k = kitPorItem[it.item_id]
    return k && typeof k === 'object' ? k.componentes : []
  }

  const erro = tomMensagem === 'erro' ? message : ''

  // Em espera (tela nova): desfaz o otimista e avisa se o POST falhar.
  const marcarEmEsperaComAviso = async (it: ItemRevisao, valor: boolean): Promise<boolean> => {
    try {
      await marcarEmEspera(it, valor)
      return true
    } catch (e: any) {
      setItensEmEspera((prev) => ({ ...prev, [it.item_id]: !valor }))
      setMessage('Erro ao ' + (valor ? 'marcar' : 'tirar') + ' em espera: ' + (e.response?.data?.erro || String(e)), 'erro')
      return false
    }
  }

  // Igual ao "Voltar pra separação" do Histórico FULL: SEMPRE grava a qtd (arredondada) e
  // depois tira da espera, nessa ordem; só então relê a revisão (sem fechá-la).
  const declararQtdEmEspera = async (it: ItemRevisao, bruto: number | string): Promise<boolean> => {
    if (!revisao) return false
    const embaleId = revisao.embale_id
    const qtd = (bruto !== undefined && bruto !== '')
      ? Math.max(0, Math.round(Number(bruto) || 0))
      : Math.round(it.quantidade_full || 0)
    const liberar = () => setFullAtualizando((p) => { const n = { ...p }; delete n[it.item_id]; return n })
    setMarcandoEmEspera(it.item_id)
    // Trava a baixa deste item até a releitura chegar (senão a baixa sairia com o FULL antigo).
    setFullAtualizando((p) => ({ ...p, [it.item_id]: true }))
    try {
      const r = await api.post(`/embaldes/${embaleId}/itens/${it.item_id}/quantidade-full`, { quantidade_full: qtd })
      // Aplicou de fato (não virou pedido ao administrador): o cartão já mostra a qtd nova.
      if (r.data?.pendente === undefined) {
        const novo: ItemRevisao | undefined = r.data?.snapshot
        setRevisao((prev) => prev && prev.embale_id === embaleId
          ? { ...prev, itens: prev.itens.map((x) => (x.item_id === it.item_id ? (novo ? { ...x, ...novo } : { ...x, quantidade_full: qtd }) : x)) }
          : prev)
      }
      await api.post(`/embaldes/${embaleId}/itens/${it.item_id}/em-espera`, { em_espera: 0 })
      setItensEmEspera((prev) => ({ ...prev, [it.item_id]: false }))
      // Relê em segundo plano (a revisão pode demorar): a folha fecha já; a baixa fica travada até lá.
      void recarregarAposAcao(embaleId, it.item_id).finally(liberar)
      return true
    } catch (e: any) {
      liberar()
      setMessage('Erro ao voltar pra separação: ' + (e.response?.data?.erro || String(e)), 'erro')
      return false
    } finally {
      setMarcandoEmEspera(null)
    }
  }

  // Balanço só com inbound aberto e quantidade numérica.
  const embaleAberto = (): number | null => revisandoId ?? null

  // Relê a lista e a revisão aberta sem fechá-la, no mesmo item (ex.: o painel Gerenciar mudou o FULL).
  const recarregarRevisao = async (): Promise<boolean> => {
    await carregarInbounds()
    const id = revisandoIdRef.current
    if (id === null) return true
    // Sem item visível (filtro vazio): -1 relê sem mexer no índice.
    return recarregarAposAcao(id, item?.item_id ?? -1)
  }

  return {
    // ---- Superfície do brief (tela nova) ----
    inboundsAtivos, inboundId: revisandoId, selecionarInbound,
    itens: revisao?.itens ?? [], itensVisiveis, indice, irPara, proximo, anterior,
    filtro, setFiltro, busca, setBusca,
    item, estadoItem, imagemDe,
    baixar: baixarItem, baixando: baixandoItemId !== null || baixandoKit,
    confirmandoBaixa, confirmarBaixa,
    salvarQtdFull,
    /** Vai pro FULL do item ainda mudando (salvando, ou declarar + releitura): baixa travada. */
    fullMudando: (it: ItemRevisao) => salvandoQuantidadeId === it.item_id || !!fullAtualizando[it.item_id],
    emEspera: {
      ids: itensEmEspera,
      marcando: marcandoEmEspera,
      marcar: (it: ItemRevisao) => marcarEmEsperaComAviso(it, true),
      declararQtd: declararQtdEmEspera,
      voltar: (it: ItemRevisao) => marcarEmEsperaComAviso(it, false),
      excluir: excluirDaSeparacao,
    },
    balancear: async (it: ItemRevisao, qtdReal: number) => {
      const id = embaleAberto()
      if (id === null || !Number.isFinite(qtdReal)) return
      await balancearItem(it, id, String(qtdReal))
    },
    balanco: {
      item: balanceandoItem, kit: balanceandoKit, qtdReal: qtdRealConferida, setQtdReal: setQtdRealConferida,
      abrir: abrirBalanceamento, abrirKit: abrirBalanceamentoKit, fechar: fecharBalanceamentos,
      confirmar: async () => {
        const id = embaleAberto()
        if (!balanceandoItem || id === null) return
        await balancearItem(balanceandoItem, id)
      },
      confirmarKit: async () => {
        const id = embaleAberto()
        if (!balanceandoKit || id === null) return false
        return balancearKit(balanceandoKit.item, balanceandoKit.kit, id)
      },
      processandoId: balanceandoId,
    },
    kit: {
      estado: (it: ItemRevisao): KitEstado | undefined => kitPorItem[it.item_id],
      componentes: kitComponentes,
      qtds: kitQtds, setQtds: setKitQtds, realQtds: kitRealQtds, setRealQtds: setKitRealQtds,
      resultado: (it: ItemRevisao): any[] => kitResultado[it.item_id] || [],
      baixar: baixarKitComponentes, baixando: baixandoKit,
    },
    vincular: {
      item: vinculandoItem, abrir: abrirVinculo, fechar: fecharVinculo,
      termo: buscaTermo, setTermo: setBuscaTermo, resultados: buscaResultados,
      buscando: buscandoOlist, naoAutorizado: buscaNaoAutorizado, vinculando: vinculandoProduto,
      buscar: buscarOlist,
      vincular: (it: ItemRevisao, p: ProdutoOlist) => vincularAnuncio(p, it),
    },
    desfazer: desfazerItem, desfazendoId,
    saldoAoVivo: saldoLive, agora,
    carregando: carregandoRevisao, erro, mensagem: message, tomMensagem, setMensagem: setMessage,
    recarregarInbounds: carregarInbounds,
    recarregarRevisao,

    // ---- Nomes originais (consumidos por GestaoInbound) ----
    inbounds, loading, setLoading, message, setMessage, carregarInbounds,
    revisao, setRevisao, revisandoId, setRevisandoId, carregandoRevisao, carregarRevisao,
    declaracoes, setDeclaracoes, baixandoItemId, itensBaixados, setItensBaixados,
    quantidadesFull, setQuantidadesFull, salvandoQuantidadeId,
    historicoFull, mostrarHistorico, setMostrarHistorico, carregarHistoricoFull,
    vinculandoItem, buscaTermo, setBuscaTermo, buscaResultados, buscandoOlist, buscaNaoAutorizado, vinculandoProduto,
    abrirVinculo, fecharVinculo, buscarOlist, vincularAnuncio,
    balanceandoItem, balanceandoKit, qtdRealConferida, setQtdRealConferida, balanceandoId,
    abrirBalanceamento, abrirBalanceamentoKit, fecharBalanceamentos, balancearItem, balancearKit,
    itensEmEspera, marcandoEmEspera, marcarEmEspera,
    sepIndex, setSepIndex, saldoLive, skuImg,
    soEditados, setSoEditados, soEmEspera, setSoEmEspera, ordemQtd, setOrdemQtd, listaSeparacao,
    kitPorItem, kitQtds, setKitQtds, kitRealQtds, setKitRealQtds, baixandoKit, kitResultado,
    baixarKitComponentes, desfazerItem, baixarItem, salvarQuantidadeFull, salvarPosicaoSeparacao,
  }
}

export type SeparacaoFull = ReturnType<typeof useSeparacaoFull>
