"""Normalizacion estricta de telefonos a E.164.

El script viejo le pegaba '+57' a cualquier cosa no vacia, incluso a
numeros de 7 o de 21 digitos. Aca un numero que no cumple la forma de un
celular colombiano se rechaza con motivo, y nunca llega al navegador.
"""

from __future__ import annotations

import re

from .config import INDICATIVO_PAIS, LARGO_CELULAR_CO, PREFIJO_CELULAR_CO

_NO_DIGITO = re.compile(r"\D")


def normalizar(bruto) -> tuple[str | None, str | None]:
    """Devuelve (telefono_e164, None) o (None, motivo_del_rechazo)."""
    if bruto is None:
        return None, "vacio"

    texto = str(bruto).strip()
    if not texto or texto.lower() in {"nan", "none", "sin_tel"}:
        return None, "vacio"

    # pandas suele traer los telefonos como float: 3000000001.0
    if texto.endswith(".0"):
        texto = texto[:-2]

    digitos = _NO_DIGITO.sub("", texto)
    if not digitos:
        return None, "sin digitos"

    # Ya viene con indicativo de pais.
    if digitos.startswith(INDICATIVO_PAIS) and len(digitos) == len(INDICATIVO_PAIS) + LARGO_CELULAR_CO:
        digitos = digitos[len(INDICATIVO_PAIS):]

    if len(digitos) != LARGO_CELULAR_CO:
        return None, f"largo invalido ({len(digitos)} digitos, se esperaban {LARGO_CELULAR_CO})"

    if not digitos.startswith(PREFIJO_CELULAR_CO):
        return None, f"no es celular (empieza por {digitos[0]}, se esperaba {PREFIJO_CELULAR_CO})"

    return f"+{INDICATIVO_PAIS}{digitos}", None


def solo_digitos(e164: str) -> str:
    """'+573000000001' -> '573000000001' (formato que usa el chat de WhatsApp)."""
    return _NO_DIGITO.sub("", e164)
