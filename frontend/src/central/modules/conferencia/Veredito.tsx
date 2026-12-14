import { useEffect, useState } from "react";

import { api, ErroApi } from "../../shared/api";
import { PLATAFORMA } from "../../shared/devolucao";
import { prazoRestante, quando, reais } from "../../shared/formato";
import { PainelML } from "./PainelML";
import { CLASSE, DEPOSITO, type Contestacao, type Lancamento, type Movimento, type Tela } from "./tipos";

/** O mesmo SKU e quantidade que o servidor usa no lançamento (servico._produto_vendido / soma dos itens). */
function alvoDoLancamento(tela: Tela, l: Lancamento): { sku: string; quantidade: number } {
  const quantidade = tela.devolucao.itens.reduce((t, i) => t + (i.quantidade || 0), 0) || 1;
  if (l.sku === "recebido") return { sku: tela.conferencia?.sku_recebido || "?", quantidade };
  const skus = new Set(tela.devolucao.itens.map((i) => i.sku).filter(Boolean));
  const itens = tela.olist.pedidos.flatMap((p) => p.itens);
  const alvo = itens.filter((i) => skus.has(i.sku));
  const lista = alvo.length ? alvo : itens;
  return { sku: lista.length === 1 ? lista[0].sku : "? (pedido com vários itens)", quantidade };
}

function textoMovimento(m: Movimento): string {
  return `${m.tipo === "E" ? "Entrada" : "Saída"} de ${m.quantidade} un do SKU ${m.sku || `(produto ${m.produto_id})`} em ${DEPOSITO[m.deposito]}`;
}

/** O movimento em dúvida. Registro antigo (sem o detalhe) só tem a chave produto:depósito:tipo. */
function textoPendente(p: Lancamento): string {
  if (p.incerto_mov) return textoMovimento(p.incerto_mov);
  const [pid, deposito, tipo] = (p.incerto ?? "").split(":");
  return `${tipo === "E" ? "Entrada" : "Saída"} no produto ${pid} da Olist em ${DEPOSITO[deposito as keyof typeof DEPOSITO] ?? deposito}`;
}

interface Props {
  tela: Tela;
  onAtualizar: () => void;
  onIrParaProvas: () => void;
  /** "olist" = passo de estoque e NF; "plataforma" = passo de aceitar ou contestar. */
  parte: "olist" | "plataforma";
}

