"""Linea de comandos.

    python src/cli.py importar                  cargar el Excel al CRM
    python cli.py base                      resumen de la base
    python cli.py campanas                  listar campanas
    python cli.py validar <campana>         revisar que este todo bien
    python cli.py audiencia <campana>       ver a quien le tocaria
    python cli.py enviar <campana>          SIMULACION (modo por defecto)
    python cli.py enviar <campana> --ejecutar   envio real
    python src/cli.py prueba <campana> --telefono <tuyo> --ejecutar
    python src/cli.py vincular              vincular WhatsApp Web (una sola vez)
    python cli.py respuestas                leer respuestas y marcar bajas
    python cli.py optout <telefono>         dar de baja a mano
    python cli.py estado <campana>          como va la campana
    python cli.py doctor                    revisar selectores de WhatsApp Web
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# La consola de Windows suele venir en cp1252 y se atraganta con los
# acentos y los emoji de los mensajes.
for flujo in (sys.stdout, sys.stderr):
    try:
        flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from wa import campana as mod_campana
from wa import config, db, importar, reporte, respuestas
from wa.campana import ErrorCampana
from wa.enviar import CampanaDetenida, ejecutar, simular
from wa.navegador import WhatsApp


def _con():
    return db.conectar()


# --- comandos --------------------------------------------------------------

def cmd_importar(args):
    ruta = Path(args.excel)
    if not ruta.is_file():
        print(f"No encuentro el archivo: {ruta}")
        return 1
    con = _con()
    print(f"Importando {ruta.name} ...")
    res = importar.importar_excel(con, ruta, hoja=args.hoja)
    print(f"\n  Filas leidas          : {res.filas_leidas}")
    print(f"  Contactos nuevos      : {res.contactos_nuevos}")
    print(f"  Contactos actualizados: {res.contactos_actualizados}")
    print(f"  Visitas nuevas        : {res.visitas_nuevas}")
    print(f"  Visitas ya cargadas   : {res.visitas_repetidas}")
    if res.descartes:
        total = sum(res.descartes.values())
        print(f"\n  Filas descartadas: {total}")
        for motivo, n in sorted(res.descartes.items(), key=lambda kv: -kv[1]):
            print(f"      {n:>4}  {motivo}")
        if res.ejemplos_descarte:
            print("\n  Ejemplos:")
            for e in res.ejemplos_descarte[:10]:
                print(f"      {e}")
    print(f"\nBase: {config.BD}")
    return 0


def cmd_base(args):
    print(reporte.resumen_base(_con()))
    return 0


def cmd_campanas(args):
    nombres = mod_campana.listar()
    if not nombres:
        print(f"No hay campanas en {config.DIR_CAMPANAS}")
        return 0
    for n in nombres:
        try:
            c = mod_campana.cargar(n, estricto=False)
            print(f"  {n:<32} [{c.estado}]  {c.descripcion}")
        except ErrorCampana as e:
            print(f"  {n:<32} [ERROR] {e}")
    return 0


def cmd_validar(args):
    try:
        c = mod_campana.cargar(args.campana)
    except ErrorCampana as e:
        print(f"\n{e}\n")
        return 1
    print(f"\nLa campana '{c.nombre}' esta bien armada.")
    print(f"  Estado    : {c.estado}")
    print(f"  Variantes : {len(c.variantes)}")
    print(f"  Adjuntos  : {len(c.adjuntos)}")
    for a in c.adjuntos:
        print(f"      {a.orden:02d}. {a.nombre}  [{a.tipo}, {a.tamano / config.MB:.2f} MB]")
    if c.estado != "activa":
        print(f"\n  Ojo: en estado '{c.estado}' no se puede enviar. "
              "Cambia a `estado: activa` en campana.yaml cuando quieras mandarla.")
    print()
    return 0


def cmd_audiencia(args):
    try:
        c = mod_campana.cargar(args.campana, estricto=False)
    except ErrorCampana as e:
        print(f"\n{e}\n")
        return 1
    con = _con()
    filas = c.audiencia.resolver(con, cooldown_dias=c.cooldown_dias)
    print(f"\nAudiencia de '{c.nombre}': {len(filas)} clienta(s)\n")
    print(f"  {'NOMBRE':<28} {'TELEFONO':<16} {'ULT.VISITA':<12} TAGS")
    for f in filas[: args.limite]:
        print(f"  {f['nombre'][:27]:<28} {f['telefono']:<16} "
              f"{str(f['ultima_visita'] or '-'):<12} {f['tags'] or ''}")
    if len(filas) > args.limite:
        print(f"\n  ... y {len(filas) - args.limite} mas (usa --limite para ver mas)")
    print()
    return 0


def cmd_enviar(args):
    try:
        c = mod_campana.cargar(args.campana)
    except ErrorCampana as e:
        print(f"\n{e}\n")
        print("La campana NO arranco. No se envio ningun mensaje.")
        return 1

    con = _con()
    if not args.ejecutar:
        simular(con, c)
        return 0

    try:
        rep = ejecutar(con, c)
    except CampanaDetenida as e:
        print(f"\n{e}\n")
        return 1
    except KeyboardInterrupt:
        # El corte a mano se maneja adentro de `ejecutar`, que devuelve su
        # reporte igual. Si llega hasta aca es que se corto antes de empezar
        # (abriendo el navegador o esperando la sesion): no se mando nada.
        print("\n\nCortada a mano antes del primer mensaje. No se envio nada.\n")
        return 2
    print(reporte.tras_la_tanda(c, rep))
    return 0 if not rep.detenida_por else 2


def cmd_respuestas(args):
    con = _con()
    try:
        res = respuestas.revisar(con, dias=args.dias)
    except respuestas.ErrorDireccion as e:
        print("\nABORTADO SIN TOCAR LA BASE\n")
        print(e)
        print()
        return 1
    print(f"\n  Revisados      : {res.revisados}")
    print(f"  Con respuesta  : {res.con_respuesta}")
    print(f"  Sin chat       : {res.sin_chat}")
    print(f"  Bajas nuevas   : {res.bajas_nuevas}")
    print(f"  Ya estaban     : {res.ya_estaban}")
    for d in res.detalle_bajas:
        print(f"      {d}")
    print()
    return 0


def cmd_optout(args):
    from wa.telefono import normalizar

    tel, motivo = normalizar(args.telefono)
    if tel is None:
        print(f"Telefono invalido: {motivo}")
        return 1
    con = _con()
    if respuestas.marcar_manual(con, tel, args.motivo):
        print(f"{tel} marcado como opt_out.")
    else:
        print(f"{tel} ya estaba en opt_out, o no esta en la base.")
    return 0


def cmd_estado(args):
    try:
        c = mod_campana.cargar(args.campana, estricto=False)
    except ErrorCampana as e:
        print(f"\n{e}\n")
        return 1
    print(reporte.estado(_con(), c))
    return 0


def cmd_chats(args):
    """Revisa cuantas clientas de la audiencia tienen chat previo.

    Solo lee: busca cada numero y anota si existe la conversacion. No
    escribe nada. Sirve para saber a cuantas va a llegar de verdad la
    campana antes de arrancarla.
    """
    from wa.navegador import WhatsApp

    try:
        c = mod_campana.cargar(args.campana, estricto=False)
    except ErrorCampana as e:
        print(f"\n{e}\n")
        return 1

    con = _con()
    filas = c.audiencia.resolver(con, cooldown_dias=c.cooldown_dias)[: args.limite]
    print(f"\nRevisando {len(filas)} numero(s) de '{c.nombre}'. Solo lectura.\n")

    con_chat, sin_chat = [], []
    wa = WhatsApp()
    try:
        wa.abrir()
        wa.esperar_sesion()
        for i, f in enumerate(filas, 1):
            try:
                r = wa.buscar_chat(f["telefono"], f["nombre"])
            except Exception as e:
                print(f"  [{i}/{len(filas)}] {f['nombre']}: ERROR {type(e).__name__}")
                continue
            destino = con_chat if r.existe else sin_chat
            destino.append((f["nombre"], f["telefono"], r.motivo))
            marca = "SI " if r.existe else "no "
            print(f"  [{i}/{len(filas)}] {marca} {f['nombre'][:24]:<25} {f['telefono']}")
    finally:
        wa.cerrar()

    total = len(con_chat) + len(sin_chat)
    print("\n" + "=" * 52)
    print(f"  Con chat previo : {len(con_chat)}")
    print(f"  Sin chat previo : {len(sin_chat)}")
    if total:
        print(f"  Cobertura real  : {100 * len(con_chat) / total:.0f}%")
    print("=" * 52)
    if sin_chat:
        print("\n  A estas NO se les va a escribir (se saltan y quedan en el log):")
        for nombre, tel, _ in sin_chat[:20]:
            print(f"    {nombre[:28]:<30} {tel}")
        if len(sin_chat) > 20:
            print(f"    ... y {len(sin_chat) - 20} mas")
    print()
    return 0


def cmd_prueba(args):
    """Manda la campana a UN solo numero, por el mismo camino que el envio real.

    Sirve para verificar el texto, el orden de los adjuntos y que todo el
    circuito funcione, sin tocar a ninguna clienta. Usalo con tu propio
    numero antes de cada campana nueva.
    """
    from wa.navegador import WhatsApp
    from wa.telefono import normalizar

    tel, motivo = normalizar(args.telefono)
    if tel is None:
        print(f"Telefono invalido: {motivo}")
        return 1

    try:
        c = mod_campana.cargar(args.campana)
    except ErrorCampana as e:
        print(f"\n{e}\n")
        return 1

    variante = max(0, min(args.variante - 1, len(c.variantes) - 1))
    texto = c.render(variante, args.nombre)

    print(f"\n=== PRUEBA: {c.nombre} -> {tel} ===")
    print(f"Variante {variante + 1} de {len(c.variantes)}, nombre de prueba: {args.nombre}\n")
    for linea in texto.split("\n"):
        print(f"    {linea}")
    for a in c.adjuntos:
        print(f"    [adjunto {a.orden:02d}] {a.nombre} ({a.tipo}, {a.tamano / config.MB:.2f} MB)")

    if not args.ejecutar:
        print("\nSIMULACION. Para mandarlo de verdad agrega --ejecutar.\n")
        return 0

    print("\nEnviando...")
    wa = WhatsApp()
    try:
        wa.abrir()
        wa.esperar_sesion()
        chat = wa.buscar_chat(tel, args.nombre)
        if not chat.existe:
            if not args.forzar:
                print(f"\nNo hay chat previo con {tel}: {chat.motivo}")
                print("La prueba no se envio.")
                print("Si es TU PROPIO numero y queres probar igual, agrega --forzar.")
                return 1
            # --forzar existe solo para probar contra tu propio numero.
            # El motor de campanas abre chats nuevos unicamente si la
            # campana lo pide con `chat_nuevo: true`.
            print(f"Sin chat previo ({chat.motivo}); --forzar: abriendo igual.")
            nuevo = wa.abrir_chat_nuevo(tel)
            if not nuevo.existe:
                print(f"No pude abrir la conversacion: {nuevo.motivo}")
                return 1
        else:
            print(f"Chat encontrado: {chat.titulo or tel}")
        wa.enviar_texto(texto)
        print("  texto enviado")
        for a in c.adjuntos:
            wa.enviar_adjunto(a.ruta, a.tipo)
            print(f"  adjunto enviado: {a.nombre}")
    except Exception as e:
        print(f"\nFALLO: {type(e).__name__}: {e}")
        return 1
    finally:
        wa.cerrar()

    print("\nListo. Revisa tu WhatsApp y confirma que llego todo, en orden.")
    return 0


def cmd_vincular(args):
    """Abre el navegador y espera a que vincules la sesion. Se hace una vez."""
    print("""
