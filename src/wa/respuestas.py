"""Lectura de respuestas -> opt_out automatico.

Se corre ANTES de cada campana. Recorre a las clientas a las que les
escribiste ultimamente, lee su ultima respuesta y marca opt_out a quien
contesto SALIR / NO / BAJA / STOP.

Criterio de deteccion: ante la duda, se marca la baja. Un falso positivo
solo significa que esa clienta no recibe promos; un falso negativo
significa escribirle a alguien que pidio no recibir mas. El error barato
es el primero.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

from . import bitacora
from .config import PALABRAS_BAJA
from .db import ahora, marcar_opt_out
from .navegador import WhatsApp


class ErrorDireccion(RuntimeError):
    """No se puede distinguir un mensaje propio de uno recibido.

    Se aborta antes de tocar la base: marcar bajas con esta duda seria peor
    que no revisar nada.
    """

# Frases completas que tambien cuentan como baja.
FRASES_BAJA = (
    "no quiero recibir",
    "no quiero mas",
    "no me manden",
    "no me mandes",
    "no me escriban",
    "no me escribas",
    "no mas mensajes",
    "sacame de la lista",
    "sacame de la base",
    "quitame de la lista",
    "borrame de la lista",
    "eliminame de la lista",
    "dejen de escribirme",
    "dejen de mandarme",
)

_PUNTUACION = re.compile(r"[^\w\s]", re.UNICODE)
_ESPACIOS = re.compile(r"\s+")


def _normalizar(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (texto or "").lower())
    sin_tildes = "".join(c for c in nfkd if not unicodedata.combining(c))
    return _ESPACIOS.sub(" ", _PUNTUACION.sub(" ", sin_tildes)).strip()


def es_baja(texto: str) -> bool:
    """True si la respuesta pide darse de baja."""
    limpio = _normalizar(texto)
    if not limpio:
        return False

    # Palabra suelta: 'salir', 'no', 'stop'. Se exige coincidencia exacta
    # para que 'no puedo el jueves' no cuente como baja.
    if limpio in PALABRAS_BAJA:
        return True

    # 'SALIR por favor', 'BAJA gracias': la palabra clave al principio de un
    # mensaje corto. 'no' queda afuera aca a proposito, es demasiado comun.
    if len(limpio) <= 25:
        for palabra in PALABRAS_BAJA - {"no"}:
            if limpio.startswith(palabra + " ") or limpio == palabra:
                return True

    return any(frase in limpio for frase in FRASES_BAJA)


@dataclass
class ResultadoRevision:
    revisados: int = 0
    con_respuesta: int = 0
    bajas_nuevas: int = 0
    ya_estaban: int = 0
    sin_chat: int = 0
    detalle_bajas: list[str] = field(default_factory=list)


def contactos_a_revisar(con, dias: int = 30) -> list:
    """Clientas a las que les escribiste en los ultimos `dias`."""
    return con.execute(
        "SELECT DISTINCT c.telefono, c.nombre, c.opt_out"
        "  FROM contactos c JOIN envios e ON e.telefono = c.telefono"
        " WHERE e.resultado = 'enviado' AND e.ts >= datetime('now', ?)"
        " ORDER BY e.ts DESC",
        (f"-{int(dias)} days",),
    ).fetchall()


def _guardar_respuesta(con, telefono: str, texto: str, baja: bool) -> None:
    huella = hashlib.sha1(f"{telefono}|{texto}".encode("utf-8")).hexdigest()
    con.execute(
        "INSERT OR IGNORE INTO respuestas (ts, telefono, texto, es_baja, huella)"
        " VALUES (?,?,?,?,?)",
        (ahora(), telefono, texto[:2000], int(baja), huella),
    )
    con.commit()


def revisar(con, dias: int = 30, avisar=print, visible: bool = True) -> ResultadoRevision:
    res = ResultadoRevision()
    pendientes = contactos_a_revisar(con, dias)

    if not pendientes:
        avisar(f"No hay envios en los ultimos {dias} dias: no hay respuestas que revisar.")
        return res

    avisar(f"Revisando respuestas de {len(pendientes)} clienta(s) de los ultimos {dias} dias.")

    wa = WhatsApp(visible=visible)
    try:
        wa.abrir()
        wa.esperar_sesion(avisar=avisar)

        verificado = False
        for fila in pendientes:
            tel, nombre = fila["telefono"], fila["nombre"]
            res.revisados += 1

            chat = wa.buscar_chat(tel, nombre)
            if not chat.existe:
                res.sin_chat += 1
                continue

            # GUARDA CRITICA. A estas clientas ya les escribimos, asi que en
            # su chat tiene que haber al menos un mensaje propio. Si no se
            # detecta ninguno, la deteccion de direccion esta rota y leeriamos
            # NUESTRO mensaje como si fuera la respuesta de la clienta. Y
            # nuestro texto dice "responde SALIR", asi que marcaria de baja a
            # todas. Antes de eso, se aborta.
            if not verificado:
                if not wa.direccion_confiable():
                    raise ErrorDireccion(
                        "no puedo distinguir tus mensajes de los de la clienta en el DOM\n"
                        f"de WhatsApp Web (revisado el chat de {nombre}).\n\n"
                        "Si siguiera, leeria TU propio mensaje como si fuera su respuesta,\n"
                        "y como tu texto dice 'responde SALIR', marcaria de baja a todas.\n\n"
                        "Se aborta sin tocar la base. Hay que actualizar los selectores de\n"
                        "direccion en wa/navegador.py (direccion_confiable y\n"
                        "_JS_ULTIMO_ENTRANTE) contra el HTML actual de WhatsApp Web."
                    )
                verificado = True

            texto = wa.leer_ultimo_entrante()
            if not texto:
                continue
            res.con_respuesta += 1

            baja = es_baja(texto)
            _guardar_respuesta(con, tel, texto, baja)
            if not baja:
                continue

            if fila["opt_out"]:
                res.ya_estaban += 1
                continue

            if marcar_opt_out(con, tel, f"respondio: {texto[:120]}"):
                res.bajas_nuevas += 1
                res.detalle_bajas.append(f"{nombre} ({tel}): \"{texto[:60]}\"")
                bitacora.suceso("opt_out", telefono=tel, nombre=nombre, texto=texto[:200])
                avisar(f"  BAJA -> {nombre} ({tel}): \"{texto[:60]}\"")
    finally:
        wa.cerrar()

    return res


def marcar_manual(con, telefono: str, motivo: str = "pedido manual") -> bool:
    return marcar_opt_out(con, telefono, motivo)
