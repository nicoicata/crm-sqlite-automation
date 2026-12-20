"""Reportes: al terminar una tanda y estado general de una campana."""

from __future__ import annotations

from . import reloj
from .campana import Campana
from .enviar import Reporte


def _linea(texto: str = "") -> str:
    return texto


def tras_la_tanda(camp: Campana, rep: Reporte) -> str:
    """Resumen de una corrida: enviados, saltados y por que, pendientes,
    y a que hora se puede reanudar."""
    out: list[str] = []
    out.append("")
    out.append("=" * 58)
    out.append(f"RESUMEN DE LA TANDA  -  {camp.nombre}")
    out.append(f"{reloj.ahora():%Y-%m-%d %H:%M} (hora Colombia)")
    out.append("=" * 58)
    out.append(f"  Enviados          : {rep.enviados}")
    if rep.en_chat_nuevo:
        out.append(f"      - en conversacion nueva: {rep.en_chat_nuevo}")
    out.append(f"  Saltados          : {rep.saltados}")
    for motivo, n in sorted(rep.motivos_salto.items(), key=lambda kv: -kv[1]):
        out.append(f"      - {motivo}: {n}")
    out.append(f"  Fallos            : {rep.fallos}")
    out.append(f"  Pendientes        : {rep.pendientes}")

    if rep.detenida_por:
        out.append("")
        out.append(f"  DETENIDA POR: {rep.detenida_por}")

    if rep.sin_adjunto:
        out.append("")
        out.append("  RECIBIERON EL TEXTO PERO NO EL VIDEO. No se reintentan")
        out.append("  solas para no mandarles el texto dos veces; mandales el")
        out.append("  video a mano desde WhatsApp:")
        for d in rep.sin_adjunto:
            out.append(f"      {d}")

    if rep.dudosos:
        out.append("")
        out.append("  SE CORTO EN MEDIO DE UN ENVIO. Quedo registrada como")
        out.append("  enviada para no mandarsela dos veces, pero puede que no")
        out.append("  le haya llegado. Revisala a mano en WhatsApp:")
        for d in rep.dudosos:
            out.append(f"      {d}")

    out.append("")
    if rep.pendientes == 0:
        out.append("  La campana quedo completa. No queda nadie pendiente.")
    elif rep.reanudar_desde:
        out.append(f"  Quedan {rep.pendientes} pendientes.")
        out.append(f"  Se puede reanudar desde: {rep.reanudar_desde:%Y-%m-%d %H:%M}")
        out.append(f"  Comando: python cli.py enviar {camp.nombre} --ejecutar")
        out.append("  Nadie de los que ya recibieron vuelve a recibir.")
    else:
        out.append("  NO reanudes todavia: la campana se corto por un problema.")
        out.append("  Revisa que paso, abri WhatsApp Web a mano y confirma que la")
        out.append("  sesion este bien antes de volver a correrla.")
    out.append("=" * 58)
    out.append("")
    return "\n".join(out)


def estado(con, camp: Campana) -> str:
    """Foto de como va una campana, sin abrir el navegador."""
    from .enviar import preparar

    plan = preparar(con, camp)
    filas = con.execute(
        "SELECT resultado, COUNT(*) n FROM envios WHERE campana = ? GROUP BY resultado",
        (camp.nombre,),
    ).fetchall()
    conteo = {f["resultado"]: f["n"] for f in filas}

    out = [
        "",
        f"CAMPANA: {camp.nombre}   [estado: {camp.estado}]",
        f"  {camp.descripcion}" if camp.descripcion else "",
        "",
        f"  Audiencia del filtro     : {plan.audiencia_total}",
        f"  Ya recibieron            : {plan.ya_enviados}",
        f"  Enviados (historico)     : {conteo.get('enviado', 0)}",
        f"  Saltados (historico)     : {conteo.get('saltado', 0)}",
        f"  Fallos   (historico)     : {conteo.get('fallo', 0)}",
        "",
        f"  Cupo diario restante     : {plan.cupo_diario_restante} de {camp.limites['tope_diario']}",
        f"  Irian hoy                : {plan.hoy}",
        f"  Quedarian para otro dia  : {plan.pendientes_otro_dia}",
        "",
        f"  Ventana horaria          : {reloj.describir_ventana(camp.horario)}",
        f"  Ahora                    : {'DENTRO' if reloj.en_ventana(camp.horario) else 'FUERA'}",
        f"  Variantes de mensaje     : {len(camp.variantes)}",
        f"  Adjuntos                 : {len(camp.adjuntos)}",
        f"  Abre conversacion nueva  : {'SI' if camp.chat_nuevo else 'no'}",
        "",
    ]
    return "\n".join(l for l in out if l is not None)


def resumen_base(con) -> str:
    from .db import enviados_hoy

    def uno(sql: str) -> int:
        return con.execute(sql).fetchone()[0]

    tags = con.execute(
        "SELECT tag, COUNT(*) n FROM tags GROUP BY tag ORDER BY n DESC LIMIT 12"
    ).fetchall()

    return "\n".join(
        [
            "",
            "BASE DE CONTACTOS",
            f"  Contactos           : {uno('SELECT COUNT(*) FROM contactos')}",
            f"  Con opt_out         : {uno('SELECT COUNT(*) FROM contactos WHERE opt_out = 1')}",
            f"  Visitas registradas : {uno('SELECT COUNT(*) FROM visitas')}",
            f"  Envios registrados  : {uno('SELECT COUNT(*) FROM envios')}",
            f"  Enviados hoy        : {enviados_hoy(con)}",
            "",
            "  Tags mas usados:",
            *[f"    {f['tag']:<14} {f['n']}" for f in tags],
            "",
        ]
    )
