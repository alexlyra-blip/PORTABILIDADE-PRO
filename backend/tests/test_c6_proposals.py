import os
from base64 import urlsafe_b64encode
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from secrets import token_bytes, token_urlsafe
from uuid import uuid4
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///c6-tests.db")

from app.database import get_db
from app.models.sqlalchemy_models import C6Proposal, C6ProposalTracking
from app.routers import c6
from app.routers.deps import get_current_user
from app.services.c6_proposals import C6ProposalService, Proposal, proposal_validation_error, read_offers


def sample():
    account = {
        "bank_code": "033", "agency_number": "0001", "agency_digit": "0", "account_type": "ContaCorrenteIndividual",
        "account_number": "000123", "account_digit": "0",
    }
    return {
        "covenant_group": "INSS", "public_agency": "000001", "typist_code": "000100",
        "tax_identifier_of_certified_agent": "111.444.777-35",
        "operation_type": "NOVA", "formalization_subtype": "DIGITAL_WEB",
        "simulation_type": "POR_VALOR_SOLICITADO", "installment_quantity": 96,
        "amount": "1000.00", "payment": account.copy(),
        "client": {
            "tax_identifier": "529.982.247-25", "name": "Cliente Fictício", "document_type": "RG",
            "document_number": "0010", "document_federation_unit": "PE", "issuance_date": "2000-01-01",
            "government_agency_which_has_issued_the_document": "SSP", "marital_status": "Solteiro",
            "politically_exposed_person": "Nao", "birth_date": "1970-01-01", "gender": "Feminino",
            "income_amount": 2000, "mother_name": "Nome Fictício", "email": "teste@example.com",
            "mobile_phone_area_code": "81", "mobile_phone_number": "900000001",
            "bank_data": account.copy(), "benefit_data": {"receive_card_benefit": "Nao", "federation_unit": "PE"},
            "address": {"zip_code": "50000000", "street": "Rua A", "number": "1",
                        "neighborhood": "Centro", "city": "Recife", "federation_unit": "PE"},
            "professional_data": {"enrollment": "0123456789", "benefit_type": "42"},
        },
    }


def terms():
    return {
        "covenant": {"code": "000014", "description": "C6 Tabela 14"}, "product": {"code": "000001"},
        "installment_quantity": 96, "requested_amount": 1000, "principal_amount": 1050,
        "installment_amount": 45, "iof_amount": 50, "net_amount": 1000, "client_amount": 1000,
        "first_due_date": "2027-01-01", "last_due_date": "2034-12-01",
        "monthly_effective_total_cost_rate": 1.9, "annual_effective_total_cost_rate": 25,
        "monthly_customer_rate": 1.8, "annual_customer_rate": 24,
    }


