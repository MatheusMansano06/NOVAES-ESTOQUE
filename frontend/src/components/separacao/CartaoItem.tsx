import { useEffect, useRef, useState } from 'react'
import { Botao, Cartao, Selo } from '../../ui/primitivos'
import { Icone } from '../../ui/icones'
import { inteiroNaoNegativo } from './useSeparacaoFull'
import type { SeparacaoFull as Sep } from './useSeparacaoFull'
import type { EstadoItem, ItemRevisao } from './tipos'

export interface AcaoPrincipal {
  rotulo: string
  executar?: () => void
  carregando?: boolean
  desabilitada?: boolean
  /** Enter dispara (só na baixa normal; nunca em kit, já baixado ou não vinculado). */
  enter: boolean
}

const jaBaixado = (s: Sep, it: ItemRevisao) => it.baixa_aplicada === 1 || !!s.itensBaixados[it.item_id]

/** Ação principal do item — a mesma usada pelo botão e pelo Enter. */
export function acaoPrincipalDe(s: Sep, it: ItemRevisao, aoConcluir: () => void, abrirEspera: () => void, editandoFull = false): AcaoPrincipal {
  const baixado = jaBaixado(s, it)
  if (s.emEspera.ids[it.item_id]) return { rotulo: 'Voltar pra separação', executar: abrirEspera, carregando: s.emEspera.marcando === it.item_id, enter: false }
  if (it.full_pendente && !baixado) return { rotulo: 'Aguardando aprovação', desabilitada: true, enter: false }
  if (baixado) return { rotulo: 'Baixado na Olist', desabilitada: true, enter: false }
  // 2 = outra aba/aparelho está escrevendo na Olist agora (trava do servidor).
  if (it.baixa_aplicada === 2) return { rotulo: 'Baixando…', desabilitada: true, enter: false }
  if (!it.olist_encontrado) return { rotulo: 'Vincular na Olist', executar: () => s.vincular.abrir(it), enter: false }
  // Vai pro FULL sendo editado/salvo: nada de baixa até o número novo estar no item (a baixa usa it.quantidade_full).
  if (editandoFull || s.fullMudando(it)) return { rotulo: 'Salvando quantidade…', desabilitada: true, enter: false }
  const kit = s.kit.estado(it)
  const vinculado = it.vinculado === 1 || !!it.olist_produto_id
  // Ainda não se sabe se é kit: não oferece a baixa normal (evita baixar o kit direto).
  if (kit === 'carregando' || (kit === undefined && vinculado)) return { rotulo: 'Verificando se é kit…', desabilitada: true, enter: false }
  if (kit && typeof kit === 'object') {
    return {
      rotulo: 'Baixar componentes na Olist',
      executar: async () => { if (await s.kit.baixar(it, kit)) aoConcluir() },
      carregando: s.kit.baixando,
      desabilitada: s.baixando,
      enter: false,
    }
  }
  if (it.estoque_indisponivel || it.tem_falta) return { rotulo: 'Baixar na Olist', desabilitada: true, enter: false }
  return {
    rotulo: 'Baixar na Olist',
    executar: async () => { if (await s.baixar(it)) aoConcluir() },
    carregando: s.baixandoItemId === it.item_id,
    desabilitada: s.baixando,
    enter: true,
  }
}

const SELO: Record<EstadoItem, { tom: 'neutro' | 'sucesso' | 'aviso' | 'erro' | 'info'; texto: string }> = {
  pendente: { tom: 'neutro', texto: 'Pendente' },
  baixado: { tom: 'sucesso', texto: 'Baixado' },
  em_espera: { tom: 'aviso', texto: 'Em espera' },
  aguardando: { tom: 'aviso', texto: 'Aguardando aprovação' },
  falhou: { tom: 'erro', texto: 'Falhou' },
  qtd_alterada: { tom: 'info', texto: 'Qtd FULL alterada' },
}

