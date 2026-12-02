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
    "Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/"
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
        f"{GITHUB_REPO_API}/git/trees/master": FakeResponse(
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


def test_scrub_game_name():
    assert main.scrub_game_name("Advance Wars (USA).gba") == "Advance Wars"
    assert main.scrub_game_name("Megaman Zero [!] (Europe).zip") == "Mega Man Zero"


def test_github_repo_name():
    assert main.github_repo_name(GBA) == GBA_REPO
    assert main.github_repo_name("DOS") == "DOS"


def test_thumbnail_hosts_default():
    assert main.thumbnail_hosts() == ["https://thumbnails.libretro.com"]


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

    assert mapping == {"Advance Wars": f"{LIBRETRO_BOXARTS}Advance%20Wars%20%28USA%29.png"}


def test_list_libretro_layout_host_failure_is_not_cached(monkeypatch):
    upstream = use_upstream(monkeypatch, {})

    for _ in range(2):
        with pytest.raises(main.ThumbnailSourceError):
            run(main.list_libretro_layout_host(main.LIBRETRO_HOST, GBA, "Named_Boxarts"))

    assert len(upstream.calls) == 2


def test_list_github(monkeypatch):
    upstream = use_upstream(monkeypatch, github_responses("Advance Wars (USA).png"))

    mapping = run(main.list_github(GBA, "Named_Boxarts"))

    assert mapping == {"Advance Wars": f"{GITHUB_BOXARTS}Advance%20Wars%20%28USA%29.png"}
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

    assert mapping["Advance Wars"].startswith(mirror_boxarts)
    assert [call["url"] for call in upstream.calls] == [mirror_boxarts]


def test_get_game_mapping_prefers_libretro_over_github(monkeypatch):
    responses = github_responses("Advance Wars (USA).png")
    responses[LIBRETRO_BOXARTS] = FakeResponse(
        text=directory_listing("Advance Wars (USA).png")
    )
    use_upstream(monkeypatch, responses)

    mapping = run(main.get_game_mapping(GBA, "Named_Boxarts"))

    assert mapping["Advance Wars"].startswith(LIBRETRO_BOXARTS)


def test_get_game_mapping_falls_back_to_github(monkeypatch):
    responses = github_responses("Advance Wars (USA).png")
    responses[LIBRETRO_BOXARTS] = requests.ConnectionError("down")
    use_upstream(monkeypatch, responses)

    mapping = run(main.get_game_mapping(GBA, "Named_Boxarts"))

    assert mapping["Advance Wars"].startswith(GITHUB_BOXARTS)


def test_get_game_mapping_returns_to_libretro_when_it_recovers(monkeypatch):
    responses = github_responses("Advance Wars (USA).png")
    use_upstream(monkeypatch, responses)
    assert run(main.get_game_mapping(GBA, "Named_Boxarts"))["Advance Wars"].startswith(
        GITHUB_BOXARTS
    )

    responses[LIBRETRO_BOXARTS] = FakeResponse(
        text=directory_listing("Advance Wars (USA).png")
    )
    assert run(main.get_game_mapping(GBA, "Named_Boxarts"))["Advance Wars"].startswith(
        LIBRETRO_BOXARTS
    )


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
