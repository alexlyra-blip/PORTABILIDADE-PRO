from typing import Annotated, Literal, get_args

import asyncio
import csv
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO, StringIO
from unicodedata import combining, normalize
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Path, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from fastapi.routing import APIRoute
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import Field, ValidationError
from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.models.sqlalchemy_models import C6Proposal, C6ProposalTracking, ConsultaLog
from app.routers.deps import get_current_user
from app.services.bank_branch_directory import lookup_branch
from app.services.bank_credentials_crypto import BankCredentialsCryptoError, bank_lookup_digest, decrypt_text, encrypt_text
from app.services.bank_credentials_service import BankCredentialsService
from app.services.c6_customer_lookup import proposal_options
from app.services.multicorban_service import MultiCorbanService
from app.services.c6_bank_service import C6BankError
from app.services.c6_proposals import Agreement, CPF, CustomerCPF, C6ProposalService, C6ProposalValidationError, INSS_TERMS, SIAPE_TERMS, Input, Proposal, Text

class C6Route(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validate(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(422, validation_messages(exc.errors())) from exc

        return validate


def validation_messages(issues):
    return [".".join(map(str, issue["loc"])) + " — " + issue["msg"] for issue in issues]


router = APIRouter(prefix="/c6", route_class=C6Route)
MAX_ROWS = 50
MAX_FILE_SIZE = 1_000_000
PREVIEW_MINUTES = 30
HISTORY_TIMEZONE = timezone(timedelta(hours=-3))
SUBMISSION_AUTH_TIMEOUT = 10
SUBMISSION_BANK_TIMEOUT = 16
logger = logging.getLogger("uvicorn.error")


def fingerprint(*data) -> str:
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def c6_service(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in ("admin", "promotora", "corretor", "vendedor"):
        raise HTTPException(403, "Seu perfil não tem acesso à integração C6.")
    credentials = await BankCredentialsService.get_decrypted_credentials(db, user_id=user.id, provider="C6")
    if not credentials or not credentials.get("is_active") or not credentials.get("login") or not credentials.get("password"):
        raise HTTPException(403, "Configure uma credencial ativa do C6 em Credenciais Bancárias.")
    return C6ProposalService(credentials)


def account_key(service: C6ProposalService) -> str:
    return fingerprint(service.base_url, service.username.casefold(), service.promoter_code)


def bank_link(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
            and any(url.hostname == domain or url.hostname.endswith("." + domain)
                    for domain in ("c6consig.com.br", "c6bank.com.br", "c6bank.info"))):
        return value
    return None


def bank_error(exc: Exception) -> HTTPException:
    if isinstance(exc, C6BankError):
        if exc.status_code in (401, 403):
            return HTTPException(502, "O C6 recusou a credencial ou o acesso à operação.")
        if exc.status_code is None and str(exc).startswith("O C6 não retornou"):
            return HTTPException(502, str(exc))
        code = f" Código do banco {exc.code}." if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", exc.code or "") else ""
        return HTTPException(502, f"O C6 recusou ou não concluiu a operação.{code}")
    return HTTPException(502, "Não foi possível obter uma resposta válida do C6.")


def submission_diagnostic(reference: str, phase: str, exc: Exception) -> str:
    upstream_status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    safe_code = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", code) else None
    logger.warning(
        "C6 proposta referencia=%s fase=%s http_c6=%s codigo_c6=%s erro=%s",
        reference, phase, upstream_status, safe_code, type(exc).__name__,
    )
    parts = []
    if upstream_status is not None:
        parts.append(f"HTTP C6 {upstream_status}")
    if safe_code:
        parts.append(f"código {safe_code}")
    parts.append(f"referência {reference}")
    return " · ".join(parts)


class AuthorizationStatus(Input):
    cpf: CPF


class AuthorizationRequest(AuthorizationStatus):
    nome: Text
    data_nascimento: date
    telefone: str | None = None


@router.get("/disponibilidade")
async def availability(service=Depends(c6_service)):
    return {"ativo": True, "promotora_configurada": bool(service.promoter_code)}


class CustomerLookup(Input):
    cpf: CustomerCPF
    convenio: Literal["INSS", "SIAPE"]


@router.post("/propostas/consultar-cliente")
async def lookup_customer(data: CustomerLookup, service=Depends(c6_service),
                          user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    provider = MultiCorbanService()
    try:
        query = provider.consultar_cpf if data.convenio == "INSS" else provider.consultar_siape
        records = await query(data.cpf)
    except (ValueError, httpx.HTTPError) as exc:
        raise HTTPException(502, "Não foi possível consultar a Multicorban. Tente novamente.") from exc
    options = proposal_options(records, data.cpf, data.convenio)
    db.add(ConsultaLog(user_id=user.id, convenio=data.convenio, documento=data.cpf,
                       nome=options[0]["cliente"].get("client.name", "") if options else ""))
    await db.commit()
    return {"beneficios": options}


@router.post("/clt/autorizacao")
async def authorize_clt(data: AuthorizationRequest, service=Depends(c6_service)):
    if data.data_nascimento >= date.today():
        raise HTTPException(422, "Informe uma data de nascimento válida.")
    try:
        result = await service.gerar_link_autorizacao(**data.model_dump(mode="json"))
        if not bank_link(result["authorization_url"]):
            raise C6BankError("O C6 não retornou um link de autorização válido.")
        return result
    except (C6BankError, httpx.HTTPError, ValueError) as exc:
        raise bank_error(exc) from exc


@router.post("/clt/autorizacao/status")
async def authorization_status(data: AuthorizationStatus, service=Depends(c6_service)):
    try:
        result = await service.consultar_status_autorizacao(data.cpf)
        return {"status": result["status"], "observacao": result["observacao"]}
    except (C6BankError, httpx.HTTPError, ValueError) as exc:
        raise bank_error(exc) from exc


@router.get("/propostas/agencia-bancaria/{bank_code}")
async def bank_branch(
    bank_code: Annotated[str, Path(pattern=r"^[0-9]{3}$")],
    agency: Annotated[str | None, Query(pattern=r"^[0-9]{1,10}$")] = None,
    service=Depends(c6_service),
):
    return await lookup_branch(bank_code, agency)


@router.get("/propostas/cep/{cep}")
async def address_by_cep(
    cep: Annotated[str, Path(pattern=r"^[0-9]{8}$")],
    service=Depends(c6_service),
):
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            response = await client.get(f"https://viacep.com.br/ws/{cep}/json/")
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Consulta de CEP indisponível.") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "Consulta de CEP indisponível.")
    if str(data.get("erro", "")).lower() == "true":
        raise HTTPException(404, "CEP não encontrado.")
    return {
        "street": data.get("logradouro") or "",
        "neighborhood": data.get("bairro") or "",
        "city": data.get("localidade") or "",
        "federation_unit": data.get("uf") or "",
    }


@router.get("/propostas/orgaos/{agreement}")
async def agencies(agreement: Agreement, service=Depends(c6_service)):
    try:
        return await service.agencies(agreement)
    except (C6BankError, httpx.HTTPError, ValueError, KeyError) as exc:
        raise bank_error(exc) from exc


@router.post("/propostas/simular")
async def simulate(proposal: Proposal, service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user)):
    user_id = user.id
    if not service.promoter_code:
        raise HTTPException(422, "Informe o código da promotora em Credenciais Bancárias.")
    try:
        offers = await service.simulate(proposal)
    except (C6BankError, httpx.HTTPError, ValueError) as exc:
        raise bank_error(exc) from exc

    now = datetime.utcnow()
    await db.execute(delete(C6Proposal).where(C6Proposal.status == "simulada", C6Proposal.expires_at <= now))
    preview = C6Proposal(
        id=str(uuid4()), user_id=user_id, account_key=account_key(service),
        input_key=fingerprint(proposal.model_dump(mode="json")), offers=offers,
        status="simulada", expires_at=now + timedelta(minutes=PREVIEW_MINUTES),
        covenant_group=proposal.covenant_group, operation_type=proposal.operation_type,
    )
    db.add(preview)
    result = {"id": preview.id, "ofertas": offers}
    await db.commit()
    return result


class Submission(Input):
    preview_id: Annotated[str, Field(min_length=36, max_length=36)]
    offer_index: Annotated[int, Field(ge=0)]
    proposal: Proposal


@router.post("/propostas/enviar")
async def submit(data: Submission, service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user)):
    user_id = user.id
    account = account_key(service)
    preview = await db.get(C6Proposal, data.preview_id)
    payload = data.proposal.model_dump(mode="json")
    if (not preview or preview.user_id != user_id or preview.account_key != account
            or preview.input_key != fingerprint(payload)):
        raise HTTPException(404, "Simulação indisponível. Valide os dados e simule novamente.")
    if preview.status in ("enviada", "em_verificacao", "enviando"):
        return proposal_result(preview, await db.get(C6ProposalTracking, preview.id))
    if preview.status != "simulada" or preview.expires_at <= datetime.utcnow():
        raise HTTPException(409, "Simulação expirada ou encerrada. Simule novamente.")
    if data.offer_index >= len(preview.offers):
        raise HTTPException(422, "Selecione uma condição retornada pelo C6.")

    offer = preview.offers[data.offer_index]
    # A autenticação tem prazo próprio e ocorre antes do envio da proposta.
    try:
        async with asyncio.timeout(SUBMISSION_AUTH_TIMEOUT):
            await service.autenticar()
    except (C6BankError, httpx.HTTPError, ValueError, TimeoutError) as exc:
        diagnostic = submission_diagnostic(data.preview_id, "autenticacao", exc)
        if getattr(exc, "status_code", None) in (401, 403):
            message = "O C6 recusou a autenticação. Confira a credencial bancária."
        elif isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            message = "A autenticação no C6 excedeu o tempo limite. A proposta ainda não foi enviada."
        else:
            message = "Não foi possível autenticar no C6. A proposta ainda não foi enviada."
        raise HTTPException(502, f"{message} {diagnostic}") from exc

    # Bloqueia o mesmo pedido mesmo após simular novamente ou em outra aba.
    submission_key = fingerprint(account, payload)
    try:
        result = await db.execute(
            update(C6Proposal).where(C6Proposal.id == data.preview_id, C6Proposal.status == "simulada")
            .values(status="enviando", submission_key=submission_key, offers=[])
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise HTTPException(409, "Envio já iniciado. Confira o histórico.")
        db.add(C6ProposalTracking(
            proposal_id=data.preview_id,
            released_amount=read_released_amount(offer.get("credit_condition", {})),
            **tracking_identity(data.proposal.client.name, data.proposal.client.tax_identifier),
        ))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Esse pedido já tem um envio registrado. Confira o histórico antes de prosseguir.") from exc
    notice = None
    proposal_number = None
    status = "em_verificacao"
    try:
        async with asyncio.timeout(SUBMISSION_BANK_TIMEOUT):
            proposal_number = await service.submit(data.proposal, offer)
        status = "enviada"
    except (C6BankError, httpx.HTTPError, ValueError, AttributeError, TimeoutError) as exc:
        diagnostic = submission_diagnostic(data.preview_id, "inclusao", exc)
        code = getattr(exc, "status_code", None)
        if code in (400, 401, 403, 404, 405, 415, 422, 429):
            await db.execute(update(C6Proposal).where(C6Proposal.id == data.preview_id)
                             .values(status="recusada", submission_key=None))
            await db.commit()
            if code in (401, 403):
                message, status_code = "O C6 recusou a permissão para incluir propostas.", 502
            elif code in (400, 422):
                message, status_code = "O C6 recusou os dados da proposta.", 422
                if isinstance(exc, C6ProposalValidationError) and exc.reasons:
                    message += " Motivo informado pelo C6: " + " · ".join(exc.reasons)
                else:
                    message += " O banco não informou o campo ou o motivo específico."
            elif code == 429:
                message, status_code = "O C6 limitou temporariamente os envios.", 503
            else:
                message, status_code = "O C6 recusou a requisição de inclusão.", 502
            raise HTTPException(status_code, f"{message} {diagnostic}") from exc
        if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            reason = "A inclusão no C6 excedeu o tempo limite."
        elif code is not None and code >= 500:
            reason = f"O C6 retornou HTTP {code} sem confirmar a inclusão."
        else:
            reason = "O C6 não confirmou a inclusão."
        notice = f"{reason} Confira o histórico ou o portal C6 antes de repetir."

    await db.execute(update(C6Proposal).where(C6Proposal.id == data.preview_id)
                     .values(status=status, proposal_number=proposal_number))
    await db.commit()
    result = {"id": data.preview_id, "status": status, "numero": proposal_number}
    if notice:
        result.update(aviso=notice, referencia=data.preview_id)
    return result


def search_name(value: str) -> str:
    return " ".join("".join(char for char in normalize("NFKD", value.casefold()) if not combining(char)).split())


def cpf_digest(value: str) -> str:
    return bank_lookup_digest("c6-proposal-cpf", value)


def tracking_identity(name, cpf) -> dict:
    fields = {}
    if isinstance(name, str) and name.strip():
        fields["customer_name"] = name.strip()[:150]
        fields["search_name"] = search_name(fields["customer_name"])[:150]
    if isinstance(cpf, str):
        digits = re.sub(r"[^0-9]", "", cpf)
        if len(digits) == 11:
            fields["cpf_digest"] = cpf_digest(digits)
            fields["cpf_suffix"] = digits[-4:]
            fields["cpf_encrypted"] = encrypt_text(digits)
    return fields


def read_released_amount(credit: dict) -> Decimal | None:
    for field in ("client_amount", "net_amount"):
        try:
            value = Decimal(str(credit.get(field)))
        except (InvalidOperation, ValueError):
            continue
        if value.is_finite() and 0 < value <= Decimal("9999999999999.99"):
            return value.quantize(Decimal("0.01"))
    return None


def tracking_cpf(tracking: C6ProposalTracking | None) -> str | None:
    if tracking and tracking.cpf_encrypted:
        try:
            return C6ProposalService.formatar_cpf(decrypt_text(tracking.cpf_encrypted))
        except BankCredentialsCryptoError:
            logger.warning("CPF indisponível no acompanhamento C6 referencia=%s", tracking.proposal_id)
    return None


def proposal_result(record: C6Proposal, tracking: C6ProposalTracking | None = None) -> dict:
    return {
        "id": record.id, "status": record.status, "numero": record.proposal_number,
        "convenio": record.covenant_group, "operacao": record.operation_type,
        "criada_em": record.created_at.isoformat() + "Z",
        "cliente": tracking.customer_name if tracking else None,
        "cpf": tracking_cpf(tracking),
        "cpf_final": tracking.cpf_suffix if tracking else None,
        "valor_liquido": str(tracking.released_amount) if tracking and tracking.released_amount is not None else None,
        "situacao_banco": tracking.bank_situation if tracking else None,
        "atividade_banco": tracking.bank_activity if tracking else None,
        "status_formalizacao": tracking.formalization_status if tracking else None,
        "consultada_em": tracking.bank_checked_at.isoformat() + "Z" if tracking and tracking.bank_checked_at else None,
    }


def history_result(record, tracking, category):
    return {**proposal_result(record, tracking), "categoria": category}


def history_query(user_id: int, account: str):
    return (
        select(C6Proposal, C6ProposalTracking)
        .outerjoin(C6ProposalTracking, C6ProposalTracking.proposal_id == C6Proposal.id)
        .where(C6Proposal.user_id == user_id, C6Proposal.account_key == account, C6Proposal.status != "simulada")
    )


@router.get("/propostas")
async def history(
    service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user),
    offset: Annotated[int, Query(ge=0)] = 0,
    limite: Annotated[int, Query(ge=1, le=100)] = 100,
):
    return await search_history(db, user.id, account_key(service), "", offset, limite)


def history_category():
    def normalized(column):
        value = func.coalesce(column, "")
        # Explicit accent folding also works on SQLite, whose lower() is ASCII-only.
        for char, replacement in (("Á", "a"), ("á", "a"), ("Ã", "a"), ("ã", "a")):
            value = func.replace(value, char, replacement)
        for separator in ("_", "\u00a0", "\u202f", "\t", "\r", "\n"):
            value = func.replace(value, separator, " ")
        return func.lower(func.trim(value))

    situation = normalized(C6ProposalTracking.bank_situation)
    activity = normalized(C6ProposalTracking.bank_activity)
    formalization = normalized(C6ProposalTracking.formalization_status)
    generic_pending = situation.in_(("", "pen", "pendente", "pending"))
    rejected = or_(
        C6Proposal.status == "recusada",
        situation == "can",
        *(situation.contains(term) for term in ("recus", "reprov", "rejeit", "indefer", "reject", "denied", "cancel")),
        and_(generic_pending, or_(activity.contains("cancelad"), formalization.contains("cancelad"))),
    )

    def payment_confirmed(status):
        return or_(
            status.in_(("pago", "paga", "paid", "int", "integrada", "integrado", "proposta paga", "pagamento efetuado",
                        "pagamento realizado", "pagamento confirmado")),
            status.startswith("pago ao cliente"), status.startswith("paga ao cliente"),
        )

    paid = or_(payment_confirmed(situation),
               and_(C6Proposal.status == "enviada", generic_pending, payment_confirmed(activity)))
    pending = or_(
        C6Proposal.status.in_(("enviando", "em_verificacao")),
        and_(C6Proposal.status == "enviada", situation == ""),
        situation.in_(("pen", "analise")),
        *(situation.contains(term) for term in ("aguard", "pendent", "em análise", "em analise", "em processamento",
                                               "em andamento", "em formaliz", "pending")),
    )
    # C6 can return a generic pending code (PEN) with the actual stage
    # in current_activity_description, e.g. AGUARDA FORM DIG WEB.
    formalization_pending = formalization.in_(
        ("pendente", "pending", "aguardando", "aguarda", "nao iniciado", "nao iniciada", "not started")
    )
    waiting_activity = and_(
        or_(activity.contains("aguard"), activity.contains("pendent"), activity.contains("pending")),
        or_(activity.contains(" form "), activity.contains(" formaliz"),
            activity.endswith(" form"), activity.startswith("form ")),
    )
    # A specific bank situation takes precedence over stale stage data.
    awaiting_formalization = or_(
        and_(situation.contains("formaliza"), or_(
            situation.contains("aguard"), situation.contains("pendent"), situation.contains("pending"),
        )),
        and_(C6Proposal.status == "enviada", generic_pending,
             or_(waiting_activity, and_(activity == "", formalization_pending))),
        and_(situation.contains("formaliza"),
             formalization.in_(("pendente", "pending")),
             or_(situation.startswith("em formaliza"), situation.startswith("formaliza"))),
    )
    return case((paid, "pagas"), (rejected, "recusadas"),
                (awaiting_formalization, "aguardando_formalizacao"),
                (pending, "pendentes"), else_="outras")


HistoryMonth = Annotated[str, Field(pattern=r"^(?:20[0-9]{2}|21[0-9]{2})-(?:0[1-9]|1[0-2])$")]


def history_period(query, mes: str | None):
    if not mes:
        return query
    year, month = map(int, mes.split("-"))
    start = datetime(year, month, 1, tzinfo=HISTORY_TIMEZONE)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=HISTORY_TIMEZONE)
    return query.where(
        C6Proposal.created_at >= start.astimezone(timezone.utc).replace(tzinfo=None),
        C6Proposal.created_at < end.astimezone(timezone.utc).replace(tzinfo=None),
    )


async def search_history(
    db, user_id: int, account: str, busca: str, offset: int, limite: int,
    filtro: str = "todos", situacao_banco: str | None = None, mes: str | None = None,
):
    query = history_period(history_query(user_id, account), mes)
    if situacao_banco:
        query = query.where(C6ProposalTracking.bank_situation == situacao_banco)
    elif filtro == "pendentes":
        query = query.where(history_category().in_(("pendentes", "aguardando_formalizacao")))
    elif filtro.startswith("local:"):
        # Match the status displayed in the history when no bank status exists.
        query = query.where(
            C6Proposal.status == filtro.removeprefix("local:"),
            func.coalesce(C6ProposalTracking.bank_situation, "") == "",
        )
    elif filtro != "todos":
        query = query.where(history_category() == filtro)
    search = busca.strip()
    if search:
        if re.fullmatch(r"[0-9.\- ]+", search):
            digits = re.sub(r"[^0-9]", "", search)
            matches = [C6Proposal.proposal_number.contains(digits, autoescape=True)] if digits else []
            if len(digits) == 11:
                matches.append(C6ProposalTracking.cpf_digest == cpf_digest(digits))
        else:
            matches = [C6ProposalTracking.search_name.contains(search_name(search), autoescape=True)]
        if not matches:
            return []
        query = query.where(or_(*matches))
    records = await db.execute(query.add_columns(history_category()).order_by(C6Proposal.created_at.desc(), C6Proposal.id.desc()).offset(offset).limit(limite))
    return [history_result(*row) for row in records]


class HistorySearch(Input):
    filtro: Literal[
        "todos", "recusadas", "pendentes", "pagas", "aguardando_formalizacao", "outras",
        "local:enviada", "local:recusada", "local:enviando", "local:em_verificacao",
    ] = "todos"
    mes: HistoryMonth | None = None
    situacao_banco: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    busca: Annotated[str, Field(max_length=150)] = ""
    offset: Annotated[int, Field(ge=0)] = 0
    limite: Annotated[int, Field(ge=1, le=100)] = 100


@router.post("/propostas/buscar")
async def history_search(
    data: HistorySearch,
    service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user),
):
    return await search_history(
        db, user.id, account_key(service), data.busca, data.offset, data.limite, data.filtro, data.situacao_banco, data.mes,
    )


