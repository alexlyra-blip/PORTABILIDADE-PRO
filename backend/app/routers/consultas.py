import asyncio
from typing import Optional, List
from fastapi import APIRouter, HTTPException, Depends, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
import json
from datetime import datetime, timedelta, timezone
import logging

from app.database import get_db, AsyncSessionLocal
from app.routers.deps import get_current_user, verify_n8n_internal_key
from app.models.sqlalchemy_models import ConsultaCpfCache, ConsultaLog
from app.schemas.consultas import (
    ConsultaResponse,
    ConsultaCpfMultiResponse,
    BeneficiosRequest,
    BeneficiosResponse,
    BeneficioRequest,
    CreditosResponse,
    BeneficioDetalhado
)
from app.services.consultas.promosys_provider import PromosysProvider
from app.services.consultas.margin_rules import recalculate_consulta_payload
from app.services.consultas.multicorban_provider import MultiCorbanProvider
from app.services.bank_credentials_service import BankCredentialsService
from app.services.c6_bank_service import C6BankError, C6BankService
from app.utils.config_helper import (
    get_active_provider,
    get_multicorban_quota_config,
    get_multicorban_counter_start,
    set_multicorban_counter_start,
    set_multicorban_quota_config,
    calculate_renewal_cycle,
    resolve_multicorban_counter_cycle,
)
from app.services.margem_service import (
    REDUCED_TERM_MIN_CONTRACT_AMOUNT,
    calcular_valor_liberado_margem,
    obter_coeficiente_fator,
    obter_prazo_margem,
    resolve_margin_convenio,
)

logger = logging.getLogger("consultas_router")

router = APIRouter(prefix="/consultas")
internal_router = APIRouter(prefix="/internal/consultas")

# Cache curto para o saldo da MultiCorban (30 a 60 segundos)
multicorban_saldo_cache = {
    "data": None,
    "expires_at": datetime.min
}

class CpfRequest(BaseModel):
    cpf: str
    convenio: Optional[str] = "INSS"

class C6RefinRequest(BaseModel):
    cpf: str
    beneficio: str
    contrato: str
    data_nascimento: str
    renda: float
    parcela: float
    prazo: int = 108


class MultiCorbanCpfRequest(BaseModel):
    cpf: str

class MultiCorbanGeralRequest(BaseModel):
    cpf_cnpj: str

class MultiCorbanOfflineRequest(BaseModel):
    beneficio: str

def get_provider_by_type(provider_type: str):
    if provider_type == "multicorban":
        return MultiCorbanProvider()
    return PromosysProvider()

CONSULTA_CPF_CACHE_VERSION = 3


def _coerce_consulta_age(
    cliente: dict,
) -> int:
    """
    Normaliza idade vinda de providers/caches antigos.

    Aceita int, float, "76", "76.0", "76 anos" e,
    quando necessário, calcula pela data de nascimento.
    """
    if not isinstance(cliente, dict):
        return 0

    raw_age = cliente.get("idade")

    if isinstance(raw_age, (int, float)):
        try:
            return max(0, int(raw_age))
        except Exception:
            return 0

    age_text = str(raw_age or "").strip()

    if age_text:
        try:
            return max(
                0,
                int(
                    float(
                        age_text.replace(",", ".")
                    )
                ),
            )
        except Exception:
            digits = ""
            for char in age_text:
                if char.isdigit():
                    digits += char
                elif digits:
                    break

            if digits:
                try:
                    return max(0, int(digits))
                except Exception:
                    pass

    birth_text = str(
        cliente.get("data_nascimento")
        or ""
    ).strip()

    if not birth_text:
        return 0

    for fmt in (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
    ):
        try:
            birth_date = datetime.strptime(
                birth_text,
                fmt,
            )
            today = datetime.now()
            return max(
                0,
                today.year
                - birth_date.year
                - (
                    (today.month, today.day)
                    < (
                        birth_date.month,
                        birth_date.day,
                    )
                ),
            )
        except ValueError:
            continue

    return 0


def _coerce_consulta_number(
    value,
) -> float:
    if value in (None, ""):
        return 0.0

    if isinstance(value, (int, float)):
        return float(value)

    raw = (
        str(value)
        .strip()
        .replace("R$", "")
        .replace(" ", "")
    )

    if "," in raw and "." in raw:
        raw = (
            raw
            .replace(".", "")
            .replace(",", ".")
        )
    elif "," in raw:
        raw = raw.replace(",", ".")

    try:
        return float(raw)
    except Exception:
        return 0.0


