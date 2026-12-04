import { Component, useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { BiPage } from "./modules/bi/BiPage";
import { AlertaChamados, ChamadosPendentesModal } from "./modules/operacao/ChamadosPendentes";
import { ConferenciaModal } from "./modules/conferencia/ConferenciaModal";
import { HistoricoPage } from "./modules/historico/HistoricoPage";
import { OperacaoPage } from "./modules/operacao/OperacaoPage";
import { OperadoresPage } from "./modules/operadores/OperadoresPage";
import { QuebradosPage } from "./modules/quebrados/QuebradosPage";
import { RetornoFullPage } from "./modules/retirada-full/RetornoFullPage";
import { ResumoPage } from "./modules/resumo/ResumoPage";
import { ehEtiquetaFull, RetiradaFullModal } from "./modules/retirada-full/RetiradaFullModal";
import { BarraSincronizacao } from "./shared/BarraSincronizacao";
import type { Plataforma } from "./shared/devolucao";
import { Icone } from "./shared/Icone";
import type { Envio } from "./shared/operacao";
import "./shared/estilo.css";

const TELAS = [
  { id: "resumo", nome: "Resumo" },
  { id: "operacao", nome: "Operação" },
  { id: "bi", nome: "B.I" },
  { id: "historico", nome: "Histórico" },
  { id: "quebrados", nome: "Quebrados" },
  { id: "garantia", nome: "Garantia" },
  { id: "full", nome: "Retorno Full" },
  { id: "operadores", nome: "Operadores" },
] as const;
export type IdTela = (typeof TELAS)[number]["id"];

/** Filtros que a tela Operação já abre aplicados (vindos de um clique no Resumo). */
export interface FiltroOperacao { plataforma?: Plataforma; envio?: Envio }

export interface Navegacao {
  /** `gravar`: é o produto chegando na bancada, a câmera filma a conferência. */
  abrir: (codigo: string, gravar?: boolean) => void;
  irPara: (tela: IdTela, statusFiltro?: string, filtro?: FiltroOperacao) => void;
  /** Muda depois de qualquer ação no modal: as telas recarregam os números. */
  versao: number;
  statusInicial?: string;
  filtroInicial?: FiltroOperacao;
}

function Central({ onVoltar }: { onVoltar: () => void }) {
  const [tela, setTela] = useState<IdTela>("resumo");
  const [statusInicial, setStatusInicial] = useState<string | undefined>();
  const [filtroInicial, setFiltroInicial] = useState<FiltroOperacao | undefined>();
  const [codigo, setCodigo] = useState<string | null>(null);
  const [gravar, setGravar] = useState(false);
  const [versao, setVersao] = useState(0);
  const [busca, setBusca] = useState("");
  const [chamados, setChamados] = useState(false);
  const campoBusca = useRef<HTMLInputElement>(null);

  const abrir = useCallback((c: string, g = false) => { setGravar(g); setCodigo(c.trim()); }, []);
  const irPara = useCallback((t: IdTela, s?: string, f?: FiltroOperacao) => { setStatusInicial(s); setFiltroInicial(f); setTela(t); }, []);
  const fechar = useCallback(() => { setCodigo(null); setVersao((v) => v + 1); }, []);
  const recarregar = useCallback(() => setVersao((v) => v + 1), []);

  // Painel vivo: a sincronização roda no servidor a cada 10 min; a tela busca os números a cada minuto.
  // Com o modal aberto não recarrega, para não mexer na conferência em andamento.
  useEffect(() => {
    if (codigo || chamados) return;
    const t = setInterval(() => { if (!document.hidden) setVersao((v) => v + 1); }, 60_000);
    return () => clearInterval(t);
  }, [codigo, chamados]);

  useEffect(() => {
    function atalho(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        campoBusca.current?.focus();
      }
    }
    window.addEventListener("keydown", atalho);
    return () => window.removeEventListener("keydown", atalho);
  }, []);

  function buscar(e: FormEvent) {
    e.preventDefault();
    if (busca.trim()) abrir(busca, true);
    setBusca("");
  }

  const nav: Navegacao = { abrir, irPara, versao, statusInicial, filtroInicial };

  return (
    <div className="cd-app">
      <header className="topo">
        <button className="voltar" onClick={onVoltar} aria-label="Voltar para o início">←</button>
        <div className="marca" aria-label="NVS Tech, Central de Devolução">
          <img className="marca-logo" src="/assets/nvs-tech-logo.jpeg" alt="NVS Tech" />
          <span className="marca-produto">Central de<strong>Devolução</strong></span>
        </div>
        <nav aria-label="Telas">
          {TELAS.map((t) => (
            <button key={t.id} aria-current={tela === t.id ? "page" : undefined} onClick={() => irPara(t.id)}>{t.nome}</button>
          ))}
        </nav>
        <form className="busca-global" onSubmit={buscar} role="search">
          <Icone nome="lupa" tamanho={18} />
          <input ref={campoBusca} value={busca} onChange={(e) => setBusca(e.target.value)} aria-label="Buscar devolução"
                 placeholder="Bipar ou buscar rastreio, pedido…" autoComplete="off" />
          <kbd>Ctrl K</kbd>
        </form>
        <BarraSincronizacao onTerminou={recarregar} />
      </header>

      <main className="conteudo">
        <AlertaChamados versao={versao} onAbrir={() => setChamados(true)} />
        {tela === "resumo" && <ResumoPage nav={nav} />}
        {tela === "operacao" && <OperacaoPage nav={nav} />}
        {tela === "bi" && <BiPage nav={nav} />}
        {tela === "historico" && <HistoricoPage nav={nav} />}
        {tela === "quebrados" && <QuebradosPage nav={nav} />}
        {tela === "garantia" && <QuebradosPage nav={nav} garantia />}
        {tela === "full" && <RetornoFullPage nav={nav} />}
        {tela === "operadores" && <OperadoresPage nav={nav} />}
      </main>

      {chamados && !codigo && (
        <ChamadosPendentesModal versao={versao} onFechar={() => { setChamados(false); recarregar(); }} onMudou={recarregar}
                                onVer={(c) => abrir(c)} />
      )}
      {codigo && (ehEtiquetaFull(codigo)
        ? <RetiradaFullModal codigo={codigo} onFechar={fechar} />
        : <ConferenciaModal codigo={codigo} gravar={gravar} onFechar={fechar} onMudou={() => setVersao((v) => v + 1)} />)}
    </div>
  );
}

class Protecao extends Component<{ children: ReactNode }, { erro: Error | null }> {
  state = { erro: null as Error | null };
  static getDerivedStateFromError(erro: Error) {
    return { erro };
  }
  render() {
    return this.state.erro ? (
      <p className="nota erro" role="alert">A tela travou: {this.state.erro.message}. Recarregue a página.</p>
    ) : this.props.children;
  }
}

/** Central de Devoluções: página própria do estoque. `.central-dev` isola o CSS da Central do resto do app. */
export function CentralDevolucoes({ onVoltar }: { onVoltar: () => void }) {
  return (
    <div className="central-dev">
      <Protecao><Central onVoltar={onVoltar} /></Protecao>
    </div>
  );
}
