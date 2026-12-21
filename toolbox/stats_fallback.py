"""Respaldo de Understat: FotMob (jugadores y calendario) + football-data (xG por partido).

Understat es la única fuente de xG por jugador y por partido del modelo. Si
cae (mantenimiento, cambio de API), ``own_goal_probability`` sale a 0 para
toda la liga y el calendario se queda sin λ. Aquí se monta el mismo payload que
devuelve Understat con dos fuentes públicas y sin clave:

* FotMob: xG, xA y ocasiones creadas por jugador de la temporada, y el
  calendario completo con jornada y hora.
* football-data.co.uk: xG de cada partido jugado (columnas ``HxG``/``AxG``).

Escala: el 2026-11-04, con 89 jugadores en ambas fuentes, el xG/90 de FotMob
correlaba 0,97 con el de Understat pero era un 14 % menor (xA: 0,82 y el mismo
14 %). football-data cuadra con FotMob (0,98). El modelo está calibrado con
Understat, así que todo se multiplica por ``FOTMOB_TO_UNDERSTAT``.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from toolbox.understat import (
    FixtureInfo,
    load_understat,
    next_fixtures,
    parse_understat_payload,
    team_rolling_windows_from_payload,
)

FOTMOB_LEAGUE_ID = 87  # LaLiga
FOTMOB_LEAGUE_URL = f"https://www.fotmob.com/api/data/leagues?id={FOTMOB_LEAGUE_ID}"
FOTMOB_STAT_URL = "https://data.fotmob.com/stats/{league}/season/{season}/{stat}.json"
FOOTBALL_DATA_URL = "https://football-data.co.uk/mmz4281/{code}/SP1.csv"
FOOTBALL_DATA_FIXTURES_URL = "https://football-data.co.uk/fixtures.csv"
_LONDRES = ZoneInfo("Europe/London")
FOTMOB_TO_UNDERSTAT = round(1 / 0.861, 4)
_STATS = ("expected_goals", "expected_assists", "total_att_assist")
_SEASON_IN_URL = re.compile(r"/season/(\d+)/")

# football-data abrevia; se usan los nombres de FotMob para que el calendario
# y las fuerzas compartan clave al normalizar.
FOOTBALL_DATA_TITLES = {
    "Alaves": "Deportivo Alavés",
    "Ath Bilbao": "Athletic Club",
    "Ath Madrid": "Atlético Madrid",
    "Betis": "Real Betis",
    "Celta": "Celta Vigo",
    "Espanol": "Espanyol",
    "La Coruna": "Deportivo A Coruña",
    "Malaga": "Málaga",
    "Santander": "Racing Santander",
    "Sociedad": "Real Sociedad",
    "Vallecano": "Rayo Vallecano",
}


def football_data_code(now: datetime | None = None) -> str:
    """Temporada en formato football-data: 2026/27 → «2627». Empieza en julio."""
    moment = now or datetime.now()
    start = moment.year if moment.month >= 7 else moment.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def fotmob_season_id(league: Any) -> str | None:
    stats = league.get("stats") if isinstance(league, dict) else None
    for row in (stats or {}).get("players") or []:
        url = row.get("fetchAllUrl") if isinstance(row, dict) else None
        match = _SEASON_IN_URL.search(url) if isinstance(url, str) else None
        if match:
            return match.group(1)
    return None


def _stat_rows(payload: Any) -> list[dict[str, Any]]:
    lists = payload.get("TopLists") if isinstance(payload, dict) else None
    if not isinstance(lists, list) or not lists or not isinstance(lists[0], dict):
        return []
    rows = lists[0].get("StatList")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fotmob_players(stats: dict[str, Any]) -> list[dict[str, Any]]:
    """Filas con el formato de ``players`` de Understat, ya en escala Understat."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for stat in _STATS:
        for row in _stat_rows(stats.get(stat)):
            name, team = row.get("ParticipantName"), row.get("TeamName")
            if not isinstance(name, str) or not isinstance(team, str):
                continue
            player = merged.setdefault(
                (name, team),
                {
                    "player_name": name,
                    "team_title": team,
                    "position": "",
                    "id": row.get("ParticiantId") or row.get("ParticipantId"),
                    "xG": 0.0,
                    "xA": 0.0,
                    "key_passes": None,
                },
            )
            minutes, games = _number(row.get("MinutesPlayed")), _number(row.get("MatchesPlayed"))
            if minutes is not None:
                player["time"] = max(minutes, _number(player.get("time")) or 0.0)
            if games is not None:
                player["games"] = max(games, _number(player.get("games")) or 0.0)
            value = _number(row.get("StatValue"))
            if value is None:
                continue
            if stat == "expected_goals":
                player["xG"] = round(value * FOTMOB_TO_UNDERSTAT, 4)
            elif stat == "expected_assists":
                player["xA"] = round(value * FOTMOB_TO_UNDERSTAT, 4)
            else:
                player["key_passes"] = value
    return [row for row in merged.values() if row.get("time")]


