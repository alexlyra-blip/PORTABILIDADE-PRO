const account = [
  ["bank_code", "Código do banco"],
  ["agency_number", "Agência"],
  ["agency_digit", "Dígito da agência", "optional"],
  ["account_type", "Tipo da conta", [
    ["ContaCorrenteIndividual", "Corrente individual"],
    ["ContaPoupancaIndividual", "Poupança individual"],
    ["ContaSalario", "Salário"],
    ["ContaCorrenteConjunta", "Corrente conjunta"],
    ["ContaPoupancaConjunta", "Poupança conjunta"],
    ["ContaInvestimento", "Investimento"],
  ]],
  ["account_number", "Número da conta"],
  ["account_digit", "Dígito da conta"],
];

export const agreements = [
  ["INSS", "INSS"],
  ["SIAPE_SERVIDOR", "SIAPE · Servidor"],
  ["SIAPE_PENSIONISTA", "SIAPE · Pensionista"],
];

const uf = "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO".split(" ");
const yesNo = [["Nao", "Não"], ["Sim", "Sim"]];
export const groups = [
  ["Operação e correspondente", [
    ["covenant_group", "Convênio", agreements],
    ["public_agency", "Órgão / UPAG", "agency"],
    ["typist_code", "Código do digitador no C6"],
    ["tax_identifier_of_certified_agent", "CPF do agente certificado"],
    ["operation_type", "Operação", [["NOVA", "Margem livre"], ["REFINANCIAMENTO", "Refinanciamento"]]],
    ["formalization_subtype", "Formalização", [["DIGITAL_WEB", "Digital Web"], ["PLUS", "Plus"]]],
    ["simulation_type", "Simular por", [["POR_VALOR_SOLICITADO", "Valor solicitado"], ["POR_VALOR_PARCELA", "Valor da parcela"]]],
    ["installment_quantity", "Prazo", "term"],
    ["amount", "Valor informado (R$)", "money"],
    ["refinancing_contracts", "Contratos C6 (separe com |)", "contracts"],
  ]],
  ["Dados do cliente", [
    ["client.tax_identifier", "CPF", "cpf"],
    ["client.name", "Nome completo"],
    ["client.birth_date", "Nascimento", "date"],
    ["client.mother_name", "Nome da mãe"],
    ["client.marital_status", "Estado civil", ["Solteiro", "Casado", "Desquitado", "Divorciado", ["Viuvo", "Viúvo"], "Outros"]],
    ["client.spouses_name", "Nome do cônjuge", "spouse"],
    ["client.gender", "Sexo", ["Masculino", "Feminino"]],
    ["client.politically_exposed_person", "Pessoa politicamente exposta?", yesNo],
    ["client.document_type", "Tipo do documento", ["RG", "RNE", "CTPS", "CNH", "CR", ["NaoDefinido", "Não definido"]]],
    ["client.document_number", "Número do documento"],
    ["client.document_federation_unit", "UF de emissão", uf],
    ["client.issuance_date", "Data de emissão", "date"],
    ["client.government_agency_which_has_issued_the_document", "Órgão emissor"],
    ["client.income_amount", "Renda mensal", "currency"],
    ["client.email", "E-mail", "email"],
    ["client.mobile_phone_area_code", "DDD", "ddd"],
    ["client.mobile_phone_number", "Celular", "phone"],
  ]],
  ["Endereço", [
    ["client.address.zip_code", "CEP", "cep"],
    ["client.address.street", "Logradouro"],
    ["client.address.number", "Número"],
    ["client.address.neighborhood", "Bairro"],
    ["client.address.city", "Cidade"],
    ["client.address.federation_unit", "UF do endereço", uf],
  ]],
  ["Benefício ou matrícula", [
    ["client.professional_data.enrollment", "NB / Matrícula"],
    ["client.professional_data.founder_enrollment", "Matrícula do instituidor", "founder"],
    ["client.professional_data.benefit_type", "Espécie do benefício", "benefit"],
    ["client.benefit_data.federation_unit", "UF do benefício", uf],
    ["client.benefit_data.receive_card_benefit", "Recebe por cartão magnético?", yesNo],
  ]],
  ["Conta de recebimento do benefício", account.map(([key, ...field]) => [`client.bank_data.${key}`, ...field])],
  ["Conta para liberação", account.map(([key, ...field]) => [`payment.${key}`, ...field])],
  ["Representante legal", [
    ["client.legal_representative.name", "Nome do representante legal"],
    ["client.legal_representative.tax_identifier", "CPF do representante legal"],
    ["client.legal_representative.tax_identifier_holder_release", "É titular da conta do benefício?", yesNo],
    ["client.legal_representative.expiration_date", "Vencimento da representação", "optional-date"],
  ]],
];

export const inssTerms = [108, 96, 84, 72, 60, 48, 36, 24, 12];
export const siapeTerms = [120, ...inssTerms];

export const initial = {
  covenant_group: "INSS",
  public_agency: "000001",
  installment_quantity: String(inssTerms[0]),
  operation_type: "NOVA",
  formalization_subtype: "DIGITAL_WEB",
  simulation_type: "POR_VALOR_SOLICITADO",
};

export function toProposal(values, fields) {
  const proposal = {};
  for (const [path, , type] of fields.flatMap(([, group]) => group)) {
    const value = values[path]?.trim();
    if (!value) continue;
    const keys = path.split(".");
    const field = keys.pop();
    let target = proposal;
    for (const key of keys) target = target[key] ||= {};
    target[field] = type === "contracts" ? value.split("|").map((item) => item.trim())
      : type === "currency" ? value.replace(/\D/g, "") / 100
      : type === "money" ? value.includes(",") ? value.replaceAll(".", "").replace(",", ".") : value
      : value;
  }
  if (proposal.covenant_group === "INSS" && proposal.client?.benefit_data?.receive_card_benefit === "Nao") {
    proposal.payment = proposal.client.bank_data;
  }
  return proposal;
}


export function padCustomerCpf(value) {
  const digits = value.trim().replace(/[.-]/g, "");
  return /^[0-9]{1,11}$/.test(digits) ? digits.padStart(11, "0") : value;
}

export function isValidCustomerCpf(value) {
  const digits = padCustomerCpf(value);
  if (!/^[0-9]{11}$/.test(digits) || /^([0-9])\1{10}$/.test(digits)) return false;
  return [9, 10].every((length) => {
    const sum = Array.from(digits.slice(0, length))
      .reduce((total, digit, index) => total + Number(digit) * (length + 1 - index), 0);
    return Number(digits[length]) === sum * 10 % 11 % 10;
  });
}


export function formatContactField(digits) {
  return digits.length > 5 ? `${digits.slice(0, 5)}-${digits.slice(5)}` : digits;
}
