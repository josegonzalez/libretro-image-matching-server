"""
Tests for the libretro image matching server.
"""

import asyncio

import pytest
import requests
from fastapi.testclient import TestClient
from fastapi_cache import FastAPICache
from fastapi_cache.backends.inmemory import InMemoryBackend

import main

GBA = "Nintendo - Game Boy Advance"
GBA_REPO = "Nintendo_-_Game_Boy_Advance"
LIBRETRO_BOXARTS = (
    "https://thumbnails.libretro.com/Nintendo%20-%20Game%20Boy%20Advance/Named_Boxarts/"
)
GITHUB_BOXARTS = (
    "https://raw.githubusercontent.com/libretro-thumbnails/"
    "Nintendo_-_Game_Boy_Advance/HEAD/Named_Boxarts/"
)
GITHUB_REPO_API = (
    "https://api.github.com/repos/libretro-thumbnails/Nintendo_-_Game_Boy_Advance"
)


class FakeResponse:
    """
    A minimal stand-in for requests.Response.
    """

    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json_data = json_data

    def json(self):
        return self._json_data


def directory_listing(*filenames):
    links = "".join(
        f'<a href="{requests.utils.quote(name)}">{name}</a>' for name in filenames
    )
    return f'<html><body><a href="../">../</a>{links}</body></html>'


class FakeUpstream:
    """
    Serves canned responses keyed by url and records requests.
    """

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": headers or {}})
        response = self.responses.get(url)
        if isinstance(response, Exception):
            raise response
        if response is None:
            return FakeResponse(status_code=404)
        return response


def github_responses(*filenames, folder="Named_Boxarts"):
    return {
        f"{GITHUB_REPO_API}/git/trees/HEAD": FakeResponse(
            json_data={
                "tree": [
                    {"path": "README.md", "type": "blob", "sha": "readme"},
                    {"path": folder, "type": "tree", "sha": "folder-sha"},
                ]
            }
        ),
        f"{GITHUB_REPO_API}/git/trees/folder-sha": FakeResponse(
            json_data={
                "truncated": False,
                "tree": [{"path": name, "type": "blob"} for name in filenames]
                + [{"path": "notes.txt", "type": "blob"}],
            }
        ),
    }


def image(path):
    return {"path": path, "type": "blob", "mode": "100644", "sha": f"sha of {path}"}


def symlink(path, target):
    return {
        "path": path,
        "type": "blob",
        "mode": main.GIT_SYMLINK_MODE,
        "sha": main.git_blob_sha(target),
    }