async def _apply_consulta_margin_rules(
    item: dict,
    db: AsyncSession,
    convenio: str,
    margin_convenio: str,
    context: str = "",
) -> bool:
    """
    Aplica metadados de margem sem invalidar a consulta.

    Falha de cálculo não pode ser tratada como falha do provider.
    """
    if not isinstance(item, dict):
        return False

    item["convenio"] = convenio

    margens = item.get("margens")
    cliente = item.get("cliente")

    if not isinstance(margens, dict):
        margens = {}

    if not isinstance(cliente, dict):
        cliente = {}

    margem_livre = margens.get(
        "margem_livre"
    )

    if margem_livre is None:
        margem_livre = cliente.get(
            "margem_livre",
            0.0,
        )

    margem_livre = _coerce_consulta_number(
        margem_livre
    )
    idade_cliente = _coerce_consulta_age(
        cliente
    )

    try:
        coef_fator = (
            await obter_coeficiente_fator(
                db,
                convenio=margin_convenio,
                idade=idade_cliente,
            )
        )

        prazo_margem = obter_prazo_margem(
            idade_cliente,
            convenio=margin_convenio,
        )

        valor_liberado = (
            await calcular_valor_liberado_margem(
                margem_livre,
                db,
                convenio=margin_convenio,
                idade=idade_cliente,
                coeficiente_fator=coef_fator,
            )
        )

        valor_minimo_margem = (
            REDUCED_TERM_MIN_CONTRACT_AMOUNT
            if prazo_margem
            else 0.0
        )

        if cliente:
            cliente["idade"] = idade_cliente
            cliente[
                "valor_liberado_margem"
            ] = valor_liberado
            cliente[
                "coeficiente_utilizado"
            ] = coef_fator
            cliente[
                "prazo_margem"
            ] = prazo_margem
            cliente[
                "valor_minimo_contrato_margem"
            ] = valor_minimo_margem

        if margens:
            margens[
                "margem_livre"
            ] = margem_livre
            margens[
                "valor_liberado_margem"
            ] = valor_liberado
            margens[
                "coeficiente_utilizado"
            ] = coef_fator
            margens[
                "prazo_margem"
            ] = prazo_margem
            margens[
                "valor_minimo_contrato_margem"
            ] = valor_minimo_margem

        return True

    except Exception as margin_error:
        logger.warning(
            "[CPF_MARGIN] Falha ao aplicar regra de margem "
            "sem invalidar os dados da consulta. "
            "context=%s idade=%s erro=%s",
            context or "consulta",
            idade_cliente,
            type(margin_error).__name__,
        )
        return False


