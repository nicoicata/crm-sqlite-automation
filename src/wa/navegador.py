"""Capa de WhatsApp Web sobre Playwright.

Por que Playwright y no pywhatkit/pyautogui: pyautogui tira clicks a
coordenadas y aprieta Enter a ciegas; no puede verificar si existe chat
previo, si el mensaje salio, si aparecio el QR ni leer respuestas. Todo
el punto C del pedido depende de poder mirar la pagina.

Que NO hace este modulo, a proposito:
  - no parchea navigator.webdriver ni usa plugins de sigilo
  - no falsifica el user-agent
  - no rota numeros, sesiones ni perfiles
Es un Chromium normal con un perfil propio del salon. Ver README.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import config
from .selectores import (
    AUSENTES_ESPERADOS,
    ENCABEZADOS_SECCION,
    MENU_ADJUNTAR,
    SECCION_CHATS,
    SELECTORES,
)
from .telefono import solo_digitos

URL = "https://web.whatsapp.com/"


class ErrorNavegador(RuntimeError):
    """Algo inesperado en la pagina. Siempre detiene la campana."""


class SesionCaida(ErrorNavegador):
    """Aparecio el QR o se perdio la conexion."""


@dataclass
class ResultadoChat:
    existe: bool
    motivo: str = ""
    titulo: str = ""


class WhatsApp:
    def __init__(self, perfil: Path | None = None, visible: bool = True, lento: int = 120):
        # visible=False no funciona y no es una opcion: verificado el 2026-09-30,
        # WhatsApp Web detecta el modo headless y responde "WhatsApp works with
        # Google Chrome 100+. To use WhatsApp, update Chrome...". Nunca carga.
        if not visible:
            raise ErrorNavegador(
                "WhatsApp Web no funciona con el navegador oculto: detecta el modo\n"
                "headless y se niega a cargar. La ventana tiene que quedar visible."
            )
        if perfil is not None:
            self.perfil, self.perfil_personal = perfil, False
        else:
            self.perfil, self.perfil_personal = config.detectar_perfil()
        self.pagina_propia = False   # True si la pestana la abrimos nosotros
        self._sel_mensajes = None    # se fija una vez por conversacion
        self.visible = True
        self.lento = lento
        self._pw = None
        self.ctx = None
        self.pagina = None

    # -- ciclo de vida ------------------------------------------------------

    def abrir(self, avisar=print):
        from playwright.sync_api import sync_playwright
        from playwright.sync_api import Error as ErrorPlaywright

        nombre, ejecutable = config.detectar_navegador()
        avisar(f"Navegador: {nombre}")
        avisar(f"Perfil   : {self.perfil}")
        if self.perfil_personal:
            avisar(
                "         (tu perfil personal: se reusa la sesion de WhatsApp Web\n"
                "          que ya tenes vinculada, no hace falta el celular)"
            )

        self.perfil.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        opciones = dict(
            user_data_dir=str(self.perfil),
            headless=not self.visible,
            slow_mo=self.lento,
            viewport={"width": 1280, "height": 900},
            args=["--start-maximized"],
        )
        if ejecutable is not None:
            opciones["executable_path"] = str(ejecutable)

        try:
            self.ctx = self._pw.chromium.launch_persistent_context(**opciones)
        except ErrorPlaywright as e:
            if self.perfil_personal:
                raise ErrorNavegador(
                    f"no pude abrir {nombre} con tu perfil personal: {e}\n\n"
                    "Casi siempre es porque el navegador esta abierto. Chromium bloquea\n"
                    "el perfil mientras corre, asi que hay que cerrarlo del todo:\n"
                    f"  1. Cerra TODAS las ventanas de {nombre}\n"
                    "  2. Revisa que no quede el icono en la bandeja, al lado del reloj\n"
                    "  3. Volve a correr el comando\n"
                    "Tus pestanas se restauran solas cuando lo vuelvas a abrir."
                ) from e
            raise ErrorNavegador(
                f"no pude abrir {nombre}: {e}\n"
                "Para usar otro navegador:\n"
                "    set WA_NAVEGADOR=C:\\ruta\\a\\tu\\navegador.exe"
            ) from e
        # Con un perfil personal, Chromium restaura las pestanas abiertas.
        # NO hay que reusar ctx.pages[0]: seria pisarle una pestana suya, y
        # ademas cual es la [0] cambia en cada arranque. Se abre una pestana
        # propia, o se reusa la de WhatsApp si ya estaba abierta.
        self.pagina = self._pagina_whatsapp()
        if self.pagina is None:
            self.pagina = self.ctx.new_page()
            self.pagina_propia = True
            self.pagina.set_default_timeout(45_000)
            self.pagina.goto(URL, wait_until="domcontentloaded", timeout=60_000)
        else:
            self.pagina.set_default_timeout(45_000)
            self.pagina.bring_to_front()

        otras = len(self.ctx.pages) - 1
        if otras > 0:
            avisar(f"         ({otras} pestana(s) tuyas abiertas; no se tocan)")
        return self

    def _pagina_whatsapp(self):
        """La pestana que ya tiene WhatsApp Web abierto, si existe."""
        if self.ctx is None:
            return None
        for p in self.ctx.pages:
            try:
                if "web.whatsapp.com" in (p.url or "") and not p.is_closed():
                    return p
            except Exception:
                continue
        return None

    def cerrar(self):
        # Si la pestana la abrimos nosotros, cerrarla antes de soltar el
        # contexto: con un perfil personal Chromium guarda la sesion de
        # pestanas, y si no se cierra se le van acumulando WhatsApp Webs.
        if self.pagina_propia and self.pagina is not None:
            try:
                if not self.pagina.is_closed():
                    self.pagina.close()
            except Exception:
                pass
        for obj, metodo in ((self.ctx, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, metodo)()
                except Exception:
                    pass
        self.ctx = self._pw = self.pagina = None
        self.pagina_propia = False

    def __enter__(self):
        return self.abrir()

    def __exit__(self, *_):
        self.cerrar()

    # -- helpers de selectores ---------------------------------------------

    def _loc(self, clave: str):
        """Primer selector candidato de `clave` que exista. None si ninguno."""
        for css in SELECTORES[clave]:
            try:
                loc = self.pagina.locator(css).first
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        return None

    def _existe(self, clave: str) -> bool:
        return self._loc(clave) is not None

    def _exigir(self, clave: str):
        loc = self._loc(clave)
        if loc is None:
            raise ErrorNavegador(
                f"no encuentro '{clave}' en la pagina. Probablemente WhatsApp Web cambio su HTML. "
                f"Corre `python cli.py doctor` y actualiza wa/selectores.py"
            )
        return loc

    # -- sesion -------------------------------------------------------------

    def esperar_sesion(self, timeout_seg: int = 180, avisar=print) -> None:
        """Espera a que cargue la lista de chats. Si sale el QR, avisa y espera
        a que lo escanees."""
        import time

        limite = time.time() + timeout_seg
        aviso_qr = False
        aviso_carga = False
        while time.time() < limite:
            # Si la pestana se cerro o WhatsApp quedo en otra, re-engancharse.
            if self.pagina is None or self.pagina.is_closed():
                nueva = self._pagina_whatsapp()
                if nueva is None:
                    raise SesionCaida("se cerro la pestana de WhatsApp Web")
                self.pagina = nueva

            if self._existe("panel_chats"):
                avisar("Sesion de WhatsApp Web activa.")
                return

            # "No cierres esta ventana, se estan descargando tus mensajes":
            # es carga normal, puede tardar. Se avisa una vez y se espera.
            try:
                cuerpo = (self.pagina.locator("body").inner_text() or "").lower()
            except Exception:
                cuerpo = ""
            if not aviso_carga and "descargando tus mensajes" in cuerpo:
                avisar("WhatsApp esta descargando los mensajes. Esperando...")
                aviso_carga = True

            if self._existe("qr") and not aviso_qr:
                avisar(
                    "Aparecio el codigo QR: escanealo con el celular del salon. "
                    "El perfil queda guardado y no te lo va a volver a pedir."
                )
                aviso_qr = True
            time.sleep(2)
        raise SesionCaida(
            f"WhatsApp Web no cargo en {timeout_seg}s. No se envio ningun mensaje."
        )

    def verificar_conexion(self) -> None:
        """Se llama antes de cada envio. Cualquier problema detiene todo."""
        if self.pagina is None or self.pagina.is_closed():
            raise SesionCaida("la pestana de WhatsApp Web se cerro")
        if self._existe("qr"):
            raise SesionCaida("aparecio el codigo QR: la sesion se cayo")
        if not self._existe("panel_chats"):
            raise SesionCaida("desaparecio la lista de chats: pantalla inesperada")

    # -- busqueda de chat ---------------------------------------------------

    def _limpiar_busqueda(self) -> None:
        try:
            self.pagina.keyboard.press("Escape")
            boton = self._loc("boton_limpiar_busqueda")
            if boton is not None and boton.is_visible():
                boton.click()
        except Exception:
            pass

    # El panel izquierdo mezcla filas de encabezado de seccion ("Chats",
    # "Contactos", "Mensajes") con las filas de resultado, todas con
    # role="row". Hacer clic en la primera fila a ciegas hace clic en el
    # encabezado. Esta funcion devuelve solo los indices de las filas que
    # son chats EXISTENTES.
    _JS_FILAS_DE_CHAT = """
    (cfg) => {
        const panel = document.querySelector('#pane-side');
        if (!panel) return [];
        const filas = Array.from(panel.querySelectorAll('div[role="row"]'));
        let seccion = null;
        const validas = [];
        filas.forEach((fila, i) => {
            const txt = (fila.innerText || '').trim().toLowerCase();
            // Encabezado de seccion: lleva un <h2> o su texto es exactamente
            // el nombre de una seccion.
            if (fila.querySelector('h2') || cfg.encabezados.includes(txt)) {
                seccion = txt;
                return;
            }
            if (!txt) return;
            // Sin encabezado previo es la lista normal de chats.
            if (seccion === null || cfg.chats.includes(seccion)) validas.push(i);
        });
        return validas;
    }
    """

    def _filas_de_chat(self) -> list[int]:
        try:
            return self.pagina.evaluate(
                self._JS_FILAS_DE_CHAT,
                {"encabezados": sorted(ENCABEZADOS_SECCION), "chats": list(SECCION_CHATS)},
            )
        except Exception:
            return []

    def buscar_chat(self, telefono: str, nombre: str = "") -> ResultadoChat:
        """Abre la conversacion con `telefono` SOLO si ya existe.

        Falla cerrado: ante cualquier duda devuelve existe=False y no se
        escribe nada. Nunca inicia una conversacion nueva.
        """
        self.verificar_conexion()
        digitos = solo_digitos(telefono)

        buscador = self._exigir("buscador")
        self._limpiar_busqueda()
        buscador.click()
        buscador.fill("")
        buscador.type(digitos, delay=40)
        self.pagina.wait_for_timeout(2500)

        resultados = None
        for css in SELECTORES["resultados"]:
            loc = self.pagina.locator(css)
            if loc.count() > 0:
                resultados = loc
                break

        if resultados is None or resultados.count() == 0:
            self._limpiar_busqueda()
            return ResultadoChat(False, "sin resultados en la busqueda")

        # Solo las filas que son chats existentes. Las de encabezado de
        # seccion y las de "Contactos" (gente sin conversacion previa) se
        # descartan aca.
        validas = self._filas_de_chat()
        if not validas:
            self._limpiar_busqueda()
            return ResultadoChat(False, "el numero no aparece como chat existente")

        self._sel_mensajes = None   # cambia la conversacion: re-resolver
        resultados.nth(validas[0]).click()
        self.pagina.wait_for_timeout(1800)

        titulo = self._titulo_conversacion()

        # Senal definitiva: si la conversacion no tiene ni un mensaje, no hay
        # relacion previa, por mas que el buscador la haya mostrado.
        mensajes = None
        for css in SELECTORES["mensajes"]:
            loc = self.pagina.locator(css)
            if loc.count() > 0:
                mensajes = loc
                break
        if mensajes is None or mensajes.count() == 0:
            self._limpiar_busqueda()
            return ResultadoChat(False, "la conversacion esta vacia: no hay chat previo", titulo)

        return ResultadoChat(True, "", titulo)

    def abrir_chat_nuevo(self, telefono: str) -> ResultadoChat:
        """Abre una conversacion por URL, exista o no. ABRE CHATS NUEVOS.

        El motor de campanas solo llama a esto si la campana trae
        `chat_nuevo: true` en su YAML (ver la invariante 6 en CLAUDE.md).
        Tambien lo usa el comando `prueba` contra tu propio numero.

        Falla cerrado igual que `buscar_chat`: si el numero no esta en
        WhatsApp, o si el compositor no aparece, devuelve existe=False y no
        se escribe nada.
        """
        digitos = solo_digitos(telefono)
        self._sel_mensajes = None   # cambia la conversacion: re-resolver
        try:
            self.pagina.goto(f"https://web.whatsapp.com/send?phone={digitos}",
                             wait_until="domcontentloaded", timeout=60_000)
        except Exception as e:
            return ResultadoChat(False, f"no cargo la pagina del chat nuevo: {e}")

        # El cartel de numero invalido puede tardar lo mismo que el
        # compositor, asi que se vigilan los dos a la vez.
        for _ in range(30):
            self.pagina.wait_for_timeout(2000)
            if self._existe("numero_invalido"):
                self._cerrar_cartel()
                return ResultadoChat(False, "el numero no esta en WhatsApp")
            if self._existe("qr"):
                raise SesionCaida("aparecio el codigo QR al abrir el chat nuevo")
            if self._existe("compositor"):
                return ResultadoChat(True, "chat nuevo", self._titulo_conversacion())
        return ResultadoChat(False, "no aparecio la caja de texto del chat nuevo")

    def _cerrar_cartel(self) -> None:
        try:
            self.pagina.keyboard.press("Escape")
            self.pagina.wait_for_timeout(500)
        except Exception:
            pass

    def _titulo_conversacion(self) -> str:
        loc = self._loc("titulo_conversacion")
        if loc is None:
            return ""
        try:
            return loc.get_attribute("title") or loc.inner_text() or ""
        except Exception:
            return ""

    # -- envio --------------------------------------------------------------

    def enviar_texto(self, texto: str) -> None:
        """Escribe en la conversacion ya abierta y envia.

        Shift+Enter para los saltos de linea: un Enter suelto mandaria el
        mensaje a la mitad.
        """
        self.verificar_conexion()
        antes = self._ultimo_id()
        compositor = self._exigir("compositor")
        compositor.click()
        for i, linea in enumerate(texto.split("\n")):
            if i:
                self.pagina.keyboard.press("Shift+Enter")
            if linea:
                self.pagina.keyboard.type(linea, delay=18)
        self.pagina.keyboard.press("Enter")

        # Confirmar que el mensaje aparecio en la conversacion. Sin esto,
        # un Enter que no toma foco se registraria como envio exitoso.
        if not self._espera_mensaje_nuevo(antes, segundos=30):
            raise ErrorNavegador(
                "escribi el mensaje y aprete Enter, pero no aparecio en la "
                "conversacion. Se detiene para no seguir a ciegas."
            )

    def enviar_adjunto(self, ruta: Path, tipo: str) -> None:
        """Adjunta un archivo a la conversacion abierta y lo envia.

        Hay que entrar por la opcion correcta del menu de Adjuntar. Un .mp4
        metido en el input de imagenes se manda como DOCUMENTO ("No hay vista
        previa disponible"), no como video reproducible. Verificado el
        2026-09-30.
        """
        self.verificar_conexion()
        antes = self._ultimo_id()
        etiqueta = MENU_ADJUNTAR["media" if tipo in ("imagen", "video") else "documento"]

        # Camino 1: el menu, que es el que da el tipo de adjunto correcto.
        abierto = False
        try:
            with self.pagina.expect_file_chooser(timeout=20_000) as espera:
                self._exigir("boton_adjuntar").click()
                self.pagina.wait_for_timeout(900)
                self.pagina.get_by_text(etiqueta, exact=True).first.click()
            espera.value.set_files(str(ruta))
            abierto = True
        except Exception:
            try:
                self.pagina.keyboard.press("Escape")
            except Exception:
                pass

        # Camino 2: el input oculto, por si el menu cambio de nombres.
        if not abierto:
            entradas = self.pagina.locator('input[type="file"]')
            if entradas.count() == 0:
                raise ErrorNavegador(
                    f"no pude abrir el selector de archivos para {ruta.name}"
                )
            quiere = {"imagen": "image", "video": "video"}.get(tipo, "")
            elegido = entradas.count() - 1
            if quiere:
                for i in range(entradas.count()):
                    accept = (entradas.nth(i).get_attribute("accept") or "").lower()
                    if quiere in accept:
                        elegido = i
                        break
            entradas.nth(elegido).set_input_files(str(ruta))

        # Esperar a que termine de subir y aparezca el boton de enviar.
        enviar = None
        for _ in range(20):
            self.pagina.wait_for_timeout(1500)
            enviar = self._loc("boton_enviar")
            if enviar is not None:
                break
        if enviar is None:
            raise ErrorNavegador(
                f"adjunte {ruta.name} pero nunca aparecio el boton de enviar. "
                "No se mando; revisa el formato o el tamano del archivo."
            )
        enviar.click()
        return self._confirmar_envio_adjunto(ruta, antes)

    def _confirmar_envio_adjunto(self, ruta: Path, antes: int) -> None:
        """Dar por enviado sin mirar fue el bug exacto del sistema viejo."""
        if not self._espera_mensaje_nuevo(antes, segundos=120):
            raise ErrorNavegador(
                f"adjunte {ruta.name} y aprete enviar, pero no aparecio en la "
                "conversacion. Se detiene para no seguir a ciegas."
            )

    def _contar_mensajes(self) -> int:
        """Cuenta los mensajes de la conversacion abierta.

        Usa SIEMPRE el mismo selector dentro de una misma sesion. Antes
        devolvia el primer candidato que diera distinto de cero, asi que el
        conteo de antes y el de despues podian venir de selectores distintos
        y la comparacion no valia nada: eso daba falsos "no se envio".
        """
        if self._sel_mensajes is None:
            for css in SELECTORES["mensajes"]:
                try:
                    if self.pagina.locator(css).count() > 0:
                        self._sel_mensajes = css
                        break
                except Exception:
                    continue
            else:
                # Ninguno coincide todavia: no se fija nada y se reintenta
                # en la proxima llamada.
                return 0
        try:
            return self.pagina.locator(self._sel_mensajes).count()
        except Exception:
            return 0

    def _ultimo_id(self) -> str:
        """data-id del ultimo mensaje de la conversacion abierta."""
        try:
            return self.pagina.evaluate(
                """() => {
                    const c = document.querySelector('#main');
                    if (!c) return '';
                    const n = c.querySelectorAll('[data-id]');
                    return n.length ? String(n[n.length - 1].getAttribute('data-id')) : '';
                }"""
            ) or ""
        except Exception:
            return ""

    def _espera_mensaje_nuevo(self, antes: str, segundos: int = 45) -> bool:
        """True si el ultimo mensaje de la conversacion cambio.

        Antes esto contaba nodos, y daba falsos negativos: la lista de
        mensajes de WhatsApp es virtualizada, asi que al agregarse uno abajo
        puede descartarse otro arriba y el total no cambia. Comparar cual es
        el ULTIMO si es fiable, porque el nuevo siempre queda al final, y
        sirve igual para texto y para adjuntos.
        """
        import time

        limite = time.time() + segundos
        while time.time() < limite:
            self.pagina.wait_for_timeout(1500)
            ahora = self._ultimo_id()
            if ahora and ahora != antes:
                return True
        return False

    # -- lectura de respuestas ---------------------------------------------

    # Los mensajes propios llevan el tilde de estado (enviado / entregado /
    # leido); los recibidos no. Ese es el unico distintivo fiable: verificado
    # el 2026-09-30, los data-id son opacos ("3EB027D36AE12124A9D8") y NO
    # llevan el prefijo true_/false_ que se suele asumir.
    _JS_ULTIMO_ENTRANTE = """
    () => {
        const cont = document.querySelector('#main');
        if (!cont) return '';
        const nodos = Array.from(cont.querySelectorAll('[data-id]'));
        for (let i = nodos.length - 1; i >= 0; i--) {
            const n = nodos[i];
            const propio = n.querySelector(
                '[data-icon^="msg-"], [aria-label*="Entregado"], [aria-label*="Leido"], ' +
                '[aria-label*="Leído"], [aria-label*="Delivered"], [aria-label*="Read"]');
            if (propio) continue;                   // es mio
            const txt = (n.innerText || '').trim();
            if (!txt) continue;
            if (txt.length > 400) continue;         // avisos del sistema
            return txt;
        }
        return '';
    }
    """

    def leer_ultimo_entrante(self) -> str:
        """Texto del ultimo mensaje RECIBIDO en la conversacion abierta.

        OJO: solo es valido si `direccion_confiable()` dice True. Si no se
        puede distinguir un mensaje propio de uno recibido, esto devolveria
        nuestro propio mensaje y el opt_out automatico marcaria de baja a
        todo el mundo, porque nuestro texto contiene la palabra SALIR.
        """
        try:
            return (self.pagina.evaluate(self._JS_ULTIMO_ENTRANTE) or "").strip()
        except Exception:
            return ""

    def direccion_confiable(self) -> bool:
        """True si en esta conversacion se distingue lo propio de lo recibido.

        Se llama sobre un chat al que YA le escribimos: si ahi no aparece ni
        un solo mensaje propio, la deteccion esta rota y hay que abortar en
        vez de marcar bajas equivocadas.
        """
        try:
            propios = self.pagina.evaluate(
                """() => {
                    const c = document.querySelector('#main');
                    if (!c) return -1;
                    let n = 0;
                    c.querySelectorAll('[data-id]').forEach(e => {
                        if (e.querySelector('[data-icon^="msg-"], [data-icon^="status-"],'
                                          + ' [aria-label*="Entregado"], [aria-label*="Leido"],'
                                          + ' [aria-label*="Leído"], [aria-label*="Delivered"],'
                                          + ' [aria-label*="Read"], [aria-label*="Enviado"]')) n++;
                    });
                    return n;
                }"""
            )
            return isinstance(propios, int) and propios > 0
        except Exception:
            return False

    # -- diagnostico --------------------------------------------------------

    def diagnostico(self) -> dict[str, str | None]:
        """Para el comando `doctor`: que selector de cada grupo esta vivo."""
        informe: dict[str, str | None] = {}
        for clave, candidatos in SELECTORES.items():
            informe[clave] = None
            for css in candidatos:
                try:
                    if self.pagina.locator(css).count() > 0:
                        informe[clave] = css
                        break
                except Exception:
                    continue
        return informe


@contextmanager
def sesion(visible: bool = True, lento: int = 120):
    wa = WhatsApp(visible=visible, lento=lento)
    try:
        yield wa.abrir()
    finally:
        wa.cerrar()
