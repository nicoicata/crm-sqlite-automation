"""Motor de filtros declarativo.

La audiencia de una campana se describe en campana.yaml, no en codigo:

    audiencia:
      incluir:
        - visito_ultimos_meses: 6
        - tiene_tag: color
      excluir:
        - opt_out
        - recibio_ultimos_dias: 21
      orden: ultima_visita_desc
      limite: 50

Regla: se incluye a quien cumple TODOS los predicados de `incluir` y
NINGUNO de los de `excluir`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import config


class ErrorFiltro(ValueError):
    """Un filtro del YAML no se entiende o esta mal escrito."""


def _hoy() -> date:
    return datetime.now(config.TZ).date()


def _hace_dias(n: int) -> str:
    return (_hoy() - timedelta(days=int(n))).isoformat()


def _hace_meses(n: int) -> str:
    # Aproximacion de mes calendario suficiente para segmentar audiencias.
    return (_hoy() - timedelta(days=int(n) * 30)).isoformat()


# --- Predicados ------------------------------------------------------------
# Cada uno devuelve (fragmento_sql, params). El fragmento se evalua sobre
# la vista `vista_contactos`, alias `v`.

def _como_lista(valor) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, (list, tuple)):
        return [str(x) for x in valor]
    raise ErrorFiltro(f"se esperaba un texto o una lista, llego {valor!r}")


def _p_todos(_):
    return "1=1", []


def _p_opt_out(_):
    return "v.opt_out = 1", []


def _p_nunca_recibio(_):
    return "v.ultimo_envio IS NULL", []


def _p_sin_telefono(_):
    return "v.telefono IS NULL", []


def _p_visito_ultimos_dias(n):
    return "v.ultima_visita >= ?", [_hace_dias(n)]


def _p_visito_ultimos_meses(n):
    return "v.ultima_visita >= ?", [_hace_meses(n)]


def _p_sin_visita_hace_mas_de_dias(n):
    return "(v.ultima_visita IS NULL OR v.ultima_visita < ?)", [_hace_dias(n)]


def _p_sin_visita_hace_mas_de_meses(n):
    return "(v.ultima_visita IS NULL OR v.ultima_visita < ?)", [_hace_meses(n)]


def _p_recibio_ultimos_dias(n):
    return "(v.ultimo_envio IS NOT NULL AND substr(v.ultimo_envio,1,10) >= ?)", [_hace_dias(n)]


def _p_tiene_tag(valor):
    tags = _como_lista(valor)
    marcas = ",".join("?" * len(tags))
    return (
        f"EXISTS (SELECT 1 FROM tags t WHERE t.telefono = v.telefono AND t.tag IN ({marcas}))",
        tags,
    )


def _p_tiene_todos_los_tags(valor):
    tags = _como_lista(valor)
    marcas = ",".join("?" * len(tags))
    return (
        f"(SELECT COUNT(DISTINCT t.tag) FROM tags t WHERE t.telefono = v.telefono"
        f" AND t.tag IN ({marcas})) = {len(tags)}",
        tags,
    )


def _p_no_tiene_tag(valor):
    sql, params = _p_tiene_tag(valor)
    return f"NOT ({sql})", params


def _p_ticket_minimo(n):
    return "(v.ticket_promedio IS NOT NULL AND v.ticket_promedio >= ?)", [float(n)]


def _p_ticket_maximo(n):
    return "(v.ticket_promedio IS NOT NULL AND v.ticket_promedio <= ?)", [float(n)]


def _p_envios_90d_minimo(n):
    return "v.total_envios_90d >= ?", [int(n)]


def _p_cliente_desde_hace_mas_de_dias(n):
    return "(v.fecha_consentimiento IS NOT NULL AND v.fecha_consentimiento <= ?)", [_hace_dias(n)]


def _p_sin_chat_conocido(_):
    """Contactos que ya se saltaron por no tener conversacion previa.

    Ponerlo en `excluir` evita volver a buscarlas en el navegador en cada
    corrida: la primera vez ya se comprobo que no hay chat. Si alguna te
    escribe despues, se vuelve a incluir sola apenas se registre un envio.
    """
    return (
        "EXISTS (SELECT 1 FROM envios e WHERE e.telefono = v.telefono"
        "   AND e.resultado = 'saltado' AND e.motivo LIKE 'sin chat previo%')",
        [],
    )


PREDICADOS = {
    "todos": _p_todos,
    "opt_out": _p_opt_out,
    "nunca_recibio": _p_nunca_recibio,
    "visito_ultimos_dias": _p_visito_ultimos_dias,
    "visito_ultimos_meses": _p_visito_ultimos_meses,
    "sin_visita_hace_mas_de_dias": _p_sin_visita_hace_mas_de_dias,
    "sin_visita_hace_mas_de_meses": _p_sin_visita_hace_mas_de_meses,
    "recibio_ultimos_dias": _p_recibio_ultimos_dias,
    "tiene_tag": _p_tiene_tag,
    "tiene_todos_los_tags": _p_tiene_todos_los_tags,
    "no_tiene_tag": _p_no_tiene_tag,
    "ticket_minimo": _p_ticket_minimo,
    "ticket_maximo": _p_ticket_maximo,
    "envios_90d_minimo": _p_envios_90d_minimo,
    "cliente_desde_hace_mas_de_dias": _p_cliente_desde_hace_mas_de_dias,
    "sin_chat_conocido": _p_sin_chat_conocido,
}

# Predicados que no llevan valor (se escriben sueltos en la lista del YAML).
SIN_VALOR = {"todos", "opt_out", "nunca_recibio", "sin_chat_conocido"}

ORDENES = {
    "ultima_visita_desc": "v.ultima_visita DESC",
    "ultima_visita_asc": "v.ultima_visita ASC",
    "ticket_promedio_desc": "v.ticket_promedio DESC NULLS LAST",
    "ticket_promedio_asc": "v.ticket_promedio ASC NULLS LAST",
    "nombre": "v.nombre ASC",
    "aleatorio": "RANDOM()",
}


def _compilar(predicado) -> tuple[str, list]:
    if isinstance(predicado, str):
        nombre, valor = predicado, None
    elif isinstance(predicado, dict):
        if len(predicado) != 1:
            raise ErrorFiltro(
                f"cada filtro debe tener una sola clave, llego {list(predicado)}. "
                "Escribilos como items separados de la lista."
            )
        nombre, valor = next(iter(predicado.items()))
    else:
        raise ErrorFiltro(f"filtro no reconocido: {predicado!r}")

    if nombre not in PREDICADOS:
        disponibles = ", ".join(sorted(PREDICADOS))
        raise ErrorFiltro(f"filtro desconocido '{nombre}'. Disponibles: {disponibles}")

    if nombre in SIN_VALOR and valor not in (None, True):
        raise ErrorFiltro(f"el filtro '{nombre}' no lleva valor")
    if nombre not in SIN_VALOR and valor is None:
        raise ErrorFiltro(f"al filtro '{nombre}' le falta el valor")

    return PREDICADOS[nombre](valor)


@dataclass
class Audiencia:
    incluir: list = None
    excluir: list = None
    orden: str = "ultima_visita_desc"
    limite: int | None = None

    @classmethod
    def desde_yaml(cls, datos: dict) -> "Audiencia":
        if not isinstance(datos, dict):
            raise ErrorFiltro("la seccion `audiencia` debe ser un diccionario")
        desconocidas = set(datos) - {"incluir", "excluir", "orden", "limite"}
        if desconocidas:
            raise ErrorFiltro(f"claves no reconocidas en audiencia: {sorted(desconocidas)}")

        orden = datos.get("orden", "ultima_visita_desc")
        if orden not in ORDENES:
            raise ErrorFiltro(f"orden desconocido '{orden}'. Disponibles: {', '.join(ORDENES)}")

        return cls(
            incluir=list(datos.get("incluir") or ["todos"]),
            excluir=list(datos.get("excluir") or []),
            orden=orden,
            limite=datos.get("limite"),
        )

    def sql(self, cooldown_dias: int | None = None) -> tuple[str, list]:
        condiciones, params = [], []

        for pred in self.incluir:
            frag, p = _compilar(pred)
            condiciones.append(frag)
            params += p

        for pred in self.excluir:
            frag, p = _compilar(pred)
            condiciones.append(f"NOT ({frag})")
            params += p

        # Guardas duras: van siempre, diga lo que diga el YAML.
        condiciones.append("v.opt_out = 0")
        if cooldown_dias:
            frag, p = _p_recibio_ultimos_dias(cooldown_dias)
            condiciones.append(f"NOT ({frag})")
            params += p

        sql = (
            "SELECT v.telefono, v.nombre, v.ultima_visita, v.ticket_promedio,"
            " v.ultimo_envio, v.total_envios_90d, v.tags"
            " FROM vista_contactos v WHERE " + " AND ".join(condiciones)
            + f" ORDER BY {ORDENES[self.orden]}"
        )
        if self.limite:
            sql += " LIMIT ?"
            params.append(int(self.limite))
        return sql, params

    def resolver(self, con, cooldown_dias: int | None = None) -> list:
        sql, params = self.sql(cooldown_dias)
        return con.execute(sql, params).fetchall()