export function CartaoItem({ s, it, acao, onEmEspera, onFaltouPeca, onEditandoFull }: {
  s: Sep
  it: ItemRevisao
  acao: AcaoPrincipal
  onEmEspera: () => void
  onFaltouPeca: () => void
  /** Avisa a tela que o campo do Vai pro FULL está aberto (trava a ação principal e o Enter). */
  onEditandoFull: (ativo: boolean) => void
}) {
  const [editando, setEditando] = useState<string | null>(null)
  const cancelarEdicao = useRef(false)
  const abertoEdicao = editando !== null
  useEffect(() => { onEditandoFull(abertoEdicao) }, [abertoEdicao]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onEditandoFull(false), []) // eslint-disable-line react-hooks/exhaustive-deps
  const estado = s.estadoItem(it)
  const baixado = jaBaixado(s, it)
  const emEspera = !!s.emEspera.ids[it.item_id]
  const naoAchado = !it.olist_encontrado
  const semEstoque = it.olist_encontrado && it.estoque_indisponivel
  const vinculado = it.vinculado === 1 || !!it.olist_produto_id
  const kit = s.kit.estado(it)
  const ehKit = !!kit && typeof kit === 'object'
  const podeBalancear = it.olist_encontrado && !semEstoque && !baixado && it.baixa_aplicada !== 2 && !emEspera && !(it.full_pendente && !baixado) && kit !== 'carregando' && !(kit === undefined && vinculado)
  const img = s.imagemDe(it)
  const selo = estado === 'pendente' && naoAchado ? { tom: 'aviso' as const, texto: 'Sem vínculo na Olist' } : SELO[estado]
  const qtdFull = Math.round(it.quantidade_full || 0)
  const salvando = s.salvandoQuantidadeId === it.item_id

  // Salva só no blur (Enter faz blur): um caminho só, sem POST duplo quando o campo some.
  const salvarEdicao = async () => {
    if (editando === null) return
    if (cancelarEdicao.current) { cancelarEdicao.current = false; setEditando(null); return }
    const txt = editando.trim()
    setEditando(null)
    if (txt === '') return
    // Só inteiro: o número salvo (e depois baixado) é exatamente o que o operador digitou.
    const n = inteiroNaoNegativo(txt)
    if (n === null) {
      s.setMensagem(`"${txt}" não é um número inteiro de unidades. Vai pro FULL continua ${qtdFull}.`, 'erro')
      return
    }
    if (n === (it.quantidade_full || 0)) return
    await s.salvarQtdFull(it, n)
  }

  const vivo = s.saldoAoVivo.itemId === it.item_id && !baixado ? s.saldoAoVivo : null
  const segundos = vivo ? Math.max(0, 30 - Math.floor((s.agora - (vivo.em || s.agora)) / 1000)) : 0

  return (
    <Cartao className={`nvs-sep-cartao${baixado ? ' is-baixado' : emEspera ? ' is-espera' : ''}`} aria-labelledby={`sep-titulo-${it.item_id}`}>
      <span className="nvs-sep-selo"><Selo tom={selo.tom}>{selo.texto}</Selo></span>

      <div className="nvs-sep-foto">
        {img ? <img src={img} alt="" /> : <Icone.caixa tamanho={64} />}
      </div>

      <div className="nvs-sep-corpo">
        <h2 className="nvs-sep-titulo" id={`sep-titulo-${it.item_id}`} title={it.titulo_anuncio}>{it.titulo_anuncio}</h2>
        <div className="nvs-sep-meta">
          <span>SKU <strong>{it.sku_inbound || '—'}</strong></span>
          {vinculado && (
            <>
              <span className="nvs-sep-vinculo" title={it.olist_nome || ''}><Icone.link tamanho={14} /> {it.olist_nome || it.olist_produto_id}</span>
              <Botao variante="texto" onClick={() => s.vincular.abrir(it)}>Trocar vínculo</Botao>
            </>
          )}
        </div>

        <div className="nvs-sep-numeros">
          <div className="nvs-sep-numero">
            <span className="nvs-sep-numero__rotulo" id={`sep-full-${it.item_id}`}>Vai pro FULL</span>
            {editando !== null ? (
              <input
                type="number" min="0" step="1" inputMode="numeric"
                aria-labelledby={`sep-full-${it.item_id}`}
                value={editando}
                autoFocus
                onFocus={(e) => e.currentTarget.select()}
                onChange={(e) => setEditando(e.target.value)}
                onBlur={salvarEdicao}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur() }
                  if (e.key === 'Escape') { e.preventDefault(); cancelarEdicao.current = true; e.currentTarget.blur() }
                }}
              />
            ) : (
              <button
                type="button"
                className="nvs-sep-numero__editar"
                disabled={baixado || emEspera || salvando}
                onClick={() => setEditando(String(qtdFull))}
                aria-label={`Vai pro FULL: ${qtdFull}. Editar`}
                title={baixado ? 'Já baixado' : emEspera ? 'Item em espera' : 'Tocar para editar'}
              >
                <span className="nvs-sep-numero__valor">{qtdFull}</span>
                {!baixado && !emEspera && <Icone.lapis tamanho={18} />}
              </button>
            )}
            <span className="nvs-sep-numero__nota">{salvando ? 'Salvando…' : it.tem_historico_full ? 'Alterado — ver Histórico' : ''}</span>
          </div>

          <div className="nvs-sep-numero">
            <span className="nvs-sep-numero__rotulo">Estoque Olist</span>
            <span className={`nvs-sep-numero__valor${naoAchado || semEstoque ? ' is-vazio' : ''}`}>
              {naoAchado ? '—' : semEstoque ? '?' : it.estoque_atual ?? '—'}
            </span>
            <span className={`nvs-sep-numero__nota${vivo ? (vivo.carregando ? '' : vivo.erro || semEstoque ? ' is-erro' : ' is-vivo') : ''}`} aria-live="polite">
              {vivo ? (vivo.carregando ? 'Atualizando…' : vivo.erro || semEstoque ? `Sem leitura da Olist · tenta de novo em ${segundos}s` : `Ao vivo · próxima em ${segundos}s`) : ''}
            </span>
          </div>
        </div>

        {it.full_pendente && (
          <div className="nvs-sep-aviso">
            <Icone.relogio tamanho={16} />
            <span>
              Aguardando o administrador aprovar: Vai pro FULL {Math.round(it.full_pendente.de)} → {Math.round(it.full_pendente.para)}
              {it.full_pendente.solicitante ? ` (pedido por ${it.full_pendente.solicitante})` : ''}. Nada é retirado até lá.
            </span>
          </div>
        )}
        {naoAchado && !baixado && !emEspera && (
          <div className="nvs-sep-aviso">
            <Icone.alerta tamanho={16} />
            <span>Produto não achado na Olist. Vincule para poder baixar.</span>
          </div>
        )}
        {semEstoque && !baixado && (
          <div className="nvs-sep-aviso is-erro">
            <Icone.alerta tamanho={16} />
            <span>Não foi possível ler o estoque deste produto na Olist. Confira a conexão no status do topo.</span>
          </div>
        )}
        {it.tem_falta && !it.full_pendente && !baixado && !naoAchado && !semEstoque && !emEspera && !ehKit && (
          <div className="nvs-sep-aviso is-erro">
            <Icone.alerta tamanho={16} />
            <span>Falta {Math.round(it.falta || 0)} no estoque da Olist para o FULL. Use "Faltou peça" ou ajuste o Vai pro FULL.</span>
          </div>
        )}
        {emEspera && (
          <div className="nvs-sep-aviso is-neutro">
            <Icone.relogio tamanho={16} />
            <span>Bloqueado: o item está em espera. Volte pra separação com ou sem nova quantidade.</span>
          </div>
        )}

        {ehKit && !baixado && !emEspera && (
          <div className="nvs-sep-kit" role="group" aria-label="Componentes do kit">
            {kit.componentes.map((c) => {
              const r = s.kit.resultado(it).find((x) => String(x.produto_id) === String(c.produto_id))
              return (
                <div key={c.produto_id} className="nvs-sep-kit__comp">
                  <Icone.kit tamanho={16} />
                  <div className="nvs-sep-kit__info">
                    <div className="nvs-sep-kit__nome" title={c.descricao}>{c.descricao || c.sku || c.produto_id}</div>
                    <div className="nvs-sep-kit__det">SKU {c.sku || '—'} · {c.quantidade_no_kit}× por kit{c.estoque_atual != null ? ` · estoque ${c.estoque_atual}` : ''}</div>
                  </div>
                  {r && <Selo tom={r.sucesso ? 'sucesso' : 'erro'}>{r.sucesso ? 'Baixado' : 'Falhou'}</Selo>}
                  <label>
                    Baixar
                    <input
                      className="nvs-sep-campo"
                      type="number" min="0" step="1" inputMode="numeric"
                      value={s.kit.qtds[c.produto_id] ?? String(c.quantidade_sugerida)}
                      onChange={(e) => s.kit.setQtds({ ...s.kit.qtds, [c.produto_id]: e.target.value })}
                    />
                  </label>
                </div>
              )
            })}
          </div>
        )}

        <div className="nvs-sep-acoes">
          {!baixado && (
            <Botao
              variante="primario"
              carregando={acao.carregando}
              disabled={acao.desabilitada || !acao.executar}
              onClick={acao.executar}
            >
              {acao.rotulo === 'Vincular na Olist' && <Icone.link tamanho={18} />}
              {acao.carregando ? (ehKit ? 'Baixando componentes…' : 'Baixando…') : acao.rotulo}
            </Botao>
          )}
          {baixado && (
            <>
              <Selo tom="sucesso"><Icone.check tamanho={14} />&nbsp;Estoque retirado</Selo>
              <Botao variante="texto" className="is-perigo" carregando={s.desfazendoId === it.item_id} onClick={() => s.desfazer(it)}>
                Desfazer baixa
              </Botao>
            </>
          )}
          {podeBalancear && (
            <Botao variante="texto" disabled={s.balanco.processandoId === it.item_id} onClick={onFaltouPeca}>Faltou peça</Botao>
          )}
          {!baixado && !emEspera && (
            <Botao variante="texto" disabled={s.emEspera.marcando === it.item_id} onClick={onEmEspera}>
              <Icone.relogio tamanho={16} /> Em espera
            </Botao>
          )}
          {acao.enter && !acao.desabilitada && <span className="nvs-sep-enter" aria-hidden="true"><kbd>Enter</kbd> baixa</span>}
        </div>
      </div>
    </Cartao>
  )
}
