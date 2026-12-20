"""Selectores del DOM de WhatsApp Web.

ESTE ES EL ARCHIVO QUE SE VA A ROMPER. WhatsApp cambia su HTML cada tanto
sin avisar. Esta todo junto aca a proposito: cuando algo deje de andar,
este es el unico archivo que hay que tocar.

Cada entrada es una LISTA de candidatos que se prueban en orden. Asi un
cambio de WhatsApp no rompe todo de golpe, y `python src/cli.py doctor`
te dice exactamente cual dejo de coincidir.

Verificado contra WhatsApp Web el 2026-09-30, sesion real. Lo que cambio
respecto de la version escrita a ciegas:

  - El buscador ya NO es un div contenteditable: ahora es un <input>.
  - Las burbujas ya NO usan las clases .message-in / .message-out.
    Se identifican por `data-id`, que empieza en "true_" si el mensaje es
    tuyo y en "false_" si lo recibiste.
  - El boton de adjuntar usa aria-label, no title.
  - `header` a secas agarra la barra lateral izquierda, no la cabecera de
    la conversacion. Hay que anclar todo lo de la conversacion en `#main`.
"""

from __future__ import annotations

SELECTORES: dict[str, list[str]] = {
    # Lista de chats de la izquierda. Si esto aparece, la sesion esta activa.
    "panel_chats": [
        "#pane-side",
        'div[data-testid="chat-list"]',
    ],
    # Codigo QR: aparece cuando la sesion se cayo y hay que volver a vincular.
    # En una sesion sana NO debe coincidir.
    "qr": [
        "canvas[aria-label*='QR']",
        "canvas[aria-label*='scan']",
        'div[data-testid="qrcode"]',
    ],
    # Buscador de chats. Verificado: <input type=text role=textbox data-tab=3>
    # con aria-label "Buscar un chat o iniciar uno nuevo".
    "buscador": [
        'input[role="textbox"][data-tab="3"]',
        'input[aria-label*="Buscar un chat"]',
        'input[aria-label*="Search"]',
        'div[contenteditable="true"][data-tab="3"]',
    ],
    "boton_limpiar_busqueda": [
        'button[aria-label*="Cancelar b"]',
        'button[aria-label*="Clear"]',
        'span[data-icon="x-alt"]',
    ],
    # Filas del panel izquierdo. OJO: incluye las filas de encabezado de
    # seccion ("Chats", "Contactos", "Mensajes"). Hay que filtrarlas; de eso
    # se encarga navegador.py, no este archivo.
    "resultados": [
        '#pane-side div[role="row"]',
        '#pane-side div[role="listitem"]',
    ],
    # Cabecera de la conversacion abierta. Anclada en #main a proposito:
    # `header` suelto agarra la barra lateral.
    "titulo_conversacion": [
        "#main header span[title]",
        "#main header h1 span",
        '[data-testid="conversation-info-header"] span[title]',
    ],
    # Burbujas de mensaje. Es la senal MAS confiable de que existe
    # conversacion previa.
    "mensajes": [
        "#main [data-id]",
        '[data-testid="conversation-panel-messages"] div[role="row"]',
        "#main div[role='row']",
        "div.message-in, div.message-out",
    ],
    # Entrantes: data-id empieza en "false_" (false = no es mio).
    "mensajes_entrantes": [
        '#main [data-id^="false_"]',
        "#main div.message-in",
        "div.message-in",
    ],
    # Caja de texto donde se escribe el mensaje.
    "compositor": [
        'div[data-testid="conversation-compose-box-input"]',
        'div[contenteditable="true"][role="textbox"][data-tab="10"]',
        'footer div[contenteditable="true"]',
    ],
    # Solo aparece cuando hay algo escrito o un adjunto en la previsualizacion.
    # Con la caja vacia sale el boton de "Mensaje de voz" en su lugar, asi que
    # es normal que el doctor lo marque ROTO.
    "boton_enviar": [
        'button[aria-label="Enviar"]',
        'button[aria-label*="Enviar"]',
        'span[data-icon="send"]',
        'span[data-icon="wds-ic-send-filled"]',
    ],
    "boton_adjuntar": [
        'footer button[aria-label="Adjuntar"]',
        'button[aria-label="Adjuntar"]',
        'button[aria-label*="Adjuntar"]',
        'span[data-icon="plus-rounded"]',
        'span[data-icon="clip"]',
    ],
    "input_archivo_media": [
        'input[type="file"][accept*="image"]',
        'input[type="file"][accept*="video"]',
    ],
    "input_archivo_documento": ['input[type="file"]'],
    # Cartel que sale al abrir send?phone= con un numero que no esta en
    # WhatsApp. Si aparece, se cierra y se salta: nunca se escribe a ciegas.
    #
    # Texto real, verificado el 2026-10-01 contra +573000000000:
    #     "El numero +57 300 0000000 no esta en WhatsApp."   (con tildes)
    # Se buscan dos trozos sin tildes a la vez, en vez del texto completo:
    # asi no depende de como WhatsApp formatee el numero en el medio, y no
    # engancha el cartel transitorio de "Iniciando chat / Cancelar" que
    # aparece mientras abre.
    "numero_invalido": [
        'div[role="dialog"]:has-text("no est"):has-text("en WhatsApp")',
        'div[role="dialog"]:has-text("not on WhatsApp")',
        'div[role="dialog"]:has-text("no es v")',    # redaccion vieja
        'div[role="dialog"]:has-text("invalid")',
    ],
    # Pantallas inesperadas -> disparan el circuit breaker.
    # En una sesion sana NO deben coincidir.
    "aviso_desconectado": [
        'div[data-testid="alert-phone"]',
        "span[data-icon='alert-phone']",
    ],
}

# Opciones del menu que abre el boton "Adjuntar". Verificado 2026-09-30:
# "Documento | Fotos y videos | Camara | Audio | Contacto".
# Es importante entrar por la correcta: un .mp4 por el input de imagenes se
# manda como documento, sin vista previa, en vez de como video.
MENU_ADJUNTAR = {
    "media": "Fotos y videos",
    "documento": "Documento",
}

# Textos de las secciones del panel izquierdo. Solo se acepta un resultado
# que este bajo la seccion de CHATS: los de "Contactos" son personas con
# las que NO hay conversacion previa.
SECCION_CHATS = ("chats",)
SECCION_NO_CHATS = ("contactos", "contacts", "mensajes", "messages", "canales", "grupos")

# Filas que son encabezado de seccion y no resultados clicables.
ENCABEZADOS_SECCION = set(SECCION_CHATS) | set(SECCION_NO_CHATS)

# En una sesion sana estos grupos no coinciden con nada, y eso esta bien:
# `doctor` no los cuenta como rotos.
AUSENTES_ESPERADOS = {
    "qr",                       # solo sin sesion
    "aviso_desconectado",       # solo si se cae la conexion
    "numero_invalido",          # solo con un numero que no esta en WhatsApp
    "boton_limpiar_busqueda",   # solo con una busqueda activa
    "titulo_conversacion",      # solo con una conversacion abierta
    "mensajes",
    "mensajes_entrantes",
    "compositor",
    "boton_enviar",             # ademas necesita texto escrito
    "boton_adjuntar",
    "input_archivo_media",
}