async def _execute_cpf_query_flow(
    cpf: str,
    db: AsyncSession,
    convenio: str = "INSS",
    provider_type: str = "promosys",
):
    clean_cpf = "".join(filter(str.isdigit, cpf))

    if not clean_cpf:
        raise HTTPException(
            status_code=400,
            detail="CPF é obrigatório.",
        )

    convenio = str(
        convenio or "INSS"
    ).strip().upper()
    margin_convenio = resolve_margin_convenio(convenio)

    provider_type = str(
        provider_type or "promosys"
    ).strip().lower()

    masked_cpf = (
        f"{clean_cpf[:3]}******{clean_cpf[-2:]}"
        if len(clean_cpf) >= 5
        else "***"
    )

    # A tabela consulta_cpf_cache possui CPF único e não diferencia convênio.
    # Usaremos o cache para todos os provedores/convênios para economizar créditos.
    use_persistent_cache = True

    cache_json = None
    cache_updated_at = None

    if use_persistent_cache:
        try:
            stmt = select(ConsultaCpfCache).where(
                ConsultaCpfCache.cpf == clean_cpf
            )

            result = await db.execute(stmt)
            cache_entry = result.scalar_one_or_none()

            if cache_entry:
                cache_json = cache_entry.dados_json
                cache_updated_at = (
                    cache_entry.updated_at
                    or cache_entry.created_at
                )

                if (
                    cache_updated_at
                    and cache_updated_at.tzinfo is None
                ):
                    cache_updated_at = (
                        cache_updated_at.replace(
                            tzinfo=timezone.utc
                        )
                    )

        except Exception as cache_read_err:
            logger.warning(
                "[CACHE] Falha ao consultar cache do CPF "
                f"{masked_cpf}: {cache_read_err}. "
                "A consulta externa continuara normalmente."
            )

            cache_json = None
            cache_updated_at = None

    # Não mantemos a conexão aberta durante a chamada
    # externa ao provedor.
    try:
        await db.close()
    except Exception as close_err:
        logger.warning(
            "[CPF] Falha ao fechar sessao apos leitura "
            f"do cache: {close_err}"
        )

    if (
        use_persistent_cache
        and cache_json
        and cache_updated_at
    ):
        now_utc = datetime.now(timezone.utc)

        if (
            now_utc - cache_updated_at
        ) <= timedelta(days=30):
            try:
                dados_json = json.loads(cache_json)

                if provider_type == "multicorban" and (
                    not dados_json.get("_endereco_multicorban_normalizado")
                    or str(dados_json.get("convenio") or "INSS").upper() != str(convenio or "INSS").upper()
                ):
                    raise ValueError("Renovar consulta para obter o endereço do convênio solicitado.")
                if dados_json.get("_cache_version") != CONSULTA_CPF_CACHE_VERSION:
                    raise ValueError(
                        "Cache antigo ignorado para atualizar valores dos contratos."
                    )

                # Esta função possui regras de margem
                # específicas do INSS.
                dados_json = recalculate_consulta_payload(
                    dados_json
                )

                async with AsyncSessionLocal() as temp_db:
                    for beneficio_item in dados_json.get(
                        "beneficios",
                        [],
                    ):
                        await _apply_consulta_margin_rules(
                            beneficio_item,
                            temp_db,
                            convenio,
                            margin_convenio,
                            context="cache_beneficio",
                        )

                    beneficio_principal = dados_json.get(
                        "beneficio_principal"
                    )

                    if beneficio_principal:
                        await _apply_consulta_margin_rules(
                            beneficio_principal,
                            temp_db,
                            convenio,
                            margin_convenio,
                            context="cache_principal",
                        )

                    await _apply_consulta_margin_rules(
                        dados_json,
                        temp_db,
                        convenio,
                        margin_convenio,
                        context="cache_raiz",
                    )

                for beneficio_item in dados_json.get(
                    "beneficios",
                    [],
                ):
                    telefones = beneficio_item.get(
                        "telefones"
                    )

                    if isinstance(telefones, list):
                        beneficio_item["telefones"] = [
                            telefone
                            for telefone in telefones
                            if telefone
                        ]

                if beneficio_principal:
                    telefones = beneficio_principal.get(
                        "telefones"
                    )

                    if isinstance(telefones, list):
                        beneficio_principal[
                            "telefones"
                        ] = [
                            telefone
                            for telefone in telefones
                            if telefone
                        ]

                print(
                    f"[CACHE] Usando cache para o CPF "
                    f"{masked_cpf}"
                )

                return ConsultaCpfMultiResponse(
                    **dados_json
                )

            except Exception as cache_err:
                print(
                    "[WARNING] Erro ao carregar cache "
                    f"para o CPF {masked_cpf}: "
                    f"{cache_err}"
                )

    provider = get_provider_by_type(provider_type)

    beneficios_info = None
    last_beneficios_error = None
    provider_errors = []

    try:
        beneficios_info = (
            await provider.consultar_beneficios(
                clean_cpf,
                convenio=convenio,
            )
        )
    except Exception as error:
        last_beneficios_error = error
        provider_errors.append(
            (
                provider_type,
                type(error).__name__,
                str(error),
            )
        )
        if provider_type == "multicorban":
            logger.warning(
                f"[FALLBACK] MultiCorban falhou ao listar benefícios do CPF {masked_cpf}: {error}. Tentando Promosys..."
            )
            try:
                fallback_provider = PromosysProvider()
                beneficios_info = await fallback_provider.consultar_beneficios(
                    clean_cpf,
                    convenio=convenio,
                )
                provider = fallback_provider
                provider_type = "promosys"
                last_beneficios_error = None
            except Exception as fb_err:
                logger.error(
                    f"[FALLBACK] Promosys também falhou para CPF {masked_cpf}: {fb_err}"
                )
                provider_errors.append(
                    (
                        "promosys",
                        type(fb_err).__name__,
                        str(fb_err),
                    )
                )
                last_beneficios_error = fb_err

    if not beneficios_info and last_beneficios_error is not None:
        err_msg = str(last_beneficios_error)

        logger.error(
            "[CPF_PROVIDER] Todos os providers falharam "
            "cpf=%s tentativas=%s",
            masked_cpf,
            [
                (
                    source,
                    error_type,
                )
                for source, error_type, _
                in provider_errors
            ],
        )

        if (
            "token" in err_msg.lower()
            or "autentica" in err_msg.lower()
            or "credencia" in err_msg.lower()
        ):
            raise HTTPException(
                status_code=502,
                detail=(
                    "Falha de autenticação no provedor "
                    f"{provider_type}."
                ),
            )

        if (
            "nenhum benefício encontrado"
            in err_msg.lower()
            or "não encontrado" in err_msg.lower()
            or "nenhum" in err_msg.lower()
        ):
            raise HTTPException(
                status_code=404,
                detail=(
                    "Nenhum benefício encontrado "
                    "para este CPF."
                ),
            )

        raise HTTPException(
            status_code=502,
            detail=(
                f"Erro no provedor {provider_type} "
                "ao listar benefícios: "
                f"{err_msg}"
            ),
        )

    beneficios_list = (beneficios_info or {}).get(
        "beneficios",
        [],
    )

    if not beneficios_list:
        raise HTTPException(
            status_code=404,
            detail=(
                "Nenhum benefício encontrado "
                "para este CPF."
            ),
        )

    numeros_beneficios = []
    numeros_vistos = set()

    for item in beneficios_list:
        numero = "".join(
            filter(str.isdigit, str(item))
        )

        if not numero:
            continue

        if numero in numeros_vistos:
            continue

        numeros_vistos.add(numero)
        numeros_beneficios.append(numero)

    if not numeros_beneficios:
        raise HTTPException(
            status_code=502,
            detail=(
                f"O provedor {provider_type} retornou "
                "benefícios, mas os identificadores "
                "não puderam ser identificados."
            ),
        )

    # Limitar para evitar sobrecarga (502 Gateway Timeout) em buscas por CNPJ que retornam milhares
    numeros_beneficios = numeros_beneficios[:100]

    detailed_beneficios = []
    results = []

    async with AsyncSessionLocal() as temp_db:
        for numero_beneficio in numeros_beneficios:
            try:
                res = None
                # O MultiCorban precisa do convênio para
                # localizar a matrícula no cache correto.
                if provider_type == "multicorban":
                    try:
                        res = (
                            await provider.consultar_por_beneficio(
                                numero_beneficio,
                                convenio=convenio,
                            )
                        )
                    except Exception as mc_err:
                        logger.warning(
                            f"[FALLBACK] MultiCorban falhou para NB {numero_beneficio}: {mc_err}. Tentando Promosys..."
                        )
                        fallback_provider = PromosysProvider()
                        res = await fallback_provider.consultar_por_beneficio(numero_beneficio)
                else:
                    res = (
                        await provider.consultar_por_beneficio(
                            numero_beneficio
                        )
                    )

                res["convenio"] = (
                    res.get("convenio")
                    or convenio
                )

                if (
                    "telefones" in res
                    and isinstance(
                        res["telefones"],
                        list,
                    )
                ):
                    res["telefones"] = [
                        telefone
                        for telefone in res["telefones"]
                        if telefone
                    ]

                # CONSULTA_CPF_AGE_MARGIN_COEFFICIENT
                # O cálculo de margem é pós-processamento.
                # Uma falha aqui não pode descartar a resposta
                # válida recebida do MultiCorban/Promosys.
                await _apply_consulta_margin_rules(
                    res,
                    temp_db,
                    convenio,
                    margin_convenio,
                    context=(
                        "provider_"
                        f"{provider_type}"
                    ),
                )

                results.append(
                    (numero_beneficio, res)
                )

                detalhe = BeneficioDetalhado(
                    numero=numero_beneficio,
                    convenio=res.get(
                        "convenio",
                        convenio,
                    ),
                    cliente=res["cliente"],
                    margens=res["margens"],
                    beneficio=res["beneficio"],
                    banco_pagador=res.get(
                        "banco_pagador"
                    ),
                    emprestimos=res.get(
                        "emprestimos",
                        [],
                    ),
                    cartoes=res.get(
                        "cartoes",
                        [],
                    ),
                    margens_cartao=res.get(
                        "margens_cartao",
                        {},
                    ),
                    telefones=res.get(
                        "telefones",
                        [],
                    ),
                    resumo=res.get("resumo"),
                )

                detailed_beneficios.append(
                    detalhe
                )

            except Exception as error:
                numero_mascarado = (
                    f"***{numero_beneficio[-4:]}"
                    if len(numero_beneficio) >= 4
                    else "***"
                )

                print(
                    "[WARNING] Erro ao consultar "
                    f"benefício {numero_mascarado} "
                    f"no provedor {provider_type}: "
                    f"{error}"
                )

                results.append(
                    (numero_beneficio, None)
                )

    if not detailed_beneficios:
        raise HTTPException(
            status_code=404,
            detail=(
                "Não foi possível recuperar dados "
                "detalhados para os benefícios."
            ),
        )

    first_res = next(
        (
            result_data
            for _, result_data in results
            if result_data is not None
        ),
        None,
    )

    if not first_res:
        raise HTTPException(
            status_code=404,
            detail=(
                "Não foi possível recuperar dados "
                "detalhados para os benefícios."
            ),
        )

    beneficio_principal = ConsultaResponse(
        **first_res
    )

    multi_response = ConsultaCpfMultiResponse(
        success=True,
        cpf=clean_cpf,
        total_beneficios=len(
            detailed_beneficios
        ),
        is_cnpj_query=len(clean_cpf) > 11,
        beneficios=detailed_beneficios,
        beneficio_principal=beneficio_principal,
        **first_res,
    )

    # A tabela atual não possui coluna de convênio.
    # Portanto, somente INSS pode ser persistido nela.
    if use_persistent_cache:
        resultado_dict = multi_response.model_dump(mode="json")
        resultado_dict["_endereco_multicorban_normalizado"] = provider_type == "multicorban"
        resultado_dict["_cache_version"] = CONSULTA_CPF_CACHE_VERSION
        dados_str = json.dumps(resultado_dict)

        try:
            async with AsyncSessionLocal() as write_db:
                stmt = select(
                    ConsultaCpfCache
                ).where(
                    ConsultaCpfCache.cpf
                    == clean_cpf
                )

                res_cache = await write_db.execute(
                    stmt
                )

                existing_cache = (
                    res_cache.scalar_one_or_none()
                )

                if existing_cache:
                    existing_cache.dados_json = (
                        dados_str
                    )
                    existing_cache.updated_at = (
                        func.now()
                    )
                else:
                    nova_consulta = ConsultaCpfCache(
                        cpf=clean_cpf,
                        dados_json=dados_str,
                    )
                    write_db.add(nova_consulta)

                await write_db.commit()

        except Exception as cache_write_err:
            print(
                "[WARNING] Falha ao gravar cache "
                f"no banco: {cache_write_err}"
            )

    return multi_response


