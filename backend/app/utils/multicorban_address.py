"""Endereço residencial de um único registro da Multicorban."""
import re


def normalize_cep(value):
    if type(value) is int or (type(value) is float and value.is_integer()):
        number = int(value)
        return f"{number:08d}" if 0 < number <= 99999999 else ""
    text = str(value or "").strip()
    decimal_integer = re.fullmatch(r"([0-9]{1,8})\.0+", text)
    if decimal_integer:
        return normalize_cep(int(decimal_integer.group(1)))
    if not re.fullmatch(r"[0-9]{2}\.?[0-9]{3}-?[0-9]{3}", text):
        return ""
    digits = text.replace(".", "").replace("-", "")
    return digits if digits != "00000000" else ""


def residential_address(raw, person):
    def lower(record):
        return {str(k).lower(): v for k, v in record.items()} if isinstance(record, dict) else {}

    person, raw = lower(person), lower(raw)
    nested = person.get("endereco") or raw.get("endereco")
    sources = [lower(nested), person, raw]

    def get(*names):
        for source in sources:
            for name in names:
                value = source.get(name)
                if isinstance(value, (str, int, float)) and str(value).strip():
                    return value
        return ""

    return {
        "Logradouro": get("logradouro", "endereco"),
        "Numero": get("numeroendereco", "numero"),
        "Bairro": get("bairro"),
        "Cidade": get("municipio", "cidade"),
        "UF": get("ufendereco", "uf"),
        "CEP": normalize_cep(get("cep", "cependereco", "cep_residencial")),
    }
