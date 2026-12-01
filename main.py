"""
This is a simple API that takes a list of games and returns a list of matches.

The list of games is sent in the body of the request.

The console is sent in the url of the request.

The response is a json object with the console and the list of matches.
"""

import asyncio
import functools
import json
import logging
import os
import posixpath
import re
import typing
import urllib.parse
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import requests
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi_cache import FastAPICache
from fastapi_cache.backends.inmemory import InMemoryBackend
from fastapi_cache.decorator import cache
from thefuzz import fuzz, process

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger(__name__)

MIN_MATCH_SCORE = 90

# thumbnails.libretro.com stopped serving images in November 2026, so the
# listings and images come from the libretro-thumbnails GitHub repositories.
# Each system is a repo named after the system with spaces as underscores.
GITHUB_API_URL = "https://api.github.com"
GITHUB_RAW_URL = "https://raw.githubusercontent.com"
THUMBNAILS_ORG = "libretro-thumbnails"
GIT_SYMLINK_MODE = "120000"


rom_mapping = {
    "PUAE": "Commodore - Amiga",
    "AMIGA": "Commodore - Amiga",
    "FBN": "FBNeo - Arcade Games",
    "CPC": "Amstrad - CPC",
    "ATARI": "Atari - 2600",
    "FIFTYTWOHUNDRED": "Atari - 5200",
    "LYNX": "Atari - Lynx",
    "COLECO": "Coleco - ColecoVision",
    "C64": "Commodore - 64",
    "COMMODORE": "Commodore - 64",
    "DOS": "DOS",
    "DOOM": "DOOM",
    "EASYRPG": "",
    "FDS": "Nintendo - Family Computer Disk System",
    "GW": "",
    "GB": "Nintendo - Game Boy",
    "GBA": "Nintendo - Game Boy Advance",
    "MGBA": "Nintendo - Game Boy Advance",
    "GBC": "Nintendo - Game Boy Color",
    "INTELLIVISION": "Mattel - Intellivision",
    "MEGADUCK": "",
    "MSX": "Microsoft - MSX",
    "NEOCD": "SNK - Neo Geo CD",
    "NGPC": "SNK - Neo Geo Pocket Color",
    "NEOGEO": "SNK - Neo Geo",
    "N64": "Nintendo - Nintendo 64",
    "NDS": "Nintendo - Nintendo DS",
    "FC": "Nintendo - Nintendo Entertainment System",
    "ODYSSEY": "Magnavox - Odyssey2",
    "OPENBOR": "",
    "P8": "",
    "PICO": "",
    "PKM": "Nintendo - Pokemon Mini",
    "QUAKE": "Quake",
    "SCUMMVM": "ScummVM",
    "THIRTYTWOX": "Sega - 32X",
    "DC": "Sega - Dreamcast",
    "GG": "Sega - Game Gear",
    "MD": "Sega - Mega Drive - Genesis",
    "SMS": "Sega - Master System - Mark III",
    "SATURN": "Sega - Saturn",
    "PS": "Sony - PlayStation",
    "PSP": "Sony - PlayStation Portable",
    "SGB": "",
    "SGFX": "NEC - PC Engine SuperGrafx",
    "SFC": "Nintendo - Super Nintendo Entertainment System",
    "SUPA": "Nintendo - Super Nintendo Entertainment System",
    "TIC": "TIC-80",
    "FFMPEG": "",
    "PCE": "NEC - PC Engine - TurboGrafx 16",
    "VIC20": "Commodore - VIC-20",
    "VB": "Nintendo - Virtual Boy",
    "SUPERVISION": "Watara - Supervision",
    "WSC": "Bandai - WonderSwan Color",
    "X68000": "Sharp - X68000",
}

common_renames = {
    "Megaman": "Mega Man",
}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """
    Initialize the cache.
    """
    FastAPICache.init(InMemoryBackend())
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/")
def handle_index():
    """
    Handle the index page.
    """
    return {"Hello": "World"}


