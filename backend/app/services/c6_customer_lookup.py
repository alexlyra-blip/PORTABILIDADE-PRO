"""Project MultiCorban records onto editable C6 proposal fields."""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.services.consultas.margin_rules import is_active_record
from app.utils.multicorban_address import residential_address
from app.utils.bank_catalog import resolve_bank_info


def field(record, *keys):
    for key in keys:
        value = record.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def iso_date(value):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value[:10], fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def mobile(values):
    for entry in values:
        if isinstance(entry, dict):
            number = re.sub(r"\D", "", field(entry, "Numero", "Telefone", "numero", "telefone"))
            entry = field(entry, "DDD", "ddd") + number if len(number) == 9 else number
        for part in re.split(r"[/;,|]", str(entry or "")):
            match = re.fullmatch(r"(?:55)?([1-9]\d)(9\d{8})", re.sub(r"\D", "", part))
            if match:
                return match.groups()
    return "", ""


def proposal_options(payload, cpf, convenio):
    records = payload.get("value", [payload]) if isinstance(payload, dict) else payload
    options = {}
    inss = convenio == "INSS"
    for raw in records or []:
        if not isinstance(raw, dict):
            continue
        person = raw.get("Beneficiario" if inss else "Cadastro") or raw
        if not isinstance(person, dict):
            continue
        document = field(person, "CPF", "Cpf") or field(raw, "CPF")
        if document and re.sub(r"\D", "", document).zfill(11) != cpf:
            continue
        nb = field(person, "Beneficio" if inss else "Matricula") or field(raw, "Beneficio" if inss else "Matricula")
        if not nb or nb in options or (inss and not is_active_record(person)):
            continue
        address = residential_address(raw, person)
        bank = person.get("DadosBancarios") or raw.get("DadosBancarios") or {}
        finance = person.get("ResumoFinanceiro") or raw.get("ResumoFinanceiro") or {}
        bank = bank if isinstance(bank, dict) else {}
        finance = finance if isinstance(finance, dict) else {}
        phones = []
        for source in (person, raw):
            for key in ("Telefone", "Telefones", "TELEFONES", "TELEFONE", "Celular"):
                value = source.get(key)
                phones.extend(value if isinstance(value, list) else [value])
        ddd, phone = mobile(phones)
        rg = field(person, "RG", "Rg") or field(raw, "RG")
        customer = {
            "name": field(person, "Nome", "NOME"),
            "birth_date": iso_date(field(person, "DataNascimento", "DATA_NASCIMENTO")),
            "mother_name": field(person, "NomeMae", "NomeDaMae", "Mae", "Filiacao", "NOME_MAE"),
            "gender": {"M": "Masculino", "F": "Feminino", "MASCULINO": "Masculino", "FEMININO": "Feminino"}.get(field(person, "Sexo").upper()),
            "document_type": "RG" if rg else "",
            "document_number": rg,
            "document_federation_unit": field(person, "UFRG", "UFEmissao").upper(),
            "issuance_date": iso_date(field(person, "DataEmissao", "DataEmissaoRG")),
            "government_agency_which_has_issued_the_document": field(person, "OrgaoEmissor", "OrgaoEmissorRG"),
            "marital_status": {"solteiro": "Solteiro", "casado": "Casado", "desquitado": "Desquitado",
                               "divorciado": "Divorciado", "viúvo": "Viuvo", "viuvo": "Viuvo"}.get(
                                   re.sub("a$", "o", field(person, "EstadoCivil").lower())),
            "spouses_name": field(person, "NomeConjuge"),
            "email": field(person, "Email", "EMAIL"),
            "mobile_phone_area_code": ddd, "mobile_phone_number": phone,
            "address.zip_code": address["CEP"],
            "address.street": field(address, "Logradouro", "Endereco"),
            "address.number": field(address, "Numero", "NumeroEndereco"),
            "address.neighborhood": field(address, "Bairro"),
            "address.city": field(address, "Municipio", "Cidade"),
            "address.federation_unit": field(address, "UF").upper(),
        }
        details = {"client.professional_data.enrollment": nb}
        if inss:
            species = re.match(r"\d+", field(person, "Especie"))
            details.update({
                "client.professional_data.benefit_type": species.group().zfill(2) if species else "",
                "client.benefit_data.federation_unit": field(person, "UFBeneficio", "UF").upper(),
                "client.benefit_data.receive_card_benefit": {"1": "Sim", "2": "Nao", "CARTÃO MAGNÉTICO": "Sim", "CONTA CORRENTE": "Nao"}.get(field(bank, "MeioPagamento").upper()),
            })
        salary = field(finance, "ValorBeneficio", "Bruto") or field(person, "ValorBeneficio", "Renda")
        if "," in salary:
            salary = salary.replace(".", "").replace(",", ".")
        try:
            income = Decimal(salary)
            if income.is_finite() and income > 0:
                details["client.income_amount"] = str(income)
        except InvalidOperation:
            pass
        prefix = "client.bank_data." if inss else "payment."
        bank_code, _ = resolve_bank_info(field(bank, "Banco"), field(bank, "NomeBanco", "Banco"))
        if re.fullmatch(r"\d{1,3}", bank_code or ""):
            details[prefix + "bank_code"] = bank_code.zfill(3)
        for key, value, digit in (
            ("agency", field(bank, "Agencia"), field(bank, "DigitoAgencia")),
            ("account", field(bank, "ContaPagto", "NumConta", "Conta"), field(bank, "DigitoConta")),
        ):
            number, separator, suffix = value.partition("-")
            if key == "account" and not digit and not separator and re.fullmatch(r"\d{2,}|\d+[Xx]", number):
                number, suffix = number[:-1], number[-1]
            details[prefix + key + "_number"] = number.strip()
            details[prefix + key + "_digit"] = digit or suffix.strip()
        options[nb] = {
            "numero": nb,
            "cliente": {"client." + k: v for k, v in customer.items() if v},
            "beneficio": {k: v for k, v in details.items() if v},
        }
    return list(options.values())
