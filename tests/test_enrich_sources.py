import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from enrich_sources import (SourceError, clean_name, parse_assets, parse_items, parse_release, parse_store, parse_tag_list,
                            pick_hltb)

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_parse_store_real_fixture():
    out = parse_store(load("store_1145360.json"), "1145360")
    assert out["genres"] and all(isinstance(g, str) for g in out["genres"])
    assert all(isinstance(c, str) for c in out["categories"])
    assert out["metacritic"] is None or isinstance(out["metacritic"], int)


def test_parse_store_delisted():
    assert parse_store({"1": {"success": False}}, "1") == {
        "genres": [], "categories": [], "metacritic": None}


def tag_names():
    return parse_tag_list(load("taglist_subset.json"))


def test_parse_tag_list():
    names = tag_names()
    assert names[19] == "Acción"
    assert all(isinstance(k, int) and isinstance(v, str) for k, v in names.items())


NO_RELEASE = {"deck": None, "early_access": False, "coming_soon": False, "release_date": None,
              "release_note": "", "release_display": ""}


def test_parse_release_deck_early_access_and_date():
    item = {"is_early_access": True,
            "platforms": {"windows": True, "steam_deck_compat_category": 2},
            "release": {"steam_release_date": 1773324148, "is_early_access": True}}
    assert parse_release(item) == {"deck": 2, "early_access": True, "coming_soon": False,
                                   "release_date": "2026-03-12", "release_note": "",
                                   "release_display": ""}


def test_parse_release_released_game():
    item = {"platforms": {"steam_deck_compat_category": 3},
            "release": {"steam_release_date": 1600353507}}
    out = parse_release(item)
    assert out["deck"] == 3 and out["early_access"] is False and out["release_date"] == "2020-09-17"


def test_parse_items_includes_release():
    payload = {"response": {"store_items": [{"success": 1, "is_early_access": True,
                                             "platforms": {"steam_deck_compat_category": 1}}]}}
    out = parse_items(payload, {})
    assert out["deck"] == 1 and out["early_access"] is True


def test_parse_items_real_fixture():
    out = parse_items(load("items_1145360.json"), tag_names())
    assert len(out["tags"]) > 5
    assert all(isinstance(v, int) for v in out["tags"].values())
    assert "Roguelike" in out["tags"]
    assert 0 <= out["reviews_positive"] <= out["reviews_total"]
    assert out["reviews_total"] > 1000


def test_parse_items_skips_unknown_tagids():
    payload = {"response": {"store_items": [{"success": 1, "tags": [
        {"tagid": 19, "weight": 10}, {"tagid": 999999, "weight": 5}]}]}}
    assert parse_items(payload, {19: "Acción"})["tags"] == {"Acción": 10}


def test_parse_items_without_tags_or_reviews():
    payload = {"response": {"store_items": [{"success": 1}]}}
    assert parse_items(payload, {}) == {"tags": {}, "reviews_positive": None, "reviews_total": None,
                                        "images": {}, **NO_RELEASE}


def test_parse_items_not_found_is_empty_not_error():
    payload = {"response": {"store_items": [{"id": 1, "success": 2}]}}
    assert parse_items(payload, {}) == {"tags": {}, "reviews_positive": None, "reviews_total": None,
                                        "images": {}, **NO_RELEASE}


def test_parse_items_bad_payload_raises():
    with pytest.raises(SourceError):
        parse_items({"response": {}}, {})


def test_clean_name():
    assert clean_name("ACE COMBAT™7: SKIES  UNKNOWN") == "ACE COMBAT 7: SKIES UNKNOWN"
    assert clean_name("Portal® 2 ©") == "Portal 2"


def entry(name, similarity, main=10.0, extra=15.0):
    return SimpleNamespace(game_name=name, similarity=similarity, main_story=main, main_extra=extra)


def test_pick_hltb_best_similarity():
    out = pick_hltb("Hades", [entry("Hades II", 0.7, 30, 40), entry("Hades", 1.0, 22, 49)])
    assert out == {"hltb_main": 22, "hltb_extra": 49}