class PrettyJSONResponse(Response):
    """
    A response that renders json with indents.
    """

    media_type = "application/json"

    def render(self, content: typing.Any) -> bytes:
        """
        Render the json with indents.
        """
        return json.dumps(
            content,
            ensure_ascii=False,
            allow_nan=False,
            indent=4,
            separators=(", ", ": "),
        ).encode("utf-8")


@app.post("/matches/{console}/{image_type}")
async def handle_rom_list(console: str, image_type: str, request: Request):
    """
    Handle the rom list page.
    """
    body = await request.body()

    try:
        matches, games = await process_game_list(console, body, image_type)
    except ThumbnailSourceError as e:
        logger.error("thumbnail source unavailable", extra={"error": str(e)})
        raise HTTPException(status_code=502, detail=str(e)) from e

    if request.headers.get("content-type") == "text/plain":
        output = [f"{game}\t{matches[game]}" for game in matches]
        return Response("\n".join(output), media_type="text/plain")

    return PrettyJSONResponse(
        {
            "data": {
                "console": console,
                "matches": matches,
            },
            "stats": {
                "total_games": len(games),
                "total_matches": len(matches.keys()),
            },
        }
    )


def scrub_game_name(game_name: str) -> str:
    """
    Scrub the game name.
    """
    game_name = re.sub(r"\.\w+$", "", game_name)

    # remove the contents inside of parenthesis or brackets
    game_name = re.sub(r"\s*\([^)]*\)", "", game_name)
    game_name = re.sub(r"\s*\[[^\]]*\]", "", game_name)

    for old_name, new_name in common_renames.items():
        game_name = game_name.replace(old_name, new_name)

    return game_name.strip()


class ThumbnailSourceError(Exception):
    """
    The thumbnail listing could not be fetched.
    """


def thumbnail_repo(mapped_console: str) -> str:
    """
    Get the libretro-thumbnails repository name for a console.
    """
    return mapped_console.replace(" ", "_")


def raw_url(repo: str, path: str) -> str:
    """
    Get the raw download url for a file in a libretro-thumbnails repository.
    """
    return f"{GITHUB_RAW_URL}/{THUMBNAILS_ORG}/{repo}/HEAD/{urllib.parse.quote(path)}"


def github_headers() -> dict[str, str]:
    """
    Get the headers for GitHub API requests.

    Unauthenticated requests are limited to 60 an hour, so a GITHUB_TOKEN
    can be set to raise the limit.
    """
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# cache for 1 day. Failures raise instead of returning, so they aren't cached.
@cache(expire=60 * 60 * 24)
def get_games_from_libretro(repo: str, image_folder: str) -> dict[str, list]:
    """
    Get the games from the libretro-thumbnails repository.

    Maps each scrubbed game name to [file name, is symlink].
    """
    url = f"{GITHUB_API_URL}/repos/{THUMBNAILS_ORG}/{repo}/git/trees/HEAD:{image_folder}"
    logger.info("getting games from libretro", extra={"url": url})
    try:
        response = requests.get(url, headers=github_headers(), timeout=30)
    except requests.RequestException as e:
        raise ThumbnailSourceError(f"could not list {repo}/{image_folder}: {e}") from e

    if response.status_code == 404:
        logger.warning("no thumbnail folder", extra={"url": url})
        return {}
    if response.status_code != 200:
        raise ThumbnailSourceError(
            f"could not list {repo}/{image_folder}: HTTP {response.status_code}"
        )

    data = response.json()
    if data.get("truncated"):
        logger.warning("thumbnail listing truncated", extra={"url": url})

    game_mapping = {}
    for entry in data.get("tree", []):
        path = entry.get("path", "")
        if entry.get("type") != "blob" or not path.endswith(".png"):
            continue

        is_symlink = entry.get("mode") == GIT_SYMLINK_MODE
        name = scrub_game_name(path)
        # prefer real images over symlinks when names collide
        existing = game_mapping.get(name)
        if existing and is_symlink and not existing[1]:
            continue
        game_mapping[name] = [path, is_symlink]

    return game_mapping