@router.get("/propostas/resumo")
async def history_summary(
    mes: Annotated[str, Query(pattern=r"^(?:20[0-9]{2}|21[0-9]{2})-(?:0[1-9]|1[0-2])$")] | None = None,
    service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user),
):
    category = history_category().label("category")
    amount = C6ProposalTracking.released_amount
    query = history_period(history_query(user.id, account_key(service)), mes).with_only_columns(
        category, func.count(C6Proposal.id), func.count(amount), func.sum(amount), maintain_column_froms=True,
    )
    rows = await db.execute(query.group_by(category))
    summary = {key: {"quantidade": 0, "com_valor": 0, "valor_total": Decimal("0.00")}
               for key in ("total", "pendentes", "recusadas", "pagas", "aguardando_formalizacao")}
    for group, count, with_amount, total_amount in rows:
        amount_sum = total_amount or Decimal("0.00")
        if group in summary:
            summary[group] = {"quantidade": count, "com_valor": with_amount, "valor_total": amount_sum}
        summary["total"]["quantidade"] += count
        summary["total"]["com_valor"] += with_amount
        summary["total"]["valor_total"] += amount_sum
    # Awaiting formalization is a subset of pending proposals, not an extra
    # contribution to the overall total.
    for key in ("quantidade", "com_valor", "valor_total"):
        summary["pendentes"][key] += summary["aguardando_formalizacao"][key]
    return {group: {**values, "valor_total": str(values["valor_total"])} for group, values in summary.items()}


