"""Automatizacion de campanas de WhatsApp para el salon.

Modulos:
    config      rutas y constantes globales
    db          esquema SQLite y acceso
    importar    Excel (historial de visitas) -> contactos.db
    filtros     motor de filtros declarativo para armar audiencias
    campana     carga y validacion de campanas (yaml, mensaje, media)
    reloj       ventana horaria, tandas y esperas
    navegador   Playwright sobre WhatsApp Web
    enviar      motor de envio con circuit breaker
    respuestas  lectura de respuestas -> opt_out automatico
    reporte     resumen de tanda
"""

__version__ = "1.0.0"