def image_url(repo: str, image_folder: str, file_name: str, is_symlink: bool) -> str:
    """
    Get the download url for an image.

    GitHub serves a symlink's target path rather than the image it points
    to, so symlinks are resolved first.
    """
    path = f"{image_folder}/{file_name}"
    if not is_symlink:
        return raw_url(repo, path)

    return resolve_symlink(repo, path)


@functools.lru_cache(maxsize=4096)
def resolve_symlink(repo: str, path: str) -> str:
    """
    Get the download url of the file a symlink in the repository points to.
    """
    url = raw_url(repo, path)
    try:
        response = requests.get(url, timeout=10)
    except requests.RequestException as e:
        raise ThumbnailSourceError(f"could not resolve {repo}/{path}: {e}") from e
    if response.status_code != 200:
        raise ThumbnailSourceError(
            f"could not resolve {repo}/{path}: HTTP {response.status_code}"
        )

    target = posixpath.normpath(
        posixpath.join(posixpath.dirname(path), response.text.strip())
    )
    if target.startswith("../"):
        raise ThumbnailSourceError(f"symlink {repo}/{path} points outside the repo")

    return raw_url(repo, target)


async def process_game_list(
    console: str, body: bytes, image_type: str
) -> dict[str, str]:
    """
    Process the game list.
    """
    games = [game.strip() for game in body.decode("utf-8").split("\n") if game.strip()]
    games = [game for game in games if not game.startswith(".")]
    games = [game for game in games if game != "neogeo.zip"]

    mapped_console = rom_mapping.get(console, None)
    if not mapped_console:
        logger.warning("no mapped console found", extra={"console": console})
        return {}, {}

    image_folders = {
        "boxart": "Named_Boxarts",
        "snap": "Named_Snaps",
        "title": "Named_Titles",
    }
    image_folder = image_folders.get(image_type, None)
    if not image_folder:
        logger.warning("no image folder found", extra={"image_type": image_type})
        return {}, {}

    repo = thumbnail_repo(mapped_console)

    game_mapping = await get_games_from_libretro(repo, image_folder)
    if len(game_mapping) == 0:
        logger.warning("no games found", extra={"console": console})
        return {}, {}

    matches = {}

    fuzzers = [
        fuzz.ratio,
        fuzz.token_sort_ratio,
        fuzz.token_set_ratio,
        fuzz.partial_ratio,
        fuzz.partial_token_sort_ratio,
    ]

    exact_matches = []
    all_games = games.copy()
    for game in games:
        scrubbed_game = scrub_game_name(game)
        exact_match = game_mapping.get(scrubbed_game, None)
        if exact_match:
            matches[game] = exact_match
            del game_mapping[scrubbed_game]
            exact_matches.append(game)

    for exact_match in exact_matches:
        games.remove(exact_match)

    game_names = list(game_mapping.keys())
    for game in games:
        scrubbed_game = scrub_game_name(game)

        best_match = None
        for fuzzer in fuzzers:
            best_match = process.extractOne(scrubbed_game, game_names, scorer=fuzzer)

            if best_match[1] < MIN_MATCH_SCORE:
                logger.warning(
                    "score too low",
                    extra={
                        "game": game,
                        "scrubbed_game": scrubbed_game,
                        "score": best_match[1],
                        "best_match": best_match[0],
                    },
                )
                continue

            break

        if not best_match:
            logger.warning(
                "no match found",
                extra={
                    "game": game,
                    "scrubbed_game": scrubbed_game,
                },
            )
            continue

        if best_match[1] < MIN_MATCH_SCORE:
            logger.warning(
                "score too low, no match found",
                extra={
                    "game": game,
                    "scrubbed_game": scrubbed_game,
                    "score": best_match[1],
                    "best_match": best_match[0],
                },
            )
            continue

        matches[game] = game_mapping[best_match[0]]

    for game, (file_name, is_symlink) in matches.items():
        matches[game] = await asyncio.to_thread(
            image_url, repo, image_folder, file_name, is_symlink
        )

    return matches, all_games