def football_data_matches(text: str) -> list[dict[str, Any]]:
    """Partidos jugados con xG, en orden de fecha."""
    rows: list[dict[str, Any]] = []
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    for row in reader:
        home, away = row.get("HomeTeam"), row.get("AwayTeam")
        hxg, axg = _number(row.get("HxG")), _number(row.get("AxG"))
        date = row.get("Date") or ""
        if not home or not away or hxg is None or axg is None:
            continue
        try:
            when = datetime.strptime(f"{date} {row.get('Time') or '00:00'}", "%d/%m/%Y %H:%M")
        except ValueError:
            continue
        rows.append(
            {
                "home": FOOTBALL_DATA_TITLES.get(home, home),
                "away": FOOTBALL_DATA_TITLES.get(away, away),
                "xg_home": round(hxg * FOTMOB_TO_UNDERSTAT, 4),
                "xg_away": round(axg * FOTMOB_TO_UNDERSTAT, 4),
                "datetime": when.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    rows.sort(key=lambda item: item["datetime"])
    return rows


def build_backup_payload(league: Any, stats: dict[str, Any], csv_text: str) -> dict[str, Any]:
    """Payload con la forma de ``getLeagueData`` de Understat."""
    played = football_data_matches(csv_text)
    teams: dict[str, dict[str, Any]] = {}
    for match in played:
        for title, xg, xga in (
            (match["home"], match["xg_home"], match["xg_away"]),
            (match["away"], match["xg_away"], match["xg_home"]),
        ):
            team = teams.setdefault(title, {"id": title, "title": title, "history": []})
            team["history"].append({"xG": xg, "xGA": xga, "date": match["datetime"]})
    dates: list[dict[str, Any]] = [
        {
            "isResult": True,
            "h": {"title": match["home"]},
            "a": {"title": match["away"]},
            "xG": {"h": match["xg_home"], "a": match["xg_away"]},
            "datetime": match["datetime"],
        }
        for match in played
    ]
    fixtures = league.get("fixtures") if isinstance(league, dict) else None
    for match in (fixtures or {}).get("allMatches") or []:
        if not isinstance(match, dict):
            continue
        status = match.get("status") if isinstance(match.get("status"), dict) else {}
        if status.get("finished") or status.get("cancelled") or status.get("started"):
            continue
        home = (match.get("home") or {}).get("name")
        away = (match.get("away") or {}).get("name")
        kickoff = status.get("utcTime")
        if isinstance(home, str) and isinstance(away, str) and isinstance(kickoff, str):
            dates.append({"isResult": False, "h": {"title": home}, "a": {"title": away}, "datetime": kickoff, "round": match.get("round")})
    return {"players": fotmob_players(stats), "teams": teams, "dates": dates}


def football_data_fixtures(text: str) -> list[dict[str, Any]]:
    """Próximos partidos de LaLiga de ``fixtures.csv``, con el formato de ``dates`` de Understat.

    football-data da la hora en horario de Londres: se pasa a UTC.
    """
    rows: list[dict[str, Any]] = []
    for row in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        if (row.get("Div") or "").strip() != "SP1":
            continue
        home, away = (row.get("HomeTeam") or "").strip(), (row.get("AwayTeam") or "").strip()
        try:
            local = datetime.strptime(f"{row.get('Date')} {row.get('Time') or ''}".strip(), "%d/%m/%Y %H:%M")
        except ValueError:
            continue
        if not home or not away:
            continue
        kickoff = local.replace(tzinfo=_LONDRES).astimezone(timezone.utc)
        rows.append(
            {
                "isResult": False,
                "h": {"title": FOOTBALL_DATA_TITLES.get(home, home)},
                "a": {"title": FOOTBALL_DATA_TITLES.get(away, away)},
                "datetime": kickoff.isoformat(),
            }
        )
    return rows


_MADRID = ZoneInfo("Europe/Madrid")
_MESES = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1)}
_FECHA_OF = re.compile(r"^\s+(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+([A-Z][a-z]{2})\s+(\d{1,2})(?:\s+(\d{4}))?\s*$")
_JORNADA_OF = re.compile(r"Matchday\s+(\d+)", re.IGNORECASE)
_HORA_OF = re.compile(r"^\s*(\d{1,2}):(\d{2})\s+")
_MARCADOR_OF = re.compile(r"\s+\d+\s*-\s*\d+.*$")


