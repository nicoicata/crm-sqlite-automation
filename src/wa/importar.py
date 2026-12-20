"""Importa el Excel de visitas al CRM (contactos.db).

Es idempotente: podes volver a correrlo cada mes con el Excel completo.
Las visitas ya cargadas se reconocen por huella y no se duplican; los
contactos se actualizan (nombre, ultima visita, tags) sin tocar opt_out.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from . import config
from .db import ahora
from .telefono import normalizar

# Fechas anteriores a esto son seriales de Excel mal parseados (1900, 1905, 1970).
FECHA_MINIMA_VALIDA = date(2015, 1, 1)

COLUMNAS_REQUERIDAS = {"nombre", "telefono", "fecha", "observacion"}


@dataclass
class ResultadoImport:
    filas_leidas: int = 0
    contactos_nuevos: int = 0
    contactos_actualizados: int = 0
    visitas_nuevas: int = 0
    visitas_repetidas: int = 0
    descartes: dict[str, int] = field(default_factory=dict)
    ejemplos_descarte: list[str] = field(default_factory=list)

    def descartar(self, motivo: str, detalle: str = "") -> None:
        self.descartes[motivo] = self.descartes.get(motivo, 0) + 1
        if detalle and len(self.ejemplos_descarte) < 15:
            self.ejemplos_descarte.append(f"{motivo}: {detalle}")


def _sin_tildes(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalizar_nombre(bruto) -> str | None:
    """'  MARIA   jose LOPEZ ' -> 'Maria Jose Lopez'."""
    if bruto is None:
        return None
    texto = re.sub(r"\s+", " ", str(bruto).strip())
    if not texto or texto.lower() in {"nan", "none"}:
        return None
    return texto.title()


def primer_nombre(nombre: str) -> str:
    partes = nombre.split()
    return partes[0] if partes else nombre


def derivar_tags(observacion: str) -> set[str]:
    """Saca etiquetas del texto libre de la observacion."""
    texto = _sin_tildes(str(observacion).lower())
    encontradas = set()
    for tag, palabras in config.MAPA_TAGS.items():
        for palabra in palabras:
            if _sin_tildes(palabra) in texto:
                encontradas.add(tag)
                break
    return encontradas


def _huella(telefono: str, fecha: str, estilista, observacion) -> str:
    crudo = f"{telefono}|{fecha}|{estilista}|{observacion}"
    return hashlib.sha1(crudo.encode("utf-8")).hexdigest()


def importar_excel(con, ruta_excel: Path, hoja=0) -> ResultadoImport:
    res = ResultadoImport()

    df = pd.read_excel(ruta_excel, sheet_name=hoja)
    df.columns = [_sin_tildes(str(c)).strip().lower().replace(" ", "_") for c in df.columns]

    faltantes = COLUMNAS_REQUERIDAS - set(df.columns)
    if faltantes:
        raise ValueError(
            f"Al Excel le faltan columnas: {sorted(faltantes)}. "
            f"Tiene: {sorted(df.columns)}"
        )

    res.filas_leidas = len(df)
    df["fecha"] = pd.to_datetime(df["fecha"], errors="coerce")

    # ---- Primera pasada: filas validas, agrupadas por telefono -------------
    por_telefono: dict[str, list[dict]] = {}

    for _, fila in df.iterrows():
        tel, motivo = normalizar(fila.get("telefono"))
        if tel is None:
            res.descartar(f"telefono {motivo}", str(fila.get("nombre"))[:40])
            continue

        nombre = normalizar_nombre(fila.get("nombre"))
        if nombre is None:
            res.descartar("sin nombre", tel)
            continue

        fecha = fila["fecha"]
        if pd.isna(fecha):
            res.descartar("fecha ilegible", f"{nombre} / {fila.get('fecha')}")
            continue
        if fecha.date() < FECHA_MINIMA_VALIDA:
            res.descartar("fecha fuera de rango", f"{nombre} / {fecha.date()}")
            continue

        por_telefono.setdefault(tel, []).append(
            {
                "nombre": nombre,
                "fecha": fecha.date().isoformat(),
                "estilista": normalizar_nombre(fila.get("estilista")),
                "observacion": str(fila.get("observacion") or "").strip(),
            }
        )

    # ---- Segunda pasada: upsert de contactos, visitas y tags --------------
    for tel, visitas in por_telefono.items():
        visitas.sort(key=lambda v: v["fecha"])
        primera = visitas[0]["fecha"]
        ultima = visitas[-1]["fecha"]
        # El nombre de la visita mas reciente gana: es el mas actualizado.
        nombre = visitas[-1]["nombre"]

        existente = con.execute(
            "SELECT telefono, fecha_consentimiento FROM contactos WHERE telefono = ?", (tel,)
        ).fetchone()

        if existente is None:
            con.execute(
                "INSERT INTO contactos (telefono, nombre, fecha_consentimiento,"
                " primera_visita, ultima_visita, creado, actualizado)"
                " VALUES (?,?,?,?,?,?,?)",
                (tel, nombre, primera, primera, ultima, ahora(), ahora()),
            )
            res.contactos_nuevos += 1
        else:
            # fecha_consentimiento: la primera visita registrada. Si un import
            # posterior trae una visita mas vieja, se corrige hacia atras.
            con.execute(
                "UPDATE contactos SET nombre = ?,"
                " primera_visita = MIN(COALESCE(primera_visita, ?), ?),"
                " fecha_consentimiento = MIN(COALESCE(fecha_consentimiento, ?), ?),"
                " ultima_visita = MAX(COALESCE(ultima_visita, ?), ?),"
                " actualizado = ? WHERE telefono = ?",
                (nombre, primera, primera, primera, primera, ultima, ultima, ahora(), tel),
            )
            res.contactos_actualizados += 1

        tags = set()
        for v in visitas:
            huella = _huella(tel, v["fecha"], v["estilista"], v["observacion"])
            cur = con.execute(
                "INSERT OR IGNORE INTO visitas (telefono, fecha, estilista, observacion, huella)"
                " VALUES (?,?,?,?,?)",
                (tel, v["fecha"], v["estilista"], v["observacion"], huella),
            )
            if cur.rowcount:
                res.visitas_nuevas += 1
            else:
                res.visitas_repetidas += 1
            tags |= derivar_tags(v["observacion"])

        for tag in tags:
            con.execute("INSERT OR IGNORE INTO tags (telefono, tag) VALUES (?,?)", (tel, tag))

    con.commit()
    return res
