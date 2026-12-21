"""Respaldo de Understat con FotMob + football-data, sin red."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from toolbox.net import EXTERNAL_HOSTS, ExternalHttpError
from toolbox.stats_fallback import (
    FOTMOB_LEAGUE_URL,
    FOTMOB_TO_UNDERSTAT,
    build_backup_payload,
    football_data_code,
    football_data_matches,
    fotmob_players,
    fotmob_season_id,
    load_understat_with_fallback,
)

CSV = (
    "﻿Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,HxG,AxG\n"
    "SP1,25/10/2026,20:00,Barcelona,Real Madrid,1,2,1.19,1.94\n"
    "SP1,18/10/2026,20:00,Real Madrid,Sevilla,4,1,2.28,0.75\n"
    "SP1,31/10/2026,20:00,Ath Bilbao,Sociedad,2,1,3.08,1.15\n"
)


def _stat(name: str, team: str, value: float, minutes: int = 900, games: int = 10) -> dict:
    return {"ParticipantName": name, "TeamName": team, "StatValue": value, "MinutesPlayed": minutes,
            "MatchesPlayed": games, "ParticiantId": 7}


STATS = {
    "expected_goals": {"TopLists": [{"StatList": [_stat("Kylian Mbappé", "Real Madrid", 10.0)]}]},
    "expected_assists": {"TopLists": [{"StatList": [_stat("Kylian Mbappé", "Real Madrid", 2.0),
                                                   _stat("Pedri", "Barcelona", 3.0, minutes=800)]}]},
    "total_att_assist": {"TopLists": [{"StatList": [_stat("Pedri", "Barcelona", 25.0, minutes=800)]}]},
}

LEAGUE = {
    "stats": {"players": [{"fetchAllUrl": "https://data.fotmob.com/stats/87/season/38843/goals.json"}]},
    "fixtures": {
        "allMatches": [
            {"home": {"name": "Barcelona"}, "away": {"name": "Real Madrid"},
             "status": {"utcTime": "2026-10-25T19:00:00Z", "finished": True}},
            {"home": {"name": "Real Madrid"}, "away": {"name": "Athletic Club"},
             "status": {"utcTime": "2026-11-08T20:00:00Z", "finished": False, "started": False}},
            {"home": {"name": "Sevilla"}, "away": {"name": "Barcelona"},
             "status": {"utcTime": "2026-11-09T17:30:00Z", "finished": False, "started": False}},
        ]
    },
}
NOW = datetime(2026, 11, 4, 20, tzinfo=timezone.utc)


def test_season_codes_and_ids() -> None:
    assert football_data_code(datetime(2026, 11, 4)) == "2627"
    assert football_data_code(datetime(2027, 3, 1)) == "2627"
    assert fotmob_season_id(LEAGUE) == "38843"


def test_fotmob_players_are_merged_and_scaled_to_understat() -> None:
    rows = {row["player_name"]: row for row in fotmob_players(STATS)}
    assert rows["Kylian Mbappé"]["xG"] == round(10.0 * FOTMOB_TO_UNDERSTAT, 4)
    assert rows["Kylian Mbappé"]["xA"] == round(2.0 * FOTMOB_TO_UNDERSTAT, 4)
    assert rows["Pedri"]["xG"] == 0.0 and rows["Pedri"]["key_passes"] == 25.0
    assert rows["Pedri"]["time"] == 800


def test_football_data_names_map_to_fotmob_and_sort_by_date() -> None:
    matches = football_data_matches(CSV)
    assert [m["home"] for m in matches] == ["Real Madrid", "Barcelona", "Athletic Club"]
    assert matches[2]["away"] == "Real Sociedad"
    assert matches[0]["xg_home"] == round(2.28 * FOTMOB_TO_UNDERSTAT, 4)


def test_payload_has_understat_shape_without_double_counting_rolling() -> None:
    payload = build_backup_payload(LEAGUE, STATS, CSV)
    madrid = payload["teams"]["Real Madrid"]["history"]
    assert len(madrid) == 2  # un registro por partido jugado
    upcoming = [row for row in payload["dates"] if not row["isResult"]]
    assert len(upcoming) == 2  # el partido terminado de FotMob no se repite
    played = [row for row in payload["dates"] if row["isResult"]]
    # El xG va en ``xG`` (como Understat), no dentro de h/a: si no, la ventana lo contaría dos veces.
    assert all("xG" not in row["h"] for row in played)


class _FakeClient:
    def __init__(self, understat_body: str) -> None:
        self.understat_body = understat_body

    def get_text(self, url: str, *, ttl: float, fresh: bool):
        if "understat.com" in url:
            return self.understat_body, False
        if "football-data.co.uk" in url:
            return CSV, False
        raise ExternalHttpError("inesperado")

    def get_json(self, url: str, *, ttl: float, fresh: bool):
        if url == FOTMOB_LEAGUE_URL:
            return LEAGUE, False
        for stat, payload in STATS.items():
            if url.endswith(f"/{stat}.json"):
                return payload, False
        raise ExternalHttpError("inesperado")


def test_falls_back_when_understat_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    import toolbox.stats_fallback as module

    real_next = module.next_fixtures
    monkeypatch.setattr(module, "next_fixtures", lambda dates, strengths, now=None: real_next(dates, strengths, now=NOW))
    players, fixtures, strengths, rolling, status = load_understat_with_fallback(
        _FakeClient("<html>We will come back soon</html>"), ttl=0, fresh=True
    )
    assert status["ok"] is True and status["source"].startswith("fotmob+football-data")
    assert "Understat caído" in status["error"]
    assert {p["source"] for p in players} == {"fotmob"}
    assert fixtures["real madrid"].opponent == "Athletic Club"
    assert strengths["real madrid"].matches == 2
    assert rolling["barcelona"].sample_size == 1


def test_understat_is_used_when_it_works() -> None:
    body = json.dumps({
        "players": [{"player_name": "Pedri", "team_title": "Barcelona", "games": "10", "time": "800", "xG": "1.0", "xA": "2.0"}],
        "teams": {"1": {"title": "Barcelona", "history": [{"xG": 2.0, "xGA": 1.0}]}},
        "dates": [{"isResult": False, "h": {"id": "1", "title": "Barcelona"}, "a": {"id": "2", "title": "Sevilla"},
                   "datetime": "2099-01-01 20:00:00"}],
    })
    players, _fixtures, _strengths, _rolling, status = load_understat_with_fallback(_FakeClient(body), ttl=0, fresh=True)
    assert status["source"] == "understat" and players[0]["source"] == "understat"


def test_backup_hosts_are_allowed() -> None:
    assert {"www.fotmob.com", "data.fotmob.com", "football-data.co.uk"} <= EXTERNAL_HOSTS


FIXTURES_CSV = (
    "﻿Div,Date,Time,HomeTeam,AwayTeam,Referee,B365H\n"
    "E0,06/12/2026,15:00,Arsenal,Chelsea,,2.1\n"
    "SP1,06/12/2026,15:15,Ath Bilbao,Real Madrid,,3.4\n"
    "SP1,07/12/2026,20:00,Sevilla,Malaga,,2.0\n"
)


def test_fixtures_csv_pasa_de_londres_a_utc() -> None:
    from toolbox.stats_fallback import football_data_fixtures

    rows = football_data_fixtures(FIXTURES_CSV)
    assert [(r["h"]["title"], r["a"]["title"]) for r in rows] == [("Athletic Club", "Real Madrid"), ("Sevilla", "Málaga")]
    assert rows[0]["datetime"] == "2026-12-06T15:15:00+00:00"  # invierno: Londres = UTC
    verano = football_data_fixtures("Div,Date,Time,HomeTeam,AwayTeam\nSP1,15/08/2027,20:00,Betis,Celta\n")
    assert verano[0]["datetime"] == "2027-08-15T19:00:00+00:00"


class _FotmobCaido(_FakeClient):
    def get_text(self, url: str, *, ttl: float, fresh: bool):
        if url.endswith("/fixtures.csv"):
            return FIXTURES_CSV, False
        return super().get_text(url, ttl=ttl, fresh=fresh)

    def get_json(self, url: str, *, ttl: float, fresh: bool):
        raise ExternalHttpError("La fuente ha denegado la petición (HTTP 401).")


def test_sin_fotmob_queda_el_calendario_de_football_data(monkeypatch: pytest.MonkeyPatch) -> None:
    import toolbox.stats_fallback as module

    real_next = module.next_fixtures
    ahora = datetime(2026, 12, 5, 22, tzinfo=timezone.utc)
    monkeypatch.setattr(module, "next_fixtures", lambda dates, strengths, now=None: real_next(dates, strengths, now=ahora))
    players, fixtures, strengths, _rolling, status = load_understat_with_fallback(
        _FotmobCaido("<html>We will come back soon</html>"), ttl=0, fresh=True
    )
    assert players == [] and status["ok"] is False
    assert "sin xG por jugador" in status["error"]
    assert fixtures["real madrid"].kickoff == "2026-12-06T15:15:00+00:00"
    assert fixtures["real madrid"].opponent == "Athletic Club"
    assert strengths["real madrid"].matches == 2


def test_club_que_ya_jugo_recibe_su_partido_de_la_jornada_siguiente() -> None:
    """fixtures.csv solo trae la semana: sin openfootball, Espanyol (jugó el viernes) no tenía próximo partido."""
    from toolbox.engine.strategy_layer import proximo_cierre
    from toolbox.stats_fallback import _completar_con_openfootball
    from toolbox.understat import next_fixtures

    ahora = datetime(2026, 12, 6, 12, 20, tzinfo=timezone.utc)
    semana = [
        ("Deportivo Alavés", "Espanyol", "2026-12-04T20:00:00+00:00"),
        ("Barcelona", "Celta Vigo", "2026-12-05T20:00:00+00:00"),
        ("Osasuna", "Elche", "2026-12-06T13:00:00+00:00"),
        ("Sevilla", "Málaga", "2026-12-07T20:00:00+00:00"),
    ]
    dates = [{"isResult": False, "h": {"title": h}, "a": {"title": a}, "datetime": k} for h, a, k in semana]
    assert _completar_con_openfootball(dates, now=ahora) > 0
    fx = next_fixtures(dates, {}, now=ahora)
    # J16 nominal domingo 13 → viernes 11 a las 21:00 de Madrid; rival con el nombre corto del resto.
    assert fx["espanyol"].kickoff == "2026-12-11T20:00:00+00:00"
    assert fx["espanyol"].opponent == "Celta Vigo"
    assert fx["osasuna"].kickoff == "2026-12-06T13:00:00+00:00"
    trends = {"players": [{"club": club, "fixture": {"kickoff": f.kickoff}} for club, f in fx.items()]}
    # La jornada ya empezó: el once que aún se puede tocar es el de la J16, no el partido de hoy.
    assert proximo_cierre(trends, ahora) == datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)


def test_reloj_marca_aprox_el_saque_estimado() -> None:
    from toolbox.jornada_plan import build_clock

    ahora = datetime(2026, 12, 6, 12, 20, tzinfo=timezone.utc)
    trends = {
        "players": [
            {"club": "osasuna", "fixture": {"kickoff": "2026-12-06T13:00:00+00:00"}},
            {"club": "elche", "fixture": {"kickoff": "2026-12-06T13:00:00+00:00"}},
            {"club": "espanyol", "fixture": {"kickoff": "2026-12-11T20:00:00+00:00", "kickoff_estimado": True}},
            {"club": "celta", "fixture": {"kickoff": "2026-12-11T20:00:00+00:00", "kickoff_estimado": True}},
        ]
    }
    events, kickoff, _ = build_clock(trends=trends, squads=None, decisions=[], now=ahora)
    assert kickoff == "2026-12-11T20:00:00+00:00"
    inicio = next(e for e in events if e["kind"] == "inicio_jornada")
    assert inicio["estimado"] is True
    trends["players"][2]["fixture"]["kickoff_estimado"] = False
    trends["players"][3]["fixture"]["kickoff_estimado"] = False
    events, _, _ = build_clock(trends=trends, squads=None, decisions=[], now=ahora)
    assert next(e for e in events if e["kind"] == "inicio_jornada")["estimado"] is False


FF_INDICE_J18 = """
<time itemprop="startDate" content="2027-01-02 14:00:00"></time>
<a href="https://www.futbolfantasy.com/partidos/22624-rayo-atletico" class="partido" data-tooltip="Rayo - Atlético" ></a>
<time itemprop="startDate" content="2027-01-03 18:30:00"></time>
<a href="https://www.futbolfantasy.com/partidos/22627-racing-athletic" class="partido" data-tooltip="Racing - Athletic" ></a>
<aside><time itemprop="startDate" content="2026-12-19 14:00:00"></time>
<a href="https://www.futbolfantasy.com/partidos/1-celta-deportivo" data-tooltip="Celta - Deportivo"></a></aside>
"""


def test_saque_publicado_sustituye_al_estimado() -> None:
    """La J18 salía el viernes 1 de enero a las 21:00 y empezaba el sábado 2 a las 14:00."""
    from toolbox.fantasy_scraper import ff_saques_por_partido
    from toolbox.stats_fallback import _completar_con_openfootball, aplicar_saques_publicados
    from toolbox.understat import next_fixtures

    ahora = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
    dates: list = []
    _completar_con_openfootball(dates, now=ahora)
    # openfootball trae todas las jornadas futuras: la primera de cada club es la que toca corregir.
    dates = [row for row in dates if row["round"] in (18, 19)]
    fx = next_fixtures(dates, {}, now=ahora)
    assert fx["rayo"].kickoff == "2027-01-01T20:00:00+00:00" and fx["rayo"].estimado

    saques = ff_saques_por_partido(FF_INDICE_J18)
    assert set(saques) == {("rayo", "atletico madrid"), ("racing", "athletic")}
    nuevos, cambios = aplicar_saques_publicados(fx, saques)
    assert cambios == 4
    for club in ("rayo", "atletico madrid"):
        assert nuevos[club].kickoff == "2027-01-02T13:00:00+00:00"
        assert nuevos[club].estimado is False
    # La jornada siguiente y los partidos sin saque publicado siguen estimados.
    assert nuevos["rayo"].siguientes[0].estimado is True
    assert nuevos["celta"] == fx["celta"]


def test_saque_publicado_no_toca_hora_conocida_ni_fechas_lejanas() -> None:
    from dataclasses import replace

    from toolbox.stats_fallback import aplicar_saques_publicados
    from toolbox.understat import FixtureInfo

    con_hora = FixtureInfo("Atlético", None, True, "2027-01-02T12:00:00+00:00", 3, None, None)
    saques = {("rayo", "atletico madrid"): datetime(2027, 1, 2, 13, 0, tzinfo=timezone.utc)}
    assert aplicar_saques_publicados({"rayo": con_hora}, saques) == ({"rayo": con_hora}, 0)
    lejos = replace(con_hora, kickoff="2027-02-12T20:00:00+00:00", estimado=True)
    assert aplicar_saques_publicados({"rayo": lejos}, saques) == ({"rayo": lejos}, 0)
