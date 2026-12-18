"use client";

import { useEffect, useState } from "react";
import { api } from "@/utils/api";

export default function BankBranchHint({ bank, agency }) {
  const [result, setResult] = useState(null);
  const validBank = /^[0-9]{3}$/.test(bank);
  const validAgency = /^[0-9]{1,10}$/.test(agency);
  const endpoint = validBank
    ? `/c6/propostas/agencia-bancaria/${bank}${validAgency ? `?agency=${agency}` : ""}`
    : "";

  useEffect(() => {
    if (!endpoint) return;
    let active = true;
    const timer = setTimeout(async () => {
      try {
        const data = await api.get(endpoint);
        if (active) setResult({ endpoint, data });
      } catch {
        if (active) setResult({ endpoint, data: { indisponivel: true } });
      }
    }, 400);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [endpoint]);

  if (!endpoint) return null;
  const data = result?.endpoint === endpoint ? result.data : null;
  return (
    <p role="status" className="mt-1 text-xs font-medium text-slate-600 dark:text-slate-300">
      {!data ? "Consultando dados bancários…" : [
        data.banco,
        data.local || (data.indisponivel ? "Consulta temporariamente indisponível" : validAgency ? "Agência não localizada" : ""),
      ].filter(Boolean).join(" · ") || "Banco não localizado"}
    </p>
  );
}
