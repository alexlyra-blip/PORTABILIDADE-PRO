from app.utils.multicorban_address import normalize_cep, residential_address


def test_cep_formats():
    for raw in ("01001-000", "01001000", "01.001-000", 1001000, 1001000.0, "1001000.0"):
        assert normalize_cep(raw) == "01001000"
    for raw in ("00000-000", "123456789", "CEP 12345678", 1234567.5, "", None):
        assert normalize_cep(raw) == ""


def test_only_residential_postcode_from_current_record():
    raw = {"CEP": "55555-100", "DadosBancarios": {"CEP": "11111-111"}}
    assert residential_address(raw, {"Endereco": {"cep": "50700-010"}})["CEP"] == "50700010"
    assert residential_address(raw, {"Endereco": "Rua A"})["CEP"] == "55555100"
    assert residential_address({"DadosBancarios": raw["DadosBancarios"]}, {})["CEP"] == ""
