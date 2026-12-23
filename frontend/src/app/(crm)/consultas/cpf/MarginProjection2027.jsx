"use client";

import { useState } from "react";
import { api } from "@/utils/api";
import { Icons } from "@/components/Icons";

const endpoint = "/admin/margin-projection-2027";
const formatBRL = (value) => new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" }).format(value);
const percent = (value) => new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 }).format(value) + "%";
const signed = (value) => (value > 0 ? "+ " : "") + formatBRL(value);

export function MarginProjectionSettings({ config, onSaved, toast }) {
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  if (!config) return null;
  const fields = [
    ["salario_minimo_atual", "Salário mínimo atual (R$)"],
    ["salario_minimo_projetado", "Salário mínimo 2027 (R$)"],
    ["reajuste_acima_minimo", "Reajuste acima do mínimo (%)"],
    ["percentual_emprestimo", "Empréstimos INSS (%)"],
    ["percentual_emprestimo_loas", "Empréstimos BPC/LOAS (%)"],
    ["percentual_rmc", "Cartão RMC (%)"],
    ["percentual_rcc", "Cartão RCC (%)"],
  ];
  const save = async (event) => {
    event.preventDefault();
    setSaving(true);
    try {
      const payload = { ...draft };
      for (const [key] of fields) payload[key] = Number(draft[key]);
      const result = await api.post(endpoint, payload);
      onSaved(result);
      setDraft(null);
      toast.success("Parâmetros da projeção 2027 salvos.");
    } catch {
      toast.error("Não foi possível salvar. Confira os valores e tente novamente.");
    } finally {
      setSaving(false);
    }
  };
  return (
    <section className="bg-white rounded-[2rem] border border-slate-100 shadow-sm p-5 md:p-6 print:hidden">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-black text-slate-800 uppercase tracking-tight">Configuração da projeção 2027</h3>
          <p className="text-xs text-slate-500 mt-1">
            {config.ativo ? formatBRL(config.salario_minimo_projetado) + " · " + percent(config.reajuste_acima_minimo) + " acima do mínimo" : "Projeção desativada"}
          </p>
        </div>
        <button type="button" onClick={() => setDraft(draft ? null : { ...config })} className="px-4 py-2.5 rounded-xl bg-slate-900 hover:bg-slate-700 text-white text-xs font-black uppercase">
          {draft ? "Fechar" : "Configurar reajuste"}
        </button>
      </div>
      {draft && (
        <form onSubmit={save} className="mt-4 space-y-4">
          <label className="flex items-center gap-2 text-sm text-slate-700 font-bold">
            <input type="checkbox" checked={draft.ativo} onChange={e => setDraft({ ...draft, ativo: e.target.checked })} />
            Exibir projeção na Consulta CPF
          </label>
          <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {fields.map(([key, label]) => (
              <label key={key} className="text-xs font-bold text-slate-600">
                {label}
                <input type="number" required min={0} step="0.01" value={draft[key]} onChange={e => setDraft({ ...draft, [key]: e.target.value })} className="mt-1 w-full rounded-xl border border-slate-200 p-2.5 bg-slate-50 text-sm font-bold" />
              </label>
            ))}
          </div>
          <p className="text-xs text-slate-500">Altere somente os parâmetros da projeção. Desative-a quando os salários reajustados já estiverem disponíveis no provedor para evitar duplicidade.</p>
          <button type="submit" disabled={saving} className="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-xs font-black uppercase">
            {saving ? "Salvando..." : "Salvar projeção"}
          </button>
        </form>
      )}
    </section>
  );
}

const shades = {
  neutral: "bg-slate-50 border-slate-100 text-slate-800",
  blue: "bg-blue-50/60 border-blue-100 text-blue-700",
  amber: "bg-amber-50/60 border-amber-100 text-amber-700",
  green: "bg-emerald-50/60 border-emerald-100 text-emerald-700",
  red: "bg-red-50/60 border-red-100 text-red-700",
  featured: "bg-emerald-100/60 border-emerald-200 text-emerald-800",
};

function Metric({ label, value, detail, tone = "neutral", highlight = false }) {
  return (
    <div className={"rounded-2xl border p-4 min-w-0 " + shades[tone]}>
      <p className="text-[10px] font-black uppercase tracking-wider leading-tight">{label}</p>
      <p className={(highlight ? "text-xl" : "text-base") + " mt-1 font-black tabular-nums break-words"}>{value}</p>
      {detail && <p className="text-[10px] font-bold mt-1">{detail}</p>}
    </div>
  );
}

export default function MarginProjection2027({ projection }) {
  if (!projection) return null;
  const p = projection;
  return (
    <section aria-label="Resumo financeiro projeção 2027" className="bg-white rounded-[2.5rem] shadow-xl border border-emerald-100 p-6 md:p-7 print-no-break">
      <div className="flex flex-wrap items-center gap-3 mb-5">
        <div className="w-10 h-10 shrink-0 rounded-xl bg-emerald-50 text-emerald-600 flex items-center justify-center border border-emerald-100">
          <Icons.TrendingUp size={20} />
        </div>
        <div className="flex-1">
          <h3 className="text-lg font-black text-slate-800 uppercase tracking-tight">Resumo Financeiro 2027</h3>
          <p className="text-[10px] font-bold text-slate-500 uppercase tracking-widest">Projeção de reajuste salarial e margens</p>
        </div>
        <span className="px-3 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-100 text-[10px] font-black uppercase">Estimativa</span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        <Metric label="Novo salário base" value={formatBRL(p.salary)} detail={signed(p.salaryIncrease) + " (" + percent(p.salaryRaisePercent) + ")"} />
        <Metric label={"Total consignável " + percent(p.totalPercent)} value={formatBRL(p.totalLimit)} tone="blue" />
        <Metric label={"Empréstimos " + percent(p.loanPercent)} value={formatBRL(p.loanLimit)} tone="blue" />
        <Metric label="Total comprometido atual" value={formatBRL(p.committed)} tone="amber" />
        <Metric label="Margem livre atual" value={formatBRL(p.currentFree)} tone={p.currentFree < 0 ? "red" : "neutral"} />
        <Metric label="Margem de aumento" value={signed(p.loanIncrease)} tone={p.loanIncrease < 0 ? "red" : "green"} />
        <Metric label="Nova margem livre" value={formatBRL(p.free)} tone={p.free < 0 ? "red" : "featured"} highlight />
        <Metric label="Valor liberado aprox." value={formatBRL(p.released)} detail={[p.reason, p.term > 0 ? "Prazo " + p.term + "x" : !p.reason ? "Coeficiente atual do sistema" : ""].filter(Boolean).join(" · ")} tone="featured" highlight />
      </div>
      <div className="grid sm:grid-cols-2 gap-3 mt-3">
        <Metric label={"Cartão consignado RMC " + percent(p.rmcPercent)} value={formatBRL(p.rmcLimit)} detail={"Aumento do limite: " + signed(p.rmcIncrease)} tone="blue" />
        <Metric label={"Cartão benefício RCC " + percent(p.rccPercent)} value={formatBRL(p.rccLimit)} detail={"Aumento do limite: " + signed(p.rccIncrease)} tone="blue" />
      </div>
      <p className="text-[11px] text-slate-500 mt-4">Estimativa sujeita à confirmação do reajuste e das regras de crédito. Os limites dos cartões não compõem a margem livre de empréstimos.</p>
    </section>
  );
}