def openfootball_fixtures(text: str, *, now: datetime, after_matchday: int = 0) -> list[dict[str, Any]]:
    """Partidos futuros del calendario de openfootball, con el formato de ``dates``.

    ``fixtures.csv`` solo trae lo que queda de la semana: un club que ya jugó la
    jornada se quedaba sin próximo partido y la app no sabía que la jornada había
    empezado (cuenta atrás al partido de hoy, sin «jornada en juego»). Las jornadas
    por jugar solo traen un domingo nominal sin hora: el saque se estima el viernes
    anterior a las 21:00 de Madrid, el inicio más temprano habitual (así la cuenta
    atrás del cierre nunca llega tarde). Solo jornadas posteriores a ``after_matchday``.
    """
    from toolbox.understat import normalize_club

    rows: list[dict[str, Any]] = []
    jornada: int | None = None
    year: int | None = None
    fecha: datetime | None = None
    for raw in text.splitlines():
        cabecera = _JORNADA_OF.search(raw)
        if cabecera:
            jornada = int(cabecera.group(1))
            continue
        dia = _FECHA_OF.match(raw)
        if dia:
            if dia.group(4):
                year = int(dia.group(4))
            elif year is not None and fecha is not None and _MESES[dia.group(2)] < fecha.month:
                year += 1
            if year is None:
                continue
            fecha = datetime(year, _MESES[dia.group(2)], int(dia.group(3)))
            continue
        if jornada is None or fecha is None or " v " not in raw or jornada <= after_matchday:
            continue
        hora = _HORA_OF.match(raw)
        if hora:
            local = fecha.replace(hour=int(hora.group(1)), minute=int(hora.group(2)))
        elif fecha.weekday() == 6:
            local = (fecha - timedelta(days=2)).replace(hour=21)
        else:
            local = fecha.replace(hour=21)
        kickoff = local.replace(tzinfo=_MADRID).astimezone(timezone.utc)
        if kickoff < now:
            continue
        home, away = (part.strip() for part in _MARCADOR_OF.sub("", _HORA_OF.sub("", raw)).split(" v ", 1))
        if not normalize_club(home) or not normalize_club(away):
            continue
        rows.append(
            {
                "isResult": False,
                "h": {"title": home},
                "a": {"title": away},
                "datetime": kickoff.isoformat(),
                "round": jornada,
                "estimado": not hora,
            }
        )
    return rows


