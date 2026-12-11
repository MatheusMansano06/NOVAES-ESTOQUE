// Tipos da separação FULL (antes declarados dentro de GestaoInbound.tsx).

export interface ItemInbound {
  id: number
  titulo_anuncio: string
  quantidade_separada: number
  sku_inbound?: string
  codigo_ml?: string
  olist_produto_id?: string
  olist_sku?: string
  olist_nome?: string
  validado: number
  validacao_mensagem?: string
}

export interface Inbound {
  id: number
  nome_embalde: string
  numero_inbound?: string
  total_unidades?: number
  arquivo_original: string
  data_upload: string
  data_limite?: string | null
  data_encerramento?: string | null
  status: string
  qtd_items: number
  qtd_validados: number
  qtd_baixados?: number
  total_lido?: number
  total_planejado_full?: number
  total_baixado_full?: number
  revisao_salva_em?: string | null
  itens?: ItemInbound[]
}

export interface ItemRevisao {
  item_id: number
  // Pedido de mudança do Vai pro FULL aguardando o administrador (nada é retirado até lá)
  full_pendente?: { id: number; de: number; para: number; solicitante?: string | null } | null
  titulo_anuncio: string
  sku_inbound?: string
  quantidade_original?: number
  quantidade_full: number
  olist_encontrado: boolean
  olist_produto_id?: string | null
  olist_nome?: string | null
  estoque_atual?: number | null
  baixa_proposta?: number | null
  resultado?: number | null
  falta?: number | null
  tem_falta: boolean
  estoque_indisponivel?: boolean
  baixa_aplicada: number
  vinculado?: number
  foi_balanceado?: number
  saldo_disponivel?: number | null
  em_espera?: number
  tem_historico_full?: boolean
  imagem?: string | null
}

export interface Revisao {
  embale_id: number
  nome_embalde: string
  numero_inbound?: string
  status: string
  revisao_salva_em?: string
  ultimo_item_separacao?: number | null
  resumo: { total: number; encontrados: number; nao_encontrados: number; com_falta: number }
  itens: ItemRevisao[]
}

// Kit da Olist: produto montado a partir de outros. A Olist não deixa baixar o
// estoque do kit direto — a baixa é feita em cada componente (anúncio unitário).
export interface KitComponente {
  produto_id: string
  sku: string
  descricao: string
  estoque_atual?: number | null
  quantidade_no_kit: number
  quantidade_sugerida: number
}
export interface KitInfo {
  eh_kit: true
  nome_kit?: string
  sku_kit?: string
  qtd_full: number
  componentes: KitComponente[]
}
export type KitEstado = 'carregando' | 'nao' | KitInfo
export type KitBalanceModal = { item: ItemRevisao; kit: KitInfo }

// Produto devolvido por GET /olist/produtos (busca do vínculo manual).
export interface ProdutoOlist {
  id: string | number
  nome?: string
  descricao?: string
  sku?: string
  codigo_produto?: string
  preco?: number
}

export type FiltroSeparacao = 'todos' | 'em_espera' | 'editados'
export type EstadoItem = 'pendente' | 'baixado' | 'em_espera' | 'aguardando' | 'falhou' | 'qtd_alterada'
