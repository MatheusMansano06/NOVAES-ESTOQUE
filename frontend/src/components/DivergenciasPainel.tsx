import { Botao } from '../ui/primitivos'
import { Icone } from '../ui/icones'
import { DivergenciasFull } from './DivergenciasFull'

export interface DivergenciaNota {
  item_id: number
  numero_nf: string
  serie: string
  fornecedor: string
  produto: string
  codigo: string
  tipo_divergencia: string
  quantidade_nf: number
  quantidade_confirmada: number
  data_registro: string
}

/** Divergências do FULL + divergências de NF (mesmos dados e handlers que a tela antiga do App). */
export function DivergenciasPainel({ divergencias, onResolverFull, onResolver, onDeletar, onVincular }: {
  divergencias: DivergenciaNota[]
  onResolverFull: () => void
  onResolver: (itemId: number) => void
  onDeletar: (itemId: number) => void
  onVincular: (div: DivergenciaNota) => void
}) {
  return (
    <div className="nvs-ger-div">
      <DivergenciasFull onResolver={onResolverFull} />
      {divergencias.length === 0 ? (
        <p className="nvs-ger-div__vazio">Nenhuma divergência de nota fiscal.</p>
      ) : (
        divergencias.map((div) => (
          <div key={div.item_id} className="nvs-ger-div__cartao">
            <div className="nvs-ger-div__cab">
              <div>
                <div className="nvs-ger-div__produto">{div.produto} ({div.codigo})</div>
                <div className="nvs-ger-div__meta">NF {div.numero_nf}/{div.serie} de {div.fornecedor}</div>
              </div>
              <div className="nvs-ger-div__tipo">
                <div>{div.tipo_divergencia}</div>
                <div>{div.data_registro}</div>
              </div>
            </div>
            <div className="nvs-ger-div__qtds">
              <span>NF: <strong>{Math.round(div.quantidade_nf)}</strong> un</span>
              <span>Confirmado: <strong>{Math.round(div.quantidade_confirmada)}</strong> un</span>
            </div>
            <div className="nvs-ger-div__acoes">
              <Botao variante="primario" onClick={() => onResolver(div.item_id)}><Icone.check tamanho={16} /> Resolver</Botao>
              <Botao variante="secundario" onClick={() => onVincular(div)}>Vincular Olist</Botao>
              <Botao variante="secundario" className="is-perigo" onClick={() => onDeletar(div.item_id)}>Deletar</Botao>
            </div>
          </div>
        ))
      )}
    </div>
  )
}