@router.get("/propostas/situacoes")
async def history_statuses(service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user)):
    situation = C6ProposalTracking.bank_situation
    query = history_query(user.id, account_key(service)).with_only_columns(situation, maintain_column_froms=True)
    return list(await db.scalars(query.where(situation.is_not(None), situation != "").distinct().order_by(situation)))


class StatusRefresh(Input):
    ids: Annotated[list[Annotated[str, Field(min_length=36, max_length=36)]], Field(min_length=1, max_length=10)]


def bank_section(data: dict, field: str) -> dict:
    value = data.get(field)
    return value if isinstance(value, dict) else {}


def extract_status(data: dict) -> dict:
    track = bank_section(data, "loan_track")
    return {
        "situation": track.get("situation") or data.get("situation"),
        "current_activity_description": track.get("current_activity_description") or data.get("current_activity_description"),
        "formalization_status": data.get("formalization_status"),
    }


async def get_bank_proposal(service: C6ProposalService, number: str) -> dict:
    data = await service.request("GET", "proposal", "c6bank_fgts_consult_v2", params={"proposalNumber": number})
    if not isinstance(data, dict):
        raise ValueError("Resposta de proposta inválida.")
    returned_number = data.get("proposal_number")
    if returned_number is not None and str(returned_number) != number:
        raise ValueError("Proposta retornada diverge da consulta.")
    return data


