"""Carga y validacion de campanas.

Una campana es una carpeta:

    campanas/<nombre>/
        campana.yaml     audiencia, limites, horario, estado, chat_nuevo
        mensaje.txt      variantes separadas por una linea con '---'
        media/           adjuntos numerados: 01-foto.jpg, 02-video.mp4

TODA la validacion ocurre aca, antes de abrir el navegador. Si algo no
sirve -- un formato de media que WhatsApp no acepta, un archivo muy
grande, una variante sin la linea de baja -- la campana no arranca.
"""

from __future__ import annotations

import re
import string
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import config
from .filtros import Audiencia, ErrorFiltro

ESTADOS = {"borrador", "activa", "pausada", "terminada"}
SEPARADOR_VARIANTES = re.compile(r"^-{3,}\s*$", re.MULTILINE)
PREFIJO_MEDIA = re.compile(r"^(\d{2,})[-_]")

VARIABLES_PERMITIDAS = {"nombre", "nombre_completo", "salon"}
MIN_VARIANTES, MAX_VARIANTES = 3, 5

# Para detectar la linea de baja hacen falta las dos cosas: la palabra clave
# que la clienta tiene que responder, y el verbo que se lo pide.
# Se comparan sin tildes, asi 'respondeme' y 'respondeme' dan lo mismo.
_PALABRAS_BAJA = ("salir", "baja", "stop")
_VERBOS_BAJA = ("responde", "respond", "escrib", "contesta", "manda", "avisa")


class ErrorCampana(ValueError):
    """La campana esta mal armada. Se levanta antes de enviar nada."""


@dataclass
class Adjunto:
    orden: int
    ruta: Path
    tipo: str
    tamano: int

    @property
    def nombre(self) -> str:
        return self.ruta.name


@dataclass
class Campana:
    nombre: str
    carpeta: Path
    estado: str
    descripcion: str
    audiencia: Audiencia
    limites: dict
    horario: dict
    variantes: list[str]
    adjuntos: list[Adjunto] = field(default_factory=list)
    salon: str = ""
    # Si no hay conversacion previa, abrirla. Apagado por defecto: ver la
    # invariante 6 en CLAUDE.md. Solo se prende campana por campana, y a
    # sabiendas de que a esas clientas les llega un mensaje de un numero
    # que no tienen agendado.
    chat_nuevo: bool = False

    @property
    def cooldown_dias(self) -> int:
        return int(self.limites["cooldown_contacto_dias"])

    def render(self, variante: int, nombre_completo: str) -> str:
        partes = nombre_completo.split()
        return self.variantes[variante].format(
            nombre=partes[0] if partes else nombre_completo,
            nombre_completo=nombre_completo,
            salon=self.salon,
        )


# --------------------------------------------------------------------------
# Validadores
# --------------------------------------------------------------------------

def _tipo_media(sufijo: str) -> str:
    if sufijo in config.MEDIA_IMAGEN:
        return "imagen"
    if sufijo in config.MEDIA_VIDEO:
        return "video"
    return "documento"


def _validar_media(carpeta: Path, errores: list[str]) -> list[Adjunto]:
    dir_media = carpeta / "media"
    if not dir_media.is_dir():
        return []

    adjuntos: list[Adjunto] = []
    vistos: dict[int, str] = {}

    for ruta in sorted(dir_media.iterdir()):
        if ruta.name.startswith(".") or ruta.suffix.lower() == ".md":
            continue
        if ruta.is_dir():
            errores.append(f"media/{ruta.name} es una carpeta; solo se aceptan archivos sueltos")
            continue

        m = PREFIJO_MEDIA.match(ruta.name)
        if not m:
            errores.append(
                f"media/{ruta.name} no tiene prefijo numerico. "
                "El orden de envio lo da el prefijo: 01-foto.jpg, 02-video.mp4"
            )
            continue
        orden = int(m.group(1))
        if orden in vistos:
            errores.append(
                f"media/{ruta.name} repite el prefijo {orden:02d}, ya usado por "
                f"{vistos[orden]}. El orden quedaria indefinido."
            )
            continue
        vistos[orden] = ruta.name

        sufijo = ruta.suffix.lower()
        if sufijo not in config.MEDIA_SOPORTADA:
            errores.append(
                f"media/{ruta.name}: WhatsApp Web no acepta '{sufijo}'. "
                f"Soportados: {', '.join(sorted(config.MEDIA_SOPORTADA))}"
            )
            continue

        tipo = _tipo_media(sufijo)
        tamano = ruta.stat().st_size
        maximo = config.TAMANO_MAX[tipo]
        if tamano == 0:
            errores.append(f"media/{ruta.name} esta vacio (0 bytes)")
            continue
        if tamano > maximo:
            errores.append(
                f"media/{ruta.name}: pesa {tamano / config.MB:.1f} MB y el maximo para "
                f"{tipo} es {maximo / config.MB:.0f} MB"
            )
            continue

        adjuntos.append(Adjunto(orden=orden, ruta=ruta, tipo=tipo, tamano=tamano))

    adjuntos.sort(key=lambda a: a.orden)
    return adjuntos