def test_pick_hltb_below_threshold():
    assert pick_hltb("Hades", [entry("Otro", 0.5)]) == {"hltb_main": None, "hltb_extra": None}
    assert pick_hltb("Hades", []) == {"hltb_main": None, "hltb_extra": None}


def test_pick_hltb_zero_times_are_none():
    assert pick_hltb("Hades", [entry("Hades", 1.0, 0, 12)]) == {"hltb_main": None, "hltb_extra": 12}


def test_fetch_hltb_is_case_insensitive_and_cleans_name(monkeypatch):
    calls = []

    class FakeHLTB:
        def search(self, name, **kw):
            calls.append((name, kw))
            return [entry("Ace Combat 7: Skies Unknown", 1.0, 12.27, 20.0)]

    import howlongtobeatpy
    import enrich_sources
    monkeypatch.setattr(howlongtobeatpy, "HowLongToBeat", FakeHLTB)
    monkeypatch.setattr(enrich_sources._HLTB, "interval", 0)
    out = enrich_sources.fetch_hltb("502500", "ACE COMBAT™7: SKIES UNKNOWN")
    assert calls == [("ACE COMBAT 7: SKIES UNKNOWN", {"similarity_case_sensitive": False})]
    assert out == {"hltb_main": 12.27, "hltb_extra": 20.0}


def test_fetch_hltb_failed_request_raises(monkeypatch):
    class FakeHLTB:
        def search(self, name, **kw):
            return None

    import howlongtobeatpy
    import enrich_sources
    monkeypatch.setattr(howlongtobeatpy, "HowLongToBeat", FakeHLTB)
    monkeypatch.setattr(enrich_sources._HLTB, "interval", 0)
    with pytest.raises(SourceError):
        enrich_sources.fetch_hltb("1", "x")


def test_parse_assets_builds_cdn_urls():
    item = {"appid": 1145360, "assets": {
        "asset_url_format": "steam/apps/1145360/${FILENAME}?t=1758127023",
        "header": "header.jpg", "main_capsule": "capsule_616x353.jpg", "library_capsule": "library_600x900.jpg",
        "community_icon": "8a3f"}}
    got = parse_assets(item)
    base = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/1145360/"
    assert got["header"] == base + "header.jpg?t=1758127023"
    assert got["portrait"] == base + "library_600x900.jpg?t=1758127023"
    assert got["icon"] == ("https://shared.akamai.steamstatic.com/community_assets/images/apps/"
                           "1145360/8a3f.jpg")
    assert "hero" not in got and parse_assets({}) == {}


def test_parse_store_search_keeps_steam_order():
    from enrich_sources import parse_store_search
    out = parse_store_search(load("storesearch_conan.json"))
    assert out[:2] == [{"appid": "440900", "name": "Conan Exiles Enhanced"},
                       {"appid": "1206200", "name": "Conan Exiles Enhanced: Isle of Siptah"}]


def test_parse_store_search_no_results_and_bad_payload():
    from enrich_sources import parse_store_search
    assert parse_store_search({"total": 0, "items": []}) == []
    with pytest.raises(SourceError):
        parse_store_search({"error": "x"})


def conan_tag_names():
    """Nombre inventado para cada tag de la fixture: lo que se prueba es el reparto, no la traducción."""
    items = load("items_conan.json")["response"]["store_items"]
    return {int(t["tagid"]): f"tag{t['tagid']}" for i in items for t in i.get("tags") or []}


def test_parse_store_games_full_entry_and_marks_dlc():
    from enrich_sources import parse_store_games
    out = parse_store_games(load("items_conan.json"), conan_tag_names())
    base, dlc, beta = out["440900"], out["1206200"], out["931180"]
    assert base["name"] == "Conan Exiles Enhanced" and base["dlc"] is False
    assert len(base["tags"]) == 20 and base["reviews_total"] > 0
    assert base["images"].get("header", "").startswith("https://")
    assert dlc["dlc"] is True
    assert beta["dlc"] is False  # la beta no es DLC: la descarta quien elige, por el nombre


def test_parse_store_games_skips_missing_items():
    from enrich_sources import parse_store_games
    payload = {"response": {"store_items": [{"appid": 1, "success": 15}]}}
    assert parse_store_games(payload, {}) == {}