async def save_tracking(db, record_id: str, data: dict, checked_at: datetime):
    # Serializa gravações por proposta, incluindo registros criados antes do histórico detalhado.
    await db.execute(select(C6Proposal.id).where(C6Proposal.id == record_id).with_for_update())
    tracking = await db.get(C6ProposalTracking, record_id)
    if tracking is None:
        tracking = C6ProposalTracking(proposal_id=record_id)
        db.add(tracking)
    if tracking.bank_checked_at and tracking.bank_checked_at > checked_at:
        return
    client = bank_section(data, "client")
    for field, value in tracking_identity(client.get("name"), client.get("tax_identifier")).items():
        setattr(tracking, field, value)
    status = extract_status(data)
    for field, key in (("bank_situation", "situation"), ("bank_activity", "current_activity_description"),
                       ("formalization_status", "formalization_status")):
        value = status[key]
        if value is not None and isinstance(value, (str, int)):
            setattr(tracking, field, str(value))
    amount = read_released_amount(bank_section(data, "credit_condition"))
    if amount is not None:
        tracking.released_amount = amount
    tracking.bank_checked_at = checked_at


async def refresh_targets(service, db, targets):
    if not targets:
        return []
    try:
        await service.autenticar()
    except (C6BankError, httpx.HTTPError, ValueError) as exc:
        raise bank_error(exc) from exc

    semaphore = asyncio.Semaphore(3)

    async def read_status(record_id, number):
        async with semaphore:
            checked_at = datetime.utcnow()
            try:
                return record_id, await get_bank_proposal(service, number), checked_at
            except (C6BankError, httpx.HTTPError, ValueError):
                return record_id, None, checked_at

    results = await asyncio.gather(*(read_status(record_id, number) for record_id, number in targets))
    failures = []
    # Mantém a ordem de aquisição dos bloqueios igual entre duas atualizações concorrentes.
    for record_id, data, checked_at in sorted(results):
        if data is None:
            failures.append(record_id)
        else:
            await save_tracking(db, record_id, data, checked_at)
    await db.commit()
    return failures


