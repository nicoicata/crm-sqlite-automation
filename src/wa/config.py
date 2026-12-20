"""Rutas, constantes y valores por defecto."""

from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path

# wa/ vive en src/, asi que la raiz del proyecto esta dos niveles arriba.
RAIZ = Path(__file__).resolve().parent.parent.parent

DIR_DATOS = RAIZ / "data" / "processed"
DIR_RAW = RAIZ / "data" / "raw"
DIR_CAMPANAS = RAIZ / "campanas"
DIR_PERFIL = DIR_DATOS / "perfil-navegador"

BD = DIR_DATOS / "contactos.db"
LOG_ENVIOS = DIR_DATOS / "envios.jsonl"

# Colombia no aplica horario de verano desde 1993, asi que el offset es fijo.
# Igual preferimos ZoneInfo si esta disponible (tzdata instalado).
try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo("America/Bogota")
except Exception:  # pragma: no cover - fallback sin tzdata
    TZ = timezone(timedelta(hours=-5), name="America/Bogota")

# ---------------------------------------------------------------------------
# Navegador
#
# Se usa el ejecutable de Brave (o el que se configure) pero SIEMPRE con el
# perfil dedicado de DIR_PERFIL, nunca con el perfil personal. Dos razones:
#   - Playwright no se puede enganchar a un perfil que ya esta abierto; si
#     tenes Brave abierto, el lanzamiento falla.
#   - La campana no debe tocar tus pestanas, tus sesiones ni tu historial.
# La sesion de WhatsApp Web del salon vive en ese perfil aparte: escaneas el
# QR una vez y queda guardada.
# ---------------------------------------------------------------------------
_LOCAL = os.environ.get("LOCALAPPDATA", "")
_PROGRAMAS = os.environ.get("ProgramFiles", r"C:\Program Files")
_PROGRAMAS_X86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")

