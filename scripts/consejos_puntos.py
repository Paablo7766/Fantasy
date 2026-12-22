"""Examen en puntos de las alineaciones que recomienda un creador.

Compara lo que puntuaron sus recomendados con jugadores parecidos, con los de
mayor xP guardado antes del saque y con una regla ingenua (mejor media previa).
Cada vídeo es una observación. Solo lee: no ajusta el xP ni escribe en Supabase.

Los ficheros de consejos viven en ``.cache`` (no se suben)::

    {"jornada": 13, "picks": [{"player_id": "1", "name": "…", "category": "dazn"}]}

``category``: ``dazn`` (once elegido entre todos), ``liga`` (de sus ligas
privadas) o ``evitar``.

    python scripts/consejos_puntos.py --historico copia.sqlite .cache/.../puntos-*.json

``--historico`` es una copia hecha con ``history_remote.pull(ruta, force=True)``.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.consejos_creadores import completos, intervalo_t, leer_precios  # noqa: E402

MADRID = ZoneInfo("Europe/Madrid")
# Primer saque de cada jornada, hora de Madrid.
SAQUES = {
    9: "2026-10-16 21:00",
    10: "2026-10-23 21:00",
    11: "2026-10-30 21:00",
    12: "2026-11-06 21:00",
    13: "2026-11-20 21:00",
    14: "2026-11-27 21:00",
    15: "2026-12-04 21:00",
    16: "2026-12-11 21:00",
    17: "2026-12-19 14:00",
    18: "2027-01-02 14:00",
}
# Partidos aplazados: (jornada, club, primera jornada en la que ya cuentan como pasado).
APLAZADOS = [(6, "levante", 10), (6, "athletic", 10), (8, "rayo", 17), (8, "athletic", 17)]
CON_CUOTAS = {12, 13, 16, 17}
DIAS_VENTANA = 4
XP_CADUCA_HORAS = 7 * 24
MINIMO_PARECIDOS = 3
CERCANOS = 5
ENTRENADOR = "5"


@dataclass
class Jornada:
    """Lo que se sabía antes del saque, más los puntos reales."""

    numero: int
    puntos: dict[str, float]
    posicion: dict[str, str]
    xp: dict[str, float] = field(default_factory=dict)
    horas: dict[str, float] = field(default_factory=dict)
    media: dict[str, float] = field(default_factory=dict)
    media_activos: dict[str, float] = field(default_factory=dict)
    precio: dict[str, float] = field(default_factory=dict)
    gana: dict[str, float] = field(default_factory=dict)
    minutos: dict[str, float] = field(default_factory=dict)
    fuera: set[str] = field(default_factory=set)
    sin_acta: set[str] = field(default_factory=set)

    def ausente(self, pid: str) -> None:
        """Quien no tiene acta no jugó: 0 puntos, sea recomendado o comparable."""
        if pid not in self.puntos and pid not in self.fuera:
            self.puntos[pid] = 0.0
            self.sin_acta.add(pid)


def saque(jornada: int) -> datetime:
    return datetime.strptime(SAQUES[jornada], "%Y-%m-%d %H:%M").replace(tzinfo=MADRID)


def media_previa(semanas: dict[int, float], jornada: int, omitidas: set[int], minimo: int = 3) -> float | None:
    """Media de las jornadas anteriores, ceros incluidos."""
    previas = [p for j, p in semanas.items() if j < jornada and j not in omitidas]
    return statistics.fmean(previas) if len(previas) >= minimo else None


def xp_previo(filas: list[tuple[Any, ...]], jornada: int, inicio: datetime) -> dict[str, tuple[float, float]]:
    """``{jugador: (xp, horas antes del saque)}`` con la última fila guardada antes del primer saque.

    ``filas``: ``(jornada_id, player_id, xp, kickoff, stored_at)``. Manda el
    saque de la fila; la etiqueta de jornada solo cuenta si no lo trae.
    """
    corte = inicio.timestamp()
    out: dict[str, tuple[float, float]] = {}
    for etiqueta, pid, xp, kickoff, guardado in sorted(filas, key=lambda f: f[4]):
        horas = (corte - guardado) / 3600
        if xp is None or not 0 < horas <= XP_CADUCA_HORAS:
            continue
        if kickoff:
            cuando = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
            if cuando.tzinfo is None:
                cuando = cuando.replace(tzinfo=ZoneInfo("UTC"))
            if not inicio - timedelta(days=1) <= cuando <= inicio + timedelta(days=DIAS_VENTANA):
                continue
        elif str(etiqueta) != str(jornada):
            continue
        out[str(pid)] = (float(xp), horas)
    return out


def parecidos_xp(pid: str, datos: Jornada, nombrados: set[str]) -> list[str]:
    if pid not in datos.xp:
        return []
    cerca = sorted(
        (abs(x - datos.xp[pid]), otro)
        for otro, x in datos.xp.items()
        if otro not in nombrados
        and otro not in datos.fuera
        and otro in datos.puntos
        and datos.posicion.get(otro) == datos.posicion.get(pid)
    )
    dentro = [otro for d, otro in cerca if d <= 0.5]
    if len(dentro) >= MINIMO_PARECIDOS:
        return dentro
    amplios = [otro for d, otro in cerca if d <= 1.0][:CERCANOS]
    return amplios if len(amplios) >= MINIMO_PARECIDOS else []


def parecidos_precio(pid: str, datos: Jornada, nombrados: set[str], favorito: bool = False) -> list[str]:
    precio = datos.precio.get(pid)
    if not precio or (favorito and pid not in datos.gana):
        return []
    out = [
        otro
        for otro, valor in datos.precio.items()
        if otro not in nombrados
        and otro not in datos.fuera
        and otro in datos.puntos
        and datos.posicion.get(otro) == datos.posicion.get(pid)
        and abs(valor / precio - 1) <= 0.25
        and (not favorito or (otro in datos.gana and abs(datos.gana[otro] - datos.gana[pid]) <= 0.15))
    ]
    return out if len(out) >= MINIMO_PARECIDOS else []


def mejores(valores: dict[str, float], datos: Jornada, cupo: Counter[str]) -> list[str]:
    """Los de más valor, con el mismo número por posición. Puede coincidir con los suyos."""
    out: list[str] = []
    for posicion, cuantos in cupo.items():
        candidatos = [
            p for p in valores if datos.posicion.get(p) == posicion and p in datos.puntos and p not in datos.fuera
        ]
        out += sorted(candidatos, key=lambda p: (-valores[p], p))[:cuantos]
    return out


def examinar(datos: Jornada, picks: list[dict[str, Any]], categorias: set[str]) -> dict[str, Any]:
    nombrados = {str(p["player_id"]) for p in picks}
    ids = [str(p["player_id"]) for p in picks if p["category"] in categorias]
    ids = [p for p in ids if p not in datos.fuera and datos.posicion.get(p) != ENTRENADOR]
    puntos = {p: datos.puntos.get(p, 0.0) for p in ids}
    con_xp = [p for p in ids if p in datos.xp]

    def pareja(vecinos: Any) -> list[float]:
        out = []
        for p in ids:
            otros = vecinos(p)
            if otros:
                out.append(puntos[p] - statistics.fmean(datos.puntos[o] for o in otros))
        return out

    def contra(valores: dict[str, float], suyos: list[str]) -> float | None:
        if not suyos or not valores:
            return None
        rivales = mejores(valores, datos, Counter(datos.posicion[p] for p in suyos if p in datos.posicion))
        if not rivales:
            return None
        return statistics.fmean(puntos[p] for p in suyos) - statistics.fmean(datos.puntos[o] for o in rivales)

    a = pareja(lambda p: parecidos_xp(p, datos, nombrados))
    d = pareja(lambda p: parecidos_precio(p, datos, nombrados))
    e = pareja(lambda p: parecidos_precio(p, datos, nombrados, favorito=True))
    con_minutos = [p for p in ids if p in datos.minutos]
    media = lambda xs: statistics.fmean(xs) if xs else None  # noqa: E731
    return {
        "jornada": datos.numero,
        "n": len(ids),
        "puntos": media(list(puntos.values())),
        "con_xp": len(con_xp),
        "puntos_con_xp": media([puntos[p] for p in con_xp]),
        "puntos_sin_xp": media([puntos[p] for p in ids if p not in datos.xp]) if datos.xp else None,
        "xp_medio": media([datos.xp[p] for p in con_xp]),
        "horas_xp": statistics.median(datos.horas[p] for p in con_xp) if con_xp else None,
        "a": media(a),
        "n_a": len(a),
        "b": contra(datos.xp, con_xp),
        "c": contra(datos.media, ids),
        "c_activos": contra(datos.media_activos, ids),
        "d": media(d),
        "n_d": len(d),
        "e": media(e),
        "n_e": len(e),
        "puntuan": media([float(puntos[p] != 0) for p in ids]),
        "titular": media([float(datos.minutos[p] >= 45) for p in con_minutos]),
        "n_titular": len(con_minutos),
        "sin_acta": [p for p in ids if p in datos.sin_acta or p not in datos.puntos],
    }


def resumir(resultados: list[dict[str, Any]], omitir: Collection[int] = ()) -> dict[str, dict[str, Any]]:
    """Media e intervalo de cada vara con cada vídeo como una observación."""
    out = {}
    for vara in ("puntos", "a", "b", "c", "c_activos", "d", "e"):
        valores = [r[vara] for r in resultados if r[vara] is not None and r["jornada"] not in omitir]
        if valores:
            out[vara] = {"videos": len(valores), "media": statistics.fmean(valores), "ic": intervalo_t(valores)}
    return out


# ── Lectura ──────────────────────────────────────────────────────────────


def _probabilidades(conn: sqlite3.Connection, inicio: datetime) -> dict[str, float]:
    """Probabilidad de ganar de cada club, con las últimas cuotas de antes del primer saque."""
    out: dict[str, float] = {}
    fin = inicio + timedelta(days=DIAS_VENTANA)
    for clave, kickoff, local, empate, visita, guardado in conn.execute(
        "select match_key, kickoff, odds_home, odds_draw, odds_away, stored_at from odds_snapshots order by stored_at"
    ):
        cuando = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
        if guardado >= inicio.timestamp() or not inicio - timedelta(hours=1) <= cuando <= fin:
            continue
        if not all(x and x > 1 for x in (local, empate, visita)):
            continue
        suma = 1 / local + 1 / empate + 1 / visita
        casa, fuera = clave.split("|")
        out[casa], out[fuera] = 1 / local / suma, 1 / visita / suma
    return out


def leer(client: Any, historico: Path, jornadas: list[int]) -> dict[int, Jornada]:
    from toolbox import snapshot_remote
    from toolbox.cache import cache_root
    from toolbox.matching import normalize_club

    sobre = snapshot_remote.load("actas", "2026-27")
    if not sobre:
        raise SystemExit("No se pudieron leer las actas de Supabase")
    jugadores = sobre["value"]["players"]
    locales = json.loads((cache_root() / "actas_jugadores.json").read_text(encoding="utf-8"))
    votos: dict[str, Counter[str]] = defaultdict(Counter)
    for j in jugadores:
        if j["id"] in locales:
            votos[str(j["team_id"])][normalize_club(locales[j["id"]]["team"])] += 1
    club = {equipo: v.most_common(1)[0][0] for equipo, v in votos.items()}
    conn = sqlite3.connect(historico)
    filas = conn.execute(
        "select jornada_id, player_id, expected_points, kickoff, stored_at from matchday_snapshot_log"
    ).fetchall()
    dias = {j: [(saque(j) - timedelta(days=k)).date().isoformat() for k in range(1, 5)] for j in jornadas}
    precios = leer_precios(client, {d for ds in dias.values() for d in ds})
    buenos = completos(precios)
    out = {}
    for n in jornadas:
        datos = Jornada(n, {}, {})
        con_puntos = {str(j["team_id"]) for j in jugadores for w in j["weeks"] if w["j"] == n and w["points"] is not None}
        previo = xp_previo(filas, n, saque(n))
        datos.xp = {p: v[0] for p, v in previo.items()}
        datos.horas = {p: v[1] for p, v in previo.items()}
        gana = _probabilidades(conn, saque(n)) if n in CON_CUOTAS else {}
        dia = next((d for d in dias[n] if d in buenos), None)
        for j in jugadores:
            pid, equipo = j["id"], str(j["team_id"])
            if str(j["position_id"]) == ENTRENADOR:
                continue
            datos.posicion[pid] = str(j["position_id"])
            semanas = {w["j"]: w["points"] for w in j["weeks"] if w["points"] is not None}
            if n in semanas:
                datos.puntos[pid] = semanas[n]
            mio = club.get(equipo, "")
            omitidas = {jj for jj, c, desde in APLAZADOS if c == mio and n < desde}
            media = media_previa(semanas, n, omitidas)
            # El grupo se decide con lo que se sabía antes: estar en la jornada anterior.
            estaba = n - 1 in semanas
            if media is not None and estaba:
                datos.media[pid] = media
                if semanas[n - 1]:
                    datos.media_activos[pid] = media
            minutos = next((w["minutes"] for w in j["weeks"] if w["j"] == n and w["minutes"] is not None), None)
            if minutos is None:
                acta = (locales.get(pid) or {}).get("weeks", {}).get(str(n))
                minutos = acta[1] if acta else None
            if minutos is not None:
                datos.minutos[pid] = float(minutos)
            if estaba and dia and precios.get(pid, {}).get(dia):
                datos.precio[pid] = float(precios[pid][dia])
            if mio in gana:
                datos.gana[pid] = gana[mio]
            # Un club sin ningún punto cargado es un partido sin acabar.
            if equipo in club and equipo not in con_puntos and j["status"] != "out_of_league":
                datos.fuera.add(pid)
            if estaba or pid in datos.xp:
                datos.ausente(pid)
        out[n] = datos
        print(f"J{n}: xP {len(datos.xp)}, precios del {dia}, clubes con cuotas {len(gana)}, sin acabar {len(datos.fuera)}")
    return out


def _num(valor: float | None, signo: bool = True) -> str:
    return "   –  " if valor is None else f"{valor:+6.2f}" if signo else f"{valor:6.2f}"


def pintar(titulo: str, resultados: list[dict[str, Any]], nombres: dict[str, str]) -> None:
    print(f"\n── {titulo} ──")
    print("  J    n  pts   conxP  pts/xP  pts sin  xP   horas |   a (n)     b      c   c.act |   d (n)     e (n) | puntúa titular(n)")
    for r in resultados:
        tit = "  –" if r["titular"] is None else f"{r['titular']:.0%}"
        print(
            f"  {r['jornada']:>2} {r['n']:>3} {_num(r['puntos'], False)} {r['con_xp']:>4} {_num(r['puntos_con_xp'], False)}"
            f" {_num(r['puntos_sin_xp'], False)} {_num(r['xp_medio'], False)} {r['horas_xp'] or 0:>4.0f} |"
            f" {_num(r['a'])} ({r['n_a']}) {_num(r['b'])} {_num(r['c'])} {_num(r['c_activos'])} |"
            f" {_num(r['d'])} ({r['n_d']}) {_num(r['e'])} ({r['n_e']}) | {r['puntuan']:.0%} {tit} ({r['n_titular']})"
        )
        if r["sin_acta"]:
            print("       sin acta:", ", ".join(nombres[p] for p in r["sin_acta"]))
    for etiqueta, omitir in (("todos", set()), ("sin J12", {12}), ("sin J17", {17})):
        partes = []
        for vara, m in resumir(resultados, omitir).items():
            ic = "sin intervalo" if m["ic"] is None else f"{m['ic'][0]:+.2f}; {m['ic'][1]:+.2f}"
            partes.append(f"{vara} {m['media']:+.2f} [{ic}] ({m['videos']})")
        print(f"  {etiqueta}: " + " · ".join(partes))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ficheros", nargs="+")
    parser.add_argument("--historico", type=Path, required=True)
    args = parser.parse_args()
    from dotenv import load_dotenv
    from supabase import create_client

    load_dotenv(ROOT / ".env")
    client = create_client(os.environ["SUPABASE_URL"].strip(), os.environ["SUPABASE_KEY"].strip())
    rutas = sorted({p for patron in args.ficheros for p in glob.glob(patron)})
    documentos = sorted((json.loads(Path(p).read_text(encoding="utf-8")) for p in rutas), key=lambda d: d["jornada"])
    datos = leer(client, args.historico, [d["jornada"] for d in documentos])
    nombres = {str(p["player_id"]): p["name"] for d in documentos for p in d["picks"]}
    for titulo, categorias in (
        ("Todos los recomendados", {"dazn", "liga"}),
        ("Solo su once de DAZN", {"dazn"}),
        ("Evitar", {"evitar"}),
    ):
        resultados = [examinar(datos[d["jornada"]], d["picks"], categorias) for d in documentos]
        pintar(titulo, [r for r in resultados if r["n"]], nombres)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