@pytest_asyncio.fixture
async def client(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("BANK_CREDENTIALS_ENCRYPTION_KEY", urlsafe_b64encode(token_bytes(32)).decode())
    async with engine.begin() as db:
        await db.run_sync(C6Proposal.__table__.create)
        await db.run_sync(C6ProposalTracking.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def db_dependency():
        async with sessions() as db:
            yield db

    actor = SimpleNamespace(id=51, role="corretor")
    credential = {"login": "ficticio", "password": token_urlsafe(24), "is_active": True,
                  "extra_credentials": {"promoter_code": "000037"}}

    async def credentials(db, *, user_id, provider):
        assert user_id == actor.id
        assert provider == "C6"
        return credential

    async def authenticate(self):
        return "token-simulado"

    calls = []

    async def request(self, method, path, media_type, **kwargs):
        calls.append((method, path, media_type, kwargs))
        if path == "proposal/simulation":
            return {"conditions": [terms()]}
        if path == "proposal" and method == "POST":
            return {"proposal_number": "90000055"}
        if path == "proposal" and method == "GET":
            return {
                "proposal_number": kwargs["params"]["proposalNumber"],
                "loan_track": {"situation": "Aguarda Formalização", "current_activity_description": "Aceite do cliente"},
                "formalization_status": "Pendente",
                "client": {"name": "Cliente Fictício", "tax_identifier": sample()["client"]["tax_identifier"]},
                "credit_condition": {"installment_quantity": 96, "installment_amount": 45, "net_amount": 975},
            }
        if path == "proposal/formalization-url":
            return {"url": "https://web.c6consig.com.br/ficticio", "status": "ACTIVE"}
        raise AssertionError(path)

    monkeypatch.setattr(c6.BankCredentialsService, "get_decrypted_credentials", credentials)
    monkeypatch.setattr(C6ProposalService, "autenticar", authenticate)
    monkeypatch.setattr(C6ProposalService, "request", request)
    app = FastAPI()
    app.include_router(c6.router, prefix="/api")
    app.dependency_overrides[get_db] = db_dependency
    app.dependency_overrides[get_current_user] = lambda: actor

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/c6/") as http:
        http.test_sessions = sessions
        yield http, calls, actor, credential
    await engine.dispose()


@pytest.mark.asyncio
async def test_proposal_full_flow_and_duplicate_protection(client):
    http, calls, actor, _ = client
    proposal = sample()
    preview = (await http.post("propostas/simular", json=proposal)).json()
    assert calls[0][3]["json"]["client"]["enrollment"] == "0123456789"
    request = {"preview_id": preview["id"], "offer_index": 0, "proposal": proposal}

    actor.id += 1
    assert (await http.post("propostas/enviar", json=request)).status_code == 404
    actor.id -= 1

    stale = sample()
    stale["amount"] = 1100
    assert (await http.post("propostas/enviar", json={**request, "proposal": stale})).status_code == 404
    result = await http.post("propostas/enviar", json=request)
    assert result.json()["numero"] == "90000055"
    sent = calls[-1][3]["json"]
    assert sent["credit_condition"]["covenant_code"] == "000014"
    assert sent["credit_condition"]["installment_amount"] == 45
    assert sent["origin"]["promoter_code"] == "000037"
    assert sent["client"]["spouses_name"] == ""
    assert (await http.post("propostas/enviar", json=request)).json()["numero"] == "90000055"

    new_preview = (await http.post("propostas/simular", json=proposal)).json()
    assert (await http.post("propostas/enviar", json={**request, "preview_id": new_preview["id"]})).status_code == 409
    assert sum(path == "proposal" and method == "POST" for method, path, *_ in calls) == 1
    assert (await http.get("propostas")).json()[0]["numero"] == "90000055"
    tracking = await http.get(f"propostas/{preview['id']}/acompanhamento")
    assert tracking.json()["situation"] == "Aguarda Formalização"
    assert tracking.json()["current_activity_description"] == "Aceite do cliente"
    assert tracking.json()["resumo"]["status_formalizacao"] == "Pendente"
    assert tracking.json()["credito"]["installment_amount"] == 45
    assert tracking.json()["resumo"]["valor_liquido"] == "975.00"
    assert tracking.json()["link"] == "https://web.c6consig.com.br/ficticio"


@pytest.mark.asyncio
async def test_timeout_prevents_resubmission(client, monkeypatch):
    http, _, _, _ = client
    attempts = 0

    async def timeout(self, *args):
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("C6 ainda pode ter recebido a proposta")

    monkeypatch.setattr(C6ProposalService, "submit", timeout)
    preview = (await http.post("propostas/simular", json=sample())).json()
    request = {"preview_id": preview["id"], "offer_index": 0, "proposal": sample()}
    assert (await http.post("propostas/enviar", json=request)).json()["status"] == "em_verificacao"
    assert (await http.post("propostas/enviar", json=request)).json()["status"] == "em_verificacao"
    assert attempts == 1


@pytest.mark.asyncio
async def test_xlsx_import_validates_rows_without_calling_bank(client):
    http, calls, _, _ = client
    template = await http.post("propostas/modelo")
    workbook = load_workbook(BytesIO(template.content))
    sheet = workbook["Propostas"]

    def write_row(number, proposal):
        for header in sheet[1]:
            value = proposal
            for key in header.value.split("."):
                value = value.get(key, {})
            if value:
                sheet.cell(number, header.column, value)

    valid = sample()
    valid["client"]["tax_identifier"] = 1234567890
    valid.pop("payment")
    write_row(2, valid)
    invalid = sample()
    invalid["client"]["tax_identifier"] = "00000000000"
    write_row(3, invalid)
    buffer = BytesIO()
    workbook.save(buffer)
    response = await http.post("propostas/importar", files={"file": ("lote.xlsx", buffer.getvalue())})
    first, second = response.json()
    assert first["linha"] == 2
    assert first["proposta"]["payment"]["account_number"] == "000123"
    assert first["proposta"]["client"]["tax_identifier"] == "01234567890"
    assert second["linha"] == 3
    assert "CPF inválido" in second["erros"][0]
    assert calls == []


def test_siape_pensioner_refin_payload():
    data = sample()
    data.update(covenant_group="SIAPE_PENSIONISTA", public_agency="013000", operation_type="REFINANCIAMENTO",
                simulation_type="POR_VALOR_PARCELA", amount=45, refinancing_contracts=["000000123"])
    data["client"].pop("benefit_data")
    data["client"].pop("bank_data")
    data["client"]["professional_data"] = {"enrollment": "000001", "founder_enrollment": "000002"}
    proposal = Proposal.model_validate(data)
    simulation = proposal.simulation_payload("000037")
    assert "requested_amount" not in simulation
    assert simulation["installment_amount"] == 45
    assert simulation["product_type_code"] == "0002"
    assert simulation["client"]["founder_enrollment"] == "000002"
    included = proposal.inclusion_payload("000037", read_offers(terms())[0])
    assert included["refinancing_contracts"] == ["000000123"]
    assert included["client"]["professional_data"]["founder_enrollment"] == "000002"


@pytest.mark.asyncio
async def test_clt_requires_active_credential_and_reports_authorization(client, monkeypatch):
    http, _, _, credentials = client

    async def generate(self, **data):
        assert data["cpf"] == "52998224725"
        assert data["data_nascimento"] == "1970-01-01"
        return {"authorization_url": "https://web.c6consig.com.br/ficticio", "data_expiracao": "2027-01-01"}

    async def check(self, cpf):
        assert cpf == "52998224725"
        return {"status": "AUTORIZADO", "observacao": None}

    monkeypatch.setattr(C6ProposalService, "gerar_link_autorizacao", generate)
    monkeypatch.setattr(C6ProposalService, "consultar_status_autorizacao", check)
    data = {"cpf": "529.982.247-25", "nome": "Cliente Fictício", "data_nascimento": "1970-01-01"}
    assert (await http.post("clt/autorizacao", json=data)).json()["authorization_url"].startswith("https://")
    assert (await http.post("clt/autorizacao/status", json={"cpf": data["cpf"]})).json()["status"] == "AUTORIZADO"
    credentials["is_active"] = False
    assert (await http.post("clt/autorizacao", json=data)).status_code == 403


@pytest.mark.asyncio
async def test_terms_and_contact_validation(client):
    http, calls, _, _ = client
    proposal = sample()
    proposal["installment_quantity"] = 120
    assert (await http.post("propostas/simular", json=proposal)).status_code == 422

    proposal["covenant_group"] = "SIAPE_SERVIDOR"
    proposal["public_agency"] = "013000"
    assert (await http.post("propostas/simular", json=proposal)).status_code == 200
    assert calls[-1][3]["json"]["installment_quantity"] == 120

    proposal["client"].update(email="nome@dominio", mobile_phone_area_code="8A", mobile_phone_number="90000000")
    invalid = await http.post("propostas/simular", json=proposal)
    assert invalid.status_code == 422
    for field in ("email", "mobile_phone_area_code", "mobile_phone_number"):
        assert any(field in message for message in invalid.json()["detail"])


@pytest.mark.asyncio
async def test_cep_lookup(client, monkeypatch):
    http, _, _, _ = client

    def lookup(request):
        payload = (
            {"logradouro": "Praça da Sé", "bairro": "Sé", "localidade": "São Paulo", "uf": "SP"}
            if request.url.path == "/ws/01001000/json/" else {"erro": True}
        )
        return httpx.Response(200, json=payload)

    client_class = httpx.AsyncClient
    monkeypatch.setattr(c6.httpx, "AsyncClient", lambda **kwargs: client_class(transport=httpx.MockTransport(lookup), **kwargs))
    valid = await http.request("GET", "propostas/cep/01001000")
    assert valid.json() == {
        "street": "Praça da Sé", "neighborhood": "Sé", "city": "São Paulo", "federation_unit": "SP",
    }
    assert (await http.request("GET", "propostas/cep/99999999")).status_code == 404
    assert (await http.request("GET", "propostas/cep/0100")).status_code == 422



@pytest.mark.asyncio
async def test_history_search_and_status_are_scoped_to_the_operator(client):
    http, calls, actor, _ = client
    proposal = sample()
    preview = (await http.post("propostas/simular", json=proposal)).json()
    await http.post("propostas/enviar", json={"preview_id": preview["id"], "offer_index": 0, "proposal": proposal})

    for term in ("90000055", "cliente ficticio", proposal["client"]["tax_identifier"]):
        matches = (await http.post("propostas/buscar", json={"busca": term})).json()
        assert [record["id"] for record in matches] == [preview["id"]]
        assert matches[0]["cpf_final"] == "4725"
        assert matches[0]["cpf"] == "529.982.247-25"

    async with http.test_sessions() as db:
        tracking = await db.get(C6ProposalTracking, preview["id"])
        assert tracking.cpf_encrypted != "52998224725"
        assert "52998224725" not in tracking.cpf_encrypted

    actor.id += 1
    before = len(calls)
    assert (await http.post("propostas/buscar", json={"busca": "cliente"})).json() == []
    assert (await http.get(f"propostas/{preview['id']}/acompanhamento")).status_code == 404
    assert (await http.post("propostas/atualizar-status", json={"ids": [preview["id"]]})).json()["propostas"] == []
    assert len(calls) == before
    actor.id -= 1

    updated = (await http.post("propostas/atualizar-status", json={"ids": [preview["id"]]})).json()
    assert updated["falhas"] == []
    assert updated["propostas"][0]["situacao_banco"] == "Aguarda Formalização"
    assert updated["propostas"][0]["categoria"] == "aguardando_formalizacao"
    url_path = f"propostas/{preview['id']}/link-formalizacao"
    assert (await http.get(url_path)).json() == {"link": "https://web.c6consig.com.br/ficticio"}
    actor.id += 1
    before = len(calls)
    assert (await http.get(url_path)).json() == {}
    actor.id -= 1
    async with http.test_sessions() as db:
        tracking = await db.get(C6ProposalTracking, preview["id"])
        tracking.bank_situation = "CAN"
        await db.commit()
    assert (await http.get(url_path)).json() == {}
    assert len(calls) == before
    assert updated["propostas"][0]["consultada_em"]
    assert (await http.get("propostas")).json()[0]["atividade_banco"] == "Aceite do cliente"


@pytest.mark.asyncio
async def test_legacy_proposal_becomes_searchable_after_bank_lookup(client):
    http, _, actor, credential = client
    number = "90000202"
    record_id = str(uuid4())
    service = C6ProposalService(credential)
    async with http.test_sessions() as db:
        db.add(C6Proposal(
            id=record_id, user_id=actor.id, account_key=c6.account_key(service),
            input_key="legacy", status="enviada", offers=[], proposal_number=number,
            covenant_group="INSS", operation_type="NOVA", expires_at=datetime.utcnow(),
        ))
        await db.commit()

    assert (await http.post("propostas/buscar", json={"busca": "Fictício"})).json() == []
    result = await http.post("propostas/indexar-anteriores", json={})
    assert result.json() == {"proximo": None, "consultadas": 1, "falhas": 0}
    matches = (await http.post("propostas/buscar", json={"busca": "FICTICIO"})).json()
    assert matches[0]["numero"] == number
    assert matches[0]["situacao_banco"] == "Aguarda Formalização"
    assert matches[0]["cpf"] == "529.982.247-25"


@pytest.mark.asyncio
async def test_customer_cpf_is_padded_before_c6_and_invalid_values_are_rejected(client):
    http, calls, _, _ = client
    proposal = sample()
    for invalid in ("1234567891", "000", "012345678901", "A1234567890"):
        proposal["client"]["tax_identifier"] = invalid
        response = await http.post("propostas/simular", json=proposal)
        assert response.status_code == 422
        assert "CPF inválido" in response.json()["detail"][0]
    assert not calls

    proposal["client"]["tax_identifier"] = "1234567890"
    response = await http.post("propostas/simular", json=proposal)
    assert response.status_code == 200
    assert calls[-1][3]["json"]["client"]["tax_identifier"] == "012.345.678-90"


@pytest.mark.asyncio
async def test_c6_reports_authentication_failure_without_sending(client, monkeypatch):
    http, calls, _, _ = client
    proposal = sample()
    preview = (await http.post("propostas/simular", json=proposal)).json()

    async def refused(self):
        raise c6.C6BankError("Mensagem interna do banco", status_code=401)

    original = C6ProposalService.autenticar
    monkeypatch.setattr(C6ProposalService, "autenticar", refused)
    request = {"preview_id": preview["id"], "offer_index": 0, "proposal": proposal}
    result = await http.post("propostas/enviar", json=request)
    assert result.status_code == 502
    assert "recusou a autenticação" in result.json()["detail"]
    assert "HTTP C6 401" in result.json()["detail"]
    assert preview["id"] in result.json()["detail"]
    assert "Mensagem interna" not in result.json()["detail"]
    assert not any(path == "proposal" and method == "POST" for method, path, *_ in calls)

    monkeypatch.setattr(C6ProposalService, "autenticar", original)
    assert (await http.post("propostas/enviar", json=request)).json()["status"] == "enviada"


@pytest.mark.asyncio
async def test_c6_returns_validation_and_keeps_unconfirmed_submissions(client, monkeypatch):
    http, _, _, _ = client
    proposal = sample()
    preview = (await http.post("propostas/simular", json=proposal)).json()

    async def refused(self, *args):
        raise c6.C6BankError("Dados recusados", status_code=422, code="INVALID_DATA")

    monkeypatch.setattr(C6ProposalService, "submit", refused)
    result = await http.post("propostas/enviar", json={"preview_id": preview["id"], "offer_index": 0, "proposal": proposal})
    assert result.status_code == 422
    assert "HTTP C6 422 · código INVALID_DATA" in result.json()["detail"]

    async def unavailable(self, *args):
        raise c6.C6BankError("Gateway indisponível", status_code=502)

    monkeypatch.setattr(C6ProposalService, "submit", unavailable)
    preview = (await http.post("propostas/simular", json=proposal)).json()
    request = {"preview_id": preview["id"], "offer_index": 0, "proposal": proposal}
    result = await http.post("propostas/enviar", json=request)
    assert result.json()["status"] == "em_verificacao"
    assert result.json()["referencia"] == preview["id"]
    assert "Confira o histórico" in result.json()["aviso"]
    assert (await http.post("propostas/enviar", json=request)).json()["status"] == "em_verificacao"


@pytest.mark.asyncio
async def test_c6_proposal_rejection_exposes_bank_reason_without_echoing_customer_data(client, monkeypatch):
    http, _, _, _ = client
    proposal = sample()
    preview = (await http.post("propostas/simular", json=proposal)).json()

    async def refused(self, submitted, offer):
        response = httpx.Response(400, json={
            "errors": {"origin.typist_code": ["Código do digitador não habilitado para o correspondente."]},
            "details": [{"field": "client.tax_identifier", "message": f"Confira {submitted.client.tax_identifier}"}],
            "codigo": "VALIDATION_ERROR",
        })
        raise proposal_validation_error(response, submitted.inclusion_payload("000037", offer))

    monkeypatch.setattr(C6ProposalService, "submit", refused)
    result = await http.post("propostas/enviar", json={"preview_id": preview["id"], "offer_index": 0, "proposal": proposal})
    assert result.status_code == 422
    detail = result.json()["detail"]
    assert "origin.typist_code: Código do digitador não habilitado" in detail
    assert "VALIDATION_ERROR" in detail
    assert proposal["client"]["tax_identifier"] not in detail
    assert "Confira [oculto]" in detail


@pytest.mark.asyncio
async def test_agency_check_digit_is_required_before_sending(client):
    http, calls, _, _ = client
    proposal = sample()
    del proposal["payment"]["agency_digit"]
    response = await http.post("propostas/simular", json=proposal)
    assert response.status_code == 422
    assert any("payment.agency_digit" in message for message in response.json()["detail"])
    assert calls == []


@pytest.mark.asyncio
async def test_c6_married_customer_requires_spouse_and_submits_name(client):
    http, calls, _, _ = client
    data = sample()
    data["client"]["marital_status"] = "Casado"
    data["client"]["spouses_name"] = " "
    invalid = await http.post("propostas/simular", json=data)
    assert invalid.status_code == 422
    assert any("nome do cônjuge" in error for error in invalid.json()["detail"])
    assert calls == []

    data["client"]["spouses_name"] = "Nome Fictício"
    preview = (await http.post("propostas/simular", json=data)).json()
    response = await http.post("propostas/enviar", json={
        "preview_id": preview["id"], "offer_index": 0, "proposal": data,
    })
    assert response.json()["status"] == "enviada"
    assert calls[-1][3]["json"]["client"]["spouses_name"] == "Nome Fictício"


@pytest.mark.asyncio
async def test_history_filters_combine_search_pagination_and_bank_statuses(client):
    http, _, actor, credential = client
    account = c6.account_key(C6ProposalService(credential))
    cases = [
        ("90000111", "recusada", None, "Pessoa A"),
        ("90000222", "enviada", "Aguarda Formalização", "Pessoa B"),
        ("90000333", "enviada", "Análise aprovada", "Pessoa C"),
        ("90000444", "enviada", "Proposta Reprovada", "Pessoa D"),
        ("90000555", "em_verificacao", None, "Pessoa E"),
    ]
    async with http.test_sessions() as db:
        for number, status, bank, name in cases:
            record_id = str(uuid4())
            db.add(C6Proposal(
                id=record_id, user_id=actor.id, account_key=account, input_key=record_id, status=status,
                offers=[], proposal_number=number, covenant_group="INSS", operation_type="NOVA",
                expires_at=datetime.utcnow(),
            ))
            db.add(C6ProposalTracking(proposal_id=record_id, bank_situation=bank, **c6.tracking_identity(name, None)))
        await db.commit()

    async def numbers(**filters):
        response = await http.post("propostas/buscar", json=filters)
        assert response.status_code == 200
        return {record["numero"] for record in response.json()}

    assert await numbers(filtro="recusadas") == {"90000111", "90000444"}
    assert await numbers(filtro="pendentes") == {"90000222", "90000555"}
    assert await numbers(filtro="aguardando_formalizacao") == {"90000222"}
    assert await numbers(filtro="aguardando_formalizacao", busca="Pessoa B", limite=1) == {"90000222"}
    assert await numbers(filtro="local:recusada") == {"90000111"}
    assert await numbers(filtro="local:em_verificacao") == {"90000555"}
    assert await numbers(filtro="local:enviada") == set()
    assert await numbers(filtro="outras") == {"90000333"}
    assert await numbers(filtro="recusadas", busca="Pessoa D", limite=1) == {"90000444"}
    assert await numbers(situacao_banco="Análise aprovada") == {"90000333"}
    statuses = (await http.get("propostas/situacoes")).json()
    assert set(statuses) == {"Aguarda Formalização", "Análise aprovada", "Proposta Reprovada"}

    actor.id += 1
    assert (await http.get("propostas/situacoes")).json() == []
    assert await numbers(filtro="recusadas") == set()
    assert await numbers(filtro="aguardando_formalizacao") == set()
    assert await numbers(filtro="local:recusada") == set()


@pytest.mark.asyncio
async def test_history_month_summary_and_paid_filter_match_local_calendar(client):
    http, _, actor, credential = client
    account = c6.account_key(C6ProposalService(credential))
    cases = [
        ("1", "enviada", "Pagamento efetuado", "1500.10", datetime(2026, 12, 1, 3)),
        ("2", "enviada", "Aguarda pagamento", "550.25", datetime(2026, 12, 9)),
        ("3", "recusada", None, "349.65", datetime(2026, 12, 10)),
        ("4", "enviada", "Proposta reprovada", None, datetime(2026, 12, 11)),
        ("5", "enviada", "AGUARDANDO_FORMALIZAÇÃO", "400.00", datetime(2026, 12, 12)),
        ("6", "enviada", "PAGA", "300.00", datetime(2026, 12, 1, 2, 59)),
        ("7", "enviada", "PAGO", "100.00", datetime(2027, 1, 1, 2, 59)),
        ("8", "enviada", "PAGO", "200.00", datetime(2027, 1, 1, 3)),
        ("9", "simulada", None, "900.00", datetime(2026, 12, 8)),
    ]
    async with http.test_sessions() as db:
        for number, status, bank, amount, when in cases:
            record_id = str(uuid4())
            db.add(C6Proposal(
                id=record_id, user_id=actor.id, account_key=account, input_key=record_id, status=status,
                offers=[], proposal_number=number, covenant_group="INSS", operation_type="NOVA",
                expires_at=when, created_at=when,
            ))
            db.add(C6ProposalTracking(proposal_id=record_id, bank_situation=bank,
                                      released_amount=Decimal(amount) if amount else None))
        await db.commit()

    monthly = (await http.get("propostas/resumo", params={"mes": "2026-12"})).json()
    assert monthly == {
        "total": {"quantidade": 6, "com_valor": 5, "valor_total": "2900.00"},
        "pendentes": {"quantidade": 2, "com_valor": 2, "valor_total": "950.25"},
        "aguardando_formalizacao": {"quantidade": 1, "com_valor": 1, "valor_total": "400.00"},
        "recusadas": {"quantidade": 2, "com_valor": 1, "valor_total": "349.65"},
        "pagas": {"quantidade": 2, "com_valor": 2, "valor_total": "1600.10"},
    }
    rows = (await http.post("propostas/buscar", json={"mes": "2026-12", "filtro": "pagas"})).json()
    assert {row["numero"] for row in rows} == {"1", "7"}
    rows = (await http.post("propostas/buscar", json={"mes": "2026-12", "filtro": "aguardando_formalizacao"})).json()
    assert {row["numero"] for row in rows} == {"5"}
    rows = (await http.post("propostas/buscar", json={"mes": "2026-12", "filtro": "pendentes"})).json()
    assert {row["numero"] for row in rows} == {"2", "5"}
    assert (await http.get("propostas/resumo")).json()["pagas"]["quantidade"] == 4
    assert (await http.get("propostas/resumo", params={"mes": "2026-14"})).status_code == 422
    actor.id += 1
    assert (await http.get("propostas/resumo", params={"mes": "2026-12"})).json()["total"]["quantidade"] == 0


@pytest.mark.asyncio
async def test_history_formalization_fallback_does_not_override_bank_status(client):
    http, _, actor, credential = client
    account = c6.account_key(C6ProposalService(credential))
    cases = [
        ("1", None, "Pendente"),
        ("2", "Aguarda pagamento", "Pendente"),
        ("3", "Paga", "Pendente"),
        ("4", "Proposta reprovada", "Pendente"),
        ("5", "Em formalização", "Pendente"),
        ("6", "Formalização concluída", "Concluída"),
        ("7", "Aguarda Formalização", None),
        ("8", None, "Concluída"),
    ]
    async with http.test_sessions() as db:
        for number, bank, formalization in cases:
            record_id = str(uuid4())
            db.add(C6Proposal(
                id=record_id, user_id=actor.id, account_key=account, input_key=record_id, status="enviada",
                offers=[], proposal_number=number, covenant_group="INSS", operation_type="NOVA",
                expires_at=datetime.utcnow(),
            ))
            db.add(C6ProposalTracking(proposal_id=record_id, bank_situation=bank,
                                      formalization_status=formalization, released_amount=Decimal("100.00")))
        await db.commit()

    result = await http.post("propostas/buscar", json={"filtro": "aguardando_formalizacao"})
    assert result.status_code == 200
    assert {row["numero"] for row in result.json()} == {"1", "5", "7"}
    summary = (await http.get("propostas/resumo")).json()
    assert summary["aguardando_formalizacao"] == {"quantidade": 3, "com_valor": 3, "valor_total": "300.00"}
    assert summary["pendentes"]["quantidade"] == 5
    assert summary["total"]["quantidade"] == 8


@pytest.mark.asyncio
async def test_history_c6_pen_and_abbreviated_formalization_activity(client):
    http, _, actor, credential = client
    account = c6.account_key(C6ProposalService(credential))
    # Real response format reported in production, with synthetic proposal data.
    cases = [
        ("1", "PEN", "AGUARDA FORM DIG WEB", "NÃO INICIADO", "5000.00"),
        ("2", "PEN", "AGUARDA FORM DIG WEB", "AGUARDA SELFIE", "100.00"),
        ("3", "PEN", "AGUARDA PAGAMENTO", "NÃO INICIADO", "200.00"),
        ("4", " PEN ", None, None, "300.00"),
        ("5", "\u00a0PAGA\t", "AGUARDA FORM DIG WEB", "NÃO INICIADO", "400.00"),
        ("6", "Proposta reprovada", "AGUARDA FORM DIG WEB", "NÃO INICIADO", None),
        ("7", "PEN", None, "NÃO INICIADO", "500.00"),
        ("8", "Aguarda pagamento", "AGUARDA FORM DIG WEB", "NÃO INICIADO", "600.00"),
        ("9", "PEN", "PAGA", None, "700.00"),
        ("10", "INT", "AGUARDA FORM DIG WEB", None, "800.00"),
        ("11", "INTEGRADA", None, None, "900.00"),
        ("13", "CAN", "CANCELADA", "CANCELADO", "5000.00"),
    ]
    when = datetime(2026, 12, 8, 22)
    async with http.test_sessions() as db:
        for number, bank, activity, formalization, amount in cases:
            record_id = str(uuid4())
            db.add(C6Proposal(
                id=record_id, user_id=actor.id, account_key=account, input_key=record_id, status="enviada",
                offers=[], proposal_number=number, covenant_group="INSS", operation_type="NOVA",
                expires_at=when, created_at=when,
            ))
            db.add(C6ProposalTracking(proposal_id=record_id, bank_situation=bank,
                                      bank_activity=activity, formalization_status=formalization,
                                      released_amount=Decimal(amount) if amount else None))
        await db.commit()

    visible = (await http.post("propostas/buscar", json={"busca": "2"})).json()
    assert visible[0]["categoria"] == "aguardando_formalizacao"
    link = await http.get(f"propostas/{visible[0]['id']}/link-formalizacao")
    assert link.json() == {"link": "https://web.c6consig.com.br/ficticio"}

    for category, expected in (
        ("aguardando_formalizacao", {"1", "2", "7"}),
        ("pendentes", {"1", "2", "3", "4", "7", "8"}),
        ("pagas", {"5", "9", "10", "11"}),
        ("recusadas", {"6", "13"}),
    ):
        response = await http.post("propostas/buscar", json={"mes": "2026-12", "filtro": category})
        assert response.status_code == 200
        assert {row["numero"] for row in response.json()} == expected

    response = await http.get("propostas/resumo", params={"mes": "2026-12"})
    assert response.status_code == 200
    summary = response.json()
    assert summary["total"]["quantidade"] == 12
    assert summary["pendentes"] == {"quantidade": 6, "com_valor": 6, "valor_total": "6700.00"}
    assert summary["aguardando_formalizacao"] == {"quantidade": 3, "com_valor": 3, "valor_total": "5600.00"}
    assert summary["pagas"] == {"quantidade": 4, "com_valor": 4, "valor_total": "2800.00"}
    assert summary["recusadas"] == {"quantidade": 2, "com_valor": 1, "valor_total": "5000.00"}