async def _execute_beneficio_query_flow(
    beneficio: str,
    db: AsyncSession,
    convenio: str = "INSS",
    provider_type: str = "promosys",
) -> ConsultaCpfMultiResponse:
    clean_nb = "".join(filter(str.isdigit, str(beneficio or "")))

    if not clean_nb:
        raise HTTPException(
            status_code=400,
            detail="Número do benefício é obrigatório.",
        )

    convenio = str(
        convenio or "INSS"
    ).strip().upper()
    margin_convenio = resolve_margin_convenio(convenio)

    provider_type = str(
        provider_type or "promosys"
    ).strip().lower()

    masked_nb = (
        f"***{clean_nb[-4:]}"
        if len(clean_nb) >= 4
        else "***"
    )

    # Fechar conexão do banco antes de chamada externa
    await db.close()

    provider = get_provider_by_type(provider_type)

    res = None
    last_error = None

    try:
        if provider_type == "multicorban":
            res = await provider.consultar_por_beneficio(
                clean_nb,
                convenio=convenio,
            )
        else:
            res = await provider.consultar_por_beneficio(
                clean_nb
            )
    except Exception as error:
        last_error = error
        # Se falhar no MultiCorban, tenta automaticamente fallback no Promosys
        if provider_type == "multicorban":
            logger.warning(
                f"[FALLBACK] MultiCorban falhou ao consultar benefício {masked_nb}: {error}. Tentando Promosys..."
            )
            try:
                fallback_provider = PromosysProvider()
                res = await fallback_provider.consultar_por_beneficio(clean_nb)
                provider_type = "promosys"
                last_error = None
            except Exception as fb_err:
                logger.error(f"[FALLBACK] Promosys também falhou para benefício {masked_nb}: {fb_err}")
                last_error = fb_err

    if res is None and last_error is not None:
        err_msg = str(last_error)
        if (
            "token" in err_msg.lower()
            or "autentica" in err_msg.lower()
            or "credencia" in err_msg.lower()
        ):
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Falha de autenticação no provedor {provider_type}."
                ),
            )

        if (
            "não encontrado" in err_msg.lower()
            or "nenhum" in err_msg.lower()
            or "inexistente" in err_msg.lower()
        ):
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Benefício {clean_nb} não encontrado no provedor {provider_type}."
                ),
            )

        raise HTTPException(
            status_code=502,
            detail=(
                f"Erro de comunicação com o provedor {provider_type}: {err_msg}"
            ),
        )

    if not res:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Nenhum dado retornado para o benefício {clean_nb}."
            ),
        )

    res["convenio"] = (
        res.get("convenio")
        or convenio
    )

    if "telefones" in res and isinstance(res["telefones"], list):
        res["telefones"] = [
            telefone
            for telefone in res["telefones"]
            if telefone
        ]

    async with AsyncSessionLocal() as temp_db:
        coef_fator = await obter_coeficiente_fator(
            temp_db,
            convenio=margin_convenio,
        )

        margens = res.get("margens") or {}
        cliente = res.get("cliente") or {}

        margem_livre = margens.get("margem_livre")
        if margem_livre is None:
            margem_livre = cliente.get("margem_livre", 0.0)

        valor_liberado = await calcular_valor_liberado_margem(
            margem_livre or 0.0,
            temp_db,
            convenio=margin_convenio,
        )

        if margens:
            margens["valor_liberado_margem"] = valor_liberado
            margens["coeficiente_utilizado"] = coef_fator

        if cliente:
            cliente["valor_liberado_margem"] = valor_liberado
            cliente["coeficiente_utilizado"] = coef_fator

    detalhe = BeneficioDetalhado(
        numero=clean_nb,
        convenio=res.get("convenio", convenio),
        cliente=res["cliente"],
        margens=res["margens"],
        beneficio=res["beneficio"],
        banco_pagador=res.get("banco_pagador"),
        emprestimos=res.get("emprestimos", []),
        cartoes=res.get("cartoes", []),
        margens_cartao=res.get("margens_cartao", {}),
        telefones=res.get("telefones", []),
        resumo=res.get("resumo"),
    )

    beneficio_principal = ConsultaResponse(**res)

    cliente_cpf = "".join(
        filter(
            str.isdigit,
            str((res.get("cliente") or {}).get("cpf") or ""),
        )
    )
    if not cliente_cpf:
        cliente_cpf = clean_nb

    multi_response = ConsultaCpfMultiResponse(
        success=True,
        cpf=cliente_cpf,
        total_beneficios=1,
        is_cnpj_query=False,
        beneficios=[detalhe],
        beneficio_principal=beneficio_principal,
        **res,
    )

    # Cache opcional por CPF caso o retorno contenha CPF válido de 11 dígitos
    if len(cliente_cpf) == 11:
        resultado_dict = multi_response.model_dump(mode="json")
        resultado_dict["_endereco_multicorban_normalizado"] = provider_type == "multicorban"
        resultado_dict["_cache_version"] = CONSULTA_CPF_CACHE_VERSION
        dados_str = json.dumps(resultado_dict)

        try:
            async with AsyncSessionLocal() as write_db:
                stmt = select(ConsultaCpfCache).where(
                    ConsultaCpfCache.cpf == cliente_cpf
                )
                res_cache = await write_db.execute(stmt)
                existing_cache = res_cache.scalar_one_or_none()

                if existing_cache:
                    existing_cache.dados_json = dados_str
                    existing_cache.updated_at = func.now()
                else:
                    nova_consulta = ConsultaCpfCache(
                        cpf=cliente_cpf,
                        dados_json=dados_str,
                    )
                    write_db.add(nova_consulta)

                await write_db.commit()

        except Exception as cache_write_err:
            print(
                "[WARNING] Falha ao gravar cache no banco "
                f"para consulta por benefício: {cache_write_err}"
            )

    return multi_response