@router.post("/propostas/atualizar-status")
async def refresh_status(
    payload: StatusRefresh, service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user),
):
    query = history_query(user.id, account_key(service)).where(C6Proposal.id.in_(payload.ids))
    records = (await db.execute(query)).all()
    targets = [(record.id, record.proposal_number) for record, _ in records if record.proposal_number]
    await db.rollback()
    failures = await refresh_targets(service, db, targets)
    records = await db.execute(query.add_columns(history_category()))
    return {"propostas": [history_result(*row) for row in records], "falhas": failures}


class LegacyLookup(Input):
    depois_de: Annotated[str, Field(max_length=36)] = ""


@router.post("/propostas/indexar-anteriores")
async def index_legacy(
    payload: LegacyLookup, service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user),
):
    query = history_query(user.id, account_key(service)).where(
        C6Proposal.proposal_number.is_not(None), C6Proposal.id > payload.depois_de,
        or_(C6ProposalTracking.customer_name.is_(None), C6ProposalTracking.cpf_digest.is_(None),
            C6ProposalTracking.cpf_encrypted.is_(None)),
    )
    records = (await db.execute(query.order_by(C6Proposal.id).limit(4))).all()
    targets = [(record.id, record.proposal_number) for record, _ in records[:3]]
    await db.rollback()
    failures = await refresh_targets(service, db, targets)
    return {
        "proximo": targets[-1][0] if len(records) > 3 else None,
        "consultadas": len(targets),
        "falhas": len(failures),
    }


