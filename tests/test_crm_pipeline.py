"""Pruebas automatizadas del motor CRM con datos 100% sintéticos."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))
sys.path.insert(0, str(RAIZ / "scripts"))

from generar_datos_demo import generar  # noqa: E402
from wa import campana, db, importar, telefono  # noqa: E402


class TestCRMPipeline(unittest.TestCase):
    def test_normalizacion_e164(self) -> None:
        self.assertEqual(telefono.normalizar("3000000001"), ("+573000000001", None))
        self.assertEqual(telefono.normalizar(3000000002.0), ("+573000000002", None))
        self.assertEqual(telefono.normalizar("+57 300 000 0003"), ("+573000000003", None))
        tel, motivo = telefono.normalizar("12345")
        self.assertIsNone(tel)
        self.assertIsNotNone(motivo)

    def test_import_idempotente_y_guardas_sql(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            excel = generar(tmp_path / "clientes_demo.xlsx")
            ruta_db = tmp_path / "contactos.db"

            with db.abrir(ruta_db) as con:
                res1 = importar.importar_excel(con, excel)
                self.assertEqual(res1.contactos_nuevos, 20)
                self.assertGreater(res1.visitas_repetidas, 0)
                self.assertGreater(sum(res1.descartes.values()), 0)

                # Segunda importación idempotente: cero contactos y visitas nuevas
                res2 = importar.importar_excel(con, excel)
                self.assertEqual(res2.contactos_nuevos, 0)
                self.assertEqual(res2.visitas_nuevas, 0)

                # Verificar campaña ejemplo en borrador con chat_nuevo=False
                c = campana.cargar(RAIZ / "campanas" / "ejemplo_reactivacion")
                self.assertEqual(c.estado, "borrador")
                self.assertFalse(c.chat_nuevo)

                # Guardas duras: opt_out y cooldown excluyen automáticamente
                db.marcar_opt_out(con, "+573000000001", "baja manual de prueba")
                db.registrar_envio(con, c.nombre, "+573000000002", "enviado")
                sql, params = c.audiencia.sql(cooldown_dias=c.cooldown_dias)
                elegibles = {
                    r["telefono"] for r in con.execute(sql, params).fetchall()
                }
                self.assertNotIn("+573000000001", elegibles)
                self.assertNotIn("+573000000002", elegibles)
                self.assertIn("+573000000003", elegibles)


if __name__ == "__main__":
    unittest.main()