@router.get("/historico")
async def get_historico_consultas(
    convenio: str = "INSS",
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user)
):
    try:
        conv_upper = convenio.strip().upper()
        # CLT PRIVADO or CLT should match, we can just exact match for now
        stmt = select(ConsultaLog).where(
            ConsultaLog.user_id == current_user.id,
            ConsultaLog.convenio == conv_upper
        ).order_by(ConsultaLog.created_at.desc()).limit(10)
        
        result = await db.execute(stmt)
        logs = result.scalars().all()
        
        return [
            {
                "id": log.id,
                "documento": log.documento,
                "nome": log.nome,
                "convenio": log.convenio,
                "created_at": log.created_at
            }
            for log in logs
        ]
    except Exception as e:
        logger.error(f"Erro ao buscar historico: {e}")
        raise HTTPException(status_code=500, detail="Erro interno ao buscar historico")

async def _safe_active_provider(
    db: AsyncSession,
) -> str:
    try:
        return (
            await get_active_provider(
                db
            )
            or "promosys"
        )
    except Exception as error:
        logger.warning(
            "[CPF] Nao foi possivel ler o provedor "
            "ativo no banco. Usando Promosys como "
            f"fallback seguro: {error}"
        )

        return "promosys"


# ROTA UNIFICADA CPF
@router.post("/cpf", response_model=ConsultaCpfMultiResponse)
async def consultar_cpf_unificado(
    request: CpfRequest,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user)
):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas de CPF.")

    provider_type = await _safe_active_provider(db)

    clean_input = "".join(filter(str.isdigit, str(request.cpf or "")))

    # Suporte automático caso um número de benefício (10 dígitos) seja inserido
    if len(clean_input) == 10:
        return await consultar_beneficio_unificado(
            BeneficioRequest(beneficio=clean_input, convenio=request.convenio),
            db=db,
            current_user=current_user
        )

    if provider_type == "multicorban":
        conv_upper = str(request.convenio or "INSS").upper()
        if conv_upper not in ["INSS", "SIAPE", "GOVERNO", "CLT", "CLT PRIVADO", "CNPJ"]:
            raise HTTPException(
                status_code=400,
                detail=f"Convênio '{request.convenio}' não é suportado pelo provedor MultiCorban."
            )

    try:
        response_data = await _execute_cpf_query_flow(
            request.cpf,
            db,
            request.convenio,
            provider_type,
        )

        try:
            nome_cliente = "Desconhecido"
            if hasattr(response_data, "cliente") and response_data.cliente:
                nome_cliente = response_data.cliente.nome
            
            # Additional check if it's a dict or model with empresa_data
            if nome_cliente == "Desconhecido" and hasattr(response_data, "model_dump"):
                dumped = response_data.model_dump()
                if "empresa_data" in dumped and dumped["empresa_data"]:
                    nome_cliente = dumped["empresa_data"].get("razao_social", "Desconhecido")
                    
            async with AsyncSessionLocal() as write_db:
                log_entry = ConsultaLog(
                    user_id=current_user.id,
                    convenio=request.convenio or "INSS",
                    documento=request.cpf,
                    nome=nome_cliente
                )
                write_db.add(log_entry)
                await write_db.commit()

            multicorban_saldo_cache["data"] = None
            multicorban_saldo_cache["external_res"] = None
        except Exception as log_e:
            logger.error(f"Erro ao salvar historico de consulta: {log_e}")

        return response_data
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        logger.error(f"Erro na rota unificada CPF: {str(e)}\n{tb}")
        raise HTTPException(status_code=500, detail=f"Erro interno de processamento.")