def github_tree_responses(*entries):
    responses = github_responses()
    responses[f"{GITHUB_REPO_API}/git/trees/folder-sha"] = FakeResponse(
        json_data={"truncated": False, "tree": list(entries)}
    )
    return responses


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    FastAPICache.init(InMemoryBackend())
    InMemoryBackend._store.clear()
    monkeypatch.delenv("THUMBNAIL_HOSTS", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    yield
    InMemoryBackend._store.clear()


def use_upstream(monkeypatch, responses):
    upstream = FakeUpstream(responses)
    monkeypatch.setattr(main.requests, "get", upstream.get)
    return upstream


def run(coroutine):
    return asyncio.run(coroutine)


def test_strip_extension():
    assert main.strip_extension("Advance Wars (USA).gba") == "Advance Wars (USA)"
    assert main.strip_extension("Mega Man X4 (USA).1.chd") == "Mega Man X4 (USA)"
    assert main.strip_extension("Virtua Striker 2 Ver. 2000.1 (Europe).chd") == (
        "Virtua Striker 2 Ver. 2000.1 (Europe)"
    )
    assert main.strip_extension("sf2.zip") == "sf2"


def test_scrub_game_name():
    assert main.scrub_game_name("Advance Wars (USA)") == "Advance Wars"
    assert main.scrub_game_name("Megaman Zero [!] (Europe)") == "Mega Man Zero"
    assert main.scrub_game_name("Namco Gallery Vol.2") == "Namco Gallery Vol.2"


def test_normalize_numerals():
    assert main.normalize_numerals("Final Fantasy II") == "Final Fantasy 2"
    assert main.normalize_numerals("Final Fantasy V") == "Final Fantasy 5"
    assert main.normalize_numerals("Final Fantasy VI") == "Final Fantasy 6"
    assert main.normalize_numerals("Mega Man X") == "Mega Man 10"
    assert main.normalize_numerals("Romance of the Three Kingdoms XIV") == (
        "Romance of the Three Kingdoms 14"
    )
    assert main.normalize_numerals("Street Fighter II Turbo") == "Street Fighter 2 Turbo"
    assert main.normalize_numerals("Ys I & II") == "Ys 1 & 2"
    assert main.normalize_numerals("X-Men") == "X-Men"
    assert main.normalize_numerals("Zelda DX") == "Zelda DX"
    assert main.normalize_numerals("Mega Man X2") == "Mega Man X2"
    assert main.normalize_numerals("Final Fantasy vi") == "Final Fantasy vi"


def test_title_numbers():
    assert main.title_numbers("Donkey Kong Country 2 - Diddy's Kong Quest") == ("2",)
    assert main.title_numbers("Final Fantasy II") == ("2",)
    assert main.title_numbers("Ys I & 2") == ("1", "2")
    assert main.title_numbers("Sonic 3D Blast") == ()
    assert main.title_numbers("Mega Man X2") == ()
    assert main.title_numbers("Pac-Man") == ()


def test_match_title():
    assert main.match_title("Final Fantasy II (USA) (Rev 1)") == "Final Fantasy 2"


def test_rom_title():
    assert main.rom_title("Final Fantasy II (USA) (Rev 1).sfc") == "Final Fantasy 2"
    assert main.rom_title("Mega Man X4 (USA).1.chd") == "Mega Man X4"


def test_title_key():
    assert main.title_key("Sonic & Knuckles") == "sonic knuckles"
    assert main.title_key("Sonic _ Knuckles") == "sonic knuckles"
    assert main.title_key("SEGA Smash Pack") == "sega smash pack"
    assert main.title_key("Cyber-Core") == "cyber core"
    assert main.title_key("I Spy - Castle") == "i spy castle"


def test_github_repo_name():
    assert main.github_repo_name(GBA) == GBA_REPO
    assert main.github_repo_name("DOS") == "DOS"


def test_thumbnail_hosts_default():
    assert main.thumbnail_hosts() == []


def test_thumbnail_hosts_custom(monkeypatch):
    monkeypatch.setenv(
        "THUMBNAIL_HOSTS",
        " https://mirror.example.com/ ,,https://thumbnails.libretro.com,https://mirror.example.com",
    )
    assert main.thumbnail_hosts() == [
        "https://mirror.example.com",
        "https://thumbnails.libretro.com",
    ]


def test_list_libretro_layout_host(monkeypatch):
    use_upstream(
        monkeypatch,
        {
            LIBRETRO_BOXARTS: FakeResponse(
                text=directory_listing("Advance Wars (USA).png", "readme.txt")
            )
        },
    )

    mapping = run(main.list_libretro_layout_host(main.LIBRETRO_HOST, GBA, "Named_Boxarts"))

    assert mapping == {"Advance Wars (USA)": f"{LIBRETRO_BOXARTS}Advance%20Wars%20%28USA%29.png"}


def test_list_libretro_layout_host_failure_is_not_cached(monkeypatch):
    upstream = use_upstream(monkeypatch, {})

    for _ in range(2):
        with pytest.raises(main.ThumbnailSourceError):
            run(main.list_libretro_layout_host(main.LIBRETRO_HOST, GBA, "Named_Boxarts"))

    assert len(upstream.calls) == 2


def test_list_github(monkeypatch):
    upstream = use_upstream(monkeypatch, github_responses("Advance Wars (USA).png"))

    mapping = run(main.list_github(GBA, "Named_Boxarts"))

    assert mapping == {"Advance Wars (USA)": f"{GITHUB_BOXARTS}Advance%20Wars%20%28USA%29.png"}
    assert all("Authorization" not in call["headers"] for call in upstream.calls)


def test_list_github_sends_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    upstream = use_upstream(monkeypatch, github_responses("Advance Wars (USA).png"))

    run(main.list_github(GBA, "Named_Boxarts"))

    assert all(
        call["headers"].get("Authorization") == "Bearer secret" for call in upstream.calls
    )


def test_list_github_missing_folder(monkeypatch):
    use_upstream(monkeypatch, github_responses("Advance Wars (USA).png", folder="Named_Snaps"))

    with pytest.raises(main.ThumbnailSourceError):
        run(main.list_github(GBA, "Named_Boxarts"))


def test_list_github_is_cached(monkeypatch):
    upstream = use_upstream(monkeypatch, github_responses("Advance Wars (USA).png"))

    run(main.list_github(GBA, "Named_Boxarts"))
    run(main.list_github(GBA, "Named_Boxarts"))

    assert len(upstream.calls) == 2


def test_git_blob_sha():
    # the sha of the "Mega Man X (USA) (Rev 1).png" symlink in the super
    # nintendo repository, which points to "Mega Man X (USA).png"
    assert (
        main.git_blob_sha("Mega Man X (USA).png")
        == "1872585ccb97b05fa5fcf998d1c096f2c40923a9"
    )


def test_list_github_follows_symlinks(monkeypatch):
    use_upstream(
        monkeypatch,
        github_tree_responses(
            image("Advance Wars (USA).png"),
            symlink("Advance Wars (USA) (Rev 1).png", "Advance Wars (USA).png"),
        ),
    )

    mapping = run(main.list_github(GBA, "Named_Boxarts"))

    target = f"{GITHUB_BOXARTS}Advance%20Wars%20%28USA%29.png"
    assert mapping == {
        "Advance Wars (USA)": target,
        "Advance Wars (USA) (Rev 1)": target,
    }


def test_list_github_follows_symlink_chains(monkeypatch):
    use_upstream(
        monkeypatch,
        github_tree_responses(
            image("Golden Sun (USA).png"),
            symlink("Golden Sun (Europe).png", "Golden Sun (USA).png"),
            symlink("Golden Sun (World).png", "Golden Sun (Europe).png"),
        ),
    )

    mapping = run(main.list_github(GBA, "Named_Boxarts"))

    assert mapping["Golden Sun (World)"] == f"{GITHUB_BOXARTS}Golden%20Sun%20%28USA%29.png"


def test_list_github_skips_unresolved_symlinks(monkeypatch):
    use_upstream(
        monkeypatch,
        github_tree_responses(
            image("Advance Wars (USA).png"),
            symlink("Elsewhere (USA).png", "../Named_Snaps/Elsewhere (USA).png"),
            symlink("Loop A (USA).png", "Loop B (USA).png"),
            symlink("Loop B (USA).png", "Loop A (USA).png"),
        ),
    )

    mapping = run(main.list_github(GBA, "Named_Boxarts"))

    assert list(mapping) == ["Advance Wars (USA)"]


def test_get_game_mapping_prefers_custom_host(monkeypatch):
    monkeypatch.setenv("THUMBNAIL_HOSTS", "https://mirror.example.com")
    mirror_boxarts = LIBRETRO_BOXARTS.replace(
        "https://thumbnails.libretro.com", "https://mirror.example.com"
    )
    upstream = use_upstream(
        monkeypatch,
        {mirror_boxarts: FakeResponse(text=directory_listing("Advance Wars (USA).png"))},
    )

    mapping = run(main.get_game_mapping(GBA, "Named_Boxarts"))

    assert mapping["Advance Wars (USA)"].startswith(mirror_boxarts)
    assert [call["url"] for call in upstream.calls] == [mirror_boxarts]


def test_get_game_mapping_prefers_github_over_libretro(monkeypatch):
    responses = github_responses("Advance Wars (USA).png")
    responses[LIBRETRO_BOXARTS] = FakeResponse(
        text=directory_listing("Advance Wars (USA).png")
    )
    upstream = use_upstream(monkeypatch, responses)

    mapping = run(main.get_game_mapping(GBA, "Named_Boxarts"))

    assert mapping["Advance Wars (USA)"].startswith(GITHUB_BOXARTS)
    assert LIBRETRO_BOXARTS not in [call["url"] for call in upstream.calls]


def test_get_game_mapping_falls_back_to_libretro(monkeypatch):
    use_upstream(
        monkeypatch,
        {LIBRETRO_BOXARTS: FakeResponse(text=directory_listing("Advance Wars (USA).png"))},
    )

    mapping = run(main.get_game_mapping(GBA, "Named_Boxarts"))

    assert mapping["Advance Wars (USA)"].startswith(LIBRETRO_BOXARTS)


def test_get_game_mapping_returns_to_github_when_it_recovers(monkeypatch):
    responses = {
        LIBRETRO_BOXARTS: FakeResponse(text=directory_listing("Advance Wars (USA).png"))
    }
    use_upstream(monkeypatch, responses)
    assert run(main.get_game_mapping(GBA, "Named_Boxarts"))["Advance Wars (USA)"].startswith(
        LIBRETRO_BOXARTS
    )

    responses.update(github_responses("Advance Wars (USA).png"))
    assert run(main.get_game_mapping(GBA, "Named_Boxarts"))["Advance Wars (USA)"].startswith(
        GITHUB_BOXARTS
    )


def test_get_game_mapping_tries_listed_libretro_host_once(monkeypatch):
    monkeypatch.setenv("THUMBNAIL_HOSTS", main.LIBRETRO_HOST)
    upstream = use_upstream(monkeypatch, {})

    assert run(main.get_game_mapping(GBA, "Named_Boxarts")) == {}
    assert [call["url"] for call in upstream.calls].count(LIBRETRO_BOXARTS) == 1


def test_github_rate_limit_warns_about_token(monkeypatch, caplog):
    use_upstream(
        monkeypatch,
        {f"{GITHUB_REPO_API}/git/trees/HEAD": FakeResponse(status_code=403)},
    )

    with pytest.raises(main.ThumbnailSourceError):
        run(main.list_github(GBA, "Named_Boxarts"))

    assert "GITHUB_TOKEN" in caplog.text


def test_get_game_mapping_all_sources_down(monkeypatch):
    use_upstream(monkeypatch, {})

    assert run(main.get_game_mapping(GBA, "Named_Boxarts")) == {}


def test_matches_endpoint_text(monkeypatch):
    responses = github_responses(
        "Advance Wars (USA).png", "Golden Sun (USA, Europe).png"
    )
    use_upstream(monkeypatch, responses)

    with TestClient(main.app) as client:
        response = client.post(
            "/matches/GBA/boxart",
            headers={"Content-Type": "text/plain"},
            content="Advance Wars (USA).gba\nGolden Sun (USA).gba\n.hidden\n",
        )

    assert response.status_code == 200
    lines = sorted(response.text.split("\n"))
    assert lines == [
        f"Advance Wars (USA).gba\t{GITHUB_BOXARTS}Advance%20Wars%20%28USA%29.png",
        f"Golden Sun (USA).gba\t{GITHUB_BOXARTS}Golden%20Sun%20%28USA%2C%20Europe%29.png",
    ]


def test_matches_endpoint_symlinked_thumbnail(monkeypatch):
    use_upstream(
        monkeypatch,
        github_tree_responses(
            image("Advance Wars (USA).png"),
            symlink("Advance Wars (USA) (Rev 1).png", "Advance Wars (USA).png"),
        ),
    )

    with TestClient(main.app) as client:
        response = client.post(
            "/matches/GBA/boxart",
            headers={"Content-Type": "text/plain"},
            content="Advance Wars (USA) (Rev 1).gba\n",
        )

    assert response.text == (
        f"Advance Wars (USA) (Rev 1).gba\t{GITHUB_BOXARTS}Advance%20Wars%20%28USA%29.png"
    )


def test_matches_endpoint_no_sources(monkeypatch):
    use_upstream(monkeypatch, {})

    with TestClient(main.app) as client:
        response = client.post(
            "/matches/GBA/boxart",
            headers={"Content-Type": "text/plain"},
            content="Advance Wars (USA).gba\n",
        )

    assert response.status_code == 200
    assert response.text == ""


def test_matches_endpoint_unknown_console():
    with TestClient(main.app) as client:
        response = client.post("/matches/NOPE/boxart", content="Game.zip\n")

    assert response.status_code == 200
    assert response.json()["stats"] == {"total_games": 0, "total_matches": 0}


SNES = "Nintendo - Super Nintendo Entertainment System"
SNES_BOXARTS = (
    "https://thumbnails.libretro.com/"
    "Nintendo%20-%20Super%20Nintendo%20Entertainment%20System/Named_Boxarts/"
)
FINAL_FANTASY_II_BOXARTS = (
    "Final Fantasy II (USA) (Rev 1).png",
    "Final Fantasy II (USA).png",
    "Final Fantasy II (USA, Europe) (Rev 1) (Virtual Console).png",
)
FINAL_FANTASY_BOXARTS = (
    "Final Fantasy II (USA) (Rev 1).png",
    "Final Fantasy II (USA).png",
    "Final Fantasy III (USA) (Rev 1).png",
    "Final Fantasy III (USA).png",
    "Final Fantasy IV (Japan) (Rev 1).png",
    "Final Fantasy IV (Japan).png",
    "Final Fantasy V (Japan).png",
    "Final Fantasy VI (Japan).png",
)
DONKEY_KONG_COUNTRY_BOXARTS = (
    "Donkey Kong Country (Europe) (En,Fr,De) (Rev 1).png",
    "Donkey Kong Country (Europe) (En,Fr,De).png",
    "Donkey Kong Country (USA) (Rev 1).png",
    "Donkey Kong Country (USA) (Rev 2).png",
    "Donkey Kong Country (USA).png",
    "Donkey Kong Country (USA, Europe) (Rev 2) (Virtual Console, Classic Mini, Switch Online).png",
    "Donkey Kong Country - Competition Cartridge (USA).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (Europe) (En,Fr) (Rev 1) (Virtual Console).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (Europe) (En,Fr) (Rev 1).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (Germany) (En,De) (Rev 1) (Virtual Console).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (Germany) (En,De) (Rev 1).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (Germany) (En,De).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (USA) (En,Fr) (Rev 1) (Virtual Console).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (USA) (En,Fr) (Rev 1).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (USA) (En,Fr).png",
    "Donkey Kong Country 2 - Diddy's Kong Quest (USA, Europe) (En,Fr) (Rev 1) (Switch Online).png",
    "Donkey Kong Country 3 - Dixie Kong's Double Trouble! (Europe) (En,Fr,De).png",
    "Donkey Kong Country 3 - Dixie Kong's Double Trouble! (USA) (En,Fr).png",
)


def snes_matches(monkeypatch, boxarts, roms):
    """
    Match roms against a libretro SNES boxart listing.
    """
    use_upstream(monkeypatch, {SNES_BOXARTS: FakeResponse(text=directory_listing(*boxarts))})

    matches, _ = run(main.process_game_list("SFC", "\n".join(roms).encode(), "boxart"))

    return {
        rom: requests.utils.unquote(url.removeprefix(SNES_BOXARTS))
        for rom, url in matches.items()
    }


def test_thumbnail_name():
    assert main.thumbnail_name("Final Fantasy II (USA).sfc") == "Final Fantasy II (USA)"
    assert main.thumbnail_name("Sonic & Knuckles (USA).md") == "Sonic _ Knuckles (USA)"
    assert main.thumbnail_name('a*b/c:d`e"f<g>h?i\\j|k.zip') == "a_b_c_d_e_f_g_h_i_j_k"


def test_short_thumbnail_name():
    assert main.short_thumbnail_name("Final Fantasy II (USA) (Rev 1).sfc") == "Final Fantasy II"
    assert main.short_thumbnail_name("Sonic & Knuckles (USA).md") == "Sonic _ Knuckles"
    assert main.short_thumbnail_name("Final Fantasy II.sfc") is None
    assert main.short_thumbnail_name("(Prototype) Game.sfc") is None


def test_game_tags():
    assert main.game_tags("Game (USA, Europe) (En,Fr) (Rev 1) [!]") == {
        "usa",
        "europe",
        "en",
        "fr",
        "rev 1",
        "!",
    }
    assert main.game_tags("Game") == set()


def test_best_variant_prefers_matching_tags():
    candidates = [name.removesuffix(".png") for name in FINAL_FANTASY_II_BOXARTS]

    assert main.best_variant("Final Fantasy II (USA) (Rev A).sfc", candidates) == (
        "Final Fantasy II (USA)"
    )
    assert main.best_variant("Final Fantasy II (U).sfc", candidates) == (
        "Final Fantasy II (USA)"
    )


def test_best_variant_prefers_region_over_revision():
    candidates = [
        name.removesuffix(".png")
        for name in DONKEY_KONG_COUNTRY_BOXARTS
        if main.scrub_game_name(name.removesuffix(".png")) == "Donkey Kong Country"
    ]

    assert main.best_variant("Donkey Kong Country (USA) (Rev A).sfc", candidates) == (
        "Donkey Kong Country (USA)"
    )
    assert main.best_variant("Donkey Kong Country (Europe).sfc", candidates) == (
        "Donkey Kong Country (Europe) (En,Fr,De)"
    )


def test_best_variant_tie_is_alphabetical():
    assert main.best_variant("Game.zip", ["Game (B)", "Game (A)"]) == "Game (A)"
    assert main.best_variant("Game.zip", ["Game (A)", "Game (B)"]) == "Game (A)"


def test_matches_exact_thumbnail_over_other_variants(monkeypatch):
    matches = snes_matches(
        monkeypatch, FINAL_FANTASY_II_BOXARTS, ["Final Fantasy II (USA).sfc"]
    )

    assert matches == {"Final Fantasy II (USA).sfc": "Final Fantasy II (USA).png"}


def test_matches_exact_thumbnails_for_donkey_kong_country(monkeypatch):
    roms = [
        "Donkey Kong Country 2 - Diddy's Kong Quest (USA) (En,Fr) (Rev 1).sfc",
        "Donkey Kong Country 3 - Dixie Kong's Double Trouble! (USA) (En,Fr).sfc",
        "Donkey Kong Country (USA) (Rev 2).sfc",
    ]

    matches = snes_matches(monkeypatch, DONKEY_KONG_COUNTRY_BOXARTS, roms)

    assert matches == {rom: rom.replace(".sfc", ".png") for rom in roms}


def test_matches_each_variant_of_a_title(monkeypatch):
    roms = ["Final Fantasy II (USA).sfc", "Final Fantasy II (USA) (Rev 1).sfc"]

    matches = snes_matches(monkeypatch, FINAL_FANTASY_II_BOXARTS, roms)

    assert matches == {rom: rom.replace(".sfc", ".png") for rom in roms}


def test_matches_sanitized_thumbnail_name(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["Sonic _ Knuckles (USA).png", "Sonic _ Knuckles (Europe).png"],
        ["Sonic & Knuckles (USA).sfc"],
    )

    assert matches == {"Sonic & Knuckles (USA).sfc": "Sonic _ Knuckles (USA).png"}


def test_matches_short_thumbnail_name_before_variants(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["Final Fantasy II.png", "Final Fantasy II (USA).png"],
        ["Final Fantasy II (USA) (Rev A).sfc"],
    )

    assert matches == {"Final Fantasy II (USA) (Rev A).sfc": "Final Fantasy II.png"}


def test_matches_closest_variant_of_title(monkeypatch):
    matches = snes_matches(
        monkeypatch, DONKEY_KONG_COUNTRY_BOXARTS, ["Donkey Kong Country (USA) (Rev A).sfc"]
    )

    assert matches == {
        "Donkey Kong Country (USA) (Rev A).sfc": "Donkey Kong Country (USA).png"
    }


def test_matches_fuzzy_title_picks_closest_variant(monkeypatch):
    rom = "Donkey Kong Country 2 - Diddys Kong Quest (USA) (En,Fr).sfc"

    matches = snes_matches(monkeypatch, DONKEY_KONG_COUNTRY_BOXARTS, [rom])

    assert matches == {
        rom: "Donkey Kong Country 2 - Diddy's Kong Quest (USA) (En,Fr).png"
    }


def test_matches_arabic_numeral_to_roman_numeral_title(monkeypatch):
    matches = snes_matches(monkeypatch, FINAL_FANTASY_BOXARTS, ["Final Fantasy 2 (USA).sfc"])

    assert matches == {"Final Fantasy 2 (USA).sfc": "Final Fantasy II (USA).png"}


def test_matches_roman_numeral_to_arabic_numeral_title(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["Super Mario World 2 - Yoshi's Island (USA, Asia) (En,Ja).png"],
        ["Super Mario World II - Yoshi's Island (USA).sfc"],
    )

    assert matches == {
        "Super Mario World II - Yoshi's Island (USA).sfc": (
            "Super Mario World 2 - Yoshi's Island (USA, Asia) (En,Ja).png"
        )
    }


def test_matches_missing_sequel_is_not_fuzzy_matched(monkeypatch):
    roms = ["Final Fantasy 7 (USA).sfc", "Final Fantasy (USA).sfc"]

    assert snes_matches(monkeypatch, FINAL_FANTASY_BOXARTS, roms) == {}


def test_matches_missing_numbered_sequel_is_not_fuzzy_matched(monkeypatch):
    roms = ["Donkey Kong Country 4 - Diddys Kong Quest (USA).sfc"]

    assert snes_matches(monkeypatch, DONKEY_KONG_COUNTRY_BOXARTS, roms) == {}


def test_matches_claimed_title_is_not_fuzzy_matched(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["Mega Man X (USA).png"],
        ["Mega Man X (USA).sfc", "Mega Man X9 (USA).sfc"],
    )

    assert matches == {"Mega Man X (USA).sfc": "Mega Man X (USA).png"}


def test_matches_title_with_ampersand_variant(monkeypatch):
    rom = "Barbie - Jet, Set & Style! (USA) (En,Fr) (Rev 1) (NDSi Enhanced).sfc"

    matches = snes_matches(
        monkeypatch,
        [
            "Barbie - Jet, Set _ Style! (Europe) (En,Fr,Nl) (NDSi Enhanced).png",
            "Barbie - Jet, Set _ Style! (USA) (En,Fr) (NDSi Enhanced).png",
        ],
        ["Barbie - Jet, Set & Style! (USA) (En,Fr) (NDSi Enhanced).sfc", rom],
    )

    assert matches[rom] == "Barbie - Jet, Set _ Style! (USA) (En,Fr) (NDSi Enhanced).png"


def test_matches_lock_on_variant_to_its_own_title(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        [
            "Sonic _ Knuckles (World).png",
            "Sonic _ Knuckles + Sonic The Hedgehog (USA).png",
        ],
        ["Sonic & Knuckles (World).sfc", "Sonic & Knuckles (World) (Lock-on).bin"],
    )

    assert matches["Sonic & Knuckles (World) (Lock-on).bin"] == "Sonic _ Knuckles (World).png"


def test_matches_romm_duplicate_suffix(monkeypatch):
    matches = snes_matches(
        monkeypatch, ["Mega Man X4 (USA).png"], ["Mega Man X4 (USA).1.chd"]
    )

    assert matches == {"Mega Man X4 (USA).1.chd": "Mega Man X4 (USA).png"}


def test_matches_title_ignoring_case_and_punctuation(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["WipEout 3 (USA) (Demo).png", "Wipeout 3 (USA).png", "Cyber Core (USA).png"],
        ["WipEout 3 (USA).chd", "Cyber-Core (USA).pce"],
    )

    assert matches == {
        "WipEout 3 (USA).chd": "Wipeout 3 (USA).png",
        "Cyber-Core (USA).pce": "Cyber Core (USA).png",
    }


def test_matches_ignores_non_rom_files(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["Final Fantasy II (USA).png"],
        ["map.txt", "Final Fantasy II (USA).sfc.disabled", "Final Fantasy II (USA).sfc"],
    )

    assert matches == {"Final Fantasy II (USA).sfc": "Final Fantasy II (USA).png"}


def test_is_alternate_title():
    assert main.is_alternate_title(
        "Tennis Ace", "Tennis Ace _ Super Tennis"
    )
    assert main.is_alternate_title(
        "Davis Cup World Tour", "Davis Cup Tennis ~ Davis Cup World Tour"
    )
    assert main.is_alternate_title(
        "F-16 Fighter", "F-16 Fighting Falcon _ F-16 Fighter _ F16 Falcon Fighter"
    )
    assert not main.is_alternate_title("Sonic", "Sonic _ Knuckles")
    assert not main.is_alternate_title("Pro Wrestling", "Zen-Nihon Pro Wrestling Jet")
    assert not main.is_alternate_title("Pokemon", "Pokemon - Evolved Version")
    assert not main.is_alternate_title(
        "Relay Station", "Welcome to Animal Crossing - Wild World - Relay Station"
    )


def test_is_fuzzy_candidate():
    assert main.is_fuzzy_candidate("Gunpey")
    assert not main.is_fuzzy_candidate("R")
    assert not main.is_fuzzy_candidate("Es")
    assert not main.is_fuzzy_candidate("Y.s")


def test_matches_short_title_only_exactly(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["R (Japan).png", "Es (Japan) (Disc 1).png"],
        ["R (Japan).chd", "GameShark CDX (USA) (Unl) (v3.4).chd", "Toys R Us Demo Disc (USA).chd"],
    )

    assert matches == {"R (Japan).chd": "R (Japan).png"}


def test_matches_contained_title_is_not_fuzzy_matched(monkeypatch):
    roms = [
        "Super Key (World) (v4.0) (Unl).nds",
        "Zen-Nihon Pro Wrestling Jet (Japan) (SGB Enhanced).gb",
        "Pokemon - Evolved Version (USA, Europe).gba",
        "Aero the Acro-Bat (USA).gba",
        "Pac-Man World (USA) (Demo).chd",
        "Official U.S. PlayStation Magazine Demo Disc 11 (USA).chd",
    ]

    matches = snes_matches(
        monkeypatch,
        [
            "Super Monkey Ball DS (Japan).png",
            "Pro Wrestling (Japan).png",
            "Pokemon (USA).png",
            "Aero the Acro-Bat - Rascal Rival Revenge (USA).png",
            "Pac-Man World 20th Anniversary (Europe).png",
            "XI [sai] (Japan) (En,Ja).png",
        ],
        roms,
    )

    assert matches == {}


def test_matches_alternate_title(monkeypatch):
    matches = snes_matches(
        monkeypatch,
        ["World Soccer _ Great Soccer _ Super Futebol (World).png"],
        ["World Soccer (World).sms"],
    )

    assert matches == {
        "World Soccer (World).sms": "World Soccer _ Great Soccer _ Super Futebol (World).png"
    }


def test_console_systems():
    assert main.console_systems("SFC") == ["Nintendo - Super Nintendo Entertainment System"]
    assert main.console_systems("WSC") == ["Bandai - WonderSwan Color", "Bandai - WonderSwan"]
    assert main.console_systems("EASYRPG") == []
    assert main.console_systems("NOPE") == []


def test_extension_system():
    systems = main.console_systems("GPGX")
    assert main.extension_system("Sonic The Hedgehog (USA).sms", systems) == (
        "Sega - Master System - Mark III"
    )
    assert main.extension_system("Sonic The Hedgehog (USA).GG", systems) == "Sega - Game Gear"
    assert main.extension_system("Sonic The Hedgehog (USA).bin", systems) is None
    assert main.extension_system("Sonic The Hedgehog (USA).gb", systems) is None
    assert main.extension_system("Sonic The Hedgehog (USA).sms", ["Sega - Game Gear"]) is None


def multi_system_matches(monkeypatch, console, listings, roms):
    """
    Match roms against per-system listings, returning "system/name" for each match.
    """

    async def fake_mapping(system, image_folder):
        return {name: f"{system}/{name}" for name in listings.get(system, [])}

    monkeypatch.setattr(main, "get_game_mapping", fake_mapping)
    matches, _ = run(main.process_game_list(console, "\n".join(roms).encode(), "boxart"))
    return matches


def test_matches_prefers_extension_system(monkeypatch):
    listings = {
        "Sega - Mega Drive - Genesis": ["Sonic The Hedgehog (USA, Europe)"],
        "Sega - Master System - Mark III": ["Sonic The Hedgehog (USA, Europe, Brazil)"],
        "Sega - Game Gear": ["Sonic The Hedgehog (USA, Europe, Brazil)"],
    }
    roms = [
        "Sonic The Hedgehog (USA, Europe).md",
        "Sonic The Hedgehog (USA, Europe, Brazil).sms",
        "Sonic The Hedgehog (USA, Europe, Brazil).gg",
        "Sonic The Hedgehog (USA).bin",
    ]

    assert multi_system_matches(monkeypatch, "GPGX", listings, roms) == {
        "Sonic The Hedgehog (USA, Europe).md": (
            "Sega - Mega Drive - Genesis/Sonic The Hedgehog (USA, Europe)"
        ),
        "Sonic The Hedgehog (USA, Europe, Brazil).sms": (
            "Sega - Master System - Mark III/Sonic The Hedgehog (USA, Europe, Brazil)"
        ),
        "Sonic The Hedgehog (USA, Europe, Brazil).gg": (
            "Sega - Game Gear/Sonic The Hedgehog (USA, Europe, Brazil)"
        ),
        "Sonic The Hedgehog (USA).bin": (
            "Sega - Mega Drive - Genesis/Sonic The Hedgehog (USA, Europe)"
        ),
    }


def test_matches_falls_back_to_other_systems(monkeypatch):
    listings = {
        "Bandai - WonderSwan Color": ["Final Fantasy (Japan)"],
        "Bandai - WonderSwan": ["Gunpey (Japan)"],
    }
    roms = ["Gunpey (Japan).wsc", "Final Fantasy (Japan).ws"]

    assert multi_system_matches(monkeypatch, "WSC", listings, roms) == {
        "Gunpey (Japan).wsc": "Bandai - WonderSwan/Gunpey (Japan)",
        "Final Fantasy (Japan).ws": "Bandai - WonderSwan Color/Final Fantasy (Japan)",
    }


def test_matches_extension_system_before_other_systems(monkeypatch):
    listings = {
        "Sega - Mega Drive - Genesis": [
            "Shadow Dancer - The Secret of Shinobi (Europe)",
            "Shikinjou (Japan)",
        ],
        "Sega - Master System - Mark III": [
            "Shadow Dancer - The Secret of Shinobi _ Shadow Dancer (Europe, Brazil) (En)",
        ],
        "Sega - Game Gear": ["Shikinjou (Japan) (En)"],
    }
    roms = [
        "Shadow Dancer - The Secret of Shinobi (Europe, Brazil) (En).sms",
        "Shikinjou (Japan).gg",
    ]

    assert multi_system_matches(monkeypatch, "GPGX", listings, roms) == {
        "Shadow Dancer - The Secret of Shinobi (Europe, Brazil) (En).sms": (
            "Sega - Master System - Mark III/"
            "Shadow Dancer - The Secret of Shinobi _ Shadow Dancer (Europe, Brazil) (En)"
        ),
        "Shikinjou (Japan).gg": "Sega - Game Gear/Shikinjou (Japan) (En)",
    }


FBNEO_DAT = '''clrmamepro (
	name "FBNeo - Arcade Games"
)

game (
	name "'88 Games"
	releaseyear "1988"
	rom ( name 88games.zip size 758474 crc C1544E79 )
)

game (
	name "64th. Street: A Detective Story (World)"
	rom ( name 64street.zip size 1 crc 00000000 )
)

game (
	name "Sengoku 2 / Sengoku Denshou 2"
	rom ( name sengoku2.zip size 1 crc 00000000 )
)
'''


def test_parse_dat():
    assert main.parse_dat(FBNEO_DAT) == {
        "88games": "'88 Games",
        "64street": "64th. Street: A Detective Story (World)",
        "sengoku2": "Sengoku 2 / Sengoku Denshou 2",
    }


def test_list_fbneo_dat(monkeypatch):
    use_upstream(monkeypatch, {main.FBNEO_DAT_URL: FakeResponse(text=FBNEO_DAT)})

    assert run(main.list_fbneo_dat())["88games"] == "'88 Games"


def test_get_dat_titles_failure_is_not_cached(monkeypatch):
    upstream = use_upstream(monkeypatch, {})

    assert run(main.get_dat_titles()) == {}
    assert run(main.get_dat_titles()) == {}
    assert len(upstream.calls) == 2


def test_is_short_name():
    assert main.is_short_name("sf2.zip")
    assert main.is_short_name("sengoku2.zip")
    assert not main.is_short_name("Metal Slug (NGM-2010).zip")
    assert not main.is_short_name("Street Fighter II.zip")


def test_matches_arcade_short_names_through_dat(monkeypatch):
    use_upstream(monkeypatch, {main.FBNEO_DAT_URL: FakeResponse(text=FBNEO_DAT)})
    listings = {
        "FBNeo - Arcade Games": [
            "'88 Games",
            "64th. Street - A Detective Story (World)",
            "Sengoku (NGH-017)(US)",
            "Metal Slug - Super Vehicle-001",
        ]
    }
    roms = [
        "88games.zip",
        "64street.zip",
        "sengoku2.zip",
        "notindat.zip",
        "Metal Slug - Super Vehicle-001 (NGM-2010).zip",
    ]

    async def fake_mapping(system, image_folder):
        return {name: f"{system}/{name}" for name in listings.get(system, [])}

    monkeypatch.setattr(main, "get_game_mapping", fake_mapping)
    matches, games = run(main.process_game_list("FBN", "\n".join(roms).encode(), "boxart"))

    assert matches == {
        "88games.zip": "FBNeo - Arcade Games/'88 Games",
        "64street.zip": "FBNeo - Arcade Games/64th. Street - A Detective Story (World)",
        "Metal Slug - Super Vehicle-001 (NGM-2010).zip": (
            "FBNeo - Arcade Games/Metal Slug - Super Vehicle-001"
        ),
    }
    assert games == roms
