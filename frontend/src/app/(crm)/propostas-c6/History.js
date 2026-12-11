"use client";

import { useEffect, useRef, useState } from "react";
import { Icons } from "@/components/Icons";
import { api } from "@/utils/api";
import { agreements } from "./fields";
import ProposalNumber from "./ProposalNumber";

const endpoint = "/c6/propostas";
const pageSize = 10;

function historyCriteria(term, page, filter, month) {
  return {
    busca: term, offset: page * pageSize, limite: pageSize + 1,
    ...(month ? { mes: month } : {}),
    ...(filter.startsWith("banco:") ? { situacao_banco: filter.slice(6) } : { filtro: filter }),
  };
}
const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const secondary = "rounded-lg border border-slate-300 px-4 py-2 font-semibold dark:border-slate-700 disabled:opacity-50";
const localStatuses = {
  enviada: "Enviada ao C6",
  recusada: "Recusada pelo C6",
  enviando: "Envio iniciado · confirme no C6",
  em_verificacao: "Retorno inconclusivo · confirme no C6",
};
const agreementLabel = (key) => agreements.find(([value]) => value === key)?.[1] || key;
const dateLabel = (value) => value?.slice(0, 10).split("-").reverse().join("/");
const moneyLabel = (value) => value != null ? money.format(value) : null;
const percentLabel = (value) => value != null ? `${String(value).replace(".", ",")}%` : null;

const pendingTone = "bg-orange-100 text-orange-900 dark:bg-orange-950 dark:text-orange-200";
const rejectedTone = "bg-red-100 text-red-900 dark:bg-red-950 dark:text-red-200";
const statusTones = {
  pagas: "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  aguardando_formalizacao: pendingTone,
  pendentes: pendingTone,
  recusadas: rejectedTone,
};

function ProposalStatus({ record }) {
  const bankStatus = record.situacao_banco?.trim();
  const cancelled = /^(can|cancelad[ao])$/i.test(bankStatus || "");
  const label = cancelled ? "Cancelada" : ({
    pagas: "Pago",
    aguardando_formalizacao: "Aguarda formalização",
    pendentes: "Pendente",
  })[record.categoria] || bankStatus || localStatuses[record.status];
  if (!label) return null;

  const tone = (cancelled ? rejectedTone : statusTones[record.categoria])
    || "bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-100";
  return <span className={`inline-flex rounded-full px-2.5 py-1 text-sm font-bold ${tone}`}>{label}</span>;
}

function RefreshButton({ disabled, loading, onClick }) {
  return (
    <button type="button" disabled={disabled || loading} aria-busy={!!loading} onClick={onClick}
      className="inline-flex items-center justify-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-4 py-2 font-semibold text-blue-800 shadow-sm transition enabled:hover:bg-blue-100 enabled:hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60 dark:border-blue-800 dark:bg-blue-950 dark:text-blue-200 dark:enabled:hover:bg-blue-900">
      <Icons.RefreshCw size={16} aria-hidden="true" className={loading ? "motion-safe:animate-spin" : ""} />
      {loading ? "Atualizando…" : "Atualizar status"}
    </button>
  );
}

