"""Look up public bank and branch identifiers without sending customer data."""
import asyncio
from time import monotonic

import httpx

from app.utils.bank_catalog import BANK_CATALOG

DIRECTORY_URL = "https://olinda.bcb.gov.br/olinda/servico/Informes_Agencias/versao/v1/odata/Agencias"
_directory = {}
_expires_at = 0
_lock = asyncio.Lock()


async def branch_locations(client):
    global _directory, _expires_at
    async with _lock:
        if monotonic() < _expires_at:
            return _directory
        response = await client.get(DIRECTORY_URL, params={
            "$select": "CnpjBase,CodigoCompe,Municipio,UF", "$top": 50000,
        })
        response.raise_for_status()
        rows = response.json()["value"]
        if not rows:
            raise ValueError("Empty branch directory")
        locations = {}
        for row in rows:
            agency = row.get("CodigoCompe")
            if agency and agency.isascii() and agency.isdigit() and row.get("Municipio") and row.get("UF"):
                key = (row["CnpjBase"], int(agency))
                locations.setdefault(key, set()).add((row["Municipio"], row["UF"]))
        _directory = locations
        _expires_at = monotonic() + 86400
        return _directory


async def lookup_branch(bank_code, agency):
    result = {"banco": BANK_CATALOG.get(bank_code), "local": None, "indisponivel": False}
    async with httpx.AsyncClient(timeout=8) as client:
        try:
            response = await client.get(f"https://brasilapi.com.br/api/banks/v1/{int(bank_code)}")
            if response.status_code == 404:
                return result
            response.raise_for_status()
            bank = response.json()
            result["banco"] = bank.get("fullName") or bank.get("name") or result["banco"]
            if agency is not None and bank.get("ispb"):
                locations = (await branch_locations(client)).get((bank["ispb"], int(agency)), set())
                if len(locations) == 1:
                    city, state = next(iter(locations))
                    result["local"] = f"{city.title()} - {state}"
        except (httpx.HTTPError, ValueError, KeyError):
            result["indisponivel"] = True
    return result