export function Veredito({ tela, onAtualizar, onIrParaProvas, parte }: Props) {
  const { devolucao: d, conferencia: c, evidencias } = tela;
  if (!c) return null;
  const classe = CLASSE[c.classe];
  const resultado = c.estoque_resultado ?? [];
  const temFoto = evidencias.some((e) => e.tipo === "foto");
  const prejuizo = (c.frete_reverso ?? 0) + (c.garantia ? 0 : c.perda_produto ?? 0);
  const pendente = d.plataforma === "shopee" ? SHOPEE_PENDENTE.includes(d.status_plataforma)
    : d.plataforma === "tiktok" ? d.pode_contestar : !!d.aguarda_revisao;
  // Shopee (e ML sem reclamação): aceitar ou contestar como antes. ML com reclamação: painel igual ao do ML.
  const fluxoAntigo = c.chamado_manual
    ? <ChamadoManual devolucaoId={d.id} abertoEm={c.chamado_aberto_em} protocolo={c.chamado_protocolo} onFeito={onAtualizar} />
    : c.contestar
      ? <Contestar devolucaoId={d.id} textoInicial={c.observacao ?? ""} temFoto={temFoto} podeAceitar={pendente} onMudou={onAtualizar} />
      : <AceitarSozinho devolucaoId={d.id} plataforma={d.plataforma} pendente={pendente} onMudou={onAtualizar} />;

  return (
    <div className={`veredito classe-${c.classe}`}>
      <div className="veredito-cabeca">
        <div className="etiqueta" aria-hidden="true"><span className="furo" /><span className="letra">{c.classe}</span></div>
        <div>
          <h3>Classe {c.classe}: {classe.nome}</h3>
          <p className="sub">{classe.explica}. Conferido em {quando(c.conferida_em)}.</p>
          <p className="prejuizo">
            Prejuízo registrado <strong>{reais(prejuizo)}</strong>
            <small>
              Frete reverso {reais(c.frete_reverso ?? 0)}, produto {c.garantia
                ? `em garantia (${c.perda_produto == null ? "sem custo cadastrado" : reais(c.perda_produto)} cobertos pelo fornecedor)`
                : c.perda_produto == null ? "sem custo cadastrado" : reais(c.perda_produto)}
            </small>
          </p>
          {c.classe === "B" && <Garantia devolucaoId={d.id} ativa={c.garantia} onMudou={onAtualizar} />}
        </div>
      </div>

      <div className="veredito-colunas">
        {parte === "olist" && <section aria-labelledby="t-estoque">
          <h4 id="t-estoque">Estoque na Olist</h4>
          {c.lancamentos.length === 0 ? (
            <p className="aviso">Nada a lançar: o item que chegou não é um produto nosso. Fica registrado só aqui.</p>
          ) : (
            <ul className="lancamentos">
              {c.lancamentos.map((l, i) => {
                const feito = resultado[i];
                const alvo = alvoDoLancamento(tela, l);
                return (
                  <li key={`${l.sku}-${l.deposito}-${l.tipo}`} className={feito ? (feito.ok ? "ok" : feito.incerto ? "" : "falhou") : ""}>
                    <strong>{l.tipo === "E" ? "Entrada" : "Saída"}</strong> de <strong>{feito?.quantidade ?? alvo.quantidade} un</strong>
                    {" "}do {l.sku === "vendido" ? "produto vendido" : "produto que chegou"} (SKU <strong>{feito?.sku_olist || alvo.sku}</strong>)
                    {" "}em {DEPOSITO[l.deposito]}{l.deposito === "avaria" ? ` ${PLATAFORMA[d.plataforma]}` : ""}
                    {feito && <small>{feito.incerto ? "Sem resposta da Olist: confira o saldo lá"
                      : feito.ok ? `Feito${feito.pela_olist ? " pela Olist" : ""} (${feito.sku_olist})` : `Falhou: ${feito.erro}`}</small>}
                  </li>
                );
              })}
            </ul>
          )}
          <Devolucao tela={tela} onFeito={onAtualizar} />
        </section>}

        {parte === "plataforma" && <section aria-labelledby="t-contestar">
          <h4 id="t-contestar">{c.chamado_manual ? "Chamado manual" : `Contestação na ${PLATAFORMA[d.plataforma]}`}</h4>
          <p className={c.contestar || c.chamado_manual ? "aviso forte" : "aviso"}>{c.motivo}</p>
          {(c.contestar || c.chamado_manual) && d.prazo_vendedor && (
            <p className="sub">Prazo da plataforma: {quando(d.prazo_vendedor)} ({prazoRestante(d.prazo_vendedor)}).</p>
          )}
          {(c.contestar || c.chamado_manual) && !temFoto && (
            <button type="button" className="botao" onClick={onIrParaProvas}>Anexar fotos antes</button>
          )}
          {d.plataforma === "mercado_livre" ? <>
            {c.chamado_manual && <ChamadoManual devolucaoId={d.id} abertoEm={c.chamado_aberto_em} protocolo={c.chamado_protocolo} onFeito={onAtualizar} />}
            <PainelML devolucaoId={d.id} temFoto={temFoto} onIrParaProvas={onIrParaProvas} onMudou={onAtualizar} semPainel={fluxoAntigo} />
          </> : fluxoAntigo}
        </section>}
      </div>
    </div>
  );
}

