"""Ventana horaria, tandas y esperas.

Todo el tiempo se mide en hora Colombia. Fuera de la ventana el proceso
espera; nunca envia y nunca "adelanta" mensajes.
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timedelta

from . import config


def ahora() -> datetime:
    return datetime.now(config.TZ)


def _hhmm(texto: str) -> tuple[int, int]:
    h, m = str(texto).split(":")
    return int(h), int(m)


def dias_permitidos(horario: dict) -> set[int]:
    """{'lun','mar',...} -> {0,1,...} segun datetime.weekday()."""
    return {config.DIAS_SEMANA[d] for d in horario["dias"] if d in config.DIAS_SEMANA}


def en_ventana(horario: dict, momento: datetime | None = None) -> bool:
    momento = momento or ahora()
    if momento.weekday() not in dias_permitidos(horario):
        return False
    h_desde, m_desde = _hhmm(horario["desde"])
    h_hasta, m_hasta = _hhmm(horario["hasta"])
    minutos = momento.hour * 60 + momento.minute
    return h_desde * 60 + m_desde <= minutos < h_hasta * 60 + m_hasta


def proxima_apertura(horario: dict, momento: datetime | None = None) -> datetime:
    """Cuando vuelve a abrirse la ventana. Si ya esta abierta, devuelve ahora."""
    momento = momento or ahora()
    if en_ventana(horario, momento):
        return momento

    h_desde, m_desde = _hhmm(horario["desde"])
    permitidos = dias_permitidos(horario)
    if not permitidos:
        raise ValueError("el horario no tiene ningun dia permitido")

    candidato = momento.replace(hour=h_desde, minute=m_desde, second=0, microsecond=0)
    if candidato <= momento:
        candidato += timedelta(days=1)

    # Como maximo hay que avanzar 7 dias para encontrar un dia permitido.
    for _ in range(8):
        if candidato.weekday() in permitidos:
            return candidato
        candidato += timedelta(days=1)
    raise ValueError("no se encontro una proxima apertura en los proximos 7 dias")


def cierre_de_hoy(horario: dict, momento: datetime | None = None) -> datetime:
    momento = momento or ahora()
    h, m = _hhmm(horario["hasta"])
    return momento.replace(hour=h, minute=m, second=0, microsecond=0)


def describir_ventana(horario: dict) -> str:
    dias = ", ".join(horario["dias"])
    return f"{horario['desde']}-{horario['hasta']} ({dias}), hora Colombia"


def esperar_hasta_ventana(horario: dict, avisar=print, verificar_cada: int = 60) -> None:
    """Bloquea hasta que se abra la ventana. Avisa una sola vez."""
    if en_ventana(horario):
        return
    objetivo = proxima_apertura(horario)
    avisar(
        f"Fuera de la ventana horaria ({describir_ventana(horario)}). "
        f"Esperando hasta {objetivo:%Y-%m-%d %H:%M}."
    )
    while not en_ventana(horario):
        restante = (proxima_apertura(horario) - ahora()).total_seconds()
        time.sleep(max(1, min(verificar_cada, restante)))
    avisar(f"Ventana abierta ({ahora():%H:%M}). Reanudando.")


# --- Esperas ---------------------------------------------------------------
# Deliberadamente lentas. El objetivo no es esconder nada: es no saturar y
# que el ritmo se parezca al de una persona escribiendo de verdad.

def espera_entre_mensajes(limites: dict) -> int:
    return random.randint(limites["espera_min_seg"], limites["espera_max_seg"])


def pausa_entre_tandas(limites: dict) -> int:
    return random.randint(limites["pausa_tanda_min_seg"], limites["pausa_tanda_max_seg"])


def tamano_de_tanda(limites: dict) -> int:
    return random.randint(limites["tanda_min"], limites["tanda_max"])


def dormir(segundos: float, avisar=None, motivo: str = "") -> None:
    if avisar and segundos >= 60:
        avisar(f"Pausa de {segundos / 60:.0f} min{(' - ' + motivo) if motivo else ''}.")
    time.sleep(segundos)
