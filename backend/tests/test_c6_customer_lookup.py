from app.services.c6_customer_lookup import proposal_options


def test_inss_options_are_distinct_and_belong_to_requested_customer():
    cpf = "12345678901"

    def record(nb, account, **attrs):
        return {"Beneficiario": {"CPF": cpf, "Beneficio": nb, "RG": "1234", **attrs},
                "Telefone": [{"DDD": "81", "Numero": "999991234"}],
                "DadosBancarios": {"ContaPagto": account}}

    options = proposal_options({"value": [
        record("00001", "001-2"), record("00002", "002-3"), record("00001", "duplicate"),
        record("00003", "", Situacao="CESSADO"), record("00004", "", CPF="99999999999")
    ]}, cpf, "INSS")
    assert [o["numero"] for o in options] == ["00001", "00002"]
    assert options[0]["cliente"]["client.document_number"] == "1234"
    assert options[0]["cliente"]["client.mobile_phone_area_code"] == "81"
    assert options[1]["beneficio"]["client.bank_data.account_number"] == "002"
    assert options[1]["beneficio"]["client.bank_data.account_digit"] == "3"
    assert "client.benefit_data.receive_card_benefit" not in options[0]["beneficio"]


def test_siape_nested_fields_and_unavailable_bank_digit():
    result, = proposal_options({"Cadastro": {
        "Matricula": "000540", "Endereco": {"Logradouro": "Rua A", "CEP": "01000-000"},
        "ResumoFinanceiro": {"Bruto": "2.300,45"}, "DadosBancarios": {"NumConta": "01234"}
    }}, "12345678901", "SIAPE")
    assert result["numero"] == "000540"
    assert result["cliente"]["client.address.zip_code"] == "01000000"
    assert result["beneficio"]["client.income_amount"] == "2300.45"
    assert result["beneficio"]["payment.account_number"] == "01234"
    assert "payment.account_digit" not in result["beneficio"]
