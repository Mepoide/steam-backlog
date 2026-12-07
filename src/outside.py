"""Juegos de fuera: los que no tienes ni tienes apuntados en la lista de deseos.

Para contestar «¿me conviene el X?» hay que encontrarlo en la tienda por su nombre
(búsqueda no oficial, sin clave) y traer su ficha con tags. Son dos peticiones por
pregunta: la búsqueda y GetItems de los primeros resultados, que es lo que dice qué
es DLC. El cruce con tu gusto lo hace taste.assess_outside.
"""
import re
import unicodedata

from enrich_sources import fetch_store_games, fetch_store_search

CANDIDATES = 5  # resultados de la búsqueda que se miran (la tienda da 10, por relevancia)
MIN_WORDS = 0.5  # parte de las palabras pedidas que tiene que llevar el nombre
# Lo que no es el juego aunque la tienda lo diga «app»: betas, demos, bandas sonoras…
NOT_A_GAME = re.compile(r"\b(beta|test|demo|playtest|soundtrack|ost|dedicated server|sdk)\b")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", s)).strip()


def _looks_like(query: str, name: str) -> bool:
    words = _norm(query).split()
    have = set(_norm(name).split())
    return bool(words) and sum(w in have for w in words) / len(words) >= MIN_WORDS


def pick(query: str, results: list[dict], games: dict[str, dict]) -> str | None:
    """El appid que mejor casa con lo pedido: el nombre exacto si está, y si no el primero
    de la tienda que se parezca. Nunca un DLC, ni una beta o una demo que no se pidan."""
    asked = set(_norm(query).split())
    candidates = []
    for r in results:
        entry = games.get(r["appid"])
        if entry is None or entry.get("dlc"):
            continue
        name = entry.get("name") or r["name"]
        if any(w not in asked for w in NOT_A_GAME.findall(_norm(name))):
            continue
        candidates.append((r["appid"], name))
    for appid, name in candidates:
        if _norm(name) == _norm(query):
            return appid
    return next((appid for appid, name in candidates if _looks_like(query, name)), None)


def find(query: str, search=fetch_store_search, items=fetch_store_games) -> tuple[str, dict] | None:
    """(appid, ficha) del juego de la tienda que se llama así, o None. Deja pasar SourceError."""
    results = search(query)[:CANDIDATES]
    if not results:
        return None
    games = items([r["appid"] for r in results])
    appid = pick(query, results, games)
    return (appid, games[appid]) if appid else None