function Info({ items }) {
  return (
    <dl className="grid gap-x-5 gap-y-3 sm:grid-cols-2">
      {items.filter(([, value]) => value != null && value !== "").map(([label, value]) => (
        <div key={label}>
          <dt className="text-sm text-slate-600 dark:text-slate-400">{label}</dt>
          <dd className="break-words font-medium">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function FormalizationLink({ url }) {
  const [feedback, setFeedback] = useState("");
  return (
    <div className="flex flex-wrap items-center gap-3">
      <a href={url} target="_blank" rel="noreferrer" className="min-w-0 flex-auto select-all break-all text-sm font-medium text-blue-800 underline dark:text-blue-200">{url}</a>
      <button type="button" className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(url);
            setFeedback("Link copiado.");
          } catch {
            setFeedback("Selecione e copie o endereço exibido.");
          }
        }}>Copiar link</button>
      {feedback && <span role="status" className="text-sm">{feedback}</span>}
    </div>
  );
}

function PendingFormalization({ id }) {
  const [result, setResult] = useState(null);
  useEffect(() => {
    let active = true;
    api.get(`${endpoint}/${id}/link-formalizacao`)
      .then((value) => { if (active) setResult(value); })
      .catch(() => { if (active) setResult({ link_indisponivel: true }); });
    return () => { active = false; };
  }, [id]);
  return (
    <section className="w-full space-y-2 rounded-xl border border-blue-200 bg-blue-50 p-3 dark:border-blue-800 dark:bg-blue-950/50">
      <h3 className="text-sm font-bold">Link de formalização</h3>
      {result?.link ? <FormalizationLink url={result.link} /> : <p role="status" className="text-sm">
        {!result ? "Consultando link no C6…" : result.link_indisponivel ? "Consulta do link indisponível. Tente atualizar o status." : "O C6 ainda não disponibilizou um link ativo."}
      </p>}
    </section>
  );
}

function Details({ record, onClose, onUpdate }) {
  const dialog = useRef(null);
  const onUpdateRef = useRef(onUpdate);
  onUpdateRef.current = onUpdate;
  const [refreshCount, setRefreshCount] = useState(0);
  const [details, setDetails] = useState(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(true);

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  useEffect(() => {
    let active = true;
    api.get(`${endpoint}/${record.id}/acompanhamento`)
      .then((result) => {
        if (!active) return;
        setDetails(result);
        onUpdateRef.current(result.resumo);
      })
      .catch((err) => { if (active) setError(err.message); })
      .finally(() => { if (active) setPending(false); });
    return () => { active = false; };
  }, [record.id, refreshCount]);

  const summary = details?.resumo || record;
  const customer = details?.cliente || {};
  const credit = details?.credito || {};
  const taxes = details?.taxas || {};
  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="c6-history-title"
      className="m-auto max-h-[90vh] w-[calc(100%-2rem)] max-w-3xl overflow-auto rounded-2xl border border-slate-200 bg-white p-5 text-slate-900 backdrop:bg-slate-950/60 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100 sm:p-7">
      <header className="mb-5 flex items-center justify-between gap-4">
        <h2 id="c6-history-title" className="text-xl font-bold">Detalhes da proposta{record.numero ? ` · ${record.numero}` : ""}</h2>
        <div className="flex flex-wrap gap-2">
          {record.numero && <RefreshButton loading={pending} onClick={() => {
            setPending(true);
            setError("");
            setRefreshCount((count) => count + 1);
          }} />}
          <button className={secondary} autoFocus onClick={() => dialog.current?.close()}>Fechar</button>
        </div>
      </header>
      {pending && <p className="mb-4" role="status">Consultando o C6…</p>}
      {error && <p role="alert" className="mb-4 text-red-700 dark:text-red-300">{error}</p>}
      <div className="space-y-5">
        <Info items={[
          ["Cliente", customer.name || summary.cliente],
          ["CPF", summary.cpf || customer.tax_identifier || (summary.cpf_final ? `Final ${summary.cpf_final}` : null)],
          ["NB / Matrícula", customer.enrolment],
          ["Convênio", agreementLabel(summary.convenio)],
          ["Operação", summary.operacao === "NOVA" ? "Margem livre" : "Refinanciamento"],
          ["Registrada em", dateLabel(details?.proposta_registrada_em) || dateLabel(summary.criada_em)],
          ["Produto", details?.produto],
          ["Tabela", details?.tabela],
          ["Situação", <ProposalStatus record={summary} />],
          ["Atividade no banco", summary.atividade_banco],
          ["Atualização da atividade", dateLabel(details?.atividade_atualizada_em)],
          ["Status da formalização", summary.status_formalizacao],
        ]} />
        {Object.values(credit).some((value) => value != null) && (
          <section className="border-t border-slate-200 pt-4 dark:border-slate-700">
            <h3 className="mb-2 font-bold">Condições da proposta</h3>
            <Info items={[
              ["Prazo", credit.installment_quantity ? `${credit.installment_quantity}X` : null],
              ["Parcela", moneyLabel(credit.installment_amount)],
              ["Valor solicitado", moneyLabel(credit.requested_amount)],
              ["Valor bruto", moneyLabel(credit.gross_amount)],
              ["Valor líquido", moneyLabel(credit.net_amount)],
              ["IOF", moneyLabel(credit.iof_amount)],
              ["Taxa mensal", percentLabel(taxes.monthly_customer_rate)],
              ["CET mensal", percentLabel(taxes.monthly_effective_total_cost_rate)],
              ["CET anual", percentLabel(taxes.annual_effective_total_cost_rate)],
              ["Primeiro vencimento", dateLabel(credit.first_due_date)],
              ["Último vencimento", dateLabel(credit.last_due_date)],
            ]} />
          </section>
        )}
        {record.numero && !pending && !error && (
          <section className="border-t border-slate-200 pt-4 dark:border-slate-700">
            <h3 className="mb-2 font-bold">Formalização</h3>
            {details?.link ? (
              <FormalizationLink url={details.link} />
            ) : <p>{details?.link_indisponivel ? "O link de formalização está indisponível no momento." : "O C6 ainda não disponibilizou um link ativo."}</p>}
          </section>
        )}
      </div>
    </dialog>
  );
}

const summaryCards = [
  ["total", "Total de propostas", "todos", "text-slate-800 dark:text-slate-100"],
  ["pendentes", "Pendentes", "pendentes", "text-amber-800 dark:text-amber-300"],
  ["aguardando_formalizacao", "Aguardando formalização", "aguardando_formalizacao", "text-blue-800 dark:text-blue-300"],
  ["recusadas", "Reprovadas, recusadas ou canceladas", "recusadas", "text-red-800 dark:text-red-300"],
  ["pagas", "Pagas", "pagas", "text-emerald-800 dark:text-emerald-300"],
];

function ProposalSummary({ summary, error, filter, onFilter }) {
  if (error) return <p role="status" className="text-sm text-slate-600 dark:text-slate-400">Resumo indisponível no momento.</p>;

  const missingAmounts = summary ? summary.total.quantidade - summary.total.com_valor : 0;
  const submitted = summary?.total.quantidade ?? 0;
  const paid = summary?.pagas.quantidade ?? 0;
  const rate = submitted ? paid / submitted : 0;
  const formattedRate = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });
  return (
    <section aria-label="Resumo do período" className="space-y-2">
      <div className="rounded-2xl border border-blue-200 bg-gradient-to-br from-blue-50 to-white p-4 shadow-sm dark:border-blue-800 dark:from-blue-950 dark:to-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="font-bold">Taxa de efetivação</h3>
            <p className="text-sm text-slate-600 dark:text-slate-300">
              {summary ? `${paid.toLocaleString("pt-BR")} de ${submitted.toLocaleString("pt-BR")} propostas digitadas foram pagas` : "Carregando resumo…"}
            </p>
          </div>
          <strong className="text-2xl tabular-nums text-blue-800 dark:text-blue-200">
            {submitted ? formattedRate.format(rate) : "—"}
          </strong>
        </div>
        {submitted > 0 && <div role="progressbar" aria-label="Taxa de efetivação" aria-valuenow={rate * 100}
          aria-valuetext={formattedRate.format(rate)} className="mt-3 h-2 overflow-hidden rounded-full bg-blue-100 dark:bg-blue-900">
          <div className="h-full rounded-full bg-blue-600 motion-safe:transition-all" style={{ width: `${rate * 100}%` }} />
        </div>}
      </div>
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-5">
        {summaryCards.map(([key, label, value, color]) => {
          const entry = summary?.[key];
          return (
            <button key={key} type="button" aria-pressed={filter === value} onClick={() => onFilter(value)}
              className={`min-w-0 space-y-1 rounded-xl border p-3 text-left shadow-sm transition-colors hover:border-blue-400 ${filter === value ? "border-blue-500 bg-blue-50 dark:bg-blue-950/40" : "border-slate-200 dark:border-slate-700"}`}>
              <span className={`block text-sm font-semibold ${color}`}>{label}</span>
              <span className="block text-2xl font-bold tabular-nums">{entry?.quantidade.toLocaleString("pt-BR") ?? "—"}</span>
              <span className="block text-sm font-medium tabular-nums">
                {entry && (!entry.quantidade || entry.com_valor) ? money.format(entry.valor_total) : "—"}
              </span>
            </button>
          );
        })}
      </div>
      <p className="text-xs text-slate-600 dark:text-slate-400">
        Valores líquidos das propostas registradas no período, conforme a última situação consultada. Aguardando formalização está incluído no total de pendentes.
      </p>
      {missingAmounts > 0 && (
        <p role="status" className="text-xs text-slate-600 dark:text-slate-400">
          {missingAmounts === 1
            ? "1 proposta ainda não tem valor disponível e foi incluída apenas na quantidade."
            : `${missingAmounts.toLocaleString("pt-BR")} propostas ainda não têm valor disponível e foram incluídas apenas na quantidade.`}
        </p>
      )}
    </section>
  );
}

