"""Log append-only en JSONL.

La tabla `envios` de SQLite ya es append-only y es la fuente de verdad
para reanudar. Este archivo es la copia en texto plano: se abre en modo
'a', una linea por evento, y sirve si la base se corrompe o si queres
mirar el historial sin abrir SQLite.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config
from .db import ahora


def escribir(evento: dict, ruta: Path | None = None) -> None:
    ruta = ruta or config.LOG_ENVIOS
    ruta.parent.mkdir(parents=True, exist_ok=True)
    evento = {"ts": ahora(), **evento}
    with ruta.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(evento, ensure_ascii=False) + "\n")
        fh.flush()


def envio(campana: str, telefono: str, resultado: str, motivo: str = "", **extra) -> None:
    escribir(
        {
            "tipo": "envio",
            "campana": campana,
            "telefono": telefono,
            "resultado": resultado,
            "motivo": motivo,
            **extra,
        }
    )


def suceso(tipo: str, **datos) -> None:
    escribir({"tipo": tipo, **datos})


def leer(ruta: Path | None = None) -> list[dict]:
    ruta = ruta or config.LOG_ENVIOS
    if not ruta.is_file():
        return []
    eventos = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea:
            continue
        try:
            eventos.append(json.loads(linea))
        except json.JSONDecodeError:
            continue
    return eventos
