"""Marcador: seguir a los creadores, seguir a la app o una regla simple.

    python scripts/consejos_marcador.py [--detalle]

Solo lee: diario de consejos de la app, vídeos guardados, subastas, precios y actas. Se
recalcula entero cada vez. Reglas fijadas el 22-dic-2026, antes de ver ningún resultado:

- Compiten en las subastas de la liga, las únicas con resultado guardado. Las ventas de
  rivales van aparte, a lo que pedían: nadie sabe si habrían aceptado.
- No son carteras seguidas. El plan de la app se calcula para la plantilla real, así que una
  cartera de papel se separaría de él. Cada semana (por día de cierre) todos parten del mismo
  presupuesto, y el dinero parado no gana nada.
- App: puja si el último plan guardado antes del cierre (48 h como mucho) lo pide, con la
  cifra que enseña la pantalla. Creadores: pujan si lo último que dijeron en 7 días, en vídeos
  de antes de ese día, es «compra» sin nadie en contra ni en duda; valor más su prima.
  Regla simple: puja por lo que más sube, valor más seis veces la subida diaria, desde
  VALOR_MINIMO (sin ese suelo se llenaba de jugadores a precio mínimo; añadido tras la prueba).
- Se gana si la puja supera lo que se pagó de verdad, o si nadie compró. Se paga la puja propia.
- Dinero: valor 9 días después menos lo pagado. Puntos: la jornada siguiente a la compra,
  frente a jugadores de la misma posición y precio parecido. No se mezclan.
- Cada semana es una observación. No hay ganador con menos de SEMANAS_MINIMAS semanas del
  periodo oficial ni si el intervalo incluye el cero.

No cuenta los clausulazos ni las ventas de la app.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.consejos_creadores import (  # noqa: E402
    VALOR_MINIMO,
    Precios,
    _m,
    _mas,
    _paginas,
    completos,
    dia_de_compra,
    dia_de_venta,
    exceso,
    intervalo_t,
    leer_precios,
    movimientos,
)
from scripts.consejos_hoja import VECES_SUBIDA, subidas, tope_prima, veredicto, vigentes  # noqa: E402
from scripts.consejos_puntos import ENTRENADOR, SAQUES, saque  # noqa: E402

DESDE = "2026-11-16"  # primera semana completa con diario de la app
OFICIAL = "2026-12-23"  # lo anterior es orientativo: Carrasco solo, y la app cambió por el camino
PRESUPUESTO = 100_000_000
DIAS = 9
PLAN_CADUCA = 48 * 3600
VIGENCIA = 7
SEMANAS_MINIMAS = 5
VECINOS = 8
LADOS = ("creadores", "app", "regla simple")


@dataclass(frozen=True)
class Subasta:
    id: str
    pid: str
    dia: str
    cierre: float
    valor: int
    pide: int
    de_liga: bool
    estado: str | None  # vendida, sin_comprador o None si no hay resultado
    importe: int | None = None
    ganada_por_mi: bool = False


@dataclass(frozen=True)
class Orden:
    subasta: Subasta
    puja: int
    prioridad: tuple


def semana(dia: str) -> str:
    d = date.fromisoformat(dia)
    return (d - timedelta(days=d.weekday())).isoformat()


# ── Qué habría hecho cada uno ────────────────────────────────────────────


def ordenes_app(subastas: list[Subasta], planes: list[dict[str, Any]]) -> list[Orden]:
    planes = sorted(planes, key=lambda p: p["stored_at"])
    out = []
    for s in subastas:
        previos = [p for p in planes if s.cierre - PLAN_CADUCA <= p["stored_at"] < s.cierre]
        for puesto, a in enumerate(previos[-1]["payload"]["acciones"] if previos else []):
            puja = a.get("puja_final") or a.get("euros")
            if a["tipo"] == "PUJA" and a["player_id"] == s.pid and puja:
                out.append(Orden(s, puja, (puesto,)))
                break
    return out


def ordenes_creadores(
    subastas: list[Subasta], videos: list[dict], picks: list[dict], subida: dict[str, dict[str, float]]
) -> list[Orden]:
    out, por_dia = [], {}
    for s in subastas:
        if s.dia not in por_dia:
            antes = [v for v in videos if v["published_on"] < s.dia]
            ids = {v["video_id"] for v in antes}
            por_dia[s.dia] = vigentes(antes, [p for p in picks if p["video_id"] in ids], s.dia, VIGENCIA)
        ops = por_dia[s.dia].get(("player", s.pid))
        if ops and veredicto(ops) == "compra":
            sube = subida.get(s.dia, {}).get(s.pid, 0.0)
            prima = tope_prima(ops, sube)[0] or 0
            out.append(Orden(s, max(s.pide, s.valor + prima), (-len(ops), -sube)))
    return out


def ordenes_regla(subastas: list[Subasta], subida: dict[str, dict[str, float]]) -> list[Orden]:
    out = []
    for s in subastas:
        sube = subida.get(s.dia, {}).get(s.pid, 0.0)
        if sube > 0 and s.valor >= VALOR_MINIMO:
            out.append(Orden(s, max(s.pide, s.valor + round(VECES_SUBIDA * sube)), (-sube,)))
    return out


def cesta(ordenes: list[Orden], presupuesto: int = PRESUPUESTO) -> tuple[list[Orden], Counter[str]]:
    """Compras de una semana, por día de cierre y prioridad, sin pasar del presupuesto."""
    compradas: list[Orden] = []
    fuera: Counter[str] = Counter()
    queda = presupuesto
    for o in sorted(ordenes, key=lambda o: (o.subasta.dia, o.prioridad, o.subasta.id)):
        s = o.subasta
        if any(c.subasta.pid == s.pid for c in compradas):
            fuera["ya comprado"] += 1
        elif s.estado is None:
            fuera["sin resultado"] += 1
        elif o.puja > queda:
            fuera["sin dinero"] += 1
        elif s.importe is not None and o.puja <= s.importe:
            # Si la ganaste tú, no se sabe cuál era la segunda puja.
            fuera["no se sabe" if s.ganada_por_mi else "perdida"] += 1
        else:
            compradas.append(o)
            queda -= o.puja
    return compradas, fuera


# ── Cómo salió ───────────────────────────────────────────────────────────


def dinero(o: Orden, precios: Precios, buenos: set[str]) -> tuple[int, float | None] | None:
    """``(ganancia neta, exceso frente a parecidos)`` a DIAS días. None si aún no ha vencido."""
    venta = dia_de_venta(buenos, o.subasta.dia, DIAS)
    if venta is None:
        return None
    # Quien sale del catálogo se queda en su último precio: si no, la semana no cerraría nunca.
    conocidos = [d for d in precios.get(o.subasta.pid, {}) if d <= venta]
    final = precios[o.subasta.pid][max(conocidos)] if conocidos else o.subasta.valor
    ventana = dia_de_compra(buenos, o.subasta.dia)
    fin = dia_de_venta(buenos, ventana[1], DIAS) if ventana else None
    mov = movimientos(precios, *ventana, fin) if ventana and fin else {}
    return final - o.puja, exceso(mov, o.subasta.pid) if o.subasta.pid in mov else None


def jornada_siguiente(cierre: float) -> int | None:
    return min((j for j in SAQUES if saque(j).timestamp() > cierre), default=None)


def puntos_jornada(jugadores: list[dict[str, Any]], jornada: int) -> dict[str, tuple[str, float]]:
    """``jugador → (posición, puntos)``. Sin acta y con su club ya puntuado, 0; si no, falta."""
    con_puntos = {str(j["team_id"]) for j in jugadores for w in j["weeks"] if w["j"] == jornada and w["points"] is not None}
    out = {}
    for j in jugadores:
        if str(j["position_id"]) == ENTRENADOR or j.get("status") == "out_of_league" or str(j["team_id"]) not in con_puntos:
            continue
        suyos = next((w["points"] for w in j["weeks"] if w["j"] == jornada and w["points"] is not None), 0)
        out[str(j["id"])] = (str(j["position_id"]), float(suyos))
    return out


def puntos(o: Orden, tabla: dict[str, tuple[str, float]], valores: dict[str, int]) -> tuple[float, float] | None:
    """``(puntos, diferencia con los de su posición y precio)`` en la jornada siguiente."""
    pid = o.subasta.pid
    if pid not in tabla:
        return None
    posicion, suyos = tabla[pid]
    cerca = sorted(
        (abs(valores[p] - o.subasta.valor), p) for p, (pos, _) in tabla.items() if pos == posicion and p != pid and p in valores
    )[:VECINOS]
    return (suyos, suyos - statistics.fmean(tabla[p][1] for _, p in cerca)) if cerca else None


def fallo(diferencias: list[float]) -> str:
    """Quién gana en dinero, con las diferencias semanales creadores − app del periodo oficial."""
    if len(diferencias) < SEMANAS_MINIMAS:
        return f"sin ganador: {len(diferencias)} de {SEMANAS_MINIMAS} semanas"
    abajo, arriba = intervalo_t(diferencias)
    if abajo > 0:
        return "ganan los creadores"
    return "gana la app" if arriba < 0 else "empate: el intervalo incluye el cero"


# ── Lectura y salida ─────────────────────────────────────────────────────


def leer_subastas(client: Any, mi_equipo: str) -> list[Subasta]:
    resultado = {r["market_id"]: r for r in _paginas(client, "auction_results", "*", ["day", "market_id"])}
    out = []
    for m in _paginas(client, "market_board", "*", ["day", "market_id"], lambda q: q.gte("day", DESDE)):
        if m["seller_team_id"] == mi_equipo or not m["player_id"] or not m["market_value"] or not m["expires_at"]:
            continue
        r = resultado.get(m["market_id"], {})
        out.append(
            Subasta(
                m["market_id"], str(m["player_id"]), m["day"], datetime.fromisoformat(m["expires_at"]).timestamp(),
                m["market_value"], m["sale_price"] or m["market_value"], bool(m["league_auction"]),
                r.get("status"), r.get("amount_eur"), r.get("winner_team_id") == mi_equipo,
            )
        )  # fmt: skip
    return out


def _ic(valores: list[float], pinta: Any) -> str:
    if not valores:
        return "—"
    ic = intervalo_t(valores)
    return pinta(statistics.fmean(valores)) + (f" [{pinta(ic[0])}; {pinta(ic[1])}]" if ic else "")


def _p(valor: float) -> str:
    return f"{valor:+.1f}".replace(".", ",")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Marcador de creadores, app y regla simple")
    parser.add_argument("--equipo", default="40960918", help="team_id propio")
    parser.add_argument("--detalle", action="store_true", help="lista cada compra")
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    from toolbox import snapshot_remote

    client = snapshot_remote._get_client()  # noqa: SLF001
    diario, actas = snapshot_remote.load("advice", "journal"), snapshot_remote.load("actas", "2026-27")
    if not diario or not actas:
        print("No se pudo leer el diario de la app o las actas de Supabase.")
        return 1
    planes, jugadores = diario["value"]["planes"], actas["value"]["players"]
    nombre = {a["player_id"]: a["nombre"] for p in planes for a in p["payload"]["acciones"]}
    videos = _paginas(client, "creator_videos", "video_id,creator,published_on", ["video_id"])
    picks = _paginas(client, "creator_picks", "*", ["video_id", "subject_kind", "subject_id"])
    nombre.update({str(p["subject_id"]): p["mention"] for p in picks if p["subject_kind"] == "player"})
    subastas = leer_subastas(client, args.equipo)
    primero, ultimo = date.fromisoformat(_mas(DESDE, -6)), date.today()
    precios = leer_precios(client, {(primero + timedelta(days=k)).isoformat() for k in range((ultimo - primero).days + 1)})
    buenos = completos(precios)
    # Subida conocida la víspera del cierre: la foto del propio día puede ser posterior.
    subida = {}
    for dia in {s.dia for s in subastas}:
        dias = {_mas(dia, -k) for k in range(1, 6)} & buenos
        subida[dia] = {p: v[1] for p, v in subidas({p: {d: x for d, x in s.items() if d in dias} for p, s in precios.items()}).items()}

    de_liga, de_rival = [s for s in subastas if s.de_liga], [s for s in subastas if not s.de_liga]
    ordenes = {
        "creadores": ordenes_creadores(de_liga, videos, picks, subida),
        "app": ordenes_app(de_liga, planes),
        "regla simple": ordenes_regla(de_liga, subida),
    }
    tablas = {j: puntos_jornada(jugadores, j) for j in SAQUES}
    netos: dict[str, dict[str, float]] = defaultdict(dict)  # lado → semana → M€ de la cesta
    excesos: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    difs: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    fuera: dict[str, Counter[str]] = {lado: Counter() for lado in LADOS}
    print("DINERO: lo que gana cada cesta semanal de 100 M€ a 9 días, ya descontado lo pagado")
    print(f"  {'semana':11}" + "".join(f"{lado:>30}" for lado in LADOS))
    for sem in sorted({semana(s.dia) for s in de_liga}):
        celdas = []
        for lado in LADOS:
            compras, descartes = cesta([o for o in ordenes[lado] if semana(o.subasta.dia) == sem])
            fuera[lado] += descartes
            medidas = [(o, dinero(o, precios, buenos)) for o in compras]
            vencidas = [d for _, d in medidas if d]
            cerrada = _mas(sem, 6 + DIAS) <= max(buenos) and len(vencidas) == len(compras)
            if cerrada:
                netos[lado][sem] = sum(d[0] for d in vencidas)
            excesos[lado][sem] += [d[1] for d in vencidas if d[1] is not None]
            total = _m(sum(d[0] for d in vencidas)) if vencidas or cerrada else "—"
            celdas.append(f"{total} ({len(vencidas)}/{len(compras)})" + ("" if cerrada else " abierta"))
            for o, d in medidas:
                j = jornada_siguiente(o.subasta.cierre)
                foto = max((d for d in buenos if d <= o.subasta.dia), default="")
                valores = {p: s[foto] for p, s in precios.items() if foto in s}
                pts = puntos(o, tablas[j], valores) if j else None
                if pts:
                    difs[lado][sem].append(pts[1])
                if args.detalle:
                    print(
                        f"    {lado:12} {o.subasta.dia} {nombre.get(o.subasta.pid) or o.subasta.pid:16} paga {o.puja / 1e6:.1f}"
                        f" · {_m(d[0]) if d else 'abierta'} · J{j} {f'{pts[0]:.0f} pts ({_p(pts[1])})' if pts else 'pendiente'}"
                    )
        marca = "" if sem >= semana(OFICIAL) else " *"
        print(f"  {sem + marca:11}" + "".join(f"{c:>30}" for c in celdas))
    print("  (compras vencidas / compras hechas; * semana de prueba, orientativa)")

    comunes = [s for s in netos["creadores"] if s in netos["app"]]
    for titulo, sems in (("Prueba", [s for s in comunes if s < semana(OFICIAL)]), ("Oficial", [s for s in comunes if s >= semana(OFICIAL)])):
        print(f"\n{titulo}: {len(sems)} semanas cerradas")
        if not sems:
            continue
        for lado in LADOS:
            print(f"  {lado:12} por semana {_ic([netos[lado][s] for s in sems if s in netos[lado]], _m)}")
        print(f"  creadores − app {_ic([netos['creadores'][s] - netos['app'][s] for s in sems], _m)}")
    oficiales = [netos["creadores"][s] - netos["app"][s] for s in comunes if s >= semana(OFICIAL)]
    print(f"\nVEREDICTO: {fallo(oficiales)}")

    print("\nPOR FICHAJE (cada semana cuenta una vez)")
    for lado in LADOS:
        subidas_sem, puntos_sem = ([statistics.fmean(v) for v in d[lado].values() if v] for d in (excesos, difs))
        print(f"  {lado:12} subida frente a parecidos {_ic(subidas_sem, _m)} · puntos frente a parecidos {_ic(puntos_sem, _p)}")
    print("\nPUJAS QUE NO ENTRAN: " + " · ".join(f"{lado}: {', '.join(f'{n} {k}' for k, n in c.items()) or 'ninguna'}" for lado, c in fuera.items()))
    for lado, lista in (("creadores", ordenes_creadores(de_rival, videos, picks, subida)), ("app", ordenes_app(de_rival, planes))):
        unicos = {(o.subasta.pid, semana(o.subasta.dia)): Orden(o.subasta, o.subasta.pide, ()) for o in lista}
        por_semana: dict[str, list[float]] = defaultdict(list)
        for (_, sem), o in unicos.items():
            if d := dinero(o, precios, buenos):
                por_semana[sem].append(d[0])
        medias = [statistics.fmean(v) for v in por_semana.values()]
        print(f"HIPOTÉTICO, ventas de rivales a lo que pedían · {lado}: {len(unicos)} fichajes, media {_ic(medias, _m)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