def _sin_tildes(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _tiene_linea_de_baja(texto: str) -> bool:
    bajo = _sin_tildes(texto)
    return any(p in bajo for p in _PALABRAS_BAJA) and any(v in bajo for v in _VERBOS_BAJA)


def _validar_variantes(carpeta: Path, errores: list[str]) -> list[str]:
    ruta = carpeta / "mensaje.txt"
    if not ruta.is_file():
        errores.append("falta mensaje.txt")
        return []

    crudo = ruta.read_text(encoding="utf-8")
    variantes = [v.strip() for v in SEPARADOR_VARIANTES.split(crudo)]
    variantes = [v for v in variantes if v]

    if not variantes:
        errores.append("mensaje.txt esta vacio")
        return []
    if not MIN_VARIANTES <= len(variantes) <= MAX_VARIANTES:
        errores.append(
            f"mensaje.txt tiene {len(variantes)} variante(s); se esperan entre "
            f"{MIN_VARIANTES} y {MAX_VARIANTES}, separadas por una linea con '---'"
        )

    for i, texto in enumerate(variantes, 1):
        campos = {nombre for _, nombre, _, _ in string.Formatter().parse(texto) if nombre}
        desconocidos = campos - VARIABLES_PERMITIDAS
        if desconocidos:
            errores.append(
                f"variante {i}: variable(s) desconocida(s) {sorted(desconocidos)}. "
                f"Permitidas: {sorted(VARIABLES_PERMITIDAS)}"
            )
        if not campos & {"nombre", "nombre_completo"}:
            errores.append(f"variante {i}: no usa {{nombre}}; el mensaje saldria impersonal")
        if not _tiene_linea_de_baja(texto):
            errores.append(
                f"variante {i}: falta la linea de baja. Tiene que decir claramente "
                "como darse de baja (ej: 'respondeme SALIR y te saco de la lista')"
            )
        if len(texto) > 4000:
            errores.append(
                f"variante {i}: {len(texto)} caracteres, demasiado largo para un mensaje"
            )

    return variantes


def _validar_limites(crudo: dict, errores: list[str]) -> dict:
    limites = dict(config.LIMITES_DEFECTO)
    desconocidas = set(crudo or {}) - set(limites)
    if desconocidas:
        errores.append(f"limites no reconocidos: {sorted(desconocidas)}")
    limites.update({k: v for k, v in (crudo or {}).items() if k in limites})

    for clave, valor in limites.items():
        if not isinstance(valor, int) or isinstance(valor, bool) or valor <= 0:
            errores.append(f"limites.{clave} debe ser un entero positivo, llego {valor!r}")

    pares = [
        ("tanda_min", "tanda_max"),
        ("espera_min_seg", "espera_max_seg"),
        ("pausa_tanda_min_seg", "pausa_tanda_max_seg"),
    ]
    for menor, mayor in pares:
        if isinstance(limites.get(menor), int) and isinstance(limites.get(mayor), int):
            if limites[menor] > limites[mayor]:
                errores.append(
                    f"limites.{menor} ({limites[menor]}) es mayor que {mayor} ({limites[mayor]})"
                )

    if isinstance(limites.get("espera_min_seg"), int) and limites["espera_min_seg"] < 20:
        errores.append("limites.espera_min_seg por debajo de 20s: demasiado rapido, subilo")
    if isinstance(limites.get("tope_diario"), int) and limites["tope_diario"] > 120:
        errores.append("limites.tope_diario por encima de 120: demasiado alto, bajalo")
    return limites


def _validar_horario(crudo: dict, errores: list[str]) -> dict:
    horario = dict(config.HORARIO_DEFECTO)
    horario.update(crudo or {})

    for clave in ("desde", "hasta"):
        valor = str(horario[clave])
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", valor):
            errores.append(f"horario.{clave} debe tener formato HH:MM, llego {valor!r}")
    if str(horario["desde"]) >= str(horario["hasta"]):
        errores.append(
            f"horario.desde ({horario['desde']}) no es anterior a hasta ({horario['hasta']})"
        )

    dias = horario.get("dias") or []
    if not dias:
        errores.append("horario.dias esta vacio: no habria ningun dia para enviar")
    malos = [d for d in dias if d not in config.DIAS_SEMANA]
    if malos:
        errores.append(
            f"horario.dias tiene valores invalidos {malos}. Usa: {list(config.DIAS_SEMANA)}"
        )
    return horario


def cargar(nombre_o_ruta, estricto: bool = True) -> Campana:
    """Carga una campana y valida todo.

    Levanta ErrorCampana con la lista completa de problemas de una vez,
    no de a uno, para que puedas arreglarlos todos juntos.
    """
    carpeta = Path(nombre_o_ruta)
    if not carpeta.is_dir():
        carpeta = config.DIR_CAMPANAS / str(nombre_o_ruta)
    if not carpeta.is_dir():
        raise ErrorCampana(
            f"no existe la campana '{nombre_o_ruta}'. Disponibles: {listar() or '(ninguna)'}"
        )

    ruta_yaml = carpeta / "campana.yaml"
    if not ruta_yaml.is_file():
        raise ErrorCampana(f"{carpeta.name}: falta campana.yaml")

    try:
        datos = yaml.safe_load(ruta_yaml.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ErrorCampana(f"{carpeta.name}: campana.yaml no es YAML valido -> {e}") from e

    errores: list[str] = []

    nombre = datos.get("nombre") or carpeta.name
    if nombre != carpeta.name:
        errores.append(
            f"campana.yaml dice nombre='{nombre}' pero la carpeta se llama '{carpeta.name}'"
        )

    estado = str(datos.get("estado", "borrador")).lower()
    if estado not in ESTADOS:
        errores.append(f"estado '{estado}' desconocido. Usa: {sorted(ESTADOS)}")

    chat_nuevo = datos.get("chat_nuevo", False)
    if not isinstance(chat_nuevo, bool):
        errores.append(
            f"chat_nuevo debe ser true o false, llego {chat_nuevo!r}. "
            "Dejalo en false salvo que quieras abrirle conversacion nueva "
            "a quien no tiene chat con el salon."
        )
        chat_nuevo = False

    try:
        audiencia = Audiencia.desde_yaml(datos.get("audiencia") or {})
        audiencia.sql()  # compila ya, para detectar filtros mal escritos
    except ErrorFiltro as e:
        errores.append(f"audiencia: {e}")
        audiencia = Audiencia.desde_yaml({})

    limites = _validar_limites(datos.get("limites"), errores)
    horario = _validar_horario(datos.get("horario"), errores)
    variantes = _validar_variantes(carpeta, errores)
    adjuntos = _validar_media(carpeta, errores)

    if errores and estricto:
        detalle = "\n".join(f"  - {e}" for e in errores)
        raise ErrorCampana(
            f"La campana '{carpeta.name}' tiene {len(errores)} problema(s):\n{detalle}"
        )

    return Campana(
        nombre=nombre,
        carpeta=carpeta,
        estado=estado,
        descripcion=str(datos.get("descripcion", "")),
        audiencia=audiencia,
        limites=limites,
        horario=horario,
        variantes=variantes,
        adjuntos=adjuntos,
        salon=str(datos.get("salon", "")),
        chat_nuevo=chat_nuevo,
    )


def listar() -> list[str]:
    if not config.DIR_CAMPANAS.is_dir():
        return []
    return sorted(p.parent.name for p in config.DIR_CAMPANAS.glob("*/campana.yaml"))
