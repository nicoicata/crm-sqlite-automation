"""Motor de envio.

Orden de las protecciones, de afuera hacia adentro:

  1. La campana tiene que estar validada y en estado 'activa'.
  2. Tope diario: cuenta TODOS los envios del dia, de todas las campanas.
  3. Ventana horaria: fuera de ella el proceso espera, no envia.
  4. Tandas de 10-15 con pausa larga entre tandas.
  5. Espera aleatoria de 40-90s entre mensajes (tambien despues de un fallo).
  6. Antes de CADA mensaje se relee opt_out y cooldown desde la base.
  7. Por defecto solo se escribe si ya existe conversacion previa. Si la
     campana trae `chat_nuevo: true`, a quien no tiene chat se le abre uno;
     el numero que no esta en WhatsApp se salta igual.
  8. Circuit breaker: 3 fallos seguidos, sesion caida o pantalla rara -> STOP.

Cada envio se escribe en la base con commit inmediato, asi que una caida
a mitad de tanda no produce duplicados al reanudar.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import bitacora, reloj
from .campana import Campana
from .db import ahora, enviados_hoy, enviados_de_campana, registrar_envio
from .navegador import ErrorNavegador, SesionCaida, WhatsApp


class CampanaDetenida(RuntimeError):
    """El circuit breaker corto la campana."""


@dataclass
class Destinatario:
    telefono: str
    nombre: str
    ultima_visita: str | None
    variante: int


@dataclass
class Plan:
    campana: Campana
    audiencia_total: int = 0
    ya_enviados: int = 0
    cupo_diario_restante: int = 0
    destinatarios: list[Destinatario] = field(default_factory=list)
    pendientes_otro_dia: int = 0

    @property
    def hoy(self) -> int:
        return len(self.destinatarios)


@dataclass
class Reporte:
    campana: str
    enviados: int = 0
    en_chat_nuevo: int = 0     # de los enviados, cuantos abrieron conversacion
    saltados: int = 0
    fallos: int = 0
    motivos_salto: dict[str, int] = field(default_factory=dict)
    # Cortes a mano justo durante un envio: quedan registrados como enviados
    # pero no se sabe si salieron. Se listan para que se puedan revisar.
    dudosos: list[str] = field(default_factory=list)
    # Recibieron el texto pero no el adjunto: hay que mandarles el video a
    # mano. No se reintentan solas, para no mandarles el texto dos veces.
    sin_adjunto: list[str] = field(default_factory=list)
    detenida_por: str | None = None
    pendientes: int = 0
    reanudar_desde: datetime | None = None

    def saltar(self, motivo: str) -> None:
        self.saltados += 1
        self.motivos_salto[motivo] = self.motivos_salto.get(motivo, 0) + 1


def _asignar_variantes(cantidad: int, n_variantes: int) -> list[int]:
    """Reparte las variantes de forma pareja y despues mezcla el orden.

    Round-robin puro haria que el reparto siga el orden de la audiencia
    (las mas recientes siempre con la variante 1).
    """
    if n_variantes <= 0:
        return [0] * cantidad
    secuencia = [i % n_variantes for i in range(cantidad)]
    random.shuffle(secuencia)
    return secuencia


def preparar(con, camp: Campana) -> Plan:
    """Resuelve a quien le toca hoy, sin abrir el navegador."""
    plan = Plan(campana=camp)

    filas = camp.audiencia.resolver(con, cooldown_dias=camp.cooldown_dias)
    plan.audiencia_total = len(filas)

    ya = enviados_de_campana(con, camp.nombre)
    plan.ya_enviados = len(ya)
    pendientes = [f for f in filas if f["telefono"] not in ya]

    cupo = max(0, int(camp.limites["tope_diario"]) - enviados_hoy(con))
    plan.cupo_diario_restante = cupo

    de_hoy = pendientes[:cupo]
    plan.pendientes_otro_dia = len(pendientes) - len(de_hoy)

    variantes = _asignar_variantes(len(de_hoy), len(camp.variantes))
    plan.destinatarios = [
        Destinatario(
            telefono=f["telefono"],
            nombre=f["nombre"],
            ultima_visita=f["ultima_visita"],
            variante=v,
        )
        for f, v in zip(de_hoy, variantes)
    ]
    return plan


def _sin_chat_conocido(con, telefonos: list[str]) -> int:
    """Cuantos de esos telefonos ya se saltaron por no tener chat previo.

    Solo para informar en la simulacion. Es un piso, no un total: de quien
    nunca se busco no se sabe nada hasta abrir el navegador.
    """
    if not telefonos:
        return 0
    marcas = ",".join("?" * len(telefonos))
    fila = con.execute(
        f"SELECT COUNT(DISTINCT telefono) n FROM envios"
        f" WHERE resultado = 'saltado' AND motivo LIKE 'sin chat previo%'"
        f"   AND telefono IN ({marcas})",
        telefonos,
    ).fetchone()
    return fila["n"]


def _registrar_fallo(con, camp: Campana, d: "Destinatario", e: Exception,
                     texto_salio: bool, rep: "Reporte") -> None:
    """Registra un fallo, distinguiendo si el texto ya habia salido.

    Si el texto llego y lo que fallo fue el adjunto, la clienta YA recibio
    el mensaje. Registrarlo como 'fallo' haria que al reanudar le llegue el
    texto de nuevo, porque para reanudar solo cuentan las filas 'enviado'.
    Fue exactamente lo que paso con Maria Alejandra Garcia el 2026-09-30:
    le llego el texto y no el video.

    Asi que se guarda como 'enviado' con el motivo explicito. No duplicar
    va antes que completar: ella ya tiene la promo, le falta el video, y eso
    se arregla a mano mirando la lista del resumen.
    """
    detalle = str(e)[:300]
    if texto_salio:
        motivo = f"texto enviado, fallo el adjunto: {detalle}"
        registrar_envio(con, camp.nombre, d.telefono, "enviado", motivo, d.variante)
        bitacora.envio(camp.nombre, d.telefono, "enviado", motivo)
        rep.enviados += 1
        rep.sin_adjunto.append(f"{d.nombre} {d.telefono}")
    else:
        registrar_envio(con, camp.nombre, d.telefono, "fallo", detalle, d.variante)
        bitacora.envio(camp.nombre, d.telefono, "fallo", detalle)
    # El circuit breaker cuenta el fallo en los dos casos: algo salio mal.
    rep.fallos += 1


def _sigue_habilitado(con, camp: Campana, tel: str) -> str | None:
    """Relectura fresca de la base antes de cada mensaje. None = puede recibir."""
    fila = con.execute(
        "SELECT opt_out, ultimo_envio FROM vista_contactos WHERE telefono = ?", (tel,)
    ).fetchone()
    if fila is None:
        return "el contacto ya no esta en la base"
    if fila["opt_out"]:
        return "opt_out"
    if fila["ultimo_envio"]:
        limite = (reloj.ahora() - timedelta(days=camp.cooldown_dias)).date().isoformat()
        if fila["ultimo_envio"][:10] >= limite:
            return f"cooldown: recibio hace menos de {camp.cooldown_dias} dias"
    return None


def simular(con, camp: Campana, avisar=print) -> Reporte:
    """--dry-run. Imprime exactamente a quien le llegaria que, sin navegador."""
    plan = preparar(con, camp)
    rep = Reporte(campana=camp.nombre, pendientes=plan.pendientes_otro_dia)

    avisar(f"\n=== SIMULACION: {camp.nombre} ===")
    avisar(f"Estado de la campana : {camp.estado}")
    avisar(f"Audiencia del filtro : {plan.audiencia_total}")
    avisar(f"Ya recibieron        : {plan.ya_enviados}")
    avisar(f"Cupo diario restante : {plan.cupo_diario_restante} (tope {camp.limites['tope_diario']}/dia)")
    avisar(f"Ventana horaria      : {reloj.describir_ventana(camp.horario)}")
    en_ventana = reloj.en_ventana(camp.horario)
    avisar(f"Ahora mismo          : {'DENTRO' if en_ventana else 'FUERA'} de la ventana")

    if camp.chat_nuevo:
        sin_chat = _sin_chat_conocido(con, [d.telefono for d in plan.destinatarios])
        avisar("")
        avisar("ATENCION: esta campana tiene chat_nuevo: true.")
        avisar(f"  De las {len(plan.destinatarios)} de hoy, {sin_chat} ya se comprobo que NO")
        avisar("  tienen conversacion previa: se les va a abrir una. El mensaje")
        avisar("  les llega de un numero que no tienen agendado.")
        avisar("  Del resto no se sabe hasta buscarlas en el navegador.")
    else:
        avisar("A quien no tenga conversacion previa se la salta (chat_nuevo: false).")

    if camp.adjuntos:
        avisar("\nAdjuntos, en este orden (el texto va primero):")
        for a in camp.adjuntos:
            avisar(f"  {a.orden:02d}. {a.nombre}  [{a.tipo}, {a.tamano / 1024 / 1024:.2f} MB]")
    else:
        avisar("\nAdjuntos: ninguno (media/ esta vacia)")

    avisar(f"\nLe llegaria a {len(plan.destinatarios)} clienta(s) hoy:\n")
    for i, d in enumerate(plan.destinatarios, 1):
        texto = camp.render(d.variante, d.nombre)
        avisar(f"--- {i}/{len(plan.destinatarios)}  {d.nombre}  {d.telefono}  "
               f"(ult. visita {d.ultima_visita}, variante {d.variante + 1}) ---")
        for linea in texto.split("\n"):
            avisar(f"    {linea}")
        for a in camp.adjuntos:
            avisar(f"    [adjunto {a.orden:02d}] {a.nombre}")
        avisar("")

    rep.enviados = 0
    avisar(f"Quedarian para otro dia: {plan.pendientes_otro_dia}")
    avisar("\nNADA de esto se envio. Para enviar de verdad agrega --ejecutar.\n")
    return rep


def ejecutar(con, camp: Campana, avisar=print, visible: bool = True) -> Reporte:
    """Envio real. Abre el navegador y manda."""
    if camp.estado != "activa":
        raise CampanaDetenida(
            f"la campana esta en estado '{camp.estado}'. Para enviar, pone "
            f"estado: activa en {camp.carpeta.name}/campana.yaml"
        )

    plan = preparar(con, camp)
    rep = Reporte(campana=camp.nombre, pendientes=plan.pendientes_otro_dia)

    if not plan.destinatarios:
        avisar("No hay nadie pendiente para hoy.")
        if plan.cupo_diario_restante == 0:
            rep.detenida_por = "tope diario alcanzado"
            rep.reanudar_desde = reloj.proxima_apertura(
                camp.horario, reloj.ahora().replace(hour=0, minute=0) + timedelta(days=1)
            )
        return rep

    limites = camp.limites
    fallos_seguidos = 0
    restantes_en_tanda = reloj.tamano_de_tanda(limites)

    bitacora.suceso(
        "inicio_campana",
        campana=camp.nombre,
        destinatarios=len(plan.destinatarios),
        pendientes_otro_dia=plan.pendientes_otro_dia,
    )
    avisar(f"Arrancando '{camp.nombre}': {len(plan.destinatarios)} mensaje(s) para hoy.")
    avisar(f"Tandas de {limites['tanda_min']}-{limites['tanda_max']}, "
           f"espera {limites['espera_min_seg']}-{limites['espera_max_seg']}s entre mensajes.")
    if camp.chat_nuevo:
        avisar("chat_nuevo: true -> a quien no tenga conversacion previa se le abre una.")

    wa = WhatsApp(visible=visible)
    try:
        wa.abrir()
        wa.esperar_sesion(avisar=avisar)

        for i, d in enumerate(plan.destinatarios, 1):
            # Antes del PRIMER mensaje se espera a que abra la ventana: podes
            # lanzar el comando a las 8 y que arranque solo a las 9.
            # Despues NO: si la ventana se cierra a mitad de la tanda, se
            # corta y se reanuda otro dia. Esperar aca dejaria el proceso
            # dormido toda la noche con el navegador abierto y el perfil de
            # Brave bloqueado.
            if i == 1:
                reloj.esperar_hasta_ventana(camp.horario, avisar=avisar)
            elif not reloj.en_ventana(camp.horario):
                rep.detenida_por = (
                    f"se cerro la ventana horaria ({camp.horario['hasta']})"
                )
                avisar(f"\nSon las {reloj.ahora():%H:%M} y la ventana cierra a "
                       f"{camp.horario['hasta']}. Se corta aca.")
                break

            if enviados_hoy(con) >= limites["tope_diario"]:
                rep.detenida_por = "tope diario alcanzado"
                avisar("Tope diario alcanzado. Se corta hasta manana.")
                break

            motivo = _sigue_habilitado(con, camp, d.telefono)
            if motivo:
                registrar_envio(con, camp.nombre, d.telefono, "saltado", motivo, d.variante)
                bitacora.envio(camp.nombre, d.telefono, "saltado", motivo)
                rep.saltar(motivo)
                avisar(f"[{i}/{len(plan.destinatarios)}] {d.nombre}: saltada ({motivo})")
                continue

            try:
                chat = wa.buscar_chat(d.telefono, d.nombre)
                nuevo = False
                texto_salio = False
                if not chat.existe and camp.chat_nuevo:
                    # La campana pide abrir conversacion nueva. Sigue
                    # fallando cerrado: si el numero no esta en WhatsApp o
                    # la caja de texto no aparece, se salta igual.
                    chat = wa.abrir_chat_nuevo(d.telefono)
                    nuevo = chat.existe
                if not chat.existe:
                    motivo = f"sin chat previo: {chat.motivo}"
                    registrar_envio(con, camp.nombre, d.telefono, "saltado", motivo, d.variante)
                    bitacora.envio(camp.nombre, d.telefono, "saltado", motivo)
                    rep.saltar("sin chat previo")
                    avisar(f"[{i}/{len(plan.destinatarios)}] {d.nombre}: saltada ({chat.motivo})")
                    # Saltar no es fallar: no toca el circuit breaker.
                    continue

                wa.enviar_texto(camp.render(d.variante, d.nombre))
                texto_salio = True
                for a in camp.adjuntos:
                    wa.enviar_adjunto(a.ruta, a.tipo)

                registrar_envio(
                    con, camp.nombre, d.telefono, "enviado",
                    "chat nuevo" if nuevo else None, d.variante,
                )
                bitacora.envio(
                    camp.nombre, d.telefono, "enviado",
                    variante=d.variante + 1, adjuntos=len(camp.adjuntos),
                    chat_nuevo=nuevo,
                )
                rep.enviados += 1
                if nuevo:
                    rep.en_chat_nuevo += 1
                fallos_seguidos = 0
                avisar(f"[{i}/{len(plan.destinatarios)}] {d.nombre}: enviado "
                       f"(variante {d.variante + 1}"
                       f"{', chat nuevo' if nuevo else ''})")

            except KeyboardInterrupt:
                # Ctrl+C justo mientras se mandaba ESTE mensaje. No se sabe si
                # salio o no: el texto puede estar ya en el chat.
                #
                # Se registra como 'enviado' a proposito, con el motivo
                # explicito. La prioridad del proyecto es no duplicar antes
                # que no perder uno: es mejor que una clienta no reciba la
                # promo que recibirla dos veces.
                motivo = "cortada a mano durante el envio: puede que no haya salido"
                registrar_envio(con, camp.nombre, d.telefono, "enviado", motivo, d.variante)
                bitacora.envio(camp.nombre, d.telefono, "enviado", motivo)
                rep.enviados += 1
                rep.dudosos.append(f"{d.nombre} {d.telefono}")
                rep.detenida_por = "cortada a mano (Ctrl+C) en medio de un envio"
                avisar(f"\n[{i}/{len(plan.destinatarios)}] {d.nombre}: CORTADA justo "
                       f"mientras se mandaba. Queda registrada como enviada para no "
                       f"mandarsela dos veces.")
                break

            except (SesionCaida, ErrorNavegador) as e:
                # Pantalla inesperada o sesion caida: se corta, sin reintentos.
                _registrar_fallo(con, camp, d, e, texto_salio, rep)
                rep.detenida_por = f"{type(e).__name__}: {e}"
                avisar(f"\nDETENIDO: {e}")
                break

            except Exception as e:  # noqa: BLE001 - cualquier otra cosa cuenta como fallo
                _registrar_fallo(con, camp, d, e, texto_salio, rep)
                fallos_seguidos += 1
                avisar(f"[{i}/{len(plan.destinatarios)}] {d.nombre}: FALLO -> {e}")
                if fallos_seguidos >= limites["max_fallos_seguidos"]:
                    rep.detenida_por = f"{fallos_seguidos} fallos seguidos"
                    avisar(f"\nDETENIDO: {fallos_seguidos} fallos seguidos. No se reintenta.")
                    break
                # La espera va TAMBIEN despues de un fallo: si no, un problema
                # sistematico dispara una rafaga sin pausa.
                reloj.dormir(reloj.espera_entre_mensajes(limites))
                continue

            # --- ritmo, solo despues de un envio exitoso ---
            if i < len(plan.destinatarios):
                restantes_en_tanda -= 1
                if restantes_en_tanda <= 0:
                    pausa = reloj.pausa_entre_tandas(limites)
                    avisar(f"Fin de tanda. Pausa de {pausa // 60} min.")
                    bitacora.suceso("pausa_tanda", campana=camp.nombre, segundos=pausa)
                    reloj.dormir(pausa)
                    restantes_en_tanda = reloj.tamano_de_tanda(limites)
                else:
                    reloj.dormir(reloj.espera_entre_mensajes(limites))

    except KeyboardInterrupt:
        # Ctrl+C en una espera, que es donde el proceso pasa la mayor parte
        # del tiempo. Caso limpio: el ultimo mensaje ya esta registrado con
        # su commit, asi que no hay nada ambiguo.
        rep.detenida_por = "cortada a mano (Ctrl+C)"
        avisar("\nCortada a mano. Lo enviado ya esta guardado; nada a medias.")

    finally:
        wa.cerrar()

    # Lo que no se alcanzo a mandar hoy queda pendiente.
    procesados = rep.enviados + rep.saltados + rep.fallos
    rep.pendientes = plan.pendientes_otro_dia + max(0, len(plan.destinatarios) - procesados)
    rep.reanudar_desde = _cuando_reanudar(camp, rep)

    bitacora.suceso(
        "fin_campana",
        campana=camp.nombre,
        enviados=rep.enviados,
        saltados=rep.saltados,
        fallos=rep.fallos,
        detenida_por=rep.detenida_por,
        pendientes=rep.pendientes,
    )
    return rep


def _cuando_reanudar(camp: Campana, rep: Reporte) -> datetime | None:
    if rep.pendientes <= 0:
        return None
    if rep.detenida_por and "tope diario" in rep.detenida_por:
        manana = (reloj.ahora() + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return reloj.proxima_apertura(camp.horario, manana)
    # Cortarla a mano o que se cierre la ventana NO son problemas: se puede
    # reanudar en cuanto la ventana este abierta otra vez.
    if rep.detenida_por and ("a mano" in rep.detenida_por
                             or "ventana horaria" in rep.detenida_por):
        return reloj.proxima_apertura(camp.horario)
    if rep.detenida_por:
        # Se corto por un problema: primero hay que revisarlo a mano.
        return None
    return reloj.proxima_apertura(camp.horario)
