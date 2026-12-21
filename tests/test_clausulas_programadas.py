"""Cláusulas que hoy están bloqueadas y se abren antes del cierre de clausulazos."""

import unittest
from datetime import datetime, timedelta, timezone

from toolbox.engine.signing_plan import build_plan_fichajes
from toolbox.engine.strategy_layer import _clause_opens_at, _coste_clausula_al_abrir
from toolbox.top4_levers import apply_overlay

AHORA = datetime(2026, 12, 21, 21, 0, tzinfo=timezone.utc)
CIERRE = datetime(2027, 1, 1, 13, 0, tzinfo=timezone.utc)
ABRE = "2026-12-28T12:51:26+00:00"


def _fila(abre: str | None, **extra: object) -> dict:
    return {"clause_lock": {"is_locked": True, "expires_at": abre}, **extra}


def _plantilla(jugadores: int = 11) -> list[dict]:
    puestos = ["POR"] + ["DEF"] * 4 + ["MC"] * 4 + ["DEL"] * 2 + ["DEF"] * 3
    return [
        {"player_id": f"o{i}", "nombre": f"O{i}", "position": p, "jornada": 3.0 if i < 11 else 1.0,
         "elegible": True, "venta_eur": 9_500_000, "valor": 10_000_000, "tiene_oferta_laliga": True}
        for i, p in enumerate(puestos[:jugadores])
    ]


def _plan(*, cash: int, euros: int, abre: str | None, owned: list[dict] | None = None) -> dict:
    return build_plan_fichajes(
        cash=cash,
        owned=owned or _plantilla(),
        mercado=[],
        clausulas=[{"player_id": "c1", "nombre": "Kounde", "position": "DEF", "jornada": 9.0,
                    "euros": euros, "valor": euros, "futuro": 9.0, "abre_at": abre}],
        ratio=4_000_000.0,
        dias_para_jornada=11.7,
        baseline_puntos=33.0,
    )


def _clausulazos(plan: dict) -> list[dict]:
    return [a for a in plan["acciones"] if a["tipo"] == "CLAUSULAZO"]


class CuandoSeAbreTest(unittest.TestCase):
    def test_solo_cuenta_si_se_abre_antes_del_cierre(self) -> None:
        self.assertEqual(_clause_opens_at(_fila(ABRE), AHORA, CIERRE), datetime.fromisoformat(ABRE))
        self.assertIsNone(_clause_opens_at(_fila("2027-01-01T13:08:00+00:00"), AHORA, CIERRE))
        self.assertIsNone(_clause_opens_at(_fila(CIERRE.isoformat()), AHORA, CIERRE))

    def test_sin_fecha_sin_cierre_o_blindada_no_cuenta(self) -> None:
        self.assertIsNone(_clause_opens_at(_fila(None), AHORA, CIERRE))
        self.assertIsNone(_clause_opens_at(_fila(ABRE), AHORA, None))
        self.assertIsNone(_clause_opens_at(_fila(ABRE, shielded=True), AHORA, CIERRE))

    def test_el_coste_sube_con_el_valor_y_nunca_baja_de_la_clausula(self) -> None:
        abre = AHORA + timedelta(days=7)
        self.assertEqual(_coste_clausula_al_abrir(20_000_000, 19_000_000, 20.0, abre, AHORA), 22_800_000)
        self.assertEqual(_coste_clausula_al_abrir(20_000_000, 10_000_000, 20.0, abre, AHORA), 20_000_000)
        self.assertEqual(_coste_clausula_al_abrir(20_000_000, 19_000_000, -30.0, abre, AHORA), 20_000_000)


class PlanConProgramadasTest(unittest.TestCase):
    def test_entra_en_el_plan_con_su_fecha_y_reserva_la_caja(self) -> None:
        plan = _plan(cash=30_000_000, euros=20_000_000, abre=ABRE)
        accion = _clausulazos(plan)[0]
        self.assertEqual((accion["momento"], accion["abre_at"]), ("luego", ABRE))
        self.assertIn("lunes 28 a las 13:51", accion["detalle"])
        self.assertEqual(plan["saldo_al_final"], 10_000_000)
        # Hoy no hay nada que pagar.
        self.assertNotEqual(plan["veredicto"], "Hazlo ya")

    def test_no_se_paga_con_credito_ni_vendiendo_a_nadie(self) -> None:
        plan = _plan(cash=15_000_000, euros=20_000_000, abre=ABRE, owned=_plantilla(14))
        self.assertEqual(_clausulazos(plan), [])

    def test_no_permite_vender_hoy_por_debajo_de_once(self) -> None:
        plan = _plan(cash=30_000_000, euros=20_000_000, abre=ABRE)
        self.assertEqual([a for a in plan["acciones"] if a["tipo"] in {"VENDE", "VENDER HOY"}], [])

    def test_la_abierta_sigue_igual(self) -> None:
        plan = _plan(cash=30_000_000, euros=20_000_000, abre=None)
        self.assertNotIn("abre_at", _clausulazos(plan)[0])
        self.assertEqual(plan["veredicto"], "Hazlo ya")


