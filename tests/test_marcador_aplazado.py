"""Un partido aplazado no puede dejar sin puntos al resto de su jornada.

J12 tuvo un aplazado el 22-nov. Las filas sin saque propio tomaban ese saque como
«el último de la jornada»: cada arranque vaciaba sus puntos por «prematuros» y el
evaluador los volvía a poner. Quien leía entre medias veía la mitad de la tabla.
"""

import sqlite3
import time
import unittest

from toolbox.marcador import reparar_historico, ultimo_saque_por_jornada


class UltimoSaque(unittest.TestCase):
    def test_el_aplazado_no_cuenta(self):
        filas = [
            ("12", "2026-11-06T20:00:00+00:00"),
            ("12", "2026-11-08T20:00:00+00:00"),
            ("12", "2026-11-22T17:30:00+00:00"),
            ("12", None),
        ]
        self.assertEqual(ultimo_saque_por_jornada(filas)["12"], "2026-11-08T20:00:00+00:00")


class Reparacion(unittest.TestCase):
    def test_las_filas_sin_saque_conservan_sus_puntos(self):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            """create table matchday_snapshots (jornada_id text, player_id text, kickoff text, stored_at real,
               evaluated_at real, actual_points real, expected_points real, ceiling_points real)"""
        )
        evaluado = time.mktime((2026, 11, 14, 12, 0, 0, 0, 0, -1))
        guardado = time.mktime((2026, 11, 5, 12, 0, 0, 0, 0, -1))
        conn.executemany(
            "insert into matchday_snapshots values (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("12", "a", "2026-11-08T20:00:00+00:00", guardado, evaluado, 5.0, 4.0, 9.0),
                ("12", "aplazado", "2026-11-22T17:30:00+00:00", guardado, None, None, 4.0, 9.0),
                ("12", "sin_saque", None, guardado, evaluado, 6.0, 5.0, 9.0),
            ],
        )
        reparar_historico(conn)
        puntos = conn.execute("select actual_points from matchday_snapshots where player_id = 'sin_saque'").fetchone()[0]
        self.assertEqual(puntos, 6.0)


class SinSaquePropio(unittest.TestCase):
    """J13–J15: filas sin saque guardadas tras el cierre traían la xP de la jornada siguiente."""

    def _conn(self):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            """create table matchday_snapshots (jornada_id text, player_id text, kickoff text, stored_at real,
               evaluated_at real, actual_points real, expected_points real, ceiling_points real)"""
        )
        conn.execute(
            """create table matchday_snapshot_log (jornada_id text, player_id text, snapshot_day text,
               expected_points real, ceiling_points real, kickoff text, stored_at real)"""
        )
        return conn

    def test_tras_el_cierre_recupera_la_previa_del_registro(self):
        conn = self._conn()
        cierre = 1795896000.0  # 2026-11-27T20:00Z
        conn.execute(
            "insert into matchday_snapshot_log values ('14','x','2026-11-25',3.2,9.0,'2026-11-28T15:15:00+00:00',?)",
            (cierre - 2 * 86400,),
        )
        # Fila mal etiquetada después del cierre: saque de la J15 en el registro.
        conn.execute(
            "insert into matchday_snapshot_log values ('14','x','2026-11-28',4.9,13.0,'2026-12-05T13:00:00+00:00',?)",
            (cierre + 17 * 3600,),
        )
        conn.execute(
            "insert into matchday_snapshot_log values ('14','y','2026-11-25',2.0,5.0,'2026-11-27T20:00:00+00:00',?)",
            (cierre - 2 * 86400,),
        )
        conn.execute(
            "insert into matchday_snapshots values ('14','x',null,?,?,10.0,4.9,13.0)",
            (cierre + 17 * 3600, cierre + 9 * 86400),
        )
        resumen = reparar_historico(conn)
        self.assertEqual(resumen["previas_recuperadas"], 1)
        self.assertEqual(conn.execute("select expected_points from matchday_snapshots").fetchone()[0], 3.2)

    def test_sin_saque_ni_cierre_no_cuenta(self):
        conn = self._conn()
        conn.execute("insert into matchday_snapshots values ('15','z',null,1796000000.0,1796600000.0,4.0,5.0,9.0)")
        resumen = reparar_historico(conn)
        self.assertEqual(resumen["previas_anuladas"], 1)
        self.assertIsNone(conn.execute("select expected_points from matchday_snapshots").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
