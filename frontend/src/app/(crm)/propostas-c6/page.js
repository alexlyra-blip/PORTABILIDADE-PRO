"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import PageHeader from "@/components/PageHeader";
import { api } from "@/utils/api";
import { inssSpecies } from "@/utils/inssSpecies";
import { groups, initial, inssTerms, siapeTerms, toProposal, formatContactField, padCustomerCpf, isValidCustomerCpf } from "./fields";
import CpfLookupButton from "@/components/CpfLookupButton";
import BankBranchHint from "./BankBranchHint";
import C6History from "./History";
import ProposalNumber from "./ProposalNumber";
import upags from "./upags.json";

const panel = "rounded-2xl border border-slate-200 bg-white p-5 dark:border-white/10 dark:bg-slate-900";
const control = "mt-1 w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700";
const button = "rounded-lg bg-blue-700 px-4 py-2 font-semibold text-white hover:bg-blue-800 disabled:opacity-50";
const secondary = "rounded-lg border border-slate-300 px-4 py-2 font-semibold dark:border-slate-700 disabled:opacity-50";
const endpoint = "/c6/propostas";
const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const rate = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 4 });

const lookupStatus = "Consultando o CPF na Multicorban…";
const customerCpfField = "client.tax_identifier";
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

function confirmedReceipt(result) {
  if (result.status !== "enviada" || !result.numero) return null;
  return { status: result.status, numero: result.numero };
}

function SubmissionResult({ result }) {
  return (
    <div role="status" className="mt-3 space-y-1">
      <p className="font-semibold">{labels[result.status]}</p>
      {result.numero && <ProposalNumber number={result.numero} />}
      {result.aviso && <p className="text-sm">{result.aviso}</p>}
      {result.referencia && <p className="break-all text-xs">Referência {result.referencia}</p>}
    </div>
  );
}

function BatchProgress({ progress }) {
  const { total, confirmed, uncertain, failed } = progress;
  const processed = confirmed + uncertain + failed;
  const percent = Math.round(processed / total * 100);
  const complete = processed === total;

  return (
    <div className="rounded-xl border border-blue-200 bg-blue-50 p-4 dark:border-blue-800 dark:bg-blue-950/50">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p id="c6-batch-progress-title" className="font-semibold">
          {complete ? "Envio em lote concluído" : "Enviando propostas ao C6…"}
        </p>
        <p className="text-sm font-semibold tabular-nums">{processed} de {total} processadas · {percent}%</p>
      </div>
      <progress value={processed} max={total} aria-labelledby="c6-batch-progress-title"
        className="mt-2 block h-2 w-full overflow-hidden rounded-full bg-blue-100 accent-blue-700 dark:bg-blue-900 [&::-moz-progress-bar]:bg-blue-700 [&::-webkit-progress-bar]:bg-transparent [&::-webkit-progress-value]:bg-blue-700 [&::-webkit-progress-value]:transition-all" />
      <p role={complete ? "status" : undefined} className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <span><strong>{confirmed}</strong> confirmadas</span>
        <span><strong>{uncertain}</strong> em conferência</span>
        <span><strong>{failed}</strong> com erro</span>
      </p>
    </div>
  );
}