def _completar_con_openfootball(dates: list[dict[str, Any]], *, now: datetime) -> int:
    """Añade a ``dates`` las jornadas de openfootball posteriores a la que ya trae el calendario."""
    from toolbox.understat import normalize_club, parse_openfootball_matchdays, ruta_calendario_openfootball

    try:
        text = ruta_calendario_openfootball().read_text(encoding="utf-8")
    except OSError:
        return 0
    jornadas = parse_openfootball_matchdays(text)
    actual = 0
    titulos: dict[str, str] = {}
    for row in dates:
        for lado in ("h", "a"):
            titulo = (row.get(lado) or {}).get("title")
            if isinstance(titulo, str) and titulo:
                titulos.setdefault(normalize_club(titulo), titulo)
        if row.get("isResult") is not False:
            continue
        home = normalize_club((row.get("h") or {}).get("title") or "")
        away = normalize_club((row.get("a") or {}).get("title") or "")
        actual = max(actual, jornadas.get((home, away), 0))
    nuevos = openfootball_fixtures(text, now=now, after_matchday=actual)
    # Mismo nombre que el resto del calendario (rival y escudo): «Celta Vigo», no «RC Celta de Vigo».
    for row in nuevos:
        for lado in ("h", "a"):
            titulo = row[lado]["title"]
            row[lado]["title"] = titulos.get(normalize_club(titulo), titulo)
    dates.extend(nuevos)
    return len(nuevos)


# El estimado es el viernes a las 21:00 y la jornada acaba el lunes; más lejos es otro partido.
_MARGEN_SAQUE_PUBLICADO = timedelta(days=6)


def aplicar_saques_publicados(
    fixtures: dict[str, FixtureInfo], saques: dict[tuple[str, str], datetime]
) -> tuple[dict[str, FixtureInfo], int]:
    """Cambia el saque estimado por el publicado (FútbolFantasy). Devuelve los partidos y cuántos cambian.

    openfootball no trae hora y el estimado es siempre el viernes a las 21:00: la J18
    salía el 1 de enero y empezaba el sábado 2 a las 14:00. Un saque que ya venía con
    hora no se toca, y sin saque publicado se queda el estimado con su marca «aprox.».
    """
    from toolbox.understat import normalize_club

    cambios = 0

    def corregir(club: str, fixture: FixtureInfo) -> FixtureInfo:
        nonlocal cambios
        siguientes = tuple(corregir(club, item) for item in fixture.siguientes)
        rival = normalize_club(fixture.opponent)
        real = saques.get((club, rival) if fixture.home else (rival, club)) if fixture.estimado else None
        previsto = datetime.fromisoformat(fixture.kickoff) if real is not None and fixture.kickoff else None
        if real is None or previsto is None or abs(real - previsto) > _MARGEN_SAQUE_PUBLICADO:
            return replace(fixture, siguientes=siguientes)
        cambios += 1
        return replace(
            fixture, kickoff=real.astimezone(timezone.utc).isoformat(), estimado=False, siguientes=siguientes
        )

    return {club: corregir(club, fixture) for club, fixture in fixtures.items()}, cambios


