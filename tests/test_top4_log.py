import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from toolbox import history_remote, snapshot_remote
from toolbox.top4_log import evaluar, freeze_forecast

NOW = datetime(2026, 11, 12, 12, tzinfo=timezone.utc)
KICK = (NOW + timedelta(days=8)).isoformat()
NAMES = [f"m{i}" for i in range(10)]


def race(base=40):
    table = [
        {"team_id": str(i), "manager_name": f"m{i}", "is_self": i == 0, "player_count": 13,
         "projection": {"expected_points": base + i, "xi": []}}
        for i in range(10)
    ]
    return {"table": table, "my_projection": {"expected_points": float(base), "xi": []}}


def rounds():
    return {r: {n: 30 + 2 * i + r for i, n in enumerate(NAMES)} for r in (9, 10, 11, 12)}


class Log(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")

    def test_writes_next_jornada_and_keeps_newest_photo(self):
        a = freeze_forecast(race(), rounds(), kickoff=KICK, photo_at="2026-11-12T10:00:00+00:00", now=NOW, conn=self.db)
        self.assertTrue(a["wrote"])
        self.assertEqual(a["jornada"], 13)
        old = freeze_forecast(race(), rounds(), kickoff=KICK, photo_at="2026-11-12T09:00:00+00:00", now=NOW, conn=self.db)
        self.assertFalse(old["wrote"])
        new = freeze_forecast(race(), rounds(), kickoff=KICK, photo_at="2026-11-12T11:00:00+00:00", now=NOW, conn=self.db)
        self.assertTrue(new["wrote"])

    def test_frozen_after_kickoff(self):
        late = NOW + timedelta(days=9)
        r = freeze_forecast(race(), rounds(), kickoff=KICK, photo_at="2026-11-20T10:00:00+00:00", now=late, conn=self.db)
        self.assertFalse(r["wrote"])

    def test_no_reescribe_con_la_jornada_empezada(self):
        """Cierre ya en la jornada siguiente pero sin premios de ésta: un acta de la 13 lo frena."""
        r = freeze_forecast(
            race(), rounds(), kickoff=KICK, photo_at="2026-11-12T10:00:00+00:00", now=NOW, conn=self.db,
            jornadas_con_actas={12, 13},
        )
        self.assertFalse(r["wrote"])
        self.assertEqual(r["reason"], "jornada ya empezada")

    def test_evaluar_compares_with_actual(self):
        freeze_forecast(race(), rounds(), kickoff=KICK, photo_at="2026-11-12T10:00:00+00:00", now=NOW, conn=self.db)
        real = rounds()
        real[13] = {n: 30 + 2 * i for i, n in enumerate(NAMES)}  # m9 mejor, m0 peor
        out = evaluar(real, conn=self.db)
        self.assertEqual(out["n"], 10)
        self.assertIsNotNone(out["brier"])
        self.assertEqual(out["jornadas"][0]["corte_real"], 42)
        self.assertIsInstance(out["gana_a_la_tasa_base"], bool)

    def test_sin_previsiones_no_rompe(self):
        out = evaluar(rounds(), conn=self.db)
        self.assertEqual(out["n"], 0)
        self.assertIsNone(out["brier"])


class Remoto(unittest.TestCase):
    """La copia en Supabase, simulada en memoria: aquí no se sale a la red."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.remote: dict = {}
        self.broken = False

        def load(kind, key):
            if self.broken:
                raise OSError("sin red")
            return self.remote.get((kind, key))

        def load_soft(kind, key):
            return None if self.broken else self.remote.get((kind, key))

        def save(kind, key, envelope):
            self.remote[(kind, key)] = json.loads(json.dumps(envelope))
            return True

        for target, name, fake in (
            (snapshot_remote, "enabled", lambda: True),
            (snapshot_remote, "load_or_raise", load),
            (snapshot_remote, "load", load_soft),
            (snapshot_remote, "save", save),
            (history_remote, "push_background", history_remote.push),
            (history_remote, "PULL_EVERY_SECONDS", 0.0),
        ):
            patcher = mock.patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def disk(self, name):
        """Un disco nuevo, como el de Render tras un despliegue."""
        path = Path(self.tmp.name) / f"{name}.sqlite"
        patcher = mock.patch("toolbox.top4_log._db_path", lambda: path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def freeze(self, photo, base=40):
        return freeze_forecast(race(base), rounds(), kickoff=KICK, photo_at=photo, now=NOW)

    def remote_photos(self):
        table = self.remote[(history_remote.KIND, history_remote.KEY)]["value"]["top4_forecasts"]
        index = table["columns"].index("photo_at")
        return [row[index] for row in table["rows"]]

    def test_sobrevive_al_despliegue(self):
        self.disk("antes")
        self.assertTrue(self.freeze("2026-11-12T10:00:00+00:00")["wrote"])
        self.disk("despues")
        self.assertEqual(evaluar({13: {n: 40 + i for i, n in enumerate(NAMES)}})["n"], 10)

    def test_una_foto_mas_vieja_no_pisa_la_remota(self):
        self.disk("antes")
        self.freeze("2026-11-12T11:00:00+00:00")
        self.disk("despues")
        self.assertFalse(self.freeze("2026-11-12T10:00:00+00:00")["wrote"])
        self.assertEqual(self.remote_photos(), ["2026-11-12T11:00:00+00:00"])

    def test_la_fusion_compara_horas_y_no_texto(self):
        # 12:00+02:00 son las 10:00 UTC: más vieja que las 11:00Z aunque ordene después.
        older, newer = {"photo_at": "2026-11-12T12:00:00+02:00", "stored_at": 9}, {"photo_at": "2026-11-12T11:00:00Z", "stored_at": 1}
        self.assertTrue(history_remote._better("top4_forecasts", newer, older))
        self.assertFalse(history_remote._better("top4_forecasts", older, newer))
        # Las demás tablas siguen mandando por ``stored_at``.
        self.assertTrue(history_remote._better("pre_lock_snapshots", older, newer))

    def test_con_la_lectura_caida_no_borra_y_gana_la_foto_nueva(self):
        self.disk("antes")
        self.freeze("2026-11-12T11:00:00+00:00")
        self.disk("despues")
        self.broken = True
        self.assertTrue(self.freeze("2026-11-12T10:00:00+00:00")["wrote"])
        self.assertEqual(self.remote_photos(), ["2026-11-12T11:00:00+00:00"])
        self.broken = False
        history_remote.push(Path(self.tmp.name) / "despues.sqlite")
        self.assertEqual(self.remote_photos(), ["2026-11-12T11:00:00+00:00"])


if __name__ == "__main__":
    unittest.main()