function OfferPicker({ row, onSelect, disabled }) {
  return (
    <fieldset className="grid gap-2" disabled={disabled}>
      <legend className="mb-2 font-semibold">Condições retornadas pelo C6</legend>
      {row.ofertas.map(({ description, credit_condition: credit }, index) => (
        <label key={index} className={`flex cursor-pointer gap-3 rounded-lg border p-3 transition-colors ${
          row.selected === index
            ? "border-blue-600 bg-blue-50 ring-1 ring-blue-600 dark:border-blue-400 dark:bg-blue-950/60 dark:ring-blue-400"
            : "border-slate-300 hover:border-blue-400 dark:border-slate-700"
        }`}>
          <input type="radio" name={row.id} checked={row.selected === index} onChange={() => onSelect(index)} />
          <span>
            <strong>{description} · {credit.covenant_code}</strong>
            {credit.monthly_customer_rate != null && (
              <strong className="block text-blue-800 dark:text-blue-300">
                Taxa CL a.m. {rate.format(credit.monthly_customer_rate)}%
              </strong>
            )}
            <span className="block text-sm">
              {credit.installment_quantity} × {money.format(credit.installment_amount)} · Liberação {money.format(credit.client_amount)}
              {" · "}IOF {money.format(credit.iof_amount)} · CET mensal {rate.format(credit.monthly_effective_total_cost_rate)}%
            </span>
            <span className="block text-sm">
              Principal {money.format(credit.principal_amount)} · CET anual {rate.format(credit.annual_effective_total_cost_rate)}%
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

function clearBenefit(values) {
  return Object.fromEntries(Object.entries(values).filter(([key]) =>
    !key.startsWith("client.professional_data.") && !key.startsWith("client.benefit_data.") &&
    !key.startsWith("client.bank_data.") && !key.startsWith("payment.") && key !== "client.income_amount"));
}

function replaceCustomerAddress(values, customer) {
  const next = { ...values };
  for (const key of Object.keys(next)) {
    if (key.startsWith("client.address.")) delete next[key];
  }
  return { ...next, ...customer };
}

function applyBenefit(values, option) {
  const next = { ...clearBenefit(values), ...option.beneficio };
  if (next["client.income_amount"]) next["client.income_amount"] = money.format(Number(next["client.income_amount"]));
  return next;
}

const enrollmentField = "client.professional_data.enrollment";

function fieldHistoryScope(path, values) {
  if (path === customerCpfField || path === "refinancing_contracts" || path === "amount") return null;
  if (!path.startsWith("client.") && !path.startsWith("payment.")) {
    return JSON.stringify([values.covenant_group, path]);
  }

  const cpf = padCustomerCpf(values[customerCpfField] || "");
  if (!isValidCustomerCpf(cpf)) return null;
  const enrollment = values[enrollmentField]?.trim();
  if (path !== enrollmentField && !enrollment) return null;
  return JSON.stringify([cpf, values.covenant_group, path === enrollmentField ? null : enrollment, path]);
}

export default function C6ProposalsPage() {
  const [mode, setMode] = useState("manual");
  const [fieldHistory, setFieldHistory] = useState({});
  const [focusedField, setFocusedField] = useState("");
  const [values, setValues] = useState(initial);
  const [representative, setRepresentative] = useState(false);
  const [availability, setAvailability] = useState(null);
  const [connected, setConnected] = useState(null);
  const [connectionError, setConnectionError] = useState("");
  const checking = useRef(false);
  const [options, setOptions] = useState([]);
  const [selectedNb, setSelectedNb] = useState("");
  const [agencySearch, setAgencySearch] = useState("");
  const [cepStatus, setCepStatus] = useState("");
  const [emailVisited, setEmailVisited] = useState(false);
  const [cpfVisited, setCpfVisited] = useState(false);
  const cpfInput = useRef(null);
  const [manual, setManual] = useState(null);
  const [receipt, setReceipt] = useState(null);
  const receiptHeading = useRef(null);
  const manualForm = useRef(null);
  const [rows, setRows] = useState([]);
  const [batchProgress, setBatchProgress] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const lock = useRef(false);

  async function verifyConnection() {
    if (checking.current) return;
    checking.current = true;
    setConnected(null);
    setConnectionError("");
    let credentialChecked = false;
    try {
      const status = await api.get("/c6/disponibilidade");
      credentialChecked = true;
      setAvailability(status);
      if (!status.promotora_configurada) {
        setConnected(false);
        return;
      }
      const result = await api.post("/bank-credentials/C6/test", {});
      if (result?.status !== "connected") {
        setConnectionError("O teste da credencial C6 retornou uma resposta inesperada.");
      }
      setConnected(result?.status === "connected");
    } catch (error) {
      setConnected(false);
      if (!credentialChecked) setAvailability(false);
      const phase = credentialChecked ? "Teste da credencial C6" : "Verificação da configuração C6";
      setConnectionError(`${phase}: ${error.message}`);
    } finally {
      checking.current = false;
    }
  }

  useEffect(() => { verifyConnection(); }, []);

  useEffect(() => {
    if (mode === "manual" && receipt) receiptHeading.current?.focus();
  }, [mode, receipt]);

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
  const cpfInvalid = cpfVisited && !!values[customerCpfField] && !isValidCustomerCpf(values[customerCpfField]);
  const emailInvalid = emailVisited && !!values["client.email"] && !emailRegex.test(values["client.email"]);
  const visibleGroups = groups.filter(([title]) => {
    if (title === "Conta de recebimento do benefício") return isInss;
    if (title === "Conta para liberação") return !isInss || values["client.benefit_data.receive_card_benefit"] !== "Nao";
    if (title === "Representante legal") return representative;
    return true;
  }).map(([title, fields]) => [title, fields.filter(([path, , type]) => {
    if (type === "benefit" || path.startsWith("client.benefit_data.")) return isInss;
    if (type === "founder") return values.covenant_group === "SIAPE_PENSIONISTA";
    if (type === "contracts") return values.operation_type === "REFINANCIAMENTO";
    return true;
  })]);

  function lookupCustomer() {
    const cpf = padCustomerCpf(values[customerCpfField] || "");
    setCpfVisited(true);
    if (!isValidCustomerCpf(cpf)) {
      cpfInput.current?.focus();
      return;
    }
    run(lookupStatus, async () => {
      const { beneficios } = await api.post(`${endpoint}/consultar-cliente`, { cpf, convenio: isInss ? "INSS" : "SIAPE" });
      setOptions(beneficios);
      setSelectedNb(beneficios.length === 1 ? beneficios[0].numero : "");
      setManual(null);
      setValues((previous) => {
        if (!beneficios.length) return previous;
        const next = { ...replaceCustomerAddress(clearBenefit(previous), beneficios[0].cliente), [customerCpfField]: cpf };
        return beneficios.length === 1 ? applyBenefit(next, beneficios[0]) : next;
      });
      setMessage(beneficios.length ? "Confira os dados retornados e complete os campos em branco."
        : "Nenhum vínculo encontrado para este CPF. Você pode continuar a digitação manual.");
    });
  }

  function selectBenefit(nb) {
    const option = options.find((item) => item.numero === nb);
    setSelectedNb(nb);
    setValues((previous) => option ? applyBenefit(replaceCustomerAddress(previous, option.cliente), option) : clearBenefit(replaceCustomerAddress(previous, {})));
    setManual(null);
  }

  function change(path, value) {
    const changingCustomer = path === customerCpfField && isValidCustomerCpf(values[customerCpfField] || "") &&
      padCustomerCpf(value) !== padCustomerCpf(values[customerCpfField]);
    const changingAgreement = path === "covenant_group" && options.length > 0;
    if (changingCustomer || changingAgreement) {
      setOptions([]);
      setSelectedNb("");
    }
    if (changingCustomer) setRepresentative(false);
    if (path === "covenant_group") setAgencySearch("");
    if (path === cepField) setCepStatus("");
    setValues((previous) => {
      const base = changingCustomer
        ? Object.fromEntries(Object.entries(previous).filter(([key]) => !key.startsWith("client.") && !key.startsWith("payment.")))
        : changingAgreement ? clearBenefit(previous) : previous;
      const next = { ...base, [path]: value };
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
    try {
      return await api.post(`${endpoint}/enviar`, {
        preview_id: row.id, offer_index: row.selected, proposal: row.proposta,
      });
    } catch (error) {
      const interrupted = error instanceof TypeError
        || (error.status >= 500 && !error.hasApiDetail)
        || error instanceof SyntaxError;
      if (!interrupted) throw error;
      return {
        status: "em_verificacao",
        aviso: "O painel perdeu a resposta do envio. Consulte o Histórico ou o portal C6 antes de enviar novamente.",
        referencia: row.id,
      };
    }
  }

  function simulateManual(event) {
    event.preventDefault();
    const cpf = padCustomerCpf(values[customerCpfField] || "");
    setCpfVisited(true);
    setValues((current) => ({ ...current, [customerCpfField]: cpf }));
    if (!isValidCustomerCpf(cpf)) {
      cpfInput.current?.focus();
      return;
    }
    setManual(null);
    run("Simulando no C6…", async () => setManual(await simulate(toProposal({ ...values, [customerCpfField]: cpf }, visibleGroups))));
  }

  function finishManual(result) {
    const confirmed = confirmedReceipt(result);
    if (!confirmed) {
      setManual((current) => current && { ...current, result });
      return;
    }
    setFieldHistory((previous) => {
      const next = { ...previous };
      for (const [path] of visibleGroups.flatMap(([, fields]) => fields)) {
        const key = fieldHistoryScope(path, values);
        const value = values[path]?.trim();
        if (!key || !value) continue;
        next[key] = [value, ...(previous[key] || []).filter((item) => item !== value)].slice(0, 5);
      }
      return next;
    });
    setFocusedField("");
    setValues(initial);
    setOptions([]);
    setSelectedNb("");
    setRepresentative(false);
    setAgencySearch("");
    setCepStatus("");
    setEmailVisited(false);
    setCpfVisited(false);
    setManual(null);
    setReceipt(confirmed);
  }

  function startNewProposal() {
    setReceipt(null);
    requestAnimationFrame(() => manualForm.current?.querySelector("select")?.focus());
  }

  function updateRow(line, patch) {
    setRows((current) => current.map((row) => row.linha === line ? { ...row, ...patch } : row));
  }

  function selectMode(next) {
    setMode(next);
    setError("");
    setMessage("");
  }

  const pending = rows.filter((row) => row.ofertas && row.selected !== null && row.checked && !row.result);

  function sendBatch() {
    return run("Enviando propostas…", async () => {
      setBatchProgress({ total: pending.length, confirmed: 0, uncertain: 0, failed: 0 });
      for (const row of pending) {
        setBusy(`Enviando linha ${row.linha} ao C6…`);
        let outcome;
        try {
          const result = await submit(row);
          const confirmed = confirmedReceipt(result);
          if (confirmed) {
            setRows((current) => current.map((item) => item.linha === row.linha
              ? { linha: item.linha, result: confirmed }
              : item));
            outcome = "confirmed";
          } else {
            updateRow(row.linha, { result, error: "" });
            outcome = result.status === "recusada" ? "failed" : "uncertain";
          }
        } catch (err) {
          updateRow(row.linha, { error: err.message, checked: false });
          outcome = "failed";
        }
        setBatchProgress((current) => ({ ...current, [outcome]: current[outcome] + 1 }));
      }
    });
  }

  return (
    <div className="mx-auto max-w-[1300px] space-y-5 pb-12">
      <PageHeader title="Digitação" highlight="Propostas" subtitle="C6 Bank · Consignado INSS e SIAPE" />
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" disabled={connected === null || !!busy} onClick={verifyConnection}
          title="Testar novamente a conexão com o C6"
          className={`inline-flex min-h-11 items-center gap-2.5 rounded-full border px-4 py-2 text-sm font-semibold shadow-sm transition-shadow enabled:hover:shadow-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-default ${
            connected === null
              ? "border-slate-300 bg-slate-50 text-slate-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200"
              : connected
                ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-700 dark:bg-emerald-950 dark:text-emerald-200"
                : "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-700 dark:bg-rose-950 dark:text-rose-200"
          }`}>
          <span aria-hidden="true" className="h-2 w-2 rounded-full bg-current ring-4 ring-current/10" />
          <span aria-live="polite">{connected === null ? "Verificando C6…" : connected ? "C6 conectado" : "C6 desconectado"}</span>
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
            strokeLinecap="round" strokeLinejoin="round"
            className={`h-4 w-4 opacity-75 ${connected === null ? "motion-safe:animate-spin" : ""}`}>
            <path d="M20 7v5h-5M4 17v-5h5" />
            <path d="M5.5 8a7.5 7.5 0 0 1 12.3-2L20 9M4 15l2.2 3A7.5 7.5 0 0 0 18.5 16" />
          </svg>
        </button>
      </div>
      {connectionError && <p role="alert" className="text-sm text-rose-700 dark:text-rose-300">{connectionError}</p>}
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
        {mode === "manual" && receipt && (
          <section className={panel} aria-labelledby="c6-proposal-receipt">
            <h2 id="c6-proposal-receipt" ref={receiptHeading} tabIndex={-1} className="text-xl font-bold">
              Proposta enviada
            </h2>
            <SubmissionResult result={receipt} />
            <button type="button" className={button + " mt-4"} onClick={startNewProposal}>Nova proposta</button>
          </section>
        )}
        {mode === "manual" && !receipt && <>
          <form ref={manualForm} onBlur={(event) => { if (!event.relatedTarget || !event.target.closest("[data-proposal-field]")?.contains(event.relatedTarget)) setFocusedField(""); }} onSubmit={simulateManual} className="space-y-4">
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
                    const storedValue = values[path] || "";
                    const displayValue = type === "phone" || type === "cep" ? formatContactField(storedValue) : storedValue;
                    const suggestions = focusedField === path
                      ? (fieldHistory[fieldHistoryScope(path, values)] || []).filter((item) =>
                        item !== storedValue && (choices
                          ? choices.some((choice) => (Array.isArray(choice) ? choice[0] : choice) === item)
                          : !storedValue || searchKey(item).includes(searchKey(storedValue))))
                      : [];
                    const props = {
                      onFocus: () => setFocusedField(path),
                      className: control, value: displayValue,
                      required: type === "spouse"
                        ? values["client.marital_status"] === "Casado"
                        : !["optional", "optional-date"].includes(type),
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
                      <div key={path} data-proposal-field className={type === "agency" && !isInss ? "sm:col-span-2" : ""}>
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
                            ref={type === "cpf" ? cpfInput : undefined}
                            inputMode={digits || type === "currency" || type === "cpf" ? "numeric" : type === "money" ? "decimal" : undefined}
                            pattern={type === "email" ? emailPattern : type === "phone" ? "9[0-9]{4}-[0-9]{4}" : type === "cep" ? "[0-9]{5}-[0-9]{3}" : digits ? `[0-9]{${digits}}` : undefined}
                            placeholder={({ ddd: "Ex. 81", phone: "XXXXX-XXXX", cep: "XXXXX-XXX", currency: "R$ 0,00", spouse: "Deixe em branco se não tiver cônjuge" })[type]}
                            aria-invalid={(type === "email" && emailInvalid) || (type === "cpf" && cpfInvalid) || undefined}
                            aria-describedby={type === "email" && emailInvalid ? "c6-email-error" : type === "cep" ? "c6-cep-status" : type === "cpf" && cpfInvalid ? "c6-cpf-error" : undefined}
                            onBlur={type === "email" ? () => setEmailVisited(true) : type === "cpf" ? (event) => {
                              const value = event.target.value;
                              const padded = padCustomerCpf(value);
                              if (padded !== value) change(path, padded);
                              setCpfVisited(true);
                            } : undefined}
                            onInvalid={type === "email" ? () => setEmailVisited(true) : undefined} />}
                        </label>
                        {path.endsWith(".agency_number") && (
                          <BankBranchHint bank={values[path.replace(/agency_number$/, "bank_code")] || ""} agency={storedValue} />
                        )}
                        {suggestions.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1.5" aria-label={`Valores recentes de ${label}`}>
                            {suggestions.map((item) => {
                              const option = choices?.find((choice) => Array.isArray(choice) && choice[0] === item);
                              return <button key={item} type="button"
                                className="max-w-full break-all rounded-lg bg-blue-50 px-2 py-1 text-left text-xs font-semibold text-blue-800 dark:bg-blue-950 dark:text-blue-200"
                                onClick={() => { change(path, item); setFocusedField(""); }}>
                                {option?.[1] || (digits ? formatContactField(item) : item)}
                              </button>;
                            })}
                          </div>
                        )}
                        {type === "cpf" && <>
                          <div className="mt-2"><CpfLookupButton onClick={lookupCustomer} disabled={!!busy} loading={busy === lookupStatus}>CONSULTA CPF</CpfLookupButton></div>
                          {options.length > 1 && <label className="mt-3 block text-sm font-semibold">
                            {isInss ? "Escolha o benefício (NB)" : "Escolha a matrícula"}
                            <select required className={control} value={selectedNb} onChange={(event) => selectBenefit(event.target.value)}>
                              <option value="">Selecione entre os {options.length} vínculos</option>
                              {options.map(({ numero, beneficio }) => {
                                const species = inssSpecies.find((item) => item.value === beneficio["client.professional_data.benefit_type"]);
                                return <option key={numero} value={numero}>{numero}{species ? " · " + species.label : ""}</option>;
                              })}
                            </select>
                          </label>}
                        </>}
                        {type === "cpf" && cpfInvalid && <p id="c6-cpf-error" role="alert" className="mt-1 text-sm text-red-700 dark:text-red-300">CPF inválido. Confira os 11 dígitos do CPF.</p>}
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
            {manual.result ? <SubmissionResult result={manual.result} /> :
              <button className={button + " mt-3"} disabled={!!busy || manual.selected === null}
                onClick={() => run("Enviando proposta…", async () => {
                  const result = await submit(manual);
                  finishManual(result);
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
                  setBatchProgress(null);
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
              {row.result && <SubmissionResult result={row.result} />}
              {row.proposta && !row.ofertas && !row.error && <p>Dados validados. Aguardando simulação.</p>}
              {row.error && row.id && !row.result && <button className={secondary + " mt-2"} disabled={!!busy}
                onClick={() => updateRow(row.linha, { id: null, ofertas: null, selected: null, checked: false, error: "" })}>Preparar nova simulação</button>}
            </article>
          ))}
          {(batchProgress || pending.length > 0) && (
            <div className="sticky bottom-3 z-10 space-y-2 rounded-xl bg-white/95 dark:bg-slate-900/95">
              {batchProgress && <BatchProgress progress={batchProgress} />}
              {pending.length > 0 && (
                <button className={button} disabled={!!busy} onClick={sendBatch}>
                  Confirmar envio de {pending.length} {pending.length === 1 ? "proposta" : "propostas"}
                </button>
              )}
            </div>
          )}
        </section>}
        {mode === "historico" && <C6History />}
      </>}
    </div>
  );
}
