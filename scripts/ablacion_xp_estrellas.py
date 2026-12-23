"""¿El xP infla a las estrellas? Diagnóstico y ablación hacia delante, J10–J17 (dic 2026).

Solo lee caché. Trabaja sobre una copia temporal (``--tmp``) que monta a partir de
``--cache``; no escribe en la caché original. Las variantes están fijadas antes
de mirar resultados. Regla: un cambio entra solo si el IC95 (remuestreo por club y
jornada) de la diferencia de MAE queda entero por debajo de 0 y no empeoran el
RMSE ni el once elegido.

    python scripts/ablacion_xp_estrellas.py --cache <.cache> --tmp <carpeta temporal>
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "scripts"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

SEMANAS = range(10, 18)
SIN_CUOTAS_EN_PRODUCCION = {13, 14, 15}
MADRID = ZoneInfo("Europe/Madrid")
B = 10_000

#: Base de la comparación: producción antes de este análisis.
BASE: dict[str, float] = {"PESO_PRECIO": 3.0}
#: Fijadas antes de mirar resultados.
VARIANTES: dict[str, dict[str, float]] = {
    "K_SUELO 8": {"K_SUELO": 8.0},
    "K_SUELO 12": {"K_SUELO": 12.0},
    "K_GOL 20 + K_ASIST 16": {"K_GOL": 20.0, "K_ASIST": 16.0},
    "sin atajo breakout (2,5 -> 5)": {"K_SUELO_BREAKOUT": 5.0},
    "DECAY_SUELO 0,5": {"DECAY_SUELO": 0.5},
    "PESO_PRECIO 1,5": {"PESO_PRECIO": 1.5},
    "K_SUELO 12 + gol/asist x2": {"K_SUELO": 12.0, "K_GOL": 20.0, "K_ASIST": 16.0},
}


def preparar_copia(origen: Path, tmp: Path) -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    for nombre in ("actas_jugadores.json", "historico_temporadas.json", "responses.sqlite",
                   "laliga_2026_27.txt", "af_balon_parado.html"):
        shutil.copy2(origen / nombre, tmp / nombre)
    (tmp / "football_data_raw_2627").mkdir(exist_ok=True)
    shutil.copy2(origen / "diagnostico_dic23" / "d" / "SP1_21dic.csv", tmp / "football_data_raw_2627" / "SP1_2627.csv")


def _a_madrid(unix: float) -> datetime:
    """``stored_at`` (segundos Unix) a hora de Madrid sin zona, como el saque."""
    return datetime.fromtimestamp(float(unix), timezone.utc).astimezone(MADRID).replace(tzinfo=None)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--tmp", type=Path, required=True)
    args = ap.parse_args()
    preparar_copia(args.cache, args.tmp)
    os.environ["FANTASY_CACHE_DIR"] = str(args.tmp)
    for k in ("SUPABASE_URL", "SUPABASE_KEY"):
        os.environ.pop(k, None)

    import ablacion_xp as ax
    import ablacion_xp_experimentos as axe
    from toolbox.engine import xp2

    diag = args.cache / "diagnostico_dic23"
    puros = json.loads((diag / "d" / "actas.json").read_text(encoding="utf-8"))["value"]["players"]
    puntos = {str(p["id"]): {w["j"]: (w["points"], w["minutes"]) for w in p["weeks"]} for p in puros}
    precios = json.loads((diag / "d" / "prices3.json").read_text(encoding="utf-8"))
    with open(diag / "st.pkl", "rb") as fh:
        st = pickle.load(fh)  # fichero propio del análisis del 23-dic
    q_filas = {(q["p"], q["j"]): q for q in st["Q"]}

    actas = ax.actas_en_cache()
    partidos = ax.cargar_partidos(args.tmp)
    senales = ax.cargar_senales(args.tmp)
    ax.ROLES_BALON_PARADO.update(axe.cargar_balon_parado(actas))

    filas: list[ax.Fila] = []
    origen_p = {"xp guardado": 0, "registro local": 0, "minutos": 0}
    for pid, entry in actas.items():
        semanas = {int(k): v for k, v in (entry.get("weeks") or {}).items()}
        desg = {int(k): v for k, v in (entry.get("desglose") or {}).items()}
        club = ax._club(entry.get("team"))
        for t in SEMANAS:
            real = puntos.get(pid, {}).get(t)
            partido = partidos.get((club, t))
            if real is None or partido is None or not partido.kickoff:
                continue
            hist = [{"jornada": w, "puntos": float(semanas[w][0]), "minutos": float(semanas[w][1]), "desglose": desg[w]}
                    for w in sorted(semanas) if w < t and w in desg]
            if not any(h["minutos"] >= 45 for h in hist):
                continue
            saque = datetime.fromisoformat(partido.kickoff)
            dias = precios.get(pid) or {}
            previos = [d for d in dias if d < saque.date().isoformat()]
            precio = float(dias[max(previos)]) if previos else None
            minutos = semanas[t][1] if t in semanas else real[1]
            fila = ax.Fila(
                pid=pid, name=str(entry.get("name") or pid), slot=ax.canonical_slot(entry.get("position") or "MC"),
                pos=str(entry.get("position") or "MC"), club=club, week=t, actual=float(real[0]),
                minutes=float(minutos) if minutos is not None else float("nan"), partido=partido, historial=hist,
                precio=precio, precio_fuga=False, gol_real=0.0, ast_real=0.0,
            )
            # Titularidad: la guardada antes del cierre; si no, la de los minutos.
            p = (q_filas.get((pid, t)) or {}).get("pt")
            fuente = "xp guardado"
            if p is None:
                antes = [s for s in senales.get(pid, []) if s["p_titular_final"] is not None
                         and saque - timedelta(days=6) < _a_madrid(s["stored_at"]) < saque]
                p = max(antes, key=lambda s: _a_madrid(s["stored_at"]))["p_titular_final"] if antes else None
                fuente = "registro local"
            if p is None:
                p, fuente = ax.p_titular_heuristica(fila), "minutos"
            p = float(p)
            fila.extra["guardada"] = fuente != "minutos"
            fila.extra["p"] = p / 100.0 if p > 1.0 else p
            origen_p[fuente] += 1
            previas = [v[0] for w, v in puntos[pid].items() if w < t and v[0] != 0]
            fila.extra["media_previa"] = (sum(previas) + 3.5 * 3) / (len(previas) + 3)
            filas.append(fila)

    y = np.array([f.actual for f in filas])
    jor = np.array([f.week for f in filas])
    media = np.array([f.extra["media_previa"] for f in filas])
    grupos = [f.match_id.split(":")[0] + ":" + f.club for f in filas]
    claves = {g: i for i, g in enumerate(sorted(set(grupos)))}
    gi = np.array([claves[g] for g in grupos])
    rng = np.random.default_rng(20261223)
    pesos = rng.multinomial(len(claves), np.full(len(claves), 1 / len(claves)), size=B).astype(float)

    def ic(valores: np.ndarray, mask: np.ndarray | None = None, nivel: float = 95.0) -> tuple[float, float]:
        m = np.ones(len(filas), bool) if mask is None else mask
        s = np.bincount(gi[m], weights=valores[m], minlength=len(claves))
        c = np.bincount(gi[m], minlength=len(claves)).astype(float)
        with np.errstate(invalid="ignore"):
            r = (pesos @ s) / (pesos @ c)
        return float(np.nanpercentile(r, 50 - nivel / 2)), float(np.nanpercentile(r, 50 + nivel / 2))

    def ic_rmse(a: np.ndarray, b: np.ndarray, m: np.ndarray) -> tuple[float, float]:
        sa = np.bincount(gi[m], weights=((a - y) ** 2)[m], minlength=len(claves))
        sb = np.bincount(gi[m], weights=((b - y) ** 2)[m], minlength=len(claves))
        c = np.bincount(gi[m], minlength=len(claves)).astype(float)
        with np.errstate(invalid="ignore"):
            r = np.sqrt((pesos @ sb) / (pesos @ c)) - np.sqrt((pesos @ sa) / (pesos @ c))
        return float(np.nanpercentile(r, 2.5)), float(np.nanpercentile(r, 97.5))

    def correr(parches: dict[str, float]) -> tuple[np.ndarray, list[dict]]:
        cfg = ax.Config("v", p_titular=lambda f: f.extra["p"], usar_rival_posicional=False, parches={**BASE, **parches})
        salidas = [ax.predecir(f, cfg) for f in filas]
        return np.array([s["xp"] for s in salidas]), salidas

    base, sal = correr({})

    print(f"filas {len(filas)} · jornadas {sorted(set(jor.tolist()))} · origen de p(titular) {origen_p}")
    # ¿Reproduce el arnés lo que vio la app?
    con_xp = np.array([(f.pid, f.week) in q_filas for f in filas])
    x_app = np.array([q_filas.get((f.pid, f.week), {}).get("x", np.nan) for f in filas])
    print(f"frente al xP guardado (n={con_xp.sum()}): corr {np.corrcoef(x_app[con_xp], base[con_xp])[0, 1]:.3f} · "
          f"MAE app {np.abs(x_app - y)[con_xp].mean():.3f} / arnés {np.abs(base - y)[con_xp].mean():.3f}")

    grupos_estrella = {"media previa >= 6,5": media >= 6.5, "xP >= 6,5": base >= 6.5, "xP < 5": base < 5}
    print("\nDIAGNÓSTICO (real - previsto)")
    p_usada = np.array([s["p"] for s in sal])
    cond = np.array([s["cond"] for s in sal])
    mins = np.array([f.minutes for f in filas])
    for nombre, g in grupos_estrella.items():
        con_min = g & ~np.isnan(mins)
        jugo = g & (mins >= 45)
        print(f"  {nombre:20} n={g.sum():4d} total {(y - base)[g].mean():+.2f} {np.round(ic(y - base, g), 2)} | "
              f"titularidad: prevista {p_usada[con_min].mean():.2f} real {(mins[con_min] >= 45).mean():.2f} "
              f"(n={con_min.sum()}) | si fue titular n={jugo.sum()}: {(y - cond)[jugo].mean():+.2f} {np.round(ic(y - cond, jugo), 2)}")

    print("\n  por bloques, titulares J10-J15 (previsto -> real)")
    for nombre, g in grupos_estrella.items():
        tot = {k: [0.0, 0.0] for k in ("suelo", "gol", "asistencia", "porteria")}
        n = 0
        for i, f in enumerate(filas):
            d = {int(k): v for k, v in (actas[f.pid].get("desglose") or {}).items()}.get(f.week)
            det = sal[i]["det"]
            if not g[i] or not d or not f.minutes >= 45 or not det:
                continue
            n += 1
            b = d["puntos"]
            reales = {"suelo": sum(b.get(k, 0.0) for k in ("min", "rating", "act", "gk", "neg")),
                      "gol": b.get("goal", 0.0), "asistencia": b.get("ast", 0.0), "porteria": b.get("def", 0.0)}
            for k in tot:
                tot[k][0] += det[k]
                tot[k][1] += reales[k]
        print(f"  {nombre:20} n={n:4d} " + " · ".join(f"{k} {a / max(n, 1):.2f}->{r / max(n, 1):.2f}" for k, (a, r) in tot.items()))

    # Once elegido desde cada plantilla de la liga (sin nombres: solo el agregado).
    indice = {(f.pid, f.week): i for i, f in enumerate(filas)}
    formaciones = [(3, 4, 3), (3, 5, 2), (4, 3, 3), (4, 4, 2), (4, 5, 1), (5, 3, 2), (5, 4, 1)]

    def onces(pred: np.ndarray) -> np.ndarray:
        out = []
        for (_, j), roster in sorted(st["ROS"].items()):
            if j not in SEMANAS:
                continue
            por: dict[str, list[int]] = {"PT": [], "DF": [], "MC": [], "DL": []}
            for pid in roster:
                i = indice.get((str(pid), j))
                if i is not None:
                    por[filas[i].slot].append(i)
            for v in por.values():
                v.sort(key=lambda i: -pred[i])
            mejores = max(
                (por["PT"][:1] + por["DF"][:d] + por["MC"][:c] + por["DL"][:a] for d, c, a in formaciones),
                key=lambda xi: float(sum(pred[i] for i in xi)),
            )
            out.append(sum(y[i] for i in mejores))
        return np.array(out, float)

    once_base = onces(base)

    def tabla(titulo: str, mask: np.ndarray) -> None:
        sub = [f for f, k in zip(filas, mask) if k]
        ndcg_b, cap_b = ax.ranking_once(base[mask], sub)
        print(f"\n{titulo} (n={mask.sum()})\n  base: MAE {np.abs(base - y)[mask].mean():.3f} RMSE "
              f"{np.sqrt(np.mean(((base - y) ** 2)[mask])):.3f} NDCG@11 {ndcg_b:.3f} captura {cap_b:.1%}")
        for nombre, parches in VARIANTES.items():
            pred = preds[nombre]
            d = np.abs(pred - y) - np.abs(base - y)
            ndcg, cap = ax.ranking_once(pred[mask], sub)
            lo, hi = ic(d, mask)
            rl, rh = ic_rmse(base, pred, mask)
            drmse = np.sqrt(np.mean(((pred - y) ** 2)[mask])) - np.sqrt(np.mean(((base - y) ** 2)[mask]))
            print(f"  {nombre:30} MAE {np.abs(pred - y)[mask].mean():.3f} Δ {d[mask].mean():+.3f} [{lo:+.3f},{hi:+.3f}] | "
                  f"RMSE Δ {drmse:+.3f} [{rl:+.3f},{rh:+.3f}] | NDCG {ndcg - ndcg_b:+.3f} captura {cap - cap_b:+.1%} | "
                  f"estrellas {(y - pred)[mask & (media >= 6.5)].mean():+.2f}")

    preds = {nombre: correr(parches)[0] for nombre, parches in VARIANTES.items()}
    tabla("TODAS LAS JORNADAS", np.ones(len(filas), bool))
    tabla("SIN J13-J15 (producción no tenía cuotas)", ~np.isin(jor, list(SIN_CUOTAS_EN_PRODUCCION)))

    print(f"\nONCE de cada plantilla (puntos reales por manager y jornada, n={len(once_base)}; base {once_base.mean():.2f})")
    for nombre, pred in preds.items():
        d = onces(pred) - once_base
        print(f"  {nombre:30} Δ {d.mean():+.2f}")
    # Robustez de cada variante: fuera del ajuste original, con titularidad guardada
    # y con el intervalo corregido por haber probado varias (Bonferroni).
    nivel = 100.0 - 5.0 / len(VARIANTES)
    guardada = np.array([f.extra["guardada"] for f in filas])
    cortes = {"todas": np.ones(len(filas), bool), "J12-J17": jor >= 12, "titularidad guardada": guardada,
              "solo p de minutos": ~guardada, "xP >= 6,5 (base)": base >= 6.5, "xP < 5 (base)": base < 5}
    for nombre, pred in preds.items():
        d = np.abs(pred - y) - np.abs(base - y)
        if ic(d)[1] >= 0:
            continue
        print(f"\nROBUSTEZ {nombre} · IC{nivel:.1f} todas: {np.round(ic(d, nivel=nivel), 3)}")
        for corte, m in cortes.items():
            print(f"  {corte:22} n={m.sum():4d} ΔMAE {d[m].mean():+.3f} {np.round(ic(d, m), 3)} · sesgo {(y - base)[m].mean():+.2f} -> {(y - pred)[m].mean():+.2f}")
        # El mismo cambio sumado al xP que la app guardó antes del cierre.
        nuevo = x_app + (pred - base)
        dg = np.where(con_xp, np.abs(nuevo - y) - np.abs(x_app - y), 0.0)
        for corte, mm in (("sobre xP guardado", con_xp), ("  sin J13-J15", con_xp & ~np.isin(jor, list(SIN_CUOTAS_EN_PRODUCCION))),
                          ("  media previa >= 6,5", con_xp & (media >= 6.5)), ("  xP guardado >= 6,5", con_xp & (x_app >= 6.5))):
            r_a, r_n = (np.sqrt(np.mean((v[mm] - y[mm]) ** 2)) for v in (x_app, nuevo))
            print(f"  {corte:22} n={mm.sum():4d} ΔMAE {dg[mm].mean():+.3f} {np.round(ic(dg, mm), 3)} · "
                  f"RMSE {r_n - r_a:+.3f} · sesgo {(y - x_app)[mm].mean():+.2f} -> {(y - nuevo)[mm].mean():+.2f}")
        print("  por jornada: " + "  ".join(f"J{w} {d[jor == w].mean():+.3f}" for w in sorted(set(jor.tolist()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