@router.get("/propostas/{record_id}/acompanhamento")
async def follow_up(record_id: str, service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user)):
    query = history_query(user.id, account_key(service)).where(C6Proposal.id == record_id)
    row = (await db.execute(query)).one_or_none()
    if not row:
        raise HTTPException(404, "Proposta C6 indisponível.")
    record, tracking = row
    result = {"resumo": proposal_result(record, tracking)}
    number = record.proposal_number
    await db.rollback()
    if not number:
        return result

    checked_at = datetime.utcnow()
    try:
        data = await get_bank_proposal(service, number)
    except (C6BankError, httpx.HTTPError, ValueError) as exc:
        raise bank_error(exc) from exc
    await save_tracking(db, record_id, data, checked_at)
    await db.commit()
    row = (await db.execute(query.add_columns(history_category()))).one()
    result.update(extract_status(data))
    result["resumo"] = history_result(*row)
    await db.rollback()
    client = bank_section(data, "client")
    credit = bank_section(data, "credit_condition")
    result.update({
        "cliente": {field: client.get(field) for field in ("name", "tax_identifier", "enrolment", "birth_date")},
        "credito": {field: credit.get(field) for field in ("requested_amount", "gross_amount", "principal_amount",
                     "net_amount", "installment_quantity", "installment_amount", "iof_amount", "first_due_date", "last_due_date")},
        "taxas": {field: bank_section(credit, "taxes").get(field) for field in (
            "monthly_customer_rate", "annual_customer_rate", "monthly_effective_total_cost_rate",
            "annual_effective_total_cost_rate")},
        "produto": bank_section(data, "product").get("description"),
        "tabela": data.get("financing_table_code"),
        "proposta_registrada_em": data.get("registration_date"),
        "atividade_atualizada_em": bank_section(data, "loan_track").get("activity_last_update"),
    })
    result.update(await formalization_link(service, number))
    return result


