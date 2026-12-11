import { API_ORIGIN } from "../../services/api";

/** Rotas da Central no backend do estoque. */
export const BASE_API = `${API_ORIGIN}/api/central`;

/** Única porta de saída do frontend para o backend. Erro vira mensagem legível do próprio backend. */
export class ErroApi extends Error {
  /** `corpo` é o JSON do erro (ex.: `incerto`, `movimento`, `marcador` do 409 de escrita sem resposta). */
  constructor(public status: number, mensagem: string, public corpo: any = null) {
    super(mensagem);
  }
}

async function pedir<T>(caminho: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${BASE_API}${caminho}`, init);
  const corpo = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) {
    const msg = corpo?.erro ?? corpo?.error ?? corpo?.detail ?? `Falha ${r.status} ao chamar ${caminho}`;
    throw new ErroApi(r.status, typeof msg === "string" ? msg : JSON.stringify(msg), corpo);
  }
  return corpo as T;
}

export const api = {
  get: <T>(caminho: string) => pedir<T>(caminho),
  post: <T>(caminho: string, corpo?: unknown) =>
    pedir<T>(caminho, {
      method: "POST",
      headers: corpo === undefined ? undefined : { "Content-Type": "application/json" },
      body: corpo === undefined ? undefined : JSON.stringify(corpo),
    }),
  put: <T>(caminho: string, corpo: unknown) =>
    pedir<T>(caminho, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) }),
  del: <T>(caminho: string) => pedir<T>(caminho, { method: "DELETE" }),
  enviarArquivo: <T>(caminho: string, arquivo: File) => {
    const dados = new FormData();
    dados.append("arquivo", arquivo);
    return pedir<T>(caminho, { method: "POST", body: dados });
  },
};
