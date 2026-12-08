"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import PageHeader from "@/components/PageHeader";
import { api } from "@/utils/api";
import { inssSpecies } from "@/utils/inssSpecies";
import { agreements, groups, initial, inssTerms, siapeTerms, toProposal } from "./fields";
import upags from "./upags.json";

const panel = "rounded-2xl border border-slate-200 bg-white p-5 dark:border-white/10 dark:bg-slate-900";
const control = "mt-1 w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700";
const button = "rounded-lg bg-blue-700 px-4 py-2 font-semibold text-white hover:bg-blue-800 disabled:opacity-50";
const secondary = "rounded-lg border border-slate-300 px-4 py-2 font-semibold dark:border-slate-700 disabled:opacity-50";
const endpoint = "/c6/propostas";
const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

const cepField = "client.address.zip_code";
const addressFields = ["street", "neighborhood", "city", "federation_unit"];
const emailPattern = String.raw`[^\s@]+@[^\s@]+\.[^\s@]+`;
const emailRegex = new RegExp(`^${emailPattern}$`);
const onlyDigits = (value) => value.replace(/\D/g, "");
const searchKey = (value) => value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

const labels = {
  enviada: "Enviada ao C6",
  recusada: "Recusada pelo C6",
  enviando: "Envio iniciado · confirme no C6 antes de repetir",
  em_verificacao: "Retorno inconclusivo · confirme no C6 antes de repetir",
};

