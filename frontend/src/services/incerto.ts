/** Textos da escrita no estoque que ficou sem resposta da Olist. O que "entrou" quer dizer depende da
 *  operação (backend: `se_foi` de cada `operacao_pendente` em rotas/inbound.py): só a baixa simples deixa o
 *  item baixado. Balanço e componente de kit deixam pendente; no desfazer a dúvida é o ESTORNO, não a baixa. */
export interface MovimentoIncerto { produto_id: string; tipo: string; quantidade: number; sku?: string; saldo_atual?: number | null }

export interface TextoIncerto { titulo: string; sim: string; nao: string; efeitoSim: string; efeitoNao: string }

export const nomeMov = (m: { sku?: string; produto_id: string | number }) => m.sku || `produto ${m.produto_id}`

export function descreverMov(m: MovimentoIncerto): string {
  if (m.tipo === 'B') return `Balanço: saldo de ${nomeMov(m)} vira ${m.quantidade} un`
  return `${m.tipo === 'E' ? 'Entrada' : 'Saída'} de ${m.quantidade} un em ${nomeMov(m)}`
}

export function textoIncerto(acao: string | null | undefined, movs: MovimentoIncerto[]): TextoIncerto {
  const m = movs[0]
  if (acao === 'desfazer') {
    return {
      titulo: 'Estorno incerto (desfazer)', sim: 'Estorno entrou', nao: 'Estorno não entrou',
      efeitoSim: 'A pergunta é sobre o ESTORNO acima, não sobre a baixa original.\nVou registrar que este estorno ENTROU: ele não será lançado de novo. Clique em Desfazer outra vez para concluir.',
      efeitoNao: 'A pergunta é sobre o ESTORNO acima, não sobre a baixa original.\nVou registrar que este estorno NÃO entrou: o item fica como estava e o próximo Desfazer lança o estorno.',
    }
  }
  if (acao === 'troca_vinculo' && m?.tipo === 'E') {
    return {
      titulo: 'Devolução ao produto antigo incerta', sim: 'Devolução entrou', nao: 'Devolução não entrou',
      efeitoSim: 'Vou registrar que a devolução ENTROU: o item fica SEM baixa, pendente, ainda no vínculo antigo. Troque o vínculo e dê a baixa no produto novo.',
      efeitoNao: 'Vou registrar que a devolução NÃO entrou: o item continua baixado no produto antigo e o vínculo não muda.',
    }
  }
  if (acao === 'troca_vinculo' && m) {
    return {
      titulo: 'Baixa no produto novo incerta', sim: 'Já baixou no novo', nao: 'Não baixou no novo',
      efeitoSim: 'Vou registrar que a baixa no produto novo ENTROU: o item fica baixado nele e nada é lançado de novo.',
      efeitoNao: 'Vou registrar que a baixa no produto novo NÃO entrou: o item fica no vínculo novo, SEM baixa, pendente para baixar.',
    }
  }
  if (m?.tipo === 'B') {
    const kit = acao === 'balanco_kit'
    return {
      titulo: kit ? 'Balanço do kit incerto' : 'Balanço incerto', sim: 'Balanço entrou', nao: 'Balanço não entrou',
      efeitoSim: `Vou registrar que o balanço ENTROU. A baixa pro FULL ${kit ? 'deste componente ' : ''}ainda NÃO saiu: o item continua PENDENTE para baixar.`,
      efeitoNao: 'Vou registrar que o balanço NÃO entrou: o item continua pendente e você pode refazer o balanço.',
    }
  }
  if ((acao === 'balanco_kit' || acao === 'baixa_kit') && m) {
    return {
      titulo: 'Baixa de componente do kit incerta', sim: 'Componente baixou', nao: 'Componente não baixou',
      efeitoSim: `Vou registrar só o componente ${nomeMov(m)} como baixado (não repete). O item continua PENDENTE até fechar o kit.`,
      efeitoNao: `Vou registrar que o componente ${nomeMov(m)} NÃO baixou: ele volta para a lista do que falta e o item continua pendente.`,
    }
  }
  return {
    titulo: 'Baixa incerta', sim: 'Já baixou', nao: 'Não baixou',
    efeitoSim: 'Vou registrar que a baixa ENTROU na Olist: o item fica baixado e NADA é lançado de novo.',
    efeitoNao: 'Vou registrar que a baixa NÃO entrou na Olist: o item volta a pendente e você poderá baixar de novo.',
  }
}