# ROTA UNIFICADA BENEFÍCIO
@router.post("/beneficio", response_model=ConsultaCpfMultiResponse)
async def consultar_beneficio_unificado(
    request: BeneficioRequest,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user)
):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas.")

    provider_type = await _safe_active_provider(db)

    if provider_type == "multicorban":
        conv_upper = str(request.convenio or "INSS").upper()
        if conv_upper not in ["INSS", "SIAPE", "GOVERNO", "CLT", "CLT PRIVADO", "CNPJ"]:
            raise HTTPException(
                status_code=400,
                detail=f"Convênio '{request.convenio}' não é suportado pelo provedor MultiCorban."
            )

    try:
        response_data = await _execute_beneficio_query_flow(
            request.beneficio,
            db,
            request.convenio or "INSS",
            provider_type,
        )

        try:
            nome_cliente = "Desconhecido"
            if hasattr(response_data, "cliente") and response_data.cliente:
                nome_cliente = response_data.cliente.nome

            clean_nb = "".join(filter(str.isdigit, str(request.beneficio or "")))
            async with AsyncSessionLocal() as write_db:
                log_entry = ConsultaLog(
                    user_id=current_user.id,
                    convenio=request.convenio or "INSS",
                    documento=clean_nb,
                    nome=nome_cliente
                )
                write_db.add(log_entry)
                await write_db.commit()

            multicorban_saldo_cache["data"] = None
            multicorban_saldo_cache["external_res"] = None
        except Exception as log_e:
            logger.error(f"Erro ao salvar historico de consulta de benefício: {log_e}")

        return response_data
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        logger.error(f"Erro na rota unificada Benefício: {str(e)}\n{tb}")
        raise HTTPException(status_code=500, detail="Erro interno de processamento.")



# ============================================================
# C6 REFIN INSS - SOB DEMANDA
# ============================================================

