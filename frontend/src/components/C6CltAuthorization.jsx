"use client";

import { useEffect, useState } from "react";
import { api } from "@/utils/api";

const statuses = {
  awaiting_authorization: "Aguardando autorização do cliente",
  AGUARDANDO_AUTORIZACAO: "Aguardando autorização do cliente",
  AUTORIZADO: "Consulta autorizada pelo cliente",
  NAO_AUTORIZADO: "Autorização recusada ou expirada",
};
const control = "mt-1 w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700";
const button = "rounded-lg border border-slate-300 px-4 py-2 font-semibold dark:border-slate-700 disabled:opacity-50";

export default function C6CltAuthorization({ cpf, nome, telefone }) {
  const [enabled, setEnabled] = useState(false);
  const [birthDate, setBirthDate] = useState("");
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const cpfDigits = cpf.replace(/\D/g, "");
  const activeResult = result?.cpf === cpfDigits ? result : null;

  useEffect(() => {
    api.get("/c6/disponibilidade").then((response) => setEnabled(response.ativo)).catch(() => {});
  }, []);

  useEffect(() => {
    setBirthDate("");
    setResult(null);
    setError("");
    setCopied(false);
  }, [cpfDigits]);

  if (!enabled) return null;

  async function request(statusOnly) {
    setBusy(true);
    setError("");
    setCopied(false);
    try {
      const data = await api.post(statusOnly ? "/c6/clt/autorizacao/status" : "/c6/clt/autorizacao",
        statusOnly ? { cpf: cpfDigits } : { cpf: cpfDigits, nome, telefone: telefone || null, data_nascimento: birthDate });
      setResult((previous) => ({
        ...(statusOnly && previous?.cpf === cpfDigits ? previous : {}),
        ...data, cpf: cpfDigits,
      }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="relative mb-6 rounded-2xl border border-slate-200 bg-white p-5 dark:border-white/10 dark:bg-slate-900">
      <h2 className="text-lg font-bold">C6 Bank · Autorização CLT</h2>
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">Use o CPF, nome e celular dos dados do cliente abaixo. Envie o link para o cliente autorizar a consulta.</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); request(false); }}>
        <label className="text-sm font-semibold">Data de nascimento
          <input className={control} type="date" required value={birthDate} disabled={busy}
            onChange={(event) => setBirthDate(event.target.value)} />
        </label>
        <button className={button} type="submit" disabled={busy || cpfDigits.length !== 11 || !nome.trim()}>Gerar link C6</button>
        <button className={button} type="button" disabled={busy || cpfDigits.length !== 11}
          onClick={() => request(true)}>Consultar status C6</button>
      </form>
      {busy && <p role="status" className="mt-3">Consultando o C6…</p>}
      {error && <p role="alert" className="mt-3 text-red-700 dark:text-red-300">{error}</p>}
      {activeResult && (
        <div className="mt-3 space-y-2" aria-live="polite">
          <p className="font-semibold">{statuses[activeResult.status] || activeResult.status || "Status indisponível"}</p>
          {activeResult.observacao && <p>{activeResult.observacao}</p>}
          {activeResult.authorization_url && ["awaiting_authorization", "AGUARDANDO_AUTORIZACAO"].includes(activeResult.status) && <>
            {activeResult.data_expiracao && <p>Validade informada pelo C6 · {activeResult.data_expiracao.split("-").reverse().join("/")}</p>}
            <div className="flex flex-wrap gap-2">
              <a className={button} href={activeResult.authorization_url} target="_blank" rel="noreferrer">Abrir autorização</a>
              <button className={button} type="button" onClick={async () => {
                try { await navigator.clipboard.writeText(activeResult.authorization_url); setCopied(true); }
                catch { setError("Não foi possível copiar. Use o botão Abrir autorização."); }
              }}>{copied ? "Link copiado" : "Copiar link"}</button>
            </div>
          </>}
        </div>
      )}
    </section>
  );
}
