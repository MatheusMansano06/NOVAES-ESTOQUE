// Folhas de "Faltou peça" (balanço simples e de kit) e "Vincular na Olist".
// Mesmo conteúdo e regras dos modais do GestaoInbound; toda a lógica vem do hook.
import { Botao } from '../../ui/primitivos'
import { inteiroNaoNegativo } from './useSeparacaoFull'
import type { SeparacaoFull as Sep } from './useSeparacaoFull'
import { Folha } from './FolhaEmEspera'

export function FolhaBalanco({ s }: { s: Sep }) {
  const it = s.balanco.item
  if (!it) return null
  const full = Math.round(it.quantidade_full)
  // Mesma regra do envio (inteiroNaoNegativo): o número mostrado é o número enviado.
  const real = inteiroNaoNegativo(s.balanco.qtdReal)
  const valido = real !== null
  const naoInteiro = s.balanco.qtdReal.trim() !== '' && !valido
  const divergente = valido && (real as number) < full
  const processando = s.balanco.processandoId !== null
  const confirmar = () => { if (valido && !processando) s.balanco.confirmar() }
  return (
    <Folha titulo="Faltou peça — balancear estoque" sub={<>{it.titulo_anuncio} · SKU {it.sku_inbound || '—'}</>} onFechar={s.balanco.fechar}>
      <div className="nvs-folha__par">
        <div className="nvs-folha__dado"><span>Estoque na Olist (hoje)</span><strong>{it.estoque_atual || 0}</strong> un</div>
        <div className="nvs-folha__dado"><span>Vai pro FULL</span><strong>{full}</strong> un</div>
      </div>
      <label className="nvs-folha__rotulo">
        Quantas unidades você conferiu no físico?
        <input
          className="nvs-sep-campo nvs-sep-campo--grande"
          type="number" min="0" step="1" inputMode="numeric" placeholder="0"
          value={s.balanco.qtdReal}
          onChange={(e) => s.balanco.setQtdReal(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') confirmar() }}
          autoFocus
        />
      </label>
      {naoInteiro && (
        <div className="nvs-sep-aviso is-erro" role="alert">Digite um número inteiro de unidades (sem vírgula).</div>
      )}
      {divergente ? (
        <div className="nvs-sep-aviso">
          <div>
            <strong>Vai gerar divergência:</strong>
            <ul className="nvs-folha__lista">
              <li>Olist será corrigida para {real} un (o real que você tem)</li>
              <li><strong>Não</strong> será baixado para o FULL (faltam {full - (real as number)} un para os {full} planejados)</li>
              <li>O item continua com divergência até você resolver</li>
              <li>Vou abrir o WhatsApp com a notificação (produto, qtd real e qtd que vai pro FULL)</li>
            </ul>
          </div>
        </div>
      ) : (
        <div className="nvs-sep-aviso is-neutro">
          <div>
            <strong>O que vai acontecer:</strong>
            <ul className="nvs-folha__lista">
              <li>Olist será atualizada para {valido ? real : '?'} un (corrigindo erros)</li>
              <li>Será descontado {full} un para o FULL</li>
              <li>Sobra: {valido ? Math.max(0, (real as number) - full) : '?'} un disponível</li>
            </ul>
          </div>
        </div>
      )}
      <div className="nvs-folha__acoes">
        <Botao variante="secundario" onClick={s.balanco.fechar}>Cancelar</Botao>
        <Botao carregando={processando} disabled={!valido} onClick={confirmar}>Confirmar balanço</Botao>
      </div>
    </Folha>
  )
}

export function FolhaBalancoKit({ s }: { s: Sep }) {
  const b = s.balanco.kit
  if (!b) return null
  const processando = s.balanco.processandoId !== null
  return (
    <Folha larga titulo="Faltou peça — balancear componentes do kit" sub={<>{b.item.titulo_anuncio} · SKU {b.item.sku_inbound || b.kit.sku_kit || '—'}</>} onFechar={s.balanco.fechar}>
      {b.kit.componentes.map((c) => {
        const realTxt = s.kit.realQtds[c.produto_id]
        const baixar = s.kit.qtds[c.produto_id] ?? String(c.quantidade_sugerida)
        const realNum = realTxt === '' || realTxt === undefined ? null : Number(realTxt)
        const baixarNum = Math.max(0, Number(baixar) || 0)
        const falta = realNum !== null && Number.isFinite(realNum) && realNum < baixarNum
        return (
          <div key={c.produto_id} className={`nvs-folha__componente${falta ? ' is-falta' : ''}`}>
            <strong>{c.descricao || c.sku || c.produto_id}</strong>
            <div className="nvs-sep-kit__det">SKU {c.sku || '—'} · {c.quantidade_no_kit}× por kit · estoque Olist {c.estoque_atual ?? '—'}</div>
            <div className="nvs-folha__par">
              <label className="nvs-folha__rotulo">
                Vai pro FULL
                <input className="nvs-sep-campo nvs-sep-campo--largo" type="number" min="0" step="1" inputMode="numeric"
                  value={baixar} onChange={(e) => s.kit.setQtds({ ...s.kit.qtds, [c.produto_id]: e.target.value })} />
              </label>
              <label className="nvs-folha__rotulo">
                Quantidade real no físico
                <input className="nvs-sep-campo nvs-sep-campo--largo" type="number" min="0" step="1" inputMode="numeric"
                  placeholder={c.estoque_atual != null ? String(c.estoque_atual) : '0'}
                  value={realTxt ?? ''} onChange={(e) => s.kit.setRealQtds({ ...s.kit.realQtds, [c.produto_id]: e.target.value })} />
              </label>
            </div>
            {falta && <div className="nvs-sep-aviso is-erro" style={{ marginTop: 8 }}>Faltam {baixarNum - (realNum || 0)} un deste componente para baixar o FULL.</div>}
          </div>
        )
      })}
      <p>Cada anúncio unitário é balanceado com a quantidade real informada e, havendo saldo, já desconta o que vai pro FULL. Se faltar, o WhatsApp abre com a divergência.</p>
      <div className="nvs-folha__acoes">
        <Botao variante="secundario" onClick={s.balanco.fechar}>Cancelar</Botao>
        <Botao carregando={processando} onClick={() => { if (!processando) s.balanco.confirmarKit() }}>Confirmar balanço dos componentes</Botao>
      </div>
    </Folha>
  )
}

export function FolhaVincular({ s }: { s: Sep }) {
  const v = s.vincular
  const it = v.item
  if (!it) return null
  return (
    <Folha larga titulo="Vincular a um produto da Olist" sub={<>{it.titulo_anuncio} · SKU {it.sku_inbound || '—'}</>} onFechar={v.fechar}>
      <form className="nvs-folha__acoes" style={{ marginTop: 0 }} onSubmit={(e) => { e.preventDefault(); v.buscar(v.termo) }}>
        <input
          className="nvs-sep-campo nvs-sep-campo--largo"
          style={{ flex: '1 1 240px' }}
          type="search" aria-label="Buscar produto na Olist" placeholder="SKU ou nome do produto"
          value={v.termo} onChange={(e) => v.setTermo(e.target.value)}
          autoFocus
        />
        <Botao type="submit" variante="secundario" carregando={v.buscando} style={{ flex: 'none' }}>Buscar</Botao>
      </form>
      {v.buscando ? (
        <p>Buscando na Olist…</p>
      ) : v.resultados.length === 0 ? (
        v.naoAutorizado ? (
          <div className="nvs-sep-aviso is-erro">
            <span>
              Olist desconectada — não dá pra buscar produtos.{' '}
              <a href={v.naoAutorizado.url || '/api/olist/conectar'} target="_blank" rel="noreferrer">Reconectar</a>
            </span>
          </div>
        ) : (
          <p>{v.termo ? 'Nenhum produto encontrado. Tente outro termo.' : 'Digite um termo e busque.'}</p>
        )
      ) : (
        <div className="nvs-folha__resultados">
          {v.resultados.map((p) => (
            <div key={p.id} className="nvs-folha__resultado">
              <div>
                <strong>{p.nome || p.descricao}</strong>
                <div className="nvs-sep-kit__det">SKU {p.sku || p.codigo_produto || '—'}{p.preco ? ` · R$ ${Number(p.preco).toFixed(2)}` : ''}</div>
              </div>
              <Botao variante="secundario" carregando={v.vinculando} onClick={() => v.vincular(it, p)}>Vincular</Botao>
            </div>
          ))}
        </div>
      )}
    </Folha>
  )
}
