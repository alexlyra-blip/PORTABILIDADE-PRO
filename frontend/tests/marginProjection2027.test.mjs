import test from "node:test";
import assert from "node:assert/strict";
import { projectMargin2027 } from "../src/app/(crm)/consultas/cpf/marginProjection2027.mjs";

const config = {
  ativo: true, salario_minimo_atual: 1621, salario_minimo_projetado: 1743,
  reajuste_acima_minimo: 5.36, percentual_emprestimo: 35,
  percentual_emprestimo_loas: 30, percentual_rmc: 5, percentual_rcc: 5,
};
const benefit = (changes = {}, client = {}, info = {}) => ({
  convenio: "INSS",
  cliente: { idade: 65, especie: "41", ...client },
  beneficio: { situacao: "ATIVO", ...info },
  margens: { salario: 1621, margem_emprestimo: 567.35, margem_livre: 36.05,
    total_comprometido: 693.4, margem_rmc: 81.05, margem_rcc: 81.05,
    coeficiente_utilizado: 0.02263, ...changes },
});
const project = (b = benefit(), c = config) => projectMargin2027(b, c, "INSS");

test("approved example: salary floor, loan and card limits, existing commitments", () => {
  const p = project();
  assert.equal(p.salary, 1743);
  assert.equal(p.salaryIncrease, 122);
  assert.equal(p.totalLimit, 784.35);
  assert.equal(p.loanLimit, 610.05);
  assert.equal(p.committed, 693.4);
  assert.equal(p.loanIncrease, 42.7);
  assert.equal(p.free, 78.75);
  assert.equal(p.released, 3479.89);
  assert.equal(p.rmcIncrease, 6.1);
  assert.equal(p.rccIncrease, 6.1);
  assert.equal(p.rmcLimit, 87.15);
  assert.equal(p.rccLimit, 87.15);
});
test("fully committed loans", () => {
  const p = project(benefit({ margem_livre: 0 }));
  assert.equal(p.free, 42.7);
  assert.equal(p.released, 1886.88);
});
test("5.36% above minimum", () => {
  const p = project(benefit({ salario: 2000, margem_emprestimo: 700, margem_rmc: 100, margem_rcc: 100, margem_livre: 50 }));
  assert.equal(p.salary, 2107.2);
  assert.equal(p.loanIncrease, 37.52);
  assert.equal(p.free, 87.52);
  assert.equal(p.totalLimit, 948.24);
  assert.equal(p.rmcLimit, 105.36);
});
test("negative margin is compensated before release", () => {
  const p = project(benefit({ margem_livre: -60 }));
  assert.equal(p.free, -17.3);
  assert.equal(p.released, 0);
  const q = project(benefit({ margem_livre: -20 }));
  assert.equal(q.free, 22.7);
  assert.equal(q.released, 1003.09);
});
test("cards never reduce the loan margin", () => {
  assert.equal(project(benefit({ total_comprometido: 531.3 })).free, 78.75);
});
test("BPC/LOAS keeps the 30% loan and 40% total limits", () => {
  const p = project(benefit({ margem_emprestimo: 486.3, margem_livre: 0 }, { especie: "87 - BPC" }));
  assert.equal(p.loanPercent, 30);
  assert.equal(p.totalPercent, 40);
  assert.equal(p.loanIncrease, 36.6);
  assert.equal(p.totalLimit, 697.2);
});
test("minimum installment and gross amount", () => {
  assert.equal(project(benefit({ margem_livre: -30 })).released, 0);
  assert.equal(project(benefit({ margem_livre: -27.7 })).released, 0);
});
test("age and backend reduced term apply with existing coefficient", () => {
  const p = project(benefit({ coeficiente_utilizado: 0.03980, prazo_margem: 36 }, { idade: 77 }));
  assert.equal(p.term, 36);
  assert.equal(p.released, 1978.64);
  assert.equal(project(benefit({}, { idade: 78 })).released, 0);
  assert.equal(project(benefit({}, { idade: 76 })).released, 0);
  assert.equal(project(benefit({}, { idade: 0 })).released, 0);
});
test("blocked or non-consignable active benefits retain estimate and warning", () => {
  for (const info of [{ bloqueado: true }, { bloqueio_emprestimo: "Sim" }, { especie_consignavel: "NÃO" }]) {
    const p = project(benefit({}, {}, info));
    assert.equal(p.released, 3479.89);
    assert.match(p.reason, /Restrição informada/);
  }
});
test("inactive benefits still have no release estimate", () => {
  for (const situacao of ["CESSADO", "INATIVO", "EXCLUÍDO", "SUSPENSO"]) {
    assert.equal(project(benefit({}, {}, { situacao })).released, 0);
  }
});
test("reported scenario: R$ 0.08 current margin + R$ 42.70 increase", () => {
  const p = project(benefit({ margem_livre: 0.08, total_comprometido: 729.37, coeficiente_utilizado: 0.02254 }, {}, { bloqueado: true }));
  assert.equal(p.free, 42.78);
  assert.equal(p.released, 1897.96);
  assert.match(p.reason, /Restrição informada/);
});
test("projected value follows the coefficient returned for the selected benefit", () => {
  const first = project(benefit({ margem_livre: 0.08, coeficiente_utilizado: 0.02254 }));
  const second = project(benefit({ margem_livre: 0.08, coeficiente_utilizado: 0.02300 }));
  assert.equal(first.released, 1897.96);
  assert.equal(second.released, 1860);
  assert.equal(project(benefit({ margem_livre: -60 }, {}, { bloqueado: true })).released, 0);
});
test("missing coefficient or financial data are not fabricated", () => {
  assert.equal(project(benefit({ coeficiente_utilizado: 0 })).released, 0);
  assert.equal(project(benefit({ margem_livre: null })), null);
  assert.equal(project(benefit({ salario: 1000 })), null);
});
test("projection is isolated from other agreements and can be disabled", () => {
  for (const convenio of ["SIAPE", "GOVERNO", "CLT PRIVADO", "CNPJ"]) {
    assert.equal(project({ ...benefit(), convenio }), null);
  }
  assert.equal(project(benefit(), { ...config, ativo: false }), null);
});
test("parameters are configurable and benefit results are independent", () => {
  const a = benefit();
  const b = benefit({ margem_livre: 0 });
  assert.equal(project(a, { ...config, salario_minimo_projetado: 1700 }).salary, 1700);
  assert.equal(project(a).free, 78.75);
  assert.equal(project(b).free, 42.7);
  assert.equal(a.margens.salario, 1621);
});
test("above minimum uses the requested percentage even near the floor", () => {
  assert.equal(project(benefit({ salario: 1650, margem_emprestimo: 577.5 })).salary, 1738.44);
});
