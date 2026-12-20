#!/usr/bin/env python3
"""Genera un Excel de clientes 100% sintético para probar el motor CRM sin datos reales."""
from datetime import date, timedelta
from pathlib import Path
import pandas as pd

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "data" / "raw" / "clientes_demo.xlsx"


def generar(salida: Path = SALIDA) -> Path:
    salida.parent.mkdir(parents=True, exist_ok=True)
    hoy = date(2026, 12, 1)
    filas = []
    for i in range(1, 21):
        # Teléfonos ficticios de prueba (+5730000000XX)
        tel = f"30000000{i:02d}"
        visitas = 1 if i % 4 == 0 else (3 if i % 2 == 0 else 2)
        for v in range(visitas):
            fecha_v = hoy - timedelta(days=45 + i * 3 + v * 35)
            filas.append({
                "nombre": f"Cliente Demo {i:02d}",
                "telefono": tel,
                "estilista": f"Especialista {chr(65 + (i % 3))}",
                "fecha": fecha_v.isoformat(),
                "observacion": "Servicio de prueba sintético",
            })
    # Incluir 1 fila duplicada para demostrar idempotencia SHA1 y 1 teléfono inválido
    filas.append(dict(filas[0]))
    filas.append({
        "nombre": "Registro Invalido",
        "telefono": "12345",
        "estilista": "Especialista A",
        "fecha": (hoy - timedelta(days=10)).isoformat(),
        "observacion": "Debe ser rechazado por validación E.164",
    })

    df = pd.DataFrame(filas)
    df.to_excel(salida, index=False)
    print(f"Base sintética generada ({len(df)} filas) en: {salida}")
    return salida


if __name__ == "__main__":
    generar()
