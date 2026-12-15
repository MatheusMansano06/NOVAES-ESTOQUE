/** Quantidade de estoque digitada pelo operador: inteiro >= 0, ou null.
 *  Fração, vazio, texto, "1.527" (milhar) => null. Nunca arredonda calado: quem chama recusa. */
export function inteiroNaoNegativo(valor: unknown): number | null {
  const texto = String(valor ?? '').trim()
  if (!/^\d+$/.test(texto)) return null
  const n = Number(texto)
  return Number.isSafeInteger(n) ? n : null
}

/** Mensagem de erro do backend (as rotas usam `erro`, algumas antigas `error`, a Central `detail`). */
export function mensagemErro(dados: any, padrao = 'Erro desconhecido'): string {
  const m = dados?.erro ?? dados?.error ?? dados?.detail
  return typeof m === 'string' && m ? m : padrao
}

/** Aviso padrão quando a Olist não respondeu: nunca repetir antes de conferir. */
export const AVISO_INCERTO = '⚠️ A Olist não respondeu a tempo. Confira o saldo na Olist antes de repetir.'
