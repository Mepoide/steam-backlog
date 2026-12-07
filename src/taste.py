#!/usr/bin/env python3
"""
Perfil de gusto (la parte "tipo Netflix"): cruza horas jugadas con los tags de
cada juego y puntúa los pendientes del backlog, con su motivo
("porque jugaste X"). Determinista, sin LLM.

    python src/taste.py   → data/enriched/profile.json y scores.json

(No se llama profile.py para no tapar el módulo `profile` de la stdlib.)
"""
import json
import math
import sys
from datetime import date, timedelta

from config import GAMES_JSON, PROFILE_JSON, RAW_CSV, SCORES_JSON
from library import Playtime, atomic_write_json, load_playtime, read_backlog

TOP_TAGS = 10
RECENT_DAYS = 180
RECENT_BOOST = 1.5
PRIOR_POSITIVE = 0.75
PRIOR_WEIGHT = 50
W_SIM, W_QUALITY = 0.7, 0.3
# Lo que dices de un juego pesa en tu perfil: lo terminado cuenta más que unas horas
# sueltas, y lo que dejaste o descartaste resta (no es «porque jugaste X»).
ESTADO_WEIGHT = {"terminado": 1.5, "jugando": 1.2, "abandonado": -0.5, "descartado": -0.5}


def _raw_vector(entry: dict, top_n: int = TOP_TAGS) -> dict[str, float]:
    tags = entry.get("tags") or {}
    if not tags:
        return {g: 1.0 for g in entry.get("genres") or []}
    top = sorted(tags.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    peak = top[0][1] or 1
    return {t: v / peak for t, v in top}


def idf_weights(games: dict) -> dict[str, float]:
    """IDF suavizado: ln((1+N)/(1+df)) + 1.

    Un tag que tiene media biblioteca («Acción», «Multijugador») apenas distingue
    gustos; uno raro («Roguelike», «Agricultura») sí. El +1 deja el mínimo en 1, así
    que los tags comunes pesan menos pero nunca desaparecen.
    """
    vectors = [_raw_vector(e) for e in games.values()]
    vectors = [v for v in vectors if v]
    df: dict[str, int] = {}
    for v in vectors:
        for t in v:
            df[t] = df.get(t, 0) + 1
    n = len(vectors)
    return {t: math.log((1 + n) / (1 + d)) + 1 for t, d in df.items()}


def tag_vector(entry: dict, top_n: int = TOP_TAGS, idf: dict[str, float] | None = None) -> dict[str, float]:
    vec = _raw_vector(entry, top_n)
    if idf is None:
        return vec
    return {t: w * idf.get(t, 1.0) for t, w in vec.items()}


def cosine(a: dict, b: dict) -> float:
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _weight(p: Playtime, today: date, estado: str | None = None) -> float:
    recent = p.last_played is not None and p.last_played >= today - timedelta(days=RECENT_DAYS)
    return math.log1p(p.hours) * (RECENT_BOOST if recent else 1.0) * ESTADO_WEIGHT.get(estado, 1.0)


def build_profile(games: dict, playtime: dict[str, Playtime], today: date,
                  idf: dict[str, float] | None = None,
                  estados: dict[str, str] | None = None) -> dict[str, float]:
    estados = estados or {}
    profile: dict[str, float] = {}
    for appid, p in playtime.items():
        if p.hours <= 0 or appid not in games:
            continue
        w = _weight(p, today, estados.get(appid))
        for tag, tw in tag_vector(games[appid], idf=idf).items():
            profile[tag] = profile.get(tag, 0.0) + w * tw
    norm = math.sqrt(sum(v * v for v in profile.values()))
    return {k: v / norm for k, v in profile.items()} if norm else {}


def quality(entry: dict) -> float:
    pos, total = entry.get("reviews_positive"), entry.get("reviews_total")
    if not total:
        return PRIOR_POSITIVE
    return (pos + PRIOR_POSITIVE * PRIOR_WEIGHT) / (total + PRIOR_WEIGHT)


def _played(games: dict, playtime: dict[str, Playtime], backlog: list[dict],
            idf: dict[str, float] | None) -> list[tuple[str, dict, float]]:
    """(appid, vector, peso) de lo jugado que puede salir como «porque jugaste X»: nunca lo
    que abandonaste o descartaste."""
    disliked = {r["appid"] for r in backlog if ESTADO_WEIGHT.get(r["estado"], 1.0) < 0}
    return [(a, tag_vector(games[a], idf=idf), math.log1p(p.hours))
            for a, p in playtime.items() if p.hours > 0 and a in games and a not in disliked]


def _anchor(appid: str | None, vec: dict, played: list, games: dict,
            idf: dict[str, float] | None) -> tuple[str | None, list[str]]:
    """El juego jugado que más se le parece (pesando las horas) y los dos tags que comparten."""
    anchor, best = None, 0.0
    for a, avec, w in played:
        if a == appid:
            continue
        s = cosine(avec, vec) * w
        if s > best:
            anchor, best = a, s
    if not anchor:
        return None, []
    avec = tag_vector(games[anchor], idf=idf)
    common = sorted((t for t in vec if t in avec), key=lambda t: vec[t] * avec[t], reverse=True)
    return anchor, common[:2]


def score_pending(games: dict, playtime: dict[str, Playtime], backlog: list[dict],
                  profile: dict[str, float], idf: dict[str, float] | None = None) -> dict[str, dict]:
    played = _played(games, playtime, backlog, idf)
    scores = {}
    for row in backlog:
        appid = row["appid"]
        if row["estado"] != "pendiente":
            continue
        entry = games.get(appid, {})
        vec = tag_vector(entry, idf=idf)
        sim, q = cosine(profile, vec), quality(entry)

        anchor, shared = _anchor(appid, vec, played, games, idf)
        scores[appid] = {
            "score": W_SIM * sim + W_QUALITY * q, "sim": sim, "quality": q,
            "anchor_appid": anchor, "anchor_name": games[anchor]["name"] if anchor else None,
            "shared_tags": shared,
            "played_hours": playtime[appid].hours if appid in playtime else 0.0,
        }
    return scores


# Tags de multijugador tal como los da la tienda en español.
MULTI_TAGS = frozenset({"Multijugador", "Multijugador masivo", "MMORPG", "JcJ", "Cooperativos",
                        "Cooperativos en línea", "Cooperativos locales", "Campañas cooperativas",
                        "Multijugador local", "4 jugadores en modo local", "Multijugador asíncrono"})
SINGLE_TAG = "Un jugador"
FOREIGN_MAX = 0.02  # peso en tu perfil por debajo del cual un tag es «algo que no tocas»
FOREIGN_TOP = 5  # de los tags principales del juego se miran estos


def is_multiplayer(entry: dict) -> bool:
    """Sobre todo multijugador: un tag de multijugador entre los 10 principales y por
    delante de «Un jugador» (que muchos survival llevan también, más abajo)."""
    top = [t for t, _ in sorted((entry.get("tags") or {}).items(), key=lambda kv: -kv[1])[:TOP_TAGS]]
    multi = next((i for i, t in enumerate(top) if t in MULTI_TAGS), None)
    return multi is not None and multi < (top.index(SINGLE_TAG) if SINGLE_TAG in top else len(top))


def assess_outside(entry: dict, games: dict, playtime: dict[str, Playtime], backlog: list[dict],
                   today: date, pending_sims: list[float] | None = None) -> dict:
    """Cuánto encaja con tu gusto un juego que no tienes, y por qué. Determinista: el LLM
    solo lo cuenta.

    `fit` compara su parecido con tu perfil con el de tus pendientes: «bien» si se parece
    más que dos de cada tres, «poco» si menos que uno de cada tres. `matching` son sus tags
    que más pesan en tu perfil; `foreign`, sus tags principales que apenas tocas.
    """
    idf = idf_weights(games)
    estados = {r["appid"]: r["estado"] for r in backlog}
    profile = build_profile(games, playtime, today, idf=idf, estados=estados)
    vec = tag_vector(entry, idf=idf)
    out = {"sim": 0.0, "fit": None, "anchor_name": None, "shared_tags": [], "matching": [],
           "foreign": [], "multiplayer": is_multiplayer(entry)}
    if not vec or not profile:
        return out
    sim = cosine(profile, vec)
    if pending_sims is None:
        pending_sims = [s["sim"] for s in score_pending(games, playtime, backlog, profile, idf).values()]
    share = sum(s < sim for s in pending_sims) / len(pending_sims) if pending_sims else None
    anchor, shared = _anchor(None, vec, _played(games, playtime, backlog, idf), games, idf)
    top = [t for t, _ in sorted(entry["tags"].items(), key=lambda kv: -kv[1])[:FOREIGN_TOP]] \
        if entry.get("tags") else list(vec)[:FOREIGN_TOP]
    out.update(
        sim=sim,
        fit=None if share is None else "bien" if share >= 2 / 3 else "a medias" if share >= 1 / 3 else "poco",
        anchor_name=games[anchor]["name"] if anchor else None, shared_tags=shared,
        matching=sorted((t for t in vec if profile.get(t, 0) > FOREIGN_MAX),
                        key=lambda t: -vec[t] * profile[t])[:3],
        foreign=[t for t in top if profile.get(t, 0) <= FOREIGN_MAX],
    )
    return out


def refresh() -> tuple[int, int]:
    """Recalcula perfil y puntuaciones (job diario y tras marcar juegos en el bot)."""
    for path in (RAW_CSV, GAMES_JSON):
        if not path.exists():
            raise FileNotFoundError(f"No existe {path}. Ejecuta antes export.py y enrich.py.")
    games = json.loads(GAMES_JSON.read_text(encoding="utf-8"))
    playtime = load_playtime()
    backlog = read_backlog()
    idf = idf_weights(games)
    estados = {r["appid"]: r["estado"] for r in backlog}
    profile = build_profile(games, playtime, date.today(), idf=idf, estados=estados)
    scores = score_pending(games, playtime, backlog, profile, idf=idf)
    atomic_write_json(PROFILE_JSON, dict(sorted(profile.items(), key=lambda kv: -kv[1])))
    atomic_write_json(SCORES_JSON, scores)
    return len(profile), len(scores)


def main() -> None:
    try:
        tags, scored = refresh()
    except FileNotFoundError as e:
        sys.exit(str(e))
    print(f"✓ perfil con {tags} tags, {scored} pendientes puntuados")


if __name__ == "__main__":
    main()
