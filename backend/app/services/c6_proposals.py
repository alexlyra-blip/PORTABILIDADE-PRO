"""Contrato do consignado C6 Marketplace, compartilhado pela digitação manual e em lote."""

import re
from datetime import date
from typing import Annotated, Literal

import httpx
from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator, model_validator

from app.services.c6_bank_service import C6BankError, C6BankService

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
UF = Annotated[str, StringConstraints(pattern=r"^(AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO)$")]
Money = Annotated[float, Field(gt=0, allow_inf_nan=False)]
YesNo = Literal["Sim", "Nao"]
Agreement = Literal["INSS", "SIAPE_SERVIDOR", "SIAPE_PENSIONISTA"]
INSS_TERMS = (108, 96, 84, 72, 60, 48, 36, 24, 12)
SIAPE_TERMS = (120, *INSS_TERMS)


def normalize_cpf(value: str) -> str:
    cpf = value.strip().replace(".", "").replace("-", "")
    if len(cpf) != 11 or not cpf.isascii() or not cpf.isdigit() or cpf == cpf[0] * 11:
        raise ValueError("CPF inválido.")
    for length in (9, 10):
        checksum = sum(int(digit) * (length + 1 - index) for index, digit in enumerate(cpf[:length]))
        if int(cpf[length]) != checksum * 10 % 11 % 10:
            raise ValueError("CPF inválido.")
    return cpf


