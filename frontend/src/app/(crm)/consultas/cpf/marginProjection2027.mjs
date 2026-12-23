// Values are calculated in integer cents; percentages are basis points.
const cents = (value) => {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return null;
  return Math.round(Number(value) * 100);
};
const brl = (value) => value / 100;
const limit = (salary, percent) => Math.floor(salary * percent / 10000);
const normalized = (v) => String(v ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().trim();
const isInactiveBenefit = (benefit) => /INATIV|CESSAD|EXCLUID|SUSPENS|CANCEL/.test(normalized(benefit?.beneficio?.situacao));
const isLoanBlocked = (benefit) => {
  const info = benefit?.beneficio || {};
  return info.bloqueado === true
    || normalized(info.bloqueio_emprestimo).includes("SIM")
    || normalized(info.especie_consignavel) === "NAO";
};

export function projectMargin2027(benefit, config, convenio) {
  if (!benefit || !config?.ativo || String(benefit.convenio || convenio).trim().toUpperCase() !== "INSS") return null;
  const m = benefit.margens || {};
  const client = benefit.cliente || {};
  const salary = cents(m.salario ?? client.salario);
  const base = cents(config.salario_minimo_atual);
  const floor = cents(config.salario_minimo_projetado);
  const raise = cents(config.reajuste_acima_minimo);
  const species = String(client.especie || benefit.beneficio?.especie || "").match(/\d+/)?.[0];
  const isLoas = [87, 88].includes(Number(species));
  const loanRate = cents(isLoas ? config.percentual_emprestimo_loas : config.percentual_emprestimo);
  const rmcRate = cents(config.percentual_rmc);
  const rccRate = cents(config.percentual_rcc);
  const currentLimit = cents(m.margem_emprestimo);
  const currentFree = cents(m.margem_livre ?? client.margem_livre);
  const committed = cents(m.total_comprometido);
  const currentRmc = cents(m.margem_rmc);
  const currentRcc = cents(m.margem_rcc);

  if ([salary, base, floor, raise, loanRate, rmcRate, rccRate, currentLimit, currentFree, committed, currentRmc, currentRcc].some(v => v === null)
    || base <= 0 || floor < base || salary < base || currentLimit <= 0
    || committed < 0 || currentRmc < 0 || currentRcc < 0) return null;

  // Above the current minimum, apply the configured percentage literally.
  // Below the minimum, do not assume eligibility for the salary floor.
  const projectedSalary = salary === base ? floor : Math.round(salary * (10000 + raise) / 10000);
  const projectedLoan = limit(projectedSalary, loanRate);
  const projectedRmc = limit(projectedSalary, rmcRate);
  const projectedRcc = limit(projectedSalary, rccRate);
  const projectedTotal = limit(projectedSalary, loanRate + rmcRate + rccRate);
  const increase = projectedLoan - currentLimit;
  // Keep negative margin: the increase first compensates existing overcommitment.
  const free = currentFree + increase;

  // Use the coefficient actually returned by the backend for the selected benefit.
  const age = Number(client.idade);
  const coefficient = Number(m.coeficiente_utilizado ?? client.coeficiente_utilizado);
  const term = Number(m.prazo_margem ?? client.prazo_margem ?? 0);
  const minimumContract = Math.max(100000, cents(m.valor_minimo_contrato_margem ?? client.valor_minimo_contrato_margem) || 0);
  let released = 0;
  let reason = "";
  if (isInactiveBenefit(benefit)) reason = "Benefício inativo";
  else if (free < 1500) reason = "Margem inferior a R$ 15,00";
  else if (!Number.isInteger(age) || age <= 0) reason = "Idade não informada";
  else if (age > 77) reason = "Idade fora da regra de margem livre";
  else if (!Number.isFinite(coefficient) || coefficient <= 0 || (age >= 72 && term <= 0)) reason = "Coeficiente ou prazo indisponível";
  else {
    const estimate = Math.round(free / coefficient);
    if (estimate < minimumContract) reason = "Valor inferior ao mínimo de contratação";
    else {
      released = estimate;
      // This is a financial projection, not a credit approval. Like the current
      // summary, use the daily (or age-specific) coefficient even when the
      // provider flags a restriction; keep the restriction visible as a warning.
      if (isLoanBlocked(benefit)) reason = "Restrição informada pelo provedor; estimativa não garante contratação";
    }
  }

  return {
    salary: brl(projectedSalary), salaryIncrease: brl(projectedSalary - salary),
    salaryRaisePercent: (projectedSalary - salary) / salary * 100,
    totalLimit: brl(projectedTotal), totalPercent: (loanRate + rmcRate + rccRate) / 100,
    loanLimit: brl(projectedLoan), loanPercent: loanRate / 100,
    committed: brl(committed), currentFree: brl(currentFree), loanIncrease: brl(increase),
    free: brl(free), released: brl(released), reason, term: released > 0 ? term : 0,
    rmcLimit: brl(projectedRmc), rccLimit: brl(projectedRcc),
    rmcIncrease: brl(projectedRmc - currentRmc), rccIncrease: brl(projectedRcc - currentRcc),
    rmcPercent: rmcRate / 100, rccPercent: rccRate / 100,
  };
}