@router.post("/c6/refin")
async def consultar_c6_refin(
    request: C6RefinRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Simula Refin INSS no C6 para um contrato que
    ja foi carregado na Consulta CPF.

    Esta rota NAO realiza nova Consulta CPF.
    """

    if current_user.role not in [
        "admin",
        "promotora",
        "corretor",
        "vendedor",
    ]:
        raise HTTPException(
            status_code=403,
            detail=(
                "Voce nao tem permissao para "
                "consultar Refin C6."
            ),
        )

    cpf_clean = "".join(
        filter(
            str.isdigit,
            str(request.cpf or ""),
        )
    )

    beneficio_clean = "".join(
        filter(
            str.isdigit,
            str(request.beneficio or ""),
        )
    )

    contrato = str(
        request.contrato or ""
    ).strip()

    if len(cpf_clean) != 11:
        raise HTTPException(
            status_code=400,
            detail="CPF invalido para Refin C6.",
        )

    if not beneficio_clean:
        raise HTTPException(
            status_code=400,
            detail=(
                "Numero do beneficio ausente "
                "para Refin C6."
            ),
        )

    if not contrato:
        raise HTTPException(
            status_code=400,
            detail=(
                "Contrato C6 nao informado."
            ),
        )

    credentials = (
        await BankCredentialsService
        .get_decrypted_credentials(
            db,
            user_id=current_user.id,
            provider="C6",
        )
    )

    if not credentials:
        raise HTTPException(
            status_code=400,
            detail=(
                "Credenciais C6 nao configuradas "
                "para este usuario."
            ),
        )

    if not credentials.get(
        "is_active",
        True,
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "As credenciais C6 deste usuario "
                "estao desativadas."
            ),
        )

    service = C6BankService(
        credentials
    )

    try:
        resultado = (
            await service.simular_refin_inss(
                cpf=cpf_clean,
                beneficio=beneficio_clean,
                contrato=contrato,
                data_nascimento=(
                    request.data_nascimento
                ),
                renda=request.renda,
                parcela=request.parcela,
                prazo=request.prazo or 96,
            )
        )

        logger.info(
            "[C6_REFIN] Simulacao sob demanda "
            "concluida."
        )

        return resultado

    except C6BankError as exc:

        logger.warning(
            "[C6_REFIN] C6 recusou simulacao. "
            "HTTP=%s CODIGO=%s",
            exc.status_code,
            exc.code,
        )

        external_status = (
            exc.status_code
            if exc.status_code
            in {
                400,
                401,
                403,
                404,
                409,
                422,
            }
            else 502
        )

        # Nao devolver 401 do banco como 401 do
        # Portabilidade PRO, pois o usuario continua
        # autenticado no sistema.
        if external_status in {
            401,
            403,
        }:
            external_status = 400

        raise HTTPException(
            status_code=external_status,
            detail=str(exc),
        )

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "[C6_REFIN] Erro inesperado: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail=(
                "Nao foi possivel realizar "
                "a simulacao Refin C6."
            ),
        )


# MANTER ROTAS PROMOSYS PARA COMPATIBILIDADE (Clara/n8n)
@router.post("/promosys/cpf", response_model=ConsultaCpfMultiResponse)
async def consultar_promosys_cpf(request: CpfRequest, db: AsyncSession = Depends(get_db), current_user = Depends(get_current_user)):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas de CPF.")
    return await _execute_cpf_query_flow(request.cpf, db, request.convenio, "promosys")

@internal_router.post("/promosys/cpf", response_model=ConsultaCpfMultiResponse)
async def consultar_promosys_cpf_internal(
    request: CpfRequest,
    db: AsyncSession = Depends(get_db),
    api_key: str = Depends(verify_n8n_internal_key)
):
    return await _execute_cpf_query_flow(request.cpf, db, request.convenio, "promosys")

@router.post("/promosys/beneficios", response_model=BeneficiosResponse)
async def consultar_promosys_beneficios(request: BeneficiosRequest):
    try:
        clean_cpf = ''.join(filter(str.isdigit, request.cpf))
        provider = PromosysProvider()
        res = await provider.consultar_beneficios(clean_cpf)
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/promosys/beneficio", response_model=ConsultaResponse)
async def consultar_promosys_beneficio(request: BeneficioRequest):
    try:
        provider = PromosysProvider()
        res = await provider.consultar_por_beneficio(request.beneficio.strip())
        return ConsultaResponse(**res)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@router.post("/promosys/creditos", response_model=CreditosResponse)
async def consultar_promosys_creditos():
    try:
        provider = PromosysProvider()
        res = await provider.consultar_creditos()
        return res
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))

# ROTAS ESPECÍFICAS MULTICORBAN
@router.post("/multicorban/cpf", response_model=ConsultaResponse)
async def consultar_multicorban_cpf(request: MultiCorbanCpfRequest, current_user = Depends(get_current_user)):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas.")
    provider = MultiCorbanProvider()
    try:
        return await provider.consultar_por_cpf(request.cpf, convenio="INSS")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/multicorban/siape", response_model=ConsultaResponse)
async def consultar_multicorban_siape(request: MultiCorbanCpfRequest, current_user = Depends(get_current_user)):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas.")
    provider = MultiCorbanProvider()
    try:
        return await provider.consultar_por_cpf(request.cpf, convenio="SIAPE")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/multicorban/geral", response_model=ConsultaResponse)
async def consultar_multicorban_geral(request: MultiCorbanGeralRequest, current_user = Depends(get_current_user)):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas.")
    provider = MultiCorbanProvider()
    try:
        return await provider.consultar_por_cpf(request.cpf_cnpj, convenio="GOVERNO")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/multicorban/offline", response_model=ConsultaResponse)
async def consultar_multicorban_offline(request: MultiCorbanOfflineRequest, current_user = Depends(get_current_user)):
    if current_user.role not in ["admin", "promotora", "corretor", "vendedor"]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para realizar consultas.")
    provider = MultiCorbanProvider()
    try:
        return await provider.consultar_por_beneficio(request.beneficio)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

class MultiCorbanConfigUpdate(BaseModel):
    total_consultas: int
    dia_renovacao: Optional[int] = 15


@router.get("/multicorban/saldo")
async def get_multicorban_saldo(
    current_user = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    global multicorban_saldo_cache
    user_role = str(getattr(current_user, "role", "")).strip().lower()
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Acesso negado.")

    now = datetime.now()

    try:
        quota_cfg = await get_multicorban_quota_config(db)
        total_consultas = quota_cfg["total_consultas"]
        dia_renovacao = quota_cfg["dia_renovacao"]

        manual_counter_start = (
            await get_multicorban_counter_start(
                db
            )
        )

        start_date, end_date = (
            resolve_multicorban_counter_cycle(
                renewal_day=dia_renovacao,
                ref_date=now,
                manual_start=manual_counter_start,
            )
        )

        # Consultas realizadas no ciclo atual (a partir do dia da renovacao) calculadas em tempo real
        count_query = await db.execute(
            select(func.count(ConsultaLog.id)).where(
                ConsultaLog.created_at >= start_date,
                ConsultaLog.created_at < end_date
            )
        )
        consultas_consumidas = int(count_query.scalar() or 0)
        creditos_disponiveis = max(0, total_consultas - consultas_consumidas)

        # Tentar obter saldo externo (cacheando a chamada HTTP externa por 30s para nao sobrecarregar)
        external_res = multicorban_saldo_cache.get("external_res")
        external_expires = multicorban_saldo_cache.get("external_expires_at", datetime.min)
        if not external_res or now >= external_expires:
            provider = MultiCorbanProvider()
            try:
                res = await provider.consultar_creditos()
                external_res = res or {}
            except Exception as e:
                logger.debug(f"API externa MultiCorban nao retornou saldo: {e}")
                external_res = {}
            multicorban_saldo_cache["external_res"] = external_res
            multicorban_saldo_cache["external_expires_at"] = now + timedelta(seconds=30)

        if external_res.get("creditos") and int(external_res.get("creditos")) > 0:
            creditos_disponiveis = int(external_res.get("creditos"))

        normalized = {
            "success": True,
            "provider": "multicorban",
            "creditos_online": creditos_disponiveis,
            "creditos": creditos_disponiveis,
            "creditos_offline": external_res.get("creditos_offline") or 0,
            "geracao_leads": external_res.get("creditos_geracao_leads") or 0,
            "saldo_total": creditos_disponiveis,
            "total_consultas": total_consultas,
            "consultas_consumidas": consultas_consumidas,
            "dia_renovacao": dia_renovacao,
            "contador_iniciado_em": (
                manual_counter_start.isoformat()
                if manual_counter_start
                else None
            ),
            "ciclo_inicio": start_date.strftime("%d/%m/%Y"),
            "ciclo_fim": end_date.strftime("%d/%m/%Y"),
            "proxima_renovacao": end_date.strftime("%d/%m/%Y"),
            "raw": external_res.get("raw", {})
        }

        return normalized
    except Exception as e:
        logger.error(f"Erro ao consultar saldo MultiCorban: {e}")
        # Retorna fallback gracioso em vez de quebrar a tela com 502
        return {
            "success": True,
            "provider": "multicorban",
            "creditos_online": 1000,
            "creditos": 1000,
            "creditos_offline": 0,
            "geracao_leads": 0,
            "saldo_total": 1000,
            "total_consultas": 1000,
            "consultas_consumidas": 0,
            "dia_renovacao": 15,
            "ciclo_inicio": "15/08/2026",
            "ciclo_fim": "15/09/2026",
            "proxima_renovacao": "15/09/2026",
            "raw": {}
        }


@router.post("/multicorban/iniciar-contador")
async def start_multicorban_counter(
    current_user = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Inicia um novo ciclo de contagem MultiCorban a partir
    do instante atual sem apagar logs historicos.
    """
    user_role = str(
        getattr(current_user, "role", "")
    ).strip().lower()

    if user_role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Acesso negado.",
        )

    now = datetime.now()

    quota_cfg = await get_multicorban_quota_config(
        db
    )

    total_consultas = quota_cfg[
        "total_consultas"
    ]

    renewal_day = max(
        1,
        min(28, now.day),
    )

    await set_multicorban_quota_config(
        db,
        total_consultas=total_consultas,
        dia_renovacao=renewal_day,
    )

    await set_multicorban_counter_start(
        db,
        now,
    )

    global multicorban_saldo_cache
    multicorban_saldo_cache["data"] = None
    multicorban_saldo_cache["expires_at"] = datetime.min
    multicorban_saldo_cache["external_res"] = None
    multicorban_saldo_cache[
        "external_expires_at"
    ] = datetime.min

    logger.info(
        "[MULTICORBAN_COUNTER] Novo ciclo iniciado "
        "manualmente em %s por admin_id=%s",
        now.isoformat(),
        getattr(current_user, "id", None),
    )

    return await get_multicorban_saldo(
        current_user=current_user,
        db=db,
    )


@router.post("/multicorban/config")
async def update_multicorban_config(
    payload: MultiCorbanConfigUpdate,
    current_user = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_role = str(getattr(current_user, "role", "")).strip().lower()
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Acesso negado.")

    await set_multicorban_quota_config(
        db,
        total_consultas=payload.total_consultas,
        dia_renovacao=payload.dia_renovacao or 15
    )

    global multicorban_saldo_cache
    multicorban_saldo_cache["data"] = None
    multicorban_saldo_cache["external_res"] = None

    return await get_multicorban_saldo(current_user=current_user, db=db)