def load_stats_backup(client: Any, *, ttl: float, fresh: bool, now: datetime | None = None):
    """Mismo resultado que ``load_understat`` a partir de FotMob + football-data.

    Si FotMob falla (desde el 2-dic pide autenticación: HTTP 401) no hay xG por
    jugador, pero football-data sigue dando fuerzas de equipo y el calendario
    con hora (``fixtures.csv``): sin él no hay saque, rival ni foto previa.
    """
    sources: list[str] = []
    try:
        league, _cached = client.get_json(FOTMOB_LEAGUE_URL, ttl=ttl, fresh=fresh)
    except Exception:  # noqa: BLE001 — sin FotMob quedan las fuerzas y el calendario de football-data
        league = None
    season = fotmob_season_id(league)
    stats: dict[str, Any] = {}
    if season:
        for stat in _STATS:
            try:
                stats[stat], _ = client.get_json(
                    FOTMOB_STAT_URL.format(league=FOTMOB_LEAGUE_ID, season=season, stat=stat), ttl=ttl, fresh=fresh
                )
            except Exception:  # noqa: BLE001 — una lista que falle no tumba las demás
                continue
        sources.append("fotmob")
    csv_text = ""
    try:
        csv_text, _ = client.get_text(FOOTBALL_DATA_URL.format(code=football_data_code(now)), ttl=ttl, fresh=fresh)
        sources.append("football-data")
    except Exception:  # noqa: BLE001 — sin xG por partido quedan los jugadores y el calendario
        csv_text = ""
    payload = build_backup_payload(league, stats, csv_text)
    if not any(row.get("isResult") is False for row in payload["dates"]):
        try:
            fixtures_text, _ = client.get_text(FOOTBALL_DATA_FIXTURES_URL, ttl=ttl, fresh=fresh)
            payload["dates"].extend(football_data_fixtures(fixtures_text))
            sources.append("football-data-calendario")
        except Exception:  # noqa: BLE001 — sin calendario, sin saque: se ve en «fixtures»
            pass
    if _completar_con_openfootball(payload["dates"], now=now or datetime.now(timezone.utc)):
        sources.append("openfootball")
    players, strengths, dates = parse_understat_payload(payload)
    for player in players:
        player["source"] = "fotmob"
    fixtures = next_fixtures(dates, strengths, now=now)
    rolling = team_rolling_windows_from_payload(payload)
    return players, fixtures, strengths, rolling, {
        "count": len(players),
        "fixtures": len(fixtures),
        "teams": len({id(v): v for v in strengths.values()}),
        "rolling_teams": len({id(v): v for v in rolling.values()}),
        "source": "+".join(sources),
    }


def load_understat_with_fallback(client: Any, *, ttl: float, fresh: bool, season: str | None = None):
    """Understat; si no da jugadores, FotMob + football-data con el aviso en el estado."""
    players, fixtures, strengths, rolling, status = load_understat(client, ttl=ttl, fresh=fresh, season=season)
    if players and fixtures:
        return players, fixtures, strengths, rolling, {**status, "source": "understat"}
    reason = status.get("error") or "Understat sin datos"
    try:
        b_players, b_fixtures, b_strengths, b_rolling, b_status = load_stats_backup(client, ttl=ttl, fresh=fresh)
    except Exception as exc:  # noqa: BLE001 — sin respaldo se devuelve lo de Understat tal cual
        return players, fixtures, strengths, rolling, {**status, "error": f"{reason}; respaldo falló: {exc}"}
    if not b_players:
        if b_fixtures and not fixtures:
            # Sin xG por jugador, pero con saque, rival y fuerzas de equipo.
            return players, b_fixtures, b_strengths or strengths, b_rolling or rolling, {
                **status,
                **b_status,
                "ok": False,
                "count": len(players),
                "error": f"{reason}; respaldo sin xG por jugador: calendario y fuerzas de {b_status['source']}",
            }
        return players, fixtures, strengths, rolling, {**status, "error": f"{reason}; respaldo sin jugadores"}
    return b_players, b_fixtures or fixtures, b_strengths or strengths, b_rolling or rolling, {
        "ok": True,
        "from_cache": False,
        "url": FOTMOB_LEAGUE_URL,
        **b_status,
        "error": f"Understat caído ({reason}): xG de {b_status['source']} (escala ×{FOTMOB_TO_UNDERSTAT})",
    }


__all__ = [
    "FOTMOB_TO_UNDERSTAT",
    "build_backup_payload",
    "football_data_code",
    "football_data_matches",
    "fotmob_players",
    "fotmob_season_id",
    "load_stats_backup",
    "load_understat_with_fallback",
]