Se va a abrir una ventana de navegador con WhatsApp Web.

NO te desconecta de tu WhatsApp Web normal: WhatsApp permite hasta 4
dispositivos vinculados a la vez. Tu ventana de siempre sigue igual.

Tenes DOS formas de vincular, no hace falta escanear nada si no queres:

  A) Vincular con el numero de telefono  <-- la mas facil
     1. En la ventana que se abre, clic en "Vincular con el numero de telefono"
     2. Escribi tu numero y te da un codigo de 8 caracteres
     3. En el celular: WhatsApp > Ajustes > Dispositivos vinculados >
        Vincular dispositivo > Vincular con el numero de telefono
     4. Escribi ahi el codigo de 8 caracteres

  B) Escanear el codigo QR con la camara del celular

Marca "Mantener la sesion iniciada en este navegador" para no repetirlo.
""")
    wa = WhatsApp()
    try:
        wa.abrir()
        wa.esperar_sesion(timeout_seg=args.espera)
        print("\nListo. La sesion quedo guardada en:")
        print(f"  {config.DIR_PERFIL}")
        print("\nYa podes correr los envios sin volver a vincular.")
    except Exception as e:
        print(f"\nNo se pudo vincular: {e}")
        return 1
    finally:
        wa.cerrar()
    return 0


def cmd_doctor(args):
    print("Abriendo WhatsApp Web para revisar los selectores...")
    wa = WhatsApp(visible=True)
    try:
        wa.abrir()
        wa.esperar_sesion()
        informe = wa.diagnostico()
    finally:
        wa.cerrar()

    print("\nSELECTORES DE WHATSAPP WEB\n")
    rotos = []
    for clave, css in informe.items():
        if css:
            print(f"  OK    {clave:<26} {css}")
        else:
            print(f"  ROTO  {clave:<26} (ningun candidato coincidio)")
            rotos.append(clave)

    # 'qr' y 'aviso_desconectado' NO deberian coincidir con la sesion sana.
    from wa.selectores import AUSENTES_ESPERADOS
    criticos = [r for r in rotos if r not in AUSENTES_ESPERADOS]
    print()
    if criticos:
        print(f"  Hay {len(criticos)} selector(es) critico(s) rotos: {criticos}")
        print("  Actualiza wa/selectores.py antes de enviar nada.")
        return 1
    print("  Los selectores criticos responden.")
    print("  Los que aparecen como ROTO solo existen en otro estado de la pagina:")
    print("    qr / aviso_desconectado -> solo si la sesion se cae (bien que falten)")
    print("    compositor, mensajes, adjuntar -> solo con una conversacion abierta")
    print("    boton_enviar -> ademas necesita texto escrito")
    return 0


# --- parser ----------------------------------------------------------------

def construir_parser():
    p = argparse.ArgumentParser(
        prog="cli.py",
        description="Campanas de WhatsApp del salon. El modo por defecto es SIMULACION.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = p.add_subparsers(dest="comando", required=True)

    s = sub.add_parser("importar", help="cargar el Excel de visitas al CRM")
    s.add_argument("--excel", default=str(config.DIR_RAW / "base_clientas_procesada.xlsx"))
    s.add_argument("--hoja", default=0)
    s.set_defaults(func=cmd_importar)

    s = sub.add_parser("base", help="resumen de la base de contactos")
    s.set_defaults(func=cmd_base)

    s = sub.add_parser("campanas", help="listar campanas")
    s.set_defaults(func=cmd_campanas)

    s = sub.add_parser("validar", help="revisar que la campana este bien armada")
    s.add_argument("campana")
    s.set_defaults(func=cmd_validar)

    s = sub.add_parser("audiencia", help="ver a quien le tocaria")
    s.add_argument("campana")
    s.add_argument("--limite", type=int, default=60)
    s.set_defaults(func=cmd_audiencia)

    s = sub.add_parser("enviar", help="simular (por defecto) o enviar de verdad")
    s.add_argument("campana")
    s.add_argument("--ejecutar", action="store_true",
                   help="enviar de verdad. Sin esto solo simula.")
    s.set_defaults(func=cmd_enviar)

    s = sub.add_parser("respuestas", help="leer respuestas y marcar bajas")
    s.add_argument("--dias", type=int, default=30)
    s.set_defaults(func=cmd_respuestas)

    s = sub.add_parser("optout", help="dar de baja a un telefono a mano")
    s.add_argument("telefono")
    s.add_argument("--motivo", default="pedido manual")
    s.set_defaults(func=cmd_optout)

    s = sub.add_parser("estado", help="como va una campana")
    s.add_argument("campana")
    s.set_defaults(func=cmd_estado)

    s = sub.add_parser("chats", help="ver cuantas de la audiencia tienen chat previo (solo lee)")
    s.add_argument("campana")
    s.add_argument("--limite", type=int, default=50)
    s.set_defaults(func=cmd_chats)

    s = sub.add_parser("prueba", help="mandar la campana a UN numero (el tuyo) para verificar")
    s.add_argument("campana")
    s.add_argument("--telefono", required=True, help="tu propio numero")
    s.add_argument("--nombre", default="Nicol", help="nombre de prueba para {nombre}")
    s.add_argument("--variante", type=int, default=1, help="que variante mandar (1..N)")
    s.add_argument("--ejecutar", action="store_true", help="mandarlo de verdad")
    s.add_argument("--forzar", action="store_true",
                   help="probar aunque no exista chat previo. SOLO para tu propio numero.")
    s.set_defaults(func=cmd_prueba)

    s = sub.add_parser("vincular", help="vincular la sesion de WhatsApp Web (una sola vez)")
    s.add_argument("--espera", type=int, default=300,
                   help="segundos de espera para que vincules (defecto 300)")
    s.set_defaults(func=cmd_vincular)

    s = sub.add_parser("doctor", help="revisar los selectores de WhatsApp Web")
    s.set_defaults(func=cmd_doctor)

    return p


def main(argv=None):
    args = construir_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCortado a mano. Lo ya enviado quedo guardado; podes reanudar.")
        sys.exit(130)
