"""La distancia al líder no cambia el once: se elige por puntos esperados."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import server
from toolbox.analyzer import REMONTADA_POSTURE, optimize_from_documents

# (posición, cuántos). Con 1-4-4-2 sobra un delantero: ahí choca media y techo.
PLANTILLA = (("POR", 1), ("DEF", 4), ("MC", 4), ("DEL", 3))


def _jugadores() -> list[tuple[str, str, float, float]]:
    """(id, posición, xP, techo). ``DEL-3`` rinde menos pero tiene mucho más techo."""
    rows = []
    for position, count in PLANTILLA:
        for n in range(1, count + 1):
            rows.append((f"{position}-{n}", position, 5.0, 6.0))
    return [
        ("DEL-3", "DEL", 4.0, 20.0) if row[0] == "DEL-3" else row for row in rows
    ]


def _trends() -> dict:
    players = [
        {
            "player_id": player_id,
            "matching_confidence": 100,
            "p_titular": 0.9,
            "own_expected_points": xp,
            "own_ceiling_points": ceiling,
        }
        for player_id, _, xp, ceiling in _jugadores()
    ]
    # Con menos de 20 jugadores el catálogo cuenta como hueco.
    players += [{"player_id": f"x-{n}"} for n in range(20)]
    return {"players": players}


def _squads(gap: int | None) -> dict:
    mine = {
        "team_id": "yo",
        "is_self": True,
        "cash": 1_000_000,
        "rank": None if gap is None else (1 if gap > 0 else 2),
        "points": None if gap is None else 500 + gap,
        "players": [
            {"player_id": player_id, "name": player_id, "position": position}
            for player_id, position, _, _ in _jugadores()
        ],
    }
    other = {
        "team_id": "otro",
        "is_self": False,
        "rank": None if gap is None else (2 if gap > 0 else 1),
        "points": None if gap is None else 500,
        "players": [],
    }
    return {"league_id": "L", "squads": [mine, other]}


def _xi(optimize: dict) -> set[str]:
    return {row["player_id"] for row in optimize["xi"]}


class OnceSinPostura(unittest.TestCase):
    def setUp(self) -> None:
        for target in (
            "server.refresh_squad_titularity_in_index",
            "toolbox.scrapers.refresh_squad_titularity_in_index",
        ):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.neutral = _xi(optimize_from_documents(_squads(None), _trends()))

    def test_el_techo_si_cambiaria_este_once(self) -> None:
        self.assertNotIn("DEL-3", self.neutral)
        con_techo = optimize_from_documents(_squads(-136), _trends(), posture=REMONTADA_POSTURE)
        self.assertIn("DEL-3", _xi(con_techo))

    def test_sin_once_en_la_foto_no_depende_de_la_distancia_al_lider(self) -> None:
        for gap in (-136, -5, 10, None):
            with self.subTest(gap=gap):
                board = {"squads": _squads(gap), "trends": _trends()}
                optimize = server._enrich_board_optimize(board, "L")["optimize"]
                self.assertEqual(_xi(optimize), self.neutral)
                self.assertEqual(optimize["posture"]["name"], "neutro")

    def test_con_once_guardado_el_objetivo_de_cada_fila_es_su_xp(self) -> None:
        """El plan compara los clausulazos con ese ``objective``."""
        guardado = optimize_from_documents(_squads(None), _trends())
        for gap in (-136, -5, 10, None):
            board = {"squads": _squads(gap), "trends": _trends(), "optimize": guardado}
            for leer in (
                lambda: server._enrich_board_optimize(board, "L"),
                lambda: server._board_with_fresh_titularity(board),
            ):
                with self.subTest(gap=gap):
                    optimize = leer()["optimize"]
                    self.assertEqual(_xi(optimize), self.neutral)
                    for row in optimize["xi"]:
                        self.assertEqual(row["objective"], row["jornada_ev"])


if __name__ == "__main__":
    unittest.main()