export default function C6History() {
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("todos");
  const [month, setMonth] = useState("");
  const [summary, setSummary] = useState(null);
  const [summaryError, setSummaryError] = useState(false);
  const summaryRequestId = useRef(0);
  const [bankStatuses, setBankStatuses] = useState([]);
  const [page, setPage] = useState(0);
  const [records, setRecords] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [selected, setSelected] = useState(null);
  const requestId = useRef(0);

  function updateRecords(updated) {
    const byId = new Map(updated.map((record) => [record.id, record]));
    setRecords((current) => current.map((record) => {
      const updatedRecord = byId.get(record.id);
      if (!updatedRecord || (record.consultada_em || "") > (updatedRecord.consultada_em || "")) return record;
      return updatedRecord;
    }));
  }

  async function refreshSummary(period, request) {
    const summaryRequest = ++summaryRequestId.current;
    setSummaryError(false);
    try {
      const result = await api.get(`${endpoint}/resumo${period ? `?mes=${encodeURIComponent(period)}` : ""}`);
      if (request === requestId.current && summaryRequest === summaryRequestId.current) setSummary(result);
    } catch {
      if (request === requestId.current && summaryRequest === summaryRequestId.current) setSummaryError(true);
    }
  }

  async function refresh(rows, request = requestId.current, criteria = historyCriteria(search, page, filter, month)) {
    const ids = rows.filter((record) => record.numero).map((record) => record.id);
    if (!ids.length) return;
    setRefreshing(true);
    setNotice("");
    try {
      const result = await api.post(`${endpoint}/atualizar-status`, { ids });
      if (request !== requestId.current) return;
      updateRecords(result.propostas);
      void refreshSummary(criteria.mes, request);
      const statuses = result.propostas.flatMap(({ situacao_banco }) => situacao_banco ? [situacao_banco] : []);
      if (statuses.length) {
        setBankStatuses((current) => [...new Set([...current, ...statuses])].sort((a, b) => a.localeCompare(b, "pt-BR")));
      }
      if (criteria.filtro !== "todos") {
        const matching = await api.post(`${endpoint}/buscar`, criteria);
        if (request !== requestId.current) return;
        setRecords(matching.slice(0, pageSize));
        setHasMore(matching.length > pageSize);
      }
      if (result.falhas.length) setNotice("Algumas propostas não puderam ser atualizadas. O histórico mostra a última situação disponível.");
    } catch (err) {
      if (request === requestId.current) setNotice(err.message);
    } finally {
      if (request === requestId.current) setRefreshing(false);
    }
  }

  async function onDetailUpdate(record) {
    const request = requestId.current;
    updateRecords([record]);
    void refreshSummary(month, request);
    if (record.situacao_banco) {
      setBankStatuses((current) => [...new Set([...current, record.situacao_banco])].sort((a, b) => a.localeCompare(b, "pt-BR")));
    }
    if (filter === "todos") return;
    try {
      const matching = await api.post(`${endpoint}/buscar`, historyCriteria(search, page, filter, month));
      if (request !== requestId.current) return;
      setRecords(matching.slice(0, pageSize));
      setHasMore(matching.length > pageSize);
    } catch (err) {
      if (request === requestId.current) setNotice(err.message);
    }
  }

  async function load(term, index, activeFilter = filter, period = month) {
    const request = ++requestId.current;
    setLoading(true);
    setRefreshing(false);
    setIndexing(false);
    setError("");
    setNotice("");
    setSearch(term);
    setFilter(activeFilter);
    setMonth(period);
    if (period !== month) setSummary(null);
    setPage(index);
    void refreshSummary(period, request);
    try {
      const criteria = historyCriteria(term, index, activeFilter, period);
      let result = await api.post(`${endpoint}/buscar`, criteria);
      const shouldIndex = index === 0 && (/\p{L}/u.test(term) || /^[0-9.\- ]+$/.test(term) && term.replace(/\D/g, "").length === 11);
      let missed = 0;
      if (shouldIndex && request === requestId.current) {
        setIndexing(true);
        let cursor = "";
        let checked = 0;
        try {
          do {
            const batch = await api.post(`${endpoint}/indexar-anteriores`, { depois_de: cursor });
            if (request !== requestId.current) return;
            checked += batch.consultadas;
            missed += batch.falhas;
            cursor = batch.proximo;
          } while (cursor);
          if (checked) result = await api.post(`${endpoint}/buscar`, criteria);
        } catch {
          missed += 1;
        } finally {
          if (request === requestId.current) setIndexing(false);
        }
      }
      if (request !== requestId.current) return;
      const visible = result.slice(0, pageSize);
      setRecords(visible);
      setHasMore(result.length > pageSize);
      setLoading(false);
      await refresh(visible, request, criteria);
      if (request === requestId.current && missed) {
        setNotice("Algumas propostas antigas não puderam ser consultadas. Tente buscar pelo número da proposta ou repita a consulta mais tarde.");
      }
    } catch (err) {
      if (request === requestId.current) {
        setRecords([]);
        setHasMore(false);
        setError(err.message);
      }
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }

  useEffect(() => {
    let active = true;
    void load("", 0, "todos", "");
    api.get(`${endpoint}/situacoes`).then((statuses) => {
      if (active) setBankStatuses((current) => [...new Set([...current, ...statuses])].sort((a, b) => a.localeCompare(b, "pt-BR")));
    }).catch(() => {});
    return () => { active = false; requestId.current += 1; };
  }, []);

  return (
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 dark:border-white/10 dark:bg-slate-900">
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm font-semibold">Mês de registro da proposta
          <input type="month" value={month} min="2000-01" max="2199-12"
            onChange={(event) => {
              const period = event.target.value;
              if (!period || event.target.validity.valid) void load(search, 0, filter, period);
            }}
            className="mt-1 block rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700" />
        </label>
        <button className={secondary} type="button" aria-pressed={!month} onClick={() => void load(search, 0, filter, "")}>
          Todo o período
        </button>
      </div>
      <ProposalSummary summary={summary} error={summaryError} filter={filter} onFilter={(value) => void load(search, 0, value)} />
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); void load(input.trim(), 0); }}>
        <label className="min-w-52 flex-1 text-sm font-semibold">Número da proposta, CPF ou nome
          <input className="mt-1 block w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700"
            type="search" value={input} maxLength={150} onChange={(event) => setInput(event.target.value)} />
        </label>
        <label className="text-sm font-semibold">Status da proposta
          <select className="mt-1 block max-w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700"
            value={filter} onChange={(event) => void load(input.trim(), 0, event.target.value)}>
            <option value="todos">Todas as situações</option>
            <optgroup label="Resumo por situação">
              <option value="pendentes">Pendentes (todas)</option>
              <option value="aguardando_formalizacao">Aguardando formalização</option>
              <option value="recusadas">Reprovadas, recusadas ou canceladas</option>
              <option value="pagas">Pagas</option>
              <option value="outras">Outras situações</option>
            </optgroup>
            <optgroup label="Status de envio (sem situação do banco)">
              {Object.entries(localStatuses).map(([status, label]) => (
                <option key={status} value={`local:${status}`}>{label}</option>
              ))}
            </optgroup>
            {!!bankStatuses.length && (
              <optgroup label="Situações retornadas pelo C6">
                {bankStatuses.map((status) => <option key={status} value={`banco:${status}`}>{status}</option>)}
              </optgroup>
            )}
          </select>
        </label>
        <button className={secondary} type="submit" disabled={loading}>Buscar</button>
        {(search || filter !== "todos") && <button className={secondary} type="button" onClick={() => { setInput(""); void load("", 0, "todos"); }}>Limpar</button>}
        <RefreshButton disabled={loading || !records.some((record) => record.numero)} loading={refreshing}
          onClick={() => void refresh(records)} />
      </form>
      {(loading || refreshing) && <p role="status">{indexing ? "Conferindo propostas antigas no C6 para localizar o cliente…" : refreshing ? "Atualizando status no C6…" : "Carregando histórico…"}</p>}
      {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!loading && !error && !records.length && <p>{search || filter !== "todos" || month ? "Nenhuma proposta encontrada." : "Nenhum envio registrado."}</p>}
      {!loading && records.map((record) => (
        <article key={record.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-300 p-4 dark:border-slate-700">
          <div>
            <div className="mb-1 flex flex-wrap items-center gap-2 font-bold">
              {record.numero ? <ProposalNumber number={record.numero} /> : <span>Envio sem número</span>}
              {record.cliente && <span>{record.cliente}</span>}
            </div>
            <p className="text-sm">{agreementLabel(record.convenio)} · {dateLabel(record.criada_em)}{record.cpf ? ` · CPF ${record.cpf}` : record.cpf_final ? ` · CPF final ${record.cpf_final}` : ""}</p>
            <div className="my-1"><ProposalStatus record={record} /></div>
            {record.status_formalizacao && <p className="text-sm">Formalização: {record.status_formalizacao}</p>}
            {record.valor_liquido != null && <p className="text-sm">Valor líquido {money.format(record.valor_liquido)}</p>}
            {record.situacao_banco && record.atividade_banco && <p className="text-sm">{record.atividade_banco}</p>}
            {record.consultada_em && <p className="text-xs text-slate-600 dark:text-slate-400">Consultada no C6 em {new Date(record.consultada_em).toLocaleString("pt-BR")}</p>}
          </div>
          <div className="flex flex-wrap gap-2">
            {record.numero && <RefreshButton disabled={refreshing} onClick={() => void refresh([record])} />}
            <button className={secondary} onClick={() => setSelected(record)}>Detalhes da proposta</button>
          </div>
          {record.numero && record.categoria === "aguardando_formalizacao" && (
            <PendingFormalization key={record.consultada_em} id={record.id} />
          )}
        </article>
      ))}
      {!!(page || hasMore) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <button className={secondary} disabled={loading || page === 0} onClick={() => void load(search, page - 1)}>Anterior</button>
          <span className="text-sm">Página {page + 1}</span>
          <button className={secondary} disabled={loading || !hasMore} onClick={() => void load(search, page + 1)}>Próxima</button>
        </div>
      )}
      {selected && <Details key={selected.id} record={selected} onClose={() => setSelected(null)} onUpdate={(record) => void onDetailUpdate(record)} />}
    </section>
  );
}
