"""Esquema SQLite y acceso a la base.

Decision de diseno importante: `ultimo_envio` y `total_envios_90d` NO se
guardan como columnas editables. Se derivan de la tabla `envios`, que es
append-only. Asi no pueden quedar desincronizados si el proceso se cae a
mitad de una tanda. La vista `vista_contactos` los expone ya calculados.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import config

ESQUEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- Una fila por clienta. La llave es el telefono normalizado a E.164.
CREATE TABLE IF NOT EXISTS contactos (
    telefono             TEXT PRIMARY KEY,
    nombre               TEXT NOT NULL,
    fecha_consentimiento TEXT,             -- ISO; primera visita registrada
    primera_visita       TEXT,
    ultima_visita        TEXT,
    ticket_promedio      REAL,             -- NULL por ahora (ver README)
    opt_out              INTEGER NOT NULL DEFAULT 0,
    opt_out_fecha        TEXT,
    opt_out_motivo       TEXT,
    notas                TEXT,
    creado               TEXT NOT NULL,
    actualizado          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    telefono TEXT NOT NULL REFERENCES contactos(telefono) ON DELETE CASCADE,
    tag      TEXT NOT NULL,
    PRIMARY KEY (telefono, tag)
);
CREATE INDEX IF NOT EXISTS idx_tags_tag ON tags(tag);

-- Historial de servicios. `huella` hace el import idempotente: podes volver
-- a cargar el Excel completo cada mes sin duplicar filas.
CREATE TABLE IF NOT EXISTS visitas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    telefono    TEXT NOT NULL REFERENCES contactos(telefono) ON DELETE CASCADE,
    fecha       TEXT NOT NULL,
    estilista   TEXT,
    observacion TEXT,
    valor       REAL,
    huella      TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_visitas_tel ON visitas(telefono, fecha DESC);

-- Append-only. Nunca se hace UPDATE ni DELETE sobre esta tabla.
CREATE TABLE IF NOT EXISTS envios (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    campana   TEXT NOT NULL,
    telefono  TEXT NOT NULL,
    resultado TEXT NOT NULL,   -- enviado | saltado | fallo
    motivo    TEXT,
    variante  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_envios_tel ON envios(telefono, ts DESC);
CREATE INDEX IF NOT EXISTS idx_envios_campana ON envios(campana, ts DESC);

-- Respuestas leidas de WhatsApp, para auditar el opt-out automatico.
CREATE TABLE IF NOT EXISTS respuestas (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT NOT NULL,
    telefono TEXT NOT NULL,
    texto    TEXT NOT NULL,
    es_baja  INTEGER NOT NULL DEFAULT 0,
    huella   TEXT NOT NULL UNIQUE
);

CREATE VIEW IF NOT EXISTS vista_contactos AS
SELECT
    c.*,
    (SELECT MAX(e.ts) FROM envios e
      WHERE e.telefono = c.telefono AND e.resultado = 'enviado')          AS ultimo_envio,
    (SELECT COUNT(*) FROM envios e
      WHERE e.telefono = c.telefono AND e.resultado = 'enviado'
        AND e.ts >= datetime('now', '-90 days'))                          AS total_envios_90d,
    (SELECT GROUP_CONCAT(t.tag, ',') FROM tags t
      WHERE t.telefono = c.telefono)                                      AS tags
FROM contactos c;
"""


def ahora() -> str:
    """Timestamp ISO en hora Colombia, sin microsegundos."""
    return datetime.now(config.TZ).replace(microsecond=0).isoformat()


def conectar(ruta: Path | None = None) -> sqlite3.Connection:
    ruta = ruta or config.BD
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ruta, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(ESQUEMA)
    return con


@contextmanager
def abrir(ruta: Path | None = None):
    con = conectar(ruta)
    try:
        yield con
        con.commit()
    finally:
        con.close()


def registrar_envio(
    con: sqlite3.Connection,
    campana: str,
    telefono: str,
    resultado: str,
    motivo: str | None = None,
    variante: int | None = None,
) -> None:
    """Escribe UNA fila de envio y hace commit inmediato.

    El commit por mensaje es deliberado: si el proceso se cae en el mensaje
    31 de 50, los 30 anteriores ya estan en disco y no se reenvian.
    """
    con.execute(
        "INSERT INTO envios (ts, campana, telefono, resultado, motivo, variante)"
        " VALUES (?,?,?,?,?,?)",
        (ahora(), campana, telefono, resultado, motivo, variante),
    )
    con.commit()


def marcar_opt_out(con: sqlite3.Connection, telefono: str, motivo: str) -> bool:
    """Marca opt_out. Devuelve True si cambio algo."""
    cur = con.execute(
        "UPDATE contactos SET opt_out = 1, opt_out_fecha = ?, opt_out_motivo = ?,"
        " actualizado = ? WHERE telefono = ? AND opt_out = 0",
        (ahora(), motivo, ahora(), telefono),
    )
    con.commit()
    return cur.rowcount > 0


def enviados_de_campana(con: sqlite3.Connection, campana: str) -> set[str]:
    """Telefonos que ya recibieron esta campana. Base para reanudar."""
    filas = con.execute(
        "SELECT DISTINCT telefono FROM envios WHERE campana = ? AND resultado = 'enviado'",
        (campana,),
    ).fetchall()
    return {f["telefono"] for f in filas}


def enviados_hoy(con: sqlite3.Connection, campana: str | None = None) -> int:
    """Cuantos mensajes se enviaron hoy (hora Colombia). Para el tope diario."""
    hoy = datetime.now(config.TZ).date().isoformat()
    sql = "SELECT COUNT(*) n FROM envios WHERE resultado = 'enviado' AND substr(ts,1,10) = ?"
    params: list = [hoy]
    if campana:
        sql += " AND campana = ?"
        params.append(campana)
    return con.execute(sql, params).fetchone()["n"]