/** Avaria que vai para a garantia do fornecedor: o custo do produto sai do gasto com devoluções e soma na aba Garantia. */
function Garantia({ devolucaoId, ativa, onMudou }: { devolucaoId: number; ativa: boolean; onMudou: () => void }) {
  const [enviando, setEnviando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  async function alternar() {
    setEnviando(true);
    setErro(null);
    try {
      await api.post(`/conferencia/${devolucaoId}/garantia`, { garantia: !ativa });
      onMudou();
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setEnviando(false);
    }
  }

  return (
    <div className="garantia-acao">
      <button type="button" className={ativa ? "botao" : "botao principal"} onClick={alternar} disabled={enviando} aria-pressed={ativa}>
        {enviando ? "Salvando…" : ativa ? "Tirar da garantia" : "Garantia"}
      </button>
      <small className="sub">
        {ativa ? "Em garantia: o custo do produto não entra no gasto com devoluções." : "Vai para a garantia do fornecedor? O custo do produto sai do gasto com devoluções."}
      </small>
      {erro && <p className="aviso erro" role="alert">{erro}</p>}
    </div>
  );
}

/** Com NF de venda autorizada, a devolução é pelo "devolver produtos" da Olist (devolve ao Geral e gera a NF);
 *  a Central só completa o que falta (avaria: tira do Geral e põe na avaria). Sem NF, a Central lança tudo. */
function Devolucao({ tela, onFeito }: { tela: Tela; onFeito: () => void }) {
  const [enviando, setEnviando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const c = tela.conferencia!;
  const pedido = tela.olist.pedidos.find((p) => p.nota);
  const nota = pedido?.nota;
  const devolucaoNota = pedido?.nota_devolucao;
  const pelaOlist = !!nota && nota.situacao !== "Cancelada" && !(c.classe === "C" && !c.erro_nosso);
  const avaria = c.lancamentos.some((l) => l.deposito === "avaria");
  const resultado = c.estoque_resultado ?? [];
  // Lançamento que ficou sem resposta da Olist (gravado pelo servidor com o marcador da tentativa).
  const pendente = resultado.find((r) => r?.incerto) ?? null;
  const [incertoAgora, setIncertoAgora] = useState(false);

  // Só leitura: exatamente o que o servidor vai postar agora (kit em componentes, o que já entrou fora).
  async function previa(viaOlist: boolean, resposta?: "foi" | "nao_foi"): Promise<Movimento[]> {
    const q = new URLSearchParams({ ...(viaOlist ? { via_olist: "1" } : {}), ...(resposta ? { incerto: resposta } : {}) });
    return (await api.get<{ movimentos: Movimento[] }>(`/conferencia/${tela.devolucao.id}/lancar-estoque?${q}`)).movimentos;
  }

  const listar = (movs: Movimento[]) => movs.map((m) => `• ${textoMovimento(m)}`).join("\n");

  /** Prévia → confirm → POST com os movimentos confirmados (o servidor recusa se mudaram). */
  async function executar(viaOlist: boolean, pergunta: (movs: Movimento[]) => string, corpo: Record<string, unknown> = {},
                          resposta?: "foi" | "nao_foi") {
    setErro(null);
    setEnviando(true);
    try {
      const movimentos = await previa(viaOlist, resposta);
      if (!window.confirm(pergunta(movimentos))) return;
      await api.post(`/conferencia/${tela.devolucao.id}/lancar-estoque`, { via_olist: viaOlist, ...corpo, movimentos_esperados: movimentos });
      setIncertoAgora(false);
    } catch (e) {
      const incerto = e instanceof ErroApi && e.corpo?.incerto;
      setIncertoAgora(!!incerto);
      setErro((e as Error).message);
    } finally {
      setEnviando(false);
      onFeito();
    }
  }

  const lancar = (viaOlist: boolean) => executar(viaOlist, (movs) => {
    const lista = movs.length ? `\n\nA Central vai lançar na Olist:\n${listar(movs)}` : "\n\nA Central não lança nada na Olist: só registra.";
    return viaOlist
      ? `Confirma que já fez o "devolver produtos" na Olist?${lista}`
      : `Lançar no estoque da Olist agora? Isso altera o saldo real.${lista}`;
  });

  // O operador conferiu na Olist: diz se o movimento pendente entrou. A resposta volta com o movimento e o
  // marcador DESTA tentativa; se a tela estiver velha, o servidor recusa (409).
  async function responder(foi: boolean) {
    if (!pendente) return;
    const resposta = foi ? "foi" : "nao_foi";
    await executar(pelaOlist, (movs) =>
      `Movimento sem resposta da Olist:\n• ${textoPendente(pendente)}\n\n`
      + (foi ? "Vou registrar que ENTROU (não lança de novo)" : "Vou registrar que NÃO entrou")
      + (movs.length ? ` e lançar agora:\n${listar(movs)}` : ". Não falta lançar mais nada.")
      + "\n\nConfirma?",
      { incerto: resposta, movimento: pendente.incerto, marcador: pendente.incerto_em }, resposta);
  }

  let acao;
  if (pendente && !c.estoque_lancado_em) {
    acao = (
      <div className="aviso" role="status" style={{ background: "#fff8e1", border: "1px solid #ffb300", color: "#8d6e00" }}>
        <strong>⚠️ Lançamento incerto — confira a Olist.</strong> {textoPendente(pendente)} ficou sem resposta.
        <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.5rem" }}>
          <button type="button" className="botao" onClick={() => responder(true)} disabled={enviando}>Entrou na Olist</button>
          <button type="button" className="botao" onClick={() => responder(false)} disabled={enviando}>Não entrou</button>
        </div>
      </div>
    );
  } else if (incertoAgora) {
    acao = null; // sem botão de repetir: espera a tela recarregar com o pendente
  } else if (c.estoque_lancado_em) {
    acao = <p className="aviso ok">Estoque lançado em {quando(c.estoque_lancado_em)}.</p>;
  } else if (pelaOlist) {
    acao = (
      <ol className="passos-olist">
        <li>
          Na Olist, abra a NF de venda {nota!.numero}, vá em <strong>mais ações → devolver produtos</strong> e confirme.
          Ela devolve o estoque ao Geral e gera a NF de devolução.
          <a className="botao" href={`https://erp.olist.com/notas_fiscais#edit/${nota!.id}`} target="_blank" rel="noopener noreferrer">
            Abrir NF de venda na Olist ↗</a>
        </li>
        <li>
          Volte aqui e confirme.{avaria && " Como é avaria, a Central move o produto do Geral para a avaria."}
          <button type="button" className="botao principal" onClick={() => lancar(true)} disabled={enviando}>
            {enviando ? "Conferindo…" : "Já devolvi na Olist"}</button>
        </li>
      </ol>
    );
  } else if (c.lancamentos.length > 0) {
    acao = (
      <button type="button" className="botao principal" onClick={() => lancar(false)} disabled={enviando}>
        {enviando ? "Lançando…" : (c.estoque_resultado ?? []).length > 0 ? "Terminar lançamento na Olist" : "Lançar estoque na Olist"}
      </button>
    );
  }

  return (
    <>
      {acao}
      {erro && <p className={incertoAgora ? "aviso" : "aviso erro"} role="alert">{erro}</p>}
      <div className="bloco-nota">
        <h4>NF de devolução</h4>
        {!nota ? (
          <p className="aviso">{tela.olist.erro ? "Olist indisponível agora." : "Sem NF de venda na Olist para este pedido."}</p>
        ) : nota.situacao === "Cancelada" ? (
          <p className="aviso">A NF de venda foi cancelada: não precisa de nota de devolução.</p>
        ) : !pelaOlist ? (
          <p className="aviso">O produto vendido não voltou: não há nota de devolução a fazer.</p>
        ) : devolucaoNota ? (
          <p className={devolucaoNota.situacao === "Pendente" ? "aviso" : "aviso ok"}>
            NF de devolução {devolucaoNota.numero} (série {devolucaoNota.serie}): {devolucaoNota.situacao.toLowerCase()}.
            {devolucaoNota.situacao === "Pendente" && " Emita pela Olist (Notas Fiscais, filtro Entrada)."}
          </p>
        ) : (
          <p className="sub">Sai junto com o "devolver produtos" da Olist.</p>
        )}
      </div>
    </>
  );
}

function ChamadoManual({ devolucaoId, abertoEm, protocolo, onFeito }:
  { devolucaoId: number; abertoEm: string | null; protocolo: string | null; onFeito: () => void }) {
  const [numero, setNumero] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  if (abertoEm) return <p className="aviso ok">Chamado aberto em {quando(abertoEm)}{protocolo ? `, protocolo ${protocolo}` : ""}.</p>;

  async function marcar() {
    setErro(null);
    setEnviando(true);
    try {
      await api.post(`/conferencia/${devolucaoId}/chamado-manual/aberto`, { protocolo: numero.trim() || null });
      onFeito();
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setEnviando(false);
    }
  }

  return (
    <div className="contestar">
      <p className="sub">Abra o chamado no painel da plataforma com as fotos daqui e anote o protocolo.</p>
      <label className="campo">
        <span>Protocolo do chamado (opcional)</span>
        <input value={numero} onChange={(e) => setNumero(e.target.value)} autoComplete="off" />
      </label>
      <button type="button" className="botao principal" onClick={marcar} disabled={enviando}>
        {enviando ? "Salvando…" : "Marcar chamado como aberto"}
      </button>
      {erro && <p className="aviso erro" role="alert">{erro}</p>}
    </div>
  );
}

type Motivo = { id: string; texto: string; exigencia?: string };

/** O que o operador mandou: motivo oficial (pelo nome, quando a lista da plataforma está à mão) e o texto. */
function OQueOperadorDisse({ r, motivos }: { r: Contestacao; motivos?: Motivo[] | null }) {
  if (r.caminho === "aceite" || (!r.motivo && !r.texto)) return null;
  const nome = r.motivo ? motivos?.find((m) => String(m.id) === r.motivo)?.texto ?? r.motivo : "sem motivo oficial";
  return <p className="sub"><strong>Motivo:</strong> {nome}. <strong>Texto do operador:</strong> “{r.texto}”</p>;
}

function resultadoEnviado(r: Contestacao, motivos?: Motivo[] | null) {
  return r.caminho === "aceite"
    ? <p className="aviso ok">{r.aviso ?? `Devolução aceita em ${quando(r.enviada_em)}. A plataforma reembolsa o comprador.`}</p>
    : <><p className="aviso ok">Disputa aberta em {quando(r.enviada_em)}.{r.aviso ? ` ${r.aviso}` : ""}</p>
        <OQueOperadorDisse r={r} motivos={motivos} /></>;
}

// Aceitar = reembolsar o comprador na plataforma. Irreversível: confirma antes.
function BotaoAceitar({ devolucaoId, onResultado }: { devolucaoId: number; onResultado: (r: Contestacao) => void }) {
  const [enviando, setEnviando] = useState(false);
  async function aceitar() {
    if (!window.confirm("Aceitar a devolução? A plataforma reembolsa o comprador e não dá para abrir disputa depois.")) return;
    setEnviando(true);
    try {
      onResultado(await api.post<Contestacao>(`/mediacoes/${devolucaoId}/aceitar`));
    } catch (e) {
      onResultado({ ok: false, caminho: null, aviso: null, erro: (e as Error).message, enviada_em: "" });
    } finally {
      setEnviando(false);
    }
  }
  return (
    <button type="button" className="botao" onClick={aceitar} disabled={enviando}>
      {enviando ? "Aceitando…" : "Aceitar devolução"}
    </button>
  );
}

// Só nesses status a Shopee aceita o "confirm"; depois disso a devolução já foi aceita ou encerrada por lá.
const SHOPEE_PENDENTE = ["REQUESTED", "PROCESSING"];

function AceitarSozinho({ devolucaoId, plataforma, pendente, onMudou }:
  { devolucaoId: number; plataforma: string; pendente: boolean; onMudou: () => void }) {
  const [historico, setHistorico] = useState<Contestacao[]>([]);
  useEffect(() => {
    let ativo = true;
    api.get<Contestacao[]>(`/mediacoes/${devolucaoId}`).then((h) => ativo && setHistorico(h)).catch(() => {});
    return () => { ativo = false; };
  }, [devolucaoId]);
  const feito = historico.find((h) => h.ok);
  if (feito) return resultadoEnviado(feito);
  if (!pendente) return <p className="aviso ok">Na {PLATAFORMA[plataforma]} esta devolução não está pendente de aceite: nada a fazer aqui.</p>;
  const ultimo = historico[historico.length - 1];
  return (
    <div className="linha-botoes">
      <BotaoAceitar devolucaoId={devolucaoId} onResultado={(r) => { setHistorico((h) => [...h, r]); onMudou(); }} />
      {ultimo?.erro && <p className="aviso erro" role="alert">{ultimo.erro}</p>}
    </div>
  );
}

function Contestar({ devolucaoId, textoInicial, temFoto, podeAceitar, onMudou }:
  { devolucaoId: number; textoInicial: string; temFoto: boolean; podeAceitar: boolean; onMudou: () => void }) {
  const [motivos, setMotivos] = useState<Motivo[] | null>(null);
  const [historico, setHistorico] = useState<Contestacao[]>([]);
  const [motivo, setMotivo] = useState("");
  const [texto, setTexto] = useState(textoInicial);
  const [enviando, setEnviando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [semDisputa, setSemDisputa] = useState<string | null>(null);

  useEffect(() => {
    let ativo = true;
    api.get<Contestacao[]>(`/mediacoes/${devolucaoId}`).then((h) => ativo && setHistorico(h)).catch(() => {});
    api.get<Motivo[]>(`/mediacoes/${devolucaoId}/motivos`)
      .then((m) => ativo && setMotivos(m))
      .catch((e) => ativo && setSemDisputa(`Não consegui buscar os motivos da plataforma: ${(e as Error).message}`));
    return () => { ativo = false; };
  }, [devolucaoId]);

  const enviada = historico.find((h) => h.ok);
  if (enviada) return resultadoEnviado(enviada, motivos);
  const falhou = historico.length > 0;
  const tentativa = historico[historico.length - 1];

  async function enviar() {
    if (!window.confirm("Enviar a contestação para a plataforma agora? Depois de enviada não dá para desfazer.")) return;
    setErro(null);
    setEnviando(true);
    try {
      const r = await api.post<Contestacao>(`/mediacoes/${devolucaoId}/contestar`, { motivo, texto });
      if (!r.ok) setErro(r.erro);
      setHistorico((h) => [...h, r]);
      onMudou();
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setEnviando(false);
    }
  }

  async function guardarParaDepois() {
    await api.post(`/conferencia/${devolucaoId}/chamado-manual`);
    onMudou();
  }

  // Sem motivos não há disputa a abrir: em vez do formulário travado em "Carregando…", o porquê e a saída manual.
  if (semDisputa) return (
    <div className="contestar">
      <p className="aviso erro" role="alert">{semDisputa}</p>
      <div className="linha-botoes">
        <button type="button" className="botao" onClick={guardarParaDepois}>Guardar para chamado manual</button>
      </div>
    </div>
  );

  // Lista vazia = a plataforma não tem motivo oficial para este caso; havendo lista, escolher é obrigatório.
  const semMotivo = motivos?.length === 0;
  const pronto = motivos && (semMotivo || motivo) && texto.trim().length >= 10 && temFoto;
  return (
    <div className="contestar">
      {tentativa && <><p className="sub">Tentativa anterior (não passou):</p><OQueOperadorDisse r={tentativa} motivos={motivos} /></>}
      {semMotivo ? (
        <p className="sub">Vai para a mediação: explique que o produto voltou exatamente como foi enviado.</p>
      ) : (
        <label className="campo">
          <span>Motivo oficial (obrigatório)</span>
          <select value={motivo} onChange={(e) => setMotivo(e.target.value)} disabled={!motivos}>
            <option value="">{motivos ? "Escolha o motivo" : "Carregando motivos…"}</option>
            {motivos?.map((m) => <option key={m.id} value={m.id}>{m.texto}{m.exigencia ? " (pede provas)" : ""}</option>)}
          </select>
        </label>
      )}
      {!semMotivo && motivos?.find((m) => String(m.id) === motivo)?.exigencia && (
        <p className="sub">{motivos.find((m) => String(m.id) === motivo)!.exigencia}</p>
      )}
      <label className="campo">
        <span>O que aconteceu (obrigatório, mín. 10 letras; vai para a plataforma)</span>
        <textarea value={texto} onChange={(e) => setTexto(e.target.value)} rows={3} maxLength={2000} />
      </label>
      <div className="linha-botoes">
        <button type="button" className="botao alerta" onClick={enviar} disabled={!pronto || enviando}>
          {enviando ? "Enviando…" : "Abrir disputa"}
        </button>
        {podeAceitar && (
          <BotaoAceitar devolucaoId={devolucaoId} onResultado={(r) => {
            if (!r.ok) setErro(r.erro);
            setHistorico((h) => [...h, r]);
            onMudou();
          }} />
        )}
        {falhou && <button type="button" className="botao" onClick={guardarParaDepois}>Guardar para chamado manual</button>}
      </div>
      {erro && <p className="aviso erro" role="alert">{erro}</p>}
    </div>
  );
}