NAVEGADORES_CONOCIDOS = [
    ("Brave", Path(_LOCAL) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
    ("Brave", Path(_PROGRAMAS) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
    ("Brave", Path(_PROGRAMAS_X86) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
    ("Chrome", Path(_PROGRAMAS) / "Google/Chrome/Application/chrome.exe"),
    ("Chrome", Path(_PROGRAMAS_X86) / "Google/Chrome/Application/chrome.exe"),
    ("Edge", Path(_PROGRAMAS_X86) / "Microsoft/Edge/Application/msedge.exe"),
]


def detectar_navegador() -> tuple[str, Path | None]:
    """Devuelve (nombre, ruta). ruta=None significa el Chromium de Playwright.

    Por defecto usa el Chromium propio de Playwright: no toca ningun navegador
    tuyo, no importa si tenes Brave o Chrome abiertos, y ya se verifico que
    WhatsApp Web lo acepta.

    Para usar otro navegador instalado:
        set WA_NAVEGADOR=C:\\ruta\\a\\brave.exe
    """
    forzado = os.environ.get("WA_NAVEGADOR", "").strip()
    if not forzado:
        return "Chromium (Playwright)", None

    ruta = Path(forzado)
    if not ruta.is_file():
        conocidos = "\n".join(f"    {n}: {p}" for n, p in NAVEGADORES_CONOCIDOS if p.is_file())
        raise FileNotFoundError(
            f"WA_NAVEGADOR apunta a {ruta}, que no existe.\n"
            f"Navegadores encontrados en esta maquina:\n{conocidos or '    (ninguno)'}"
        )
    return ruta.stem, ruta


PERFILES_NAVEGADOR = {
    "brave": Path(_LOCAL) / "BraveSoftware/Brave-Browser/User Data",
    "chrome": Path(_LOCAL) / "Google/Chrome/User Data",
    "edge": Path(_LOCAL) / "Microsoft/Edge/User Data",
}


def detectar_perfil() -> tuple[Path, bool]:
    """Devuelve (carpeta_de_perfil, es_tu_perfil_personal).

    Por defecto usa el perfil dedicado del salon en data/processed/.
    Con WA_PERFIL se puede usar el perfil personal de un navegador que YA
    tenga WhatsApp Web vinculado, para no vincular un dispositivo nuevo:

        set WA_PERFIL=brave

    Eso NO copia nada a ningun lado: abre tu propio navegador con tu propio
    perfil, igual que cuando lo abris vos. Requiere que el navegador este
    completamente cerrado, porque Chromium bloquea el perfil mientras corre.
    """
    pedido = os.environ.get("WA_PERFIL", "").strip()
    if not pedido:
        return DIR_PERFIL, False

    clave = pedido.lower()
    if clave in PERFILES_NAVEGADOR:
        ruta = PERFILES_NAVEGADOR[clave]
        if not ruta.is_dir():
            raise FileNotFoundError(f"no encuentro el perfil de {clave} en {ruta}")
        return ruta, True

    ruta = Path(pedido)
    if not ruta.is_dir():
        raise FileNotFoundError(
            f"WA_PERFIL={pedido} no es una carpeta ni un navegador conocido "
            f"({', '.join(sorted(PERFILES_NAVEGADOR))})"
        )
    return ruta, True


INDICATIVO_PAIS = "57"

# Un celular colombiano son 10 digitos y empieza por 3.
LARGO_CELULAR_CO = 10
PREFIJO_CELULAR_CO = "3"

# ---------------------------------------------------------------------------
# Limites por defecto de una campana. Se pueden pisar desde campana.yaml.
# ---------------------------------------------------------------------------
LIMITES_DEFECTO = {
    "tope_diario": 50,
    "tanda_min": 10,
    "tanda_max": 15,
    "pausa_tanda_min_seg": 15 * 60,
    "pausa_tanda_max_seg": 30 * 60,
    "espera_min_seg": 40,
    "espera_max_seg": 90,
    "cooldown_contacto_dias": 21,
    "max_fallos_seguidos": 3,
}

HORARIO_DEFECTO = {
    "zona": "America/Bogota",
    "desde": "09:00",
    "hasta": "19:00",
    "dias": ["lun", "mar", "mie", "jue", "vie", "sab"],
}

DIAS_SEMANA = {"lun": 0, "mar": 1, "mie": 2, "jue": 3, "vie": 4, "sab": 5, "dom": 6}

# ---------------------------------------------------------------------------
# Media: lo que WhatsApp Web acepta. Si un archivo no cumple, la campana
# no arranca (se valida antes del primer envio).
# ---------------------------------------------------------------------------
MEDIA_IMAGEN = {".jpg", ".jpeg", ".png", ".webp"}
MEDIA_VIDEO = {".mp4", ".3gp"}
MEDIA_DOC = {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".csv"}
MEDIA_SOPORTADA = MEDIA_IMAGEN | MEDIA_VIDEO | MEDIA_DOC

MB = 1024 * 1024
TAMANO_MAX = {"imagen": 16 * MB, "video": 16 * MB, "documento": 100 * MB}

# ---------------------------------------------------------------------------
# Palabras que contesta una clienta para darse de baja.
# ---------------------------------------------------------------------------
PALABRAS_BAJA = {
    "salir", "no", "baja", "stop", "nomas", "no mas", "basta",
    "eliminar", "borrar", "quitar", "unsubscribe", "cancelar",
}

# Etiquetas derivadas del texto libre de la columna `observacion`.
MAPA_TAGS = {
    "color": ["color", "tinte", "tintura"],
    "raiz": ["raiz", "raiz", "base", "retoque"],
    "keratina": ["keratina", "queratina", "alisado", "botox"],
    "corte": ["corte", "cortey"],
    "blower": ["blower", "cepillado", "secado"],
    "maquillaje": ["maquillaje", "make up", "makeup"],
    "peinado": ["peinado", "recogido"],
    "novia": ["novia", "boda", "matrimonio", "quince"],
    "mechas": ["mecha", "balayage", "babylight", "highlight", "iluminacion"],
    "tratamiento": ["tratamiento", "hidratacion", "bonacure", "argan", "coctel", "celulas"],
    "unas": ["uña", "unas", "manicure", "pedicure", "semipermanente"],
    "cejas": ["ceja", "pestana", "pestaña", "lifting"],
}