CPF = Annotated[str, AfterValidator(normalize_cpf)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Account(Input):
    bank_code: Annotated[str, StringConstraints(pattern=r"^[0-9]{3}$")]
    agency_number: Annotated[str, StringConstraints(pattern=r"^[0-9]{1,10}$")]
    agency_digit: Annotated[str, StringConstraints(pattern=r"^[0-9Xx]$")]
    account_type: Literal[
        "ContaCorrenteIndividual", "ContaPoupancaIndividual", "ContaSalario",
        "ContaCorrenteConjunta", "ContaPoupancaConjunta", "ContaInvestimento",
    ]
    account_number: Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
    account_digit: Annotated[str, StringConstraints(pattern=r"^[0-9Xx]{1,2}$")]


class Address(Input):
    zip_code: Annotated[str, StringConstraints(pattern=r"^[0-9]{8}$")]
    street: Text
    number: Text
    neighborhood: Text
    city: Text
    federation_unit: UF


class Benefit(Input):
    receive_card_benefit: YesNo
    federation_unit: UF


class Employment(Input):
    enrollment: Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
    benefit_type: Annotated[str, StringConstraints(pattern=r"^[0-9]{2}$")] | None = None
    founder_enrollment: Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")] | None = None


class Representative(Input):
    name: Text
    tax_identifier: CPF
    tax_identifier_holder_release: YesNo
    expiration_date: date = date(2079, 12, 12)


def normalize_customer_cpf(value: str) -> str:
    digits = value.strip().replace(".", "").replace("-", "")
    if not digits.isascii() or not digits.isdigit() or len(digits) > 11:
        raise ValueError("CPF inválido.")
    return normalize_cpf(digits.zfill(11))


CustomerCPF = Annotated[str, AfterValidator(normalize_customer_cpf)]


class Customer(Input):
    tax_identifier: CustomerCPF
    name: Text
    document_type: Literal["RG", "RNE", "CTPS", "CNH", "CR", "NaoDefinido"]
    document_number: Text
    document_federation_unit: UF
    issuance_date: date
    government_agency_which_has_issued_the_document: Text
    marital_status: Literal["Solteiro", "Casado", "Desquitado", "Divorciado", "Viuvo", "Outros"]
    politically_exposed_person: YesNo
    birth_date: date
    gender: Literal["Masculino", "Feminino"]
    spouses_name: Text | None = None
    income_amount: Money
    mother_name: Text
    email: EmailStr
    mobile_phone_area_code: Annotated[str, StringConstraints(pattern=r"^[0-9]{2}$")]
    mobile_phone_number: Annotated[str, StringConstraints(pattern=r"^9[0-9]{8}$")]
    bank_data: Account | None = None
    benefit_data: Benefit | None = None
    address: Address
    professional_data: Employment
    legal_representative: Representative | None = None

    @field_validator("spouses_name", mode="before")
    @classmethod
    def blank_spouse_name(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def check_customer(self):
        if not self.birth_date <= self.issuance_date <= date.today() or self.birth_date >= date.today():
            raise ValueError("Confira as datas de nascimento e de emissão do documento.")
        if self.marital_status == "Casado" and not self.spouses_name:
            raise ValueError("Informe o nome do cônjuge.")
        return self


class Proposal(Input):
    covenant_group: Agreement
    public_agency: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]
    typist_code: Text
    tax_identifier_of_certified_agent: CPF
    operation_type: Literal["NOVA", "REFINANCIAMENTO"]
    formalization_subtype: Literal["DIGITAL_WEB", "PLUS"]
    simulation_type: Literal["POR_VALOR_SOLICITADO", "POR_VALOR_PARCELA"]
    installment_quantity: Annotated[int, Field(gt=0, le=120)]
    amount: Money
    refinancing_contracts: list[Text] = Field(default_factory=list, max_length=20)
    client: Customer
    payment: Account

    @model_validator(mode="after")
    def check_agreement(self):
        allowed_terms = INSS_TERMS if self.covenant_group == "INSS" else SIAPE_TERMS
        if self.installment_quantity not in allowed_terms:
            raise ValueError("Prazo inválido para o convênio. Use " + ", ".join(map(str, allowed_terms)) + " parcelas.")
        customer = self.client
        employment = customer.professional_data
        if self.covenant_group == "INSS":
            if not employment.benefit_type or not customer.benefit_data or not customer.bank_data:
                raise ValueError("INSS exige espécie, UF, meio de recebimento e dados bancários do benefício.")
            if customer.benefit_data.receive_card_benefit == "Nao" and self.payment != customer.bank_data:
                raise ValueError("Para benefício recebido em conta, use a conta do benefício na liberação.")
        if self.covenant_group == "SIAPE_PENSIONISTA" and not employment.founder_enrollment:
            raise ValueError("Informe a matrícula do instituidor para SIAPE pensionista.")
        if (self.operation_type == "REFINANCIAMENTO") != bool(self.refinancing_contracts):
            raise ValueError("Informe os contratos somente para refinanciamento.")
        if len(set(self.refinancing_contracts)) != len(self.refinancing_contracts):
            raise ValueError("Remova os contratos repetidos.")
        return self

    def simulation_payload(self, promoter_code: str) -> dict:
        customer = self.client.model_dump(mode="json")
        employment = self.client.professional_data
        client = {
            "tax_identifier": C6BankService.formatar_cpf(self.client.tax_identifier),
            "birth_date": customer["birth_date"],
            "income_amount": self.client.income_amount,
            "enrollment": employment.enrollment,
        }
        if employment.founder_enrollment:
            client["founder_enrollment"] = employment.founder_enrollment
        amount_key = "requested_amount" if self.simulation_type == "POR_VALOR_SOLICITADO" else "installment_amount"
        return {
            "operation_type": self.operation_type,
            "product_type_code": "0002" if self.refinancing_contracts else "0001",
            "formalization_subtype": self.formalization_subtype,
            "simulation_type": self.simulation_type,
            "promoter_code": promoter_code,
            "covenant_group": self.covenant_group,
            "public_agency": self.public_agency,
            "installment_quantity": self.installment_quantity,
            amount_key: self.amount,
            "client": client,
            **({"refinancing_contracts": self.refinancing_contracts} if self.refinancing_contracts else {}),
        }

    def inclusion_payload(self, promoter_code: str, offer: dict) -> dict:
        client = self.client.model_dump(mode="json", exclude_none=True)
        client["tax_identifier"] = C6BankService.formatar_cpf(self.client.tax_identifier)
        # The inclusion endpoint requires the key even when there is no spouse name.
        client["spouses_name"] = self.client.spouses_name or ""
        client.setdefault("bank_data", self.payment.model_dump())
        return {
            "operation_type": self.operation_type,
            "formalization_subtype": self.formalization_subtype,
            "simulation_type": self.simulation_type,
            "origin": {
                "promoter_code": promoter_code,
                "covenant_group": self.covenant_group,
                "public_agency": self.public_agency,
                "typist_code": self.typist_code,
                "tax_identifier_of_certified_agent": self.tax_identifier_of_certified_agent,
            },
            "credit_condition": offer["credit_condition"],
            "client": client,
            "payment": self.payment.model_dump(),
            **({"refinancing_contracts": self.refinancing_contracts} if self.refinancing_contracts else {}),
        }


CREDIT_FIELDS = (
    "installment_quantity", "requested_amount", "principal_amount", "installment_amount",
    "iof_amount", "client_amount", "first_due_date", "last_due_date",
    "monthly_effective_total_cost_rate", "annual_effective_total_cost_rate",
    "monthly_customer_rate", "annual_customer_rate",
)


def read_offers(data: dict | list) -> list[dict]:
    if isinstance(data, list):
        return [offer for item in data for offer in read_offers(item)]
    if not isinstance(data, dict):
        return []
    if not all(data.get(field) is not None for field in CREDIT_FIELDS):
        return [offer for value in data.values() if isinstance(value, (dict, list)) for offer in read_offers(value)]
    covenant, product = data.get("covenant", {}), data.get("product", {})
    if not isinstance(covenant, dict) or not isinstance(product, dict) or not covenant.get("code") or not product.get("code"):
        return []
    credit = {field: data[field] for field in CREDIT_FIELDS}
    for field in ("gross_amount", "net_amount", "expenses"):
        if data.get(field) is not None:
            credit[field] = data[field]
    credit["covenant_code"] = covenant["code"]
    credit["product_code"] = product["code"]
    return [{"description": covenant.get("description") or covenant["code"], "credit_condition": credit}]


class C6ProposalValidationError(C6BankError):
    def __init__(self, status_code: int, code: str | None, reasons: list[str]):
        super().__init__("O C6 recusou os dados da proposta.", status_code=status_code, code=code)
        self.reasons = reasons


def proposal_validation_error(response: httpx.Response, payload: dict) -> C6ProposalValidationError:
    try:
        data = response.json()
    except ValueError:
        data = response.text if response.headers.get("content-type", "").startswith("text/plain") else None

    def sensitive_values(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if key in {"credit_condition", "formalization_subtype", "operation_type", "simulation_type"}:
                    continue
                if isinstance(value, (dict, list)):
                    yield from sensitive_values(value)
                elif isinstance(value, str) and len(value) >= 5:
                    yield value
        elif isinstance(obj, list):
            for entry in obj:
                if isinstance(entry, str) and len(entry) >= 5:
                    yield entry
                elif isinstance(entry, (dict, list)):
                    yield from sensitive_values(entry)

    values = sorted(set(sensitive_values(payload)), key=len, reverse=True)

    def safe_message(message: str) -> str:
        message = " ".join(message.split())
        if not message or message.startswith(("<", "{", "[")):
            return ""
        for value in values:
            message = re.sub(re.escape(value), "[oculto]", message, flags=re.IGNORECASE)
        message = re.sub(r"[^\s@]+@[^\s@]+\.[^\s@]+", "[oculto]", message)
        message = re.sub(r"(?<!\w)(?:[0-9][. /()+-]?){6,}[0-9](?!\w)", "[oculto]", message)
        message = re.sub(r"\b[A-Za-z0-9_-]{35,}\b", "[oculto]", message)
        return message[:240]

    def read_details(node, depth=0, field=None):
        if depth > 4:
            return
        if isinstance(node, str):
            clean = safe_message(node)
            if clean:
                yield f"{field}: {clean}" if field else clean
        elif isinstance(node, list):
            for item in node[:8]:
                yield from read_details(item, depth + 1, field)
        elif isinstance(node, dict):
            path = node.get("field") or node.get("property") or node.get("path") or node.get("campo")
            if isinstance(path, str) and re.fullmatch(r"[a-zA-Z_.\[\]0-9]{1,80}", path) and re.search("[a-zA-Z]", path):
                field = path
            for key in ("errors", "erros", "violations", "fieldErrors", "details", "detail", "error", "message",
                        "mensagens", "mensagem", "error_description", "defaultMessage", "reason", "description", "msg", "title"):
                if key in node:
                    value = node[key]
                    if key in ("errors", "erros", "fieldErrors") and isinstance(value, dict) and not {
                        "field", "campo", "path", "message", "mensagem", "defaultMessage"
                    }.intersection(value):
                        for error_field, entry in list(value.items())[:8]:
                            if re.fullmatch(r"[a-zA-Z_.\[\]0-9]{1,80}", error_field):
                                yield from read_details(entry, depth + 1, error_field)
                    else:
                        yield from read_details(value, depth + 1, field)

    code = C6BankService._extrair_erro(response)["code"] if response.content else None
    if not code and isinstance(data, dict) and isinstance(data.get("codigo"), (str, int)):
        code = str(data["codigo"])
    reasons = list(dict.fromkeys(read_details(data)))[:3]
    return C6ProposalValidationError(response.status_code, code, reasons)


class C6ProposalService(C6BankService):
    async def request(self, method: str, path: str, media_type: str, **kwargs):
        headers = await self._headers(f"application/vnd.{media_type}+json")
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.request(method, f"{self.base_url}/marketplace/{path}", headers=headers, **kwargs)
        if not response.is_success:
            if method == "POST" and path == "proposal" and response.status_code in (400, 422):
                raise proposal_validation_error(response, kwargs.get("json") or {})
            self._raise_response_error(response, "Operação C6")
        return response.json()

    async def agencies(self, agreement: Agreement):
        data = await self.request("GET", f"covenant-companies/covenant-groups/{agreement}", "c6bank_public_agencies_v1")
        return data["public_agencies"]

    async def simulate(self, proposal: Proposal):
        data = await self.request("POST", "proposal/simulation", "c6bank_simulation_v1",
                                  json=proposal.simulation_payload(self.promoter_code))
        offers = read_offers(data)
        if not offers:
            raise C6BankError("O C6 não retornou uma condição completa para digitação.")
        return offers

    async def submit(self, proposal: Proposal, offer: dict):
        data = await self.request("POST", "proposal", "c6bank_error_data_v2",
                                  json=proposal.inclusion_payload(self.promoter_code, offer))
        number = str(data.get("proposal_number") or "")
        if not number.isascii() or not number.isdigit() or len(number) > 40:
            raise C6BankError("Resposta de inclusão sem número de proposta.")
        return number