class CreditoYProgramadaTest(unittest.TestCase):
    """La puja se cobra antes de que se abra la cláusula, y la cláusula no admite crédito."""

    def _con_puja(self, *, cash: int, abre: str | None) -> tuple[int, int, int]:
        owned = [{**row, "tiene_oferta_laliga": False, "p_titular": 0.9, "pct": 0.0, "futuro": 9.0}
                 for row in _plantilla(14)]
        plan = build_plan_fichajes(
            cash=cash,
            owned=owned,
            mercado=[{"player_id": "felix", "nombre": "Félix", "position": "DEL", "jornada": 7.0,
                      "elegible": True, "euros": 12_000_000, "valor": 12_000_000, "pct": 28.0, "futuro": 21.0}],
            clausulas=[{"player_id": "c1", "nombre": "Kounde", "position": "DEF", "jornada": 9.0,
                        "euros": 20_000_000, "valor": 20_000_000, "futuro": 27.0, "abre_at": abre}],
            ratio=4_000_000.0,
            dias_para_jornada=11.7,
            baseline_puntos=33.0,
        )
        suma = {t: sum(a["euros"] for a in plan["acciones"] if a["tipo"] == t)
                for t in ("PUJA", "CLAUSULAZO", "VENDER HOY", "VENDE")}
        return suma["PUJA"], suma["CLAUSULAZO"], suma["VENDER HOY"] + suma["VENDE"]

    def test_con_programada_puja_y_clausula_caben_en_la_caja(self) -> None:
        for cash in (20_000_000, 24_000_000, 28_000_000):
            puja, clausula, ventas = self._con_puja(cash=cash, abre=ABRE)
            if clausula:
                self.assertLessEqual(puja + clausula, cash + ventas, cash)

    def test_con_la_abierta_el_credito_sigue_disponible(self) -> None:
        puja, clausula, ventas = self._con_puja(cash=24_000_000, abre=None)
        self.assertGreater(puja + clausula, 24_000_000 + ventas)


class Top4ConProgramadasTest(unittest.TestCase):
    """El once de hoy no suma lo de «luego»: tampoco se puede restar como perdido."""

    def _plan_top4(self, acciones: list[dict], jugadores: int = 14) -> dict:
        table = [
            {"team_id": str(i), "manager_name": f"m{i}", "is_self": i == 0,
             "player_count": jugadores if i == 0 else 14,
             "projection": {"expected_points": 40 + 2 * i, "xi": []}}
            for i in range(10)
        ]
        race = {"table": table, "my_projection": {"expected_points": 40.0, "xi": [{"expected_points": 4.0}] * 11}}
        doc = {
            "league_race": race,
            "decisions": [],
            "plan_fichajes": {"puntos_once": 40.0, "puntos_once_actual": 40.0, "puntos_once_referencia": 40.0,
                              "mejora_puntos_jornada": 0.0, "acciones": acciones},
        }
        roster = [{"position": row["position"]} for row in _plantilla(jugadores)]
        return apply_overlay(doc, {}, roster)["plan"]

    def test_una_clausula_por_abrir_no_baja_la_probabilidad_de_hoy(self) -> None:
        accion = {"tipo": "CLAUSULAZO", "momento": "luego", "player_id": "c1", "nombre": "Kounde",
                  "posicion": "DEF", "mejora_neta": 5.0, "euros": 20_000_000, "abre_at": ABRE}
        con = self._plan_top4([accion])
        self.assertEqual(con["p_despues"], self._plan_top4([])["p_despues"])
        self.assertEqual(con["jugadores_despues"], 14)

    def test_puja_para_luego_y_su_venta_atada_no_dejan_la_plantilla_corta(self) -> None:
        acciones = [
            {"tipo": "PUJA", "momento": "luego", "player_id": "m1", "nombre": "Crack", "posicion": "DEL",
             "mejora_neta": 5.0, "euros": 12_000_000},
            {"tipo": "VENDE", "momento": "condicional", "player_id": "o1", "nombre": "O1", "posicion": "DEF",
             "euros": 9_500_000},
        ]
        con = self._plan_top4(acciones, jugadores=11)
        self.assertEqual(con["jugadores_despues"], 11)
        self.assertEqual(con["p_despues"], self._plan_top4([], jugadores=11)["p_despues"])


if __name__ == "__main__":
    unittest.main()