async def formalization_link(service, number):
    try:
        formalization = await service.request("GET", "proposal/formalization-url", "c6bank_url_consult_v1", params={"proposalNumber": number})
    except (C6BankError, httpx.HTTPError, ValueError):
        return {"link_indisponivel": True}
    if isinstance(formalization, dict):
        url = bank_link(formalization.get("url"))
        if formalization.get("status") == "ACTIVE" and url:
            return {"link": url}
    return {}


@router.get("/propostas/{record_id}/link-formalizacao")
async def history_formalization_link(record_id: str, service=Depends(c6_service), db=Depends(get_db), user=Depends(get_current_user)):
    query = history_query(user.id, account_key(service)).where(
        C6Proposal.id == record_id, history_category() == "aguardando_formalizacao",
    ).with_only_columns(C6Proposal.proposal_number, maintain_column_froms=True)
    number = (await db.execute(query)).scalar_one_or_none()
    await db.rollback()
    if not number:
        return {}
    return await formalization_link(service, number)


def spreadsheet_rows(content: bytes, filename: str):
    if filename.lower().endswith(".csv"):
        source = content.decode("utf-8-sig")
        delimiter = ";" if source.splitlines() and ";" in source.splitlines()[0] else ","
        yield from csv.reader(StringIO(source), delimiter=delimiter, strict=True)
        return
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("Selecione um arquivo .xlsx ou .csv.")
    with ZipFile(BytesIO(content)) as archive:
        if sum(member.file_size for member in archive.infolist()) > MAX_FILE_SIZE * 10:
            raise ValueError("A planilha excede o tamanho permitido.")
    workbook = load_workbook(BytesIO(content), read_only=True, keep_links=False)
    try:
        for row in workbook.worksheets[0].iter_rows(max_col=80):
            if any(cell.data_type == "f" for cell in row):
                raise ValueError("Substitua as fórmulas por valores na planilha.")
            yield [
                cell.value.date().isoformat() if isinstance(cell.value, datetime)
                else str(cell.value).strip() if cell.value is not None else ""
                for cell in row
            ]
    finally:
        workbook.close()