function OfferPicker({ row, onSelect, disabled }) {
  return (
    <fieldset className="grid gap-2" disabled={disabled}>
      <legend className="mb-2 font-semibold">Condições retornadas pelo C6</legend>
      {row.ofertas.map(({ description, credit_condition: credit }, index) => (
        <label className="flex gap-3 rounded-lg border border-slate-300 p-3 dark:border-slate-700" key={index}>
          <input type="radio" name={row.id} checked={row.selected === index} onChange={() => onSelect(index)} />
          <span>
            <strong>{description} · {credit.covenant_code}</strong>
            <span className="block text-sm">
              {credit.installment_quantity} × {money.format(credit.installment_amount)} · Liberação {money.format(credit.client_amount)}
              {" · "}IOF {money.format(credit.iof_amount)} · CET mensal {credit.monthly_effective_total_cost_rate}%
            </span>
            <span className="block text-sm">
              Principal {money.format(credit.principal_amount)} · CET anual {credit.annual_effective_total_cost_rate}%
            </span>
            {credit.expenses?.filter((expense) => expense.exempt !== "Sim" && Number(expense.amount) > 0).map((expense, expenseIndex) => (
              <span className="block text-sm" key={expenseIndex}>{expense.description} · {money.format(expense.amount)}</span>
            ))}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

async function downloadTemplate() {
  const file = await api.post(`${endpoint}/modelo`, {}, { responseType: "blob" });
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = "modelo_propostas_c6.xlsx";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function C6ProposalsPage() {
  const [mode, setMode] = useState("manual");
  const [values, setValues] = useState(initial);
  const [representative, setRepresentative] = useState(false);
  const [availability, setAvailability] = useState(null);
  const [agencySearch, setAgencySearch] = useState("");
  const [cepStatus, setCepStatus] = useState("");
  const [emailVisited, setEmailVisited] = useState(false);
  const [manual, setManual] = useState(null);
  const [rows, setRows] = useState([]);
  const [history, setHistory] = useState([]);
  const [followUp, setFollowUp] = useState({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const lock = useRef(false);

  useEffect(() => {
    api.get("/c6/disponibilidade")
      .then(setAvailability)
      .catch((err) => { setAvailability(false); setError(err.message); });
  }, []);

  const cep = values[cepField] || "";
  useEffect(() => {
    if (mode !== "manual" || cep.length !== 8) return;
    let current = true;
    setCepStatus("Consultando o CEP…");
    api.get(`${endpoint}/cep/${cep}`).then((address) => {
      if (!current) return;
      setValues((previous) => {
        if (previous[cepField] !== cep) return previous;
        const fields = { ...previous };
        for (const field of addressFields) {
          const path = `client.address.${field}`;
          if (!fields[path] && address[field]) fields[path] = address[field];
        }
        return fields;
      });
      setManual(null);
      setCepStatus(address.street ? "Confira o endereço e informe o número." : "Confira a cidade e a UF. Preencha os campos restantes.");
    }).catch((error) => {
      if (!current) return;
      setCepStatus(error.message.includes("CEP não encontrado")
        ? "CEP não encontrado. Confira o número ou preencha o endereço manualmente."
        : "Consulta de CEP indisponível. Você pode preencher o endereço manualmente.");
    });
    return () => { current = false; };
  }, [cep, mode]);

  const isInss = values.covenant_group === "INSS";
  const terms = isInss ? inssTerms : siapeTerms;
  const agencyOptions = (upags[values.covenant_group] || [])
    .filter(([code, name]) => code === values.public_agency || searchKey(`${code} ${name}`).includes(searchKey(agencySearch.trim())))
    .map(([code, name]) => [code, `${code} · ${name}`]);
  const emailInvalid = emailVisited && !!values["client.email"] && !emailRegex.test(values["client.email"]);
  const visibleGroups = groups.filter(([title]) => {
    if (title === "Conta de recebimento do benefício") return isInss;
    if (title === "Conta para liberação") return !isInss || values["client.benefit_data.receive_card_benefit"] !== "Nao";
    if (title === "Representante legal") return representative;
    return true;
  }).map(([title, fields]) => [title, fields.filter(([path, , type]) => {
    if (type === "benefit" || path.startsWith("client.benefit_data.")) return isInss;
    if (type === "spouse") return values["client.marital_status"] === "Casado";
    if (type === "founder") return values.covenant_group === "SIAPE_PENSIONISTA";
    if (type === "contracts") return values.operation_type === "REFINANCIAMENTO";
    return true;
  })]);

  function change(path, value) {
    if (path === "covenant_group") setAgencySearch("");
    if (path === cepField) setCepStatus("");
    setValues((previous) => {
      const next = { ...previous, [path]: value };
      if (path === "covenant_group") {
        next.public_agency = value === "INSS" ? "000001" : "";
        next.installment_quantity = String(value === "INSS" ? inssTerms[0] : siapeTerms[0]);
      }
      if (path === cepField && previous[cepField]?.length === 8 && previous[cepField] !== value) {
        for (const field of [...addressFields, "number"]) delete next[`client.address.${field}`];
      }
      return next;
    });
    setManual(null);
    setMessage("");
  }

  async function run(label, action) {
    if (lock.current) return;
    lock.current = true;
    setBusy(label);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
      lock.current = false;
    }
  }

  async function simulate(proposal) {
    const result = await api.post(`${endpoint}/simular`, proposal);
    return { ...result, proposta: proposal, selected: result.ofertas.length === 1 ? 0 : null };
  }

  async function submit(row) {
    return api.post(`${endpoint}/enviar`, {
      preview_id: row.id, offer_index: row.selected, proposal: row.proposta,
    });
  }

  function simulateManual(event) {
    event.preventDefault();
    setManual(null);
    run("Simulando no C6…", async () => setManual(await simulate(toProposal(values, visibleGroups))));
  }

  function updateRow(line, patch) {
    setRows((current) => current.map((row) => row.linha === line ? { ...row, ...patch } : row));
  }

  function selectMode(next) {
    setMode(next);
    setError("");
    setMessage("");
    if (next === "historico") run("Carregando histórico…", async () => setHistory(await api.get(endpoint)));
  }

  const pending = rows.filter((row) => row.ofertas && row.selected !== null && row.checked && !row.result);
  return (
    <div className="mx-auto max-w-[1300px] space-y-5 pb-12">
      <PageHeader title="Digitação" highlight="Propostas" subtitle="C6 Bank · Consignado INSS e SIAPE" />
      {availability === null && <p role="status">Verificando credencial C6…</p>}
      {availability === false && <Link className={secondary} href="/credenciais-bancarias">Configurar credencial C6</Link>}
      {availability?.ativo && !availability.promotora_configurada && (
        <p>Informe o código da promotora em <Link className="underline" href="/credenciais-bancarias">Credenciais Bancárias</Link> antes de simular.</p>
      )}
      {error && <p role="alert" className="rounded-lg bg-red-100 p-3 text-red-900">{error}</p>}
      {message && <p role="status" className="rounded-lg bg-blue-100 p-3 text-blue-900">{message}</p>}
      {busy && <p role="status" aria-live="polite">{busy}</p>}
      {availability?.ativo && <>
        <nav aria-label="Propostas C6" className="flex flex-wrap gap-2">
          {[["manual", "Digitação manual"], ["lote", "Importar planilha"], ["historico", "Histórico"]].map(([key, label]) => (
            <button key={key} type="button" disabled={!!busy} aria-pressed={mode === key}
              className={mode === key ? button : secondary} onClick={() => selectMode(key)}>{label}</button>
          ))}
        </nav>
        {mode === "manual" && <>
          <form onSubmit={simulateManual} className="space-y-4">
            {visibleGroups.map(([title, fields]) => (
              <fieldset key={title} disabled={!!busy} className={panel}>
                <legend className="px-2 text-lg font-bold">{title}</legend>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  {fields.map(([path, label, type]) => {
                    const choices = type === "agency" ? isInss ? [["000001", "000001 · INSS"]] : agencyOptions
                      : type === "term" ? terms.map((term) => [String(term), `${term}X`])
                      : type === "benefit" ? inssSpecies.map(({ value, label }) => [value, label])
                      : Array.isArray(type) ? type : null;
                    const digits = { ddd: 2, phone: 9, cep: 8 }[type];
                    const props = {
                      className: control, value: values[path] || "",
                      required: !["optional", "optional-date"].includes(type),
                      onChange: (event) => {
                        const value = event.target.value;
                        if (digits) change(path, onlyDigits(value).slice(0, digits));
                        else if (type === "currency") {
                          const cents = onlyDigits(value).slice(0, 12);
                          change(path, cents ? money.format(Number(cents) / 100) : "");
                        } else change(path, value);
                      },
                    };
                    return (
                      <div key={path} className={type === "agency" && !isInss ? "sm:col-span-2" : ""}>
                        {type === "agency" && !isInss && (
                          <label className="mb-2 block text-sm font-medium">Buscar UPAG por código ou nome
                            <input className={control} value={agencySearch} type="search"
                              onChange={(event) => setAgencySearch(event.target.value)} />
                          </label>
                        )}
                        <label className="block text-sm font-medium">
                          {label}{!props.required && " (opcional)"}
                          {choices ? <select {...props}><option value="">{choices.length ? "Selecione" : "Nenhuma opção encontrada"}</option>
                            {choices.map((choice) => {
                              const [code, name] = Array.isArray(choice) ? choice : [choice, choice];
                              return <option value={code} key={code}>{name}</option>;
                            })}
                          </select> : <input {...props}
                            type={type === "optional-date" ? "date" : ["date", "email"].includes(type) ? type : "text"}
                            inputMode={digits || type === "currency" ? "numeric" : type === "money" ? "decimal" : undefined}
                            pattern={type === "email" ? emailPattern : type === "phone" ? "9[0-9]{8}" : digits ? `[0-9]{${digits}}` : undefined}
                            placeholder={({ ddd: "Ex. 81", phone: "9 dígitos, sem DDD", cep: "8 dígitos", currency: "R$ 0,00" })[type]}
                            aria-invalid={type === "email" && emailInvalid ? true : undefined}
                            aria-describedby={type === "email" && emailInvalid ? "c6-email-error" : type === "cep" ? "c6-cep-status" : undefined}
                            onBlur={type === "email" ? () => setEmailVisited(true) : undefined}
                            onInvalid={type === "email" ? () => setEmailVisited(true) : undefined} />}
                        </label>
                        {type === "email" && emailInvalid && <p id="c6-email-error" className="mt-1 text-sm text-red-700 dark:text-red-300">Informe um e-mail válido, como nome@dominio.com.br.</p>}
                        {type === "cep" && <p id="c6-cep-status" role="status" className="mt-1 text-sm">{cepStatus}</p>}
                      </div>
                    );
                  })}
                </div>
              </fieldset>
            ))}
            <label className="flex gap-2">
              <input type="checkbox" checked={representative} disabled={!!busy}
                onChange={(event) => { setRepresentative(event.target.checked); setManual(null); }} />
              O cliente tem representante legal
            </label>
            <button type="submit" className={button} disabled={!!busy || !availability.promotora_configurada}>Simular no C6</button>
          </form>
          {manual && <div className={panel}>
            <OfferPicker row={manual} disabled={!!busy || !!manual.result} onSelect={(selected) => setManual({ ...manual, selected })} />
            {manual.result ? <p className="mt-3 font-semibold">{labels[manual.result.status]} {manual.result.numero && `· Nº ${manual.result.numero}`}</p> :
              <button className={button + " mt-3"} disabled={!!busy || manual.selected === null}
                onClick={() => run("Enviando proposta…", async () => {
                  const result = await submit(manual);
                  setManual({ ...manual, result });
                })}>Confirmar e enviar proposta</button>}
          </div>}
        </>}
        {mode === "lote" && <section className={panel + " space-y-4"}>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className={secondary} disabled={!!busy} onClick={() => run("Preparando modelo…", downloadTemplate)}>Baixar modelo Excel</button>
            <label className="text-sm font-semibold">
              Selecionar planilha
              <input className="ml-2" type="file" accept=".xlsx,.csv" disabled={!!busy}
                onChange={(event) => {
                  const file = event.target.files[0];
                  event.target.value = "";
                  if (!file) return;
                  setRows([]);
                  run("Validando planilha…", async () => {
                    const form = new FormData();
                    form.append("file", file);
                    setRows(await api.postFormData(`${endpoint}/importar`, form));
                  });
                }} />
            </label>
          </div>
          <details className="text-sm">
            <summary className="cursor-pointer font-semibold">Como preencher a planilha</summary>
            <p className="my-2">Use até 50 propostas por arquivo, preserve o cabeçalho e formate CPF, NB, matrículas e códigos como texto para manter os zeros à esquerda. Use AAAA-MM-DD nas datas. No refinanciamento, separe os contratos com |.</p>
            <p>Para INSS, preencha o benefício e a conta de recebimento. Para SIAPE, informe o código UPAG. SIAPE pensionista requer a matrícula do instituidor. INSS com benefício em conta usa os mesmos dados para a liberação. Preencha os campos de representante legal quando aplicáveis.</p>
            <dl className="mt-3 grid gap-2 sm:grid-cols-2">
              {groups.flatMap(([, fields]) => fields).filter(([, , type]) => Array.isArray(type)).map(([path, label, options]) => (
                <div key={path}><dt className="font-semibold">{label} · <code>{path}</code></dt>
                  <dd>{options.map((option) => Array.isArray(option) ? option[0] : option).join(", ")}</dd></div>
              ))}
            </dl>
          </details>
          {rows.some((row) => row.proposta && !row.id && !row.result) && (
            <button className={button} disabled={!!busy || !availability.promotora_configurada}
              onClick={() => run("Simulando propostas válidas…", async () => {
                for (const row of rows.filter((item) => item.proposta && !item.id && !item.result)) {
                  setBusy(`Simulando linha ${row.linha} no C6…`);
                  try {
                    updateRow(row.linha, { ...await simulate(row.proposta), error: "" });
                  } catch (err) {
                    updateRow(row.linha, { error: err.message });
                  }
                }
              })}>Simular linhas válidas</button>
          )}
          {rows.map((row) => (
            <article className="rounded-lg border border-slate-300 p-4 dark:border-slate-700" key={row.linha}>
              <h3 className="mb-2 font-bold">Linha {row.linha}{row.proposta && ` · ${row.proposta.client.name} · ${row.proposta.covenant_group}`}</h3>
              {row.erros?.map((issue) => <p className="text-sm text-red-700 dark:text-red-300" key={issue}>{issue}</p>)}
              {row.error && <p className="text-sm text-red-700 dark:text-red-300">{row.error}</p>}
              {row.ofertas && !row.result && <>
                <OfferPicker row={row} disabled={!!busy} onSelect={(selected) => updateRow(row.linha, { selected })} />
                <label className="mt-2 flex gap-2"><input type="checkbox" disabled={!!busy || row.selected === null}
                  checked={!!row.checked} onChange={(event) => updateRow(row.linha, { checked: event.target.checked })} />
                  Incluir esta proposta no envio</label>
              </>}
              {row.result && <p>{labels[row.result.status]} {row.result.numero && `· Nº ${row.result.numero}`}</p>}
              {row.proposta && !row.ofertas && !row.error && <p>Dados validados. Aguardando simulação.</p>}
              {row.error && row.id && !row.result && <button className={secondary + " mt-2"} disabled={!!busy}
                onClick={() => updateRow(row.linha, { id: null, ofertas: null, selected: null, checked: false, error: "" })}>Preparar nova simulação</button>}
            </article>
          ))}
          {!!pending.length && <button className={button} disabled={!!busy}
            onClick={() => run("Enviando propostas…", async () => {
              for (const row of pending) {
                setBusy(`Enviando linha ${row.linha} ao C6…`);
                try {
                  updateRow(row.linha, { result: await submit(row), error: "" });
                } catch (err) {
                  updateRow(row.linha, { error: err.message, checked: false });
                }
              }
              setMessage("Envio concluído. Confira o resultado de cada linha.");
            })}>Confirmar envio de {pending.length} {pending.length === 1 ? "proposta" : "propostas"}</button>}
        </section>}
        {mode === "historico" && <section className={panel + " space-y-3"}>
          <button className={secondary} disabled={!!busy} onClick={() => selectMode("historico")}>Atualizar histórico</button>
          {!history.length && !busy && <p>Nenhum envio registrado.</p>}
          {history.map((record) => (
            <article key={record.id} className="rounded-lg border border-slate-300 p-4 dark:border-slate-700">
              <p className="font-semibold">{labels[record.status]} {record.numero && `· Nº ${record.numero}`}</p>
              <p>{agreements.find(([key]) => key === record.convenio)?.[1]} · {new Date(record.criada_em).toLocaleString("pt-BR")}</p>
              {record.numero && <button className={secondary + " mt-2"} disabled={!!busy}
                onClick={() => run("Consultando proposta…", async () => {
                  const result = await api.get(`${endpoint}/${record.id}/acompanhamento`);
                  setFollowUp((current) => ({ ...current, [record.id]: result }));
                })}>Consultar situação e formalização</button>}
              {followUp[record.id] && <div className="mt-2">
                <p>{[followUp[record.id].situation, followUp[record.id].current_activity_description, followUp[record.id].formalization_status].filter(Boolean).join(" · ")}</p>
                {followUp[record.id].link
                  ? <a href={followUp[record.id].link} target="_blank" rel="noreferrer" className="underline">Abrir link de formalização</a>
                  : <p>O C6 ainda não disponibilizou um link ativo.</p>}
              </div>}
            </article>
          ))}
        </section>}
      </>}
    </div>
  );
}
