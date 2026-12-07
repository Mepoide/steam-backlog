import json
from pathlib import Path

import pytest

import outside
from enrich_sources import SourceError, parse_store_games, parse_store_search

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def results():
    return parse_store_search(load("storesearch_conan.json"))


def games():
    items = load("items_conan.json")
    names = {int(t["tagid"]): f"tag{t['tagid']}" for i in items["response"]["store_items"]
             for t in i.get("tags") or []}
    return parse_store_games(items, names)


def test_pick_prefers_exact_name_over_steam_order():
    found = games()
    order = [{"appid": "931180", "name": "Conan Exiles - Public Beta Client"},
             {"appid": "440900", "name": "Conan Exiles Enhanced"}]
    assert outside.pick("conan exiles enhanced", order, found) == "440900"


def test_pick_skips_dlc_and_betas():
    found = games()
    order = [{"appid": "1206200", "name": "Conan Exiles Enhanced: Isle of Siptah"},
             {"appid": "931180", "name": "Conan Exiles - Public Beta Client"},
             {"appid": "440900", "name": "Conan Exiles Enhanced"}]
    assert outside.pick("conan exiles", order, found) == "440900"


def test_pick_needs_the_name_to_look_like_the_query():
    assert outside.pick("hollow knight silksong", results(), games()) is None


def test_find_makes_one_search_and_one_items_request():
    calls = []

    def search(term):
        calls.append(("search", term))
        return results()

    def items(appids):
        calls.append(("items", list(appids)))
        return games()

    appid, entry = outside.find("Conan Exiles", search=search, items=items)
    assert appid == "440900" and entry["name"] == "Conan Exiles Enhanced"
    assert [c[0] for c in calls] == ["search", "items"]
    assert len(calls[1][1]) <= outside.CANDIDATES


def test_find_without_results_skips_the_items_request():
    def items(appids):
        raise AssertionError("no debería pedir fichas")
    assert outside.find("zzzz", search=lambda t: [], items=items) is None


def test_find_lets_source_errors_through():
    def search(term):
        raise SourceError("caída")
    with pytest.raises(SourceError):
        outside.find("Conan", search=search, items=lambda a: {})