def parse_sheet(content: bytes, filename: str) -> list[dict]:
    rows = spreadsheet_rows(content, filename)
    raw_headers = next(rows, [])
    headers = [field.strip() for field in raw_headers]
    while headers and not headers[-1]:
        headers.pop()
    if not headers or len(headers) != len(set(headers)) or set(headers) - set(spreadsheet_columns(Proposal)):
        raise ValueError("Use o cabeçalho do modelo de planilha.")
    result = []
    for number, values in enumerate(rows, start=2):
        if number > MAX_ROWS + 1:
            raise ValueError(f"Use até {MAX_ROWS} linhas de propostas por arquivo.")
        if not any(value.strip() for value in values):
            continue
        payload = {}
        try:
            if any(value.strip() for value in values[len(headers):]):
                raise ValueError("Há valores em colunas sem cabeçalho.")
            for field, value in zip(headers, values):
                value = value.strip()
                if not value:
                    continue
                *parents, leaf = field.split(".")
                target = payload
                for parent in parents:
                    target = target.setdefault(parent, {})
                    if not isinstance(target, dict):
                        raise ValueError("Cabeçalhos incompatíveis.")
                if leaf in target:
                    raise ValueError("Cabeçalhos incompatíveis.")
                if field == "refinancing_contracts":
                    target[leaf] = [item.strip() for item in value.split("|")]
                elif field in ("amount", "client.income_amount"):
                    target[leaf] = value.replace(".", "").replace(",", ".") if "," in value else value
                else:
                    target[leaf] = value
            client = payload.get("client")
            if (payload.get("covenant_group") == "INSS" and isinstance(client, dict)
                    and isinstance(client.get("benefit_data"), dict)
                    and client["benefit_data"].get("receive_card_benefit") == "Nao"):
                payload.setdefault("payment", client.get("bank_data"))
            proposal = Proposal.model_validate(payload)
            result.append({"linha": number, "proposta": proposal.model_dump(mode="json")})
        except ValidationError as exc:
            errors = validation_messages(exc.errors(include_input=False))
            result.append({"linha": number, "erros": errors})
        except ValueError as exc:
            result.append({"linha": number, "erros": [str(exc)]})
    if not result:
        raise ValueError("A planilha não contém propostas.")
    return result


@router.post("/propostas/importar")
async def import_sheet(file: UploadFile = File(...), service=Depends(c6_service)):
    content = await file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(422, "A planilha deve ter até 1 MB.")
    try:
        return await run_in_threadpool(parse_sheet, content, file.filename or "")
    except (ValueError, csv.Error, BadZipFile, InvalidFileException, OSError, KeyError) as exc:
        raise HTTPException(422, "Planilha inválida. " + (str(exc) if type(exc) is ValueError else "Confira o arquivo.")) from exc


def spreadsheet_columns(model: type[Input], prefix: str = ""):
    for field, info in model.model_fields.items():
        column = prefix + field
        nested = next(
            (arg for arg in (info.annotation, *get_args(info.annotation))
             if isinstance(arg, type) and issubclass(arg, Input)),
            None,
        )
        if nested:
            yield from spreadsheet_columns(nested, column + ".")
        else:
            yield column


@router.post("/propostas/modelo")
async def spreadsheet_template(service=Depends(c6_service)):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Propostas"
    sheet.freeze_panes = "A2"
    sheet.append(list(spreadsheet_columns(Proposal)))
    for cell in sheet[1]:
        sheet.column_dimensions[cell.column_letter].width = min(55, max(18, len(cell.value) + 3))
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E3A8A")
    for cells in sheet.iter_rows(min_row=2, max_row=MAX_ROWS + 1):
        for cell in cells:
            cell.number_format = "@"

    guide = workbook.create_sheet("Instruções")
    guide.column_dimensions["A"].width = 110
    for line in (
        "Propostas C6 · preencha a primeira aba e preserve os cabeçalhos.",
        "Uma linha por proposta. Datas: AAAA-MM-DD. Preserve os zeros de CPF, códigos, NB e matrícula.",
        "covenant_group: INSS, SIAPE_SERVIDOR ou SIAPE_PENSIONISTA.",
        "public_agency: código do órgão / UPAG do cliente. Para INSS, o padrão da API é 000001.",
        "operation_type: NOVA (margem livre) ou REFINANCIAMENTO. Separe os contratos com |.",
        "formalization_subtype: DIGITAL_WEB ou PLUS.",
        "simulation_type: POR_VALOR_SOLICITADO ou POR_VALOR_PARCELA. Preencha o valor em amount.",
        "Prazos INSS: " + ", ".join(map(str, INSS_TERMS)) + " parcelas.",
        "Prazos SIAPE: " + ", ".join(map(str, SIAPE_TERMS)) + " parcelas.",
        "Sentido de Sim / Nao: use a grafia do banco sem acento.",
        "INSS: preencha a espécie, o UF, a forma de recebimento e os campos client.bank_data.",
        "INSS com benefício em conta: os dados de liberação são preenchidos a partir da conta do benefício.",
        "SIAPE pensionista: preencha a matrícula do instituidor em client.professional_data.founder_enrollment.",
        "Preencha o dígito da agência nas contas informadas, conforme o cadastro bancário.",
        "Consulte os demais códigos no painel Importar planilha do Portabilidade PRO.",
    ):
        guide.append([line])
    output = BytesIO()
    workbook.save(output)
    return Response(
        output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="modelo_propostas_c6.xlsx"'},
    )
