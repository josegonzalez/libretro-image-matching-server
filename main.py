"""
This is a simple API that takes a list of games and returns a list of matches.

The list of games is sent in the body of the request.

The console is sent in the url of the request.

The response is a json object with the console and the list of matches.
"""

import hashlib
import json
import logging
import os
import re
import typing
import urllib.parse
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, Request, Response
from fastapi_cache import FastAPICache
from fastapi_cache.backends.inmemory import InMemoryBackend
from fastapi_cache.decorator import cache
from thefuzz import fuzz, process

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger(__name__)

MIN_MATCH_SCORE = 90

CACHE_EXPIRE_SECONDS = 60 * 60 * 24
REQUEST_TIMEOUT_SECONDS = 10

LIBRETRO_HOST = "https://thumbnails.libretro.com"
GITHUB_API_URL = "https://api.github.com"
GITHUB_RAW_URL = "https://raw.githubusercontent.com"
GITHUB_ORG = "libretro-thumbnails"
# the default branch of each repository, as some use "master" and others "main"
GITHUB_BRANCH = "HEAD"
# the git tree mode of a symlink. raw.githubusercontent.com serves a symlink's
# contents, which is only the name of the file it points to.
GIT_SYMLINK_MODE = "120000"

IMAGE_FOLDERS = {
    "boxart": "Named_Boxarts",
    "snap": "Named_Snaps",
    "title": "Named_Titles",
}


GAME_BOY = "Nintendo - Game Boy"
GAME_BOY_COLOR = "Nintendo - Game Boy Color"
MEGA_DRIVE = "Sega - Mega Drive - Genesis"
MASTER_SYSTEM = "Sega - Master System - Mark III"
GAME_GEAR = "Sega - Game Gear"
SG_1000 = "Sega - SG-1000"
SEGA_CD = "Sega - Mega-CD - Sega CD"
WONDERSWAN = "Bandai - WonderSwan"
WONDERSWAN_COLOR = "Bandai - WonderSwan Color"
NEO_GEO_POCKET = "SNK - Neo Geo Pocket"
NEO_GEO_POCKET_COLOR = "SNK - Neo Geo Pocket Color"
ATARI_8_BIT = "Atari - 8-bit Family"
ATARI_5200 = "Atari - 5200"

# rom folder tags to libretro thumbnail systems. a tag whose emulator runs more
# than one system maps to a list of systems, which are listed together.
rom_mapping: dict[str, typing.Union[str, list[str]]] = {
    "PUAE": "Commodore - Amiga",
    "AMIGA": "Commodore - Amiga",
    "FBN": "FBNeo - Arcade Games",
    "CPC": "Amstrad - CPC",
    "ATARI": "Atari - 2600",
    "A2600": "Atari - 2600",
    "FIFTYTWOHUNDRED": ATARI_5200,
    "A5200": ATARI_5200,
    "A7800": "Atari - 7800",
    "A800": [ATARI_8_BIT, ATARI_5200],
    "JAGUAR": "Atari - Jaguar",
    "LYNX": "Atari - Lynx",
    "COLECO": "Coleco - ColecoVision",
    "C64": "Commodore - 64",
    "COMMODORE": "Commodore - 64",
    "PET": "Commodore - PET",
    "PLUS4": "Commodore - Plus-4",
    "VIC": "Commodore - VIC-20",
    "VIC20": "Commodore - VIC-20",
    "DOS": "DOS",
    "DOOM": "DOOM",
    "PRBOOM": "DOOM",
    "EASYRPG": "",
    "FDS": "Nintendo - Family Computer Disk System",
    "GW": "Handheld Electronic Game",
    "GB": GAME_BOY,
    "GBA": "Nintendo - Game Boy Advance",
    "MGBA": "Nintendo - Game Boy Advance",
    "GBC": GAME_BOY_COLOR,
    "SGB": [GAME_BOY, GAME_BOY_COLOR],
    "INTELLIVISION": "Mattel - Intellivision",
    "INTV": "Mattel - Intellivision",
    "MEGADUCK": "",
    "MSX": "Microsoft - MSX",
    "NEOCD": "SNK - Neo Geo CD",
    "NGP": NEO_GEO_POCKET,
    "NGPC": [NEO_GEO_POCKET_COLOR, NEO_GEO_POCKET],
    "NEOGEO": "SNK - Neo Geo",
    "N64": "Nintendo - Nintendo 64",
    "NDS": "Nintendo - Nintendo DS",
    "DSP": "Nintendo - Nintendo DS",
    "FC": "Nintendo - Nintendo Entertainment System",
    "ODYSSEY": "Magnavox - Odyssey2",
    "O2": "Magnavox - Odyssey2",
    "OPENBOR": "",
    "P8": "",
    "PICO": "",
    "PKM": "Nintendo - Pokemon Mini",
    "QUAKE": "Quake",
    "SCUMMVM": "ScummVM",
    "SCUMMVMSA": "ScummVM",
    "THIRTYTWOX": "Sega - 32X",
    "32X": "Sega - 32X",
    "DC": "Sega - Dreamcast",
    "DC-DEADCAST": "Sega - Dreamcast",
    "GG": GAME_GEAR,
    "MD": MEGA_DRIVE,
    "SMSU": MEGA_DRIVE,
    "GPGX": [MEGA_DRIVE, MASTER_SYSTEM, GAME_GEAR, SG_1000, SEGA_CD],
    "SMS": MASTER_SYSTEM,
    "SG1000": SG_1000,
    "SEGACD": SEGA_CD,
    "SATURN": "Sega - Saturn",
    "SS": "Sega - Saturn",
    "PS": "Sony - PlayStation",
    "SWAN": "Sony - PlayStation",
    "PS-DEADSTATION-1": "Sony - PlayStation",
    "PSP": "Sony - PlayStation Portable",
    "PSP-DEADSTATION-PORTABLE": "Sony - PlayStation Portable",
    "SGFX": "NEC - PC Engine SuperGrafx",
    "SGX": "NEC - PC Engine SuperGrafx",
    "SUPERGRAFX": "NEC - PC Engine SuperGrafx",
    "SFC": "Nintendo - Super Nintendo Entertainment System",
    "SUPA": "Nintendo - Super Nintendo Entertainment System",
    "TIC": "TIC-80",
    "FFMPEG": "",
    "PCE": "NEC - PC Engine - TurboGrafx 16",
    "VB": "Nintendo - Virtual Boy",
    "SUPERVISION": "Watara - Supervision",
    "WSC": [WONDERSWAN_COLOR, WONDERSWAN],
    "X68000": "Sharp - X68000",
    "3DO": "The 3DO Company - 3DO",
    "VECTREX": "GCE - Vectrex",
    "WASM": "WASM-4",
    "ARDENS": "Arduboy Inc - Arduboy",
}

# the system a file extension belongs to, used to prefer that system's
# thumbnails when a tag maps to several systems
EXTENSION_SYSTEMS = {
    ".md": MEGA_DRIVE,
    ".gen": MEGA_DRIVE,
    ".smd": MEGA_DRIVE,
    ".sms": MASTER_SYSTEM,
    ".gg": GAME_GEAR,
    ".sg": SG_1000,
    ".chd": SEGA_CD,
    ".cue": SEGA_CD,
    ".iso": SEGA_CD,
    ".ws": WONDERSWAN,
    ".wsc": WONDERSWAN_COLOR,
    ".ngp": NEO_GEO_POCKET,
    ".ngc": NEO_GEO_POCKET_COLOR,
    ".a52": ATARI_5200,
    ".atr": ATARI_8_BIT,
    ".atx": ATARI_8_BIT,
    ".xex": ATARI_8_BIT,
    ".xfd": ATARI_8_BIT,
    ".car": ATARI_8_BIT,
    ".cas": ATARI_8_BIT,
    ".gb": GAME_BOY,
    ".gbc": GAME_BOY_COLOR,
}

common_renames = {
    "Megaman": "Mega Man",
}

# characters RetroArch replaces with an underscore in thumbnail filenames
THUMBNAIL_SANITIZED_CHARS = re.compile(r'[&*/:`"<>?\\|]')

# standalone uppercase roman numerals from 1 to 39. hyphenated words such as
# X-Men are not numerals.
ROMAN_NUMERAL = re.compile(r"(?<![\w-])X{0,3}(?:IX|IV|V?I{0,3})(?![\w-])")
ROMAN_VALUES = {"I": 1, "V": 5, "X": 10}

# standalone arabic numbers, such as the 2 in "Donkey Kong Country 2"
TITLE_NUMBER = re.compile(r"(?<![\w-])\d+(?![\w-])")

# a rom file extension, along with the ".1" romm adds to duplicate files such as
# "Mega Man X4 (USA).1.chd"
ROM_EXTENSION = re.compile(r"(?:(?<=\))\.\d+)?\.\w+$")

# separators between the alternate names of a game, such as
# "Tennis Ace _ Super Tennis" or "Davis Cup Tennis ~ Davis Cup World Tour"
ALTERNATE_TITLE_SEPARATOR = re.compile(r"\s+[_~/]\s+")

# titles shorter than this many letters and digits are not fuzzy matched, as
# they are contained in too many other titles
MIN_FUZZY_TITLE_LENGTH = 4

# the FinalBurn Neo dat, which maps the short names of arcade rom sets such as
# "sf2.zip" to the full titles thumbnails are named after
FBNEO_DAT_URL = (
    "https://raw.githubusercontent.com/libretro/libretro-database/master/"
    "metadat/fbneo-split/FBNeo%20-%20Arcade%20Games.dat"
)

# tags whose roms are arcade rom sets named by their short name
DAT_CONSOLES = {"FBN"}

DAT_GAME = re.compile(r"^game \($(.*?)^\)", re.MULTILINE | re.DOTALL)
DAT_GAME_NAME = re.compile(r'^\s*name "((?:[^"\\]|\\.)*)"', re.MULTILINE)
DAT_ROM_NAME = re.compile(r"^\s*rom \( name (\S+)\.zip ", re.MULTILINE)

# files a rom folder can contain that are not roms
IGNORED_FILES = {"map.txt", "neogeo.zip"}
IGNORED_SUFFIXES = (".disabled",)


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

    matches, games = await process_game_list(console, body, image_type)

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


def strip_extension(game_name: str) -> str:
    """
    Remove the file extension from a rom filename.
    """
    return ROM_EXTENSION.sub("", game_name)


def scrub_game_name(game_name: str) -> str:
    """
    Scrub the game name.
    """
    # remove the contents inside of parenthesis or brackets
    game_name = re.sub(r"\s*\([^)]*\)", "", game_name)
    game_name = re.sub(r"\s*\[[^\]]*\]", "", game_name)

    for old_name, new_name in common_renames.items():
        game_name = game_name.replace(old_name, new_name)

    return game_name.strip()


def roman_to_int(numeral: str) -> int:
    """
    Convert a roman numeral made of I, V and X to an integer.
    """
    total = 0
    for index, char in enumerate(numeral):
        value = ROMAN_VALUES[char]
        if index + 1 < len(numeral) and value < ROMAN_VALUES[numeral[index + 1]]:
            total -= value
        else:
            total += value

    return total


def normalize_numerals(title: str) -> str:
    """
    Replace the standalone roman numerals in a title with arabic numbers.
    """

    def replace(match: re.Match) -> str:
        numeral = match.group(0)
        if not numeral:
            return numeral
        return str(roman_to_int(numeral))

    return ROMAN_NUMERAL.sub(replace, title)


def title_numbers(title: str) -> tuple[str, ...]:
    """
    Get the standalone numbers in a title, in order.
    """
    return tuple(TITLE_NUMBER.findall(normalize_numerals(title)))


def match_title(name: str) -> str:
    """
    Get the title used to match a rom or thumbnail name.

    Tags are removed and roman numerals are replaced with arabic numbers, so
    "Final Fantasy 2 (USA)" and "Final Fantasy II (USA)" share a title.
    """
    return normalize_numerals(scrub_game_name(name))


def rom_title(game_name: str) -> str:
    """
    Get the title used to match a rom filename.
    """
    return match_title(strip_extension(game_name))


def title_key(title: str) -> str:
    """
    Get the key used to compare titles.

    Case, punctuation and the characters RetroArch replaces in thumbnail names
    are ignored, so "Sonic & Knuckles", "Sonic _ Knuckles" and "SONIC KNUCKLES"
    share a key.
    """
    title = THUMBNAIL_SANITIZED_CHARS.sub(" ", title).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", title).split())


def is_alternate_title(first: str, second: str) -> bool:
    """
    Check whether the shorter title is one of the alternate names of the longer.

    Thumbnail names list the alternate names of a game separated by " _ ",
    " ~ " or " / ", such as "Tennis Ace _ Super Tennis". Alternates of a single
    word are skipped, as "Sonic _ Knuckles" is one game rather than "Sonic".
    """
    shorter, longer = sorted([first, second], key=len)
    alternates = {
        title_key(alternate)
        for alternate in ALTERNATE_TITLE_SEPARATOR.split(longer)
        if len(title_key(alternate).split()) > 1
    }
    return title_key(shorter) in alternates


def is_fuzzy_candidate(title: str) -> bool:
    """
    Check whether a thumbnail title is long enough to be fuzzy matched.
    """
    return len(re.sub(r"[\W_]", "", title)) >= MIN_FUZZY_TITLE_LENGTH


def thumbnail_stem(filename: str) -> str:
    """
    Get the thumbnail name for an image filename.
    """
    return filename.removesuffix(".png")


def thumbnail_name(game_name: str) -> str:
    """
    Get the thumbnail name RetroArch looks up for a rom filename.

    The extension is removed and characters that are not allowed in thumbnail
    filenames are replaced with an underscore.
    """
    return THUMBNAIL_SANITIZED_CHARS.sub("_", strip_extension(game_name))


def short_thumbnail_name(game_name: str) -> typing.Optional[str]:
    """
    Get the title-only thumbnail name RetroArch looks up for a rom filename.

    The name is cut at the first parenthesis. Returns None when the rom has no
    parenthesis, as the short name would be the same as the full name.
    """
    name = thumbnail_name(game_name)
    index = name.find(" (")
    if index <= 0:
        return None

    return name[:index]


def game_tags(name: str) -> set[str]:
    """
    Get the lowercased tags inside of the parenthesis and brackets of a name.
    """
    tags = set()
    for group in re.findall(r"\(([^)]*)\)|\[([^\]]*)\]", name):
        for tag in "".join(group).split(","):
            tag = tag.strip().lower()
            if tag:
                tags.add(tag)

    return tags


def best_variant(game_name: str, candidates: list[str]) -> str:
    """
    Pick the thumbnail whose tags best match the tags of a rom.

    Candidates sharing the most tags with the rom win, then those with the
    fewest tags the rom does not have. Ties are broken by the similarity of the
    full names, then alphabetically.
    """
    name = thumbnail_name(game_name)
    tags = game_tags(name)

    def score(candidate: str) -> tuple[int, int, int]:
        candidate_tags = game_tags(candidate)
        shared = len(tags & candidate_tags)
        extra = len(candidate_tags - tags)
        return shared, -extra, fuzz.ratio(name, candidate)

    return max(sorted(candidates), key=score)


class ThumbnailSourceError(Exception):
    """
    Raised when a thumbnail source cannot list images.

    Raising instead of returning an empty mapping keeps failures out of the cache,
    so a source that is down is retried on the next request.
    """


def thumbnail_hosts() -> list[str]:
    """
    Get the hosts from the comma-separated THUMBNAIL_HOSTS environment variable.

    These hosts use the libretro thumbnails layout and are tried, in order,
    before any other source.
    """
    hosts = []
    for host in os.environ.get("THUMBNAIL_HOSTS", "").split(","):
        host = host.strip().rstrip("/")
        if host and host not in hosts:
            hosts.append(host)

    return hosts


def github_repo_name(system: str) -> str:
    """
    Get the libretro-thumbnails github repository name for a system.
    """
    return system.replace(" ", "_")


def quote_path(path: str) -> str:
    """
    Quote a url path segment.
    """
    return urllib.parse.quote(path, safe="")


@cache(expire=CACHE_EXPIRE_SECONDS)
def list_libretro_layout_host(host: str, system: str, image_folder: str) -> dict[str, str]:
    """
    List the images for a system from a host with the libretro thumbnails layout.

    Returns a mapping of thumbnail name to image url.
    """
    base_url = f"{host}/{quote_path(system)}/{quote_path(image_folder)}/"
    logger.info("listing images from host", extra={"base_url": base_url})
    response = requests.get(base_url, timeout=REQUEST_TIMEOUT_SECONDS)
    if response.status_code != 200:
        raise ThumbnailSourceError(
            f"{base_url} returned status code {response.status_code}"
        )

    soup = BeautifulSoup(response.text, "html.parser")
    game_mapping = {}
    for link in soup.find_all("a"):
        href = link.get("href") or ""
        filename = urllib.parse.unquote(href.split("?")[0].rsplit("/", 1)[-1])
        if not filename.endswith(".png"):
            continue

        game_mapping[thumbnail_stem(filename)] = f"{base_url}{quote_path(filename)}"

    if not game_mapping:
        raise ThumbnailSourceError(f"{base_url} did not list any images")

    return game_mapping


def github_get(url: str) -> dict:
    """
    Fetch a json document from the github api.
    """
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    response = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
    if response.status_code == 403 and not token:
        logger.warning(
            "github api request refused, set GITHUB_TOKEN to raise the rate limit",
            extra={"url": url},
        )
    if response.status_code != 200:
        raise ThumbnailSourceError(f"{url} returned status code {response.status_code}")

    return response.json()


def git_blob_sha(content: str) -> str:
    """
    Get the sha git gives a blob with the given content.
    """
    data = content.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def resolve_symlinks(entries: list[dict]) -> dict[str, str]:
    """
    Get the file each png in a github tree listing points to.

    Regular files point to themselves. A symlink's blob holds the path it
    points to, so a symlink to another file in the same folder has the same sha
    as a blob holding that file's name, and can be followed from the listing
    alone. Symlinks that point anywhere else, or that loop, are left out.
    """
    names_by_sha = {git_blob_sha(entry["path"]): entry["path"] for entry in entries}
    symlinks = {
        entry["path"]: entry.get("sha")
        for entry in entries
        if entry.get("mode") == GIT_SYMLINK_MODE
    }

    targets = {}
    for entry in entries:
        path = entry["path"]
        seen = set()
        while path in symlinks and path not in seen:
            seen.add(path)
            path = names_by_sha.get(symlinks[path])

        if path is None or path in symlinks:
            logger.warning("skipping unresolved symlink", extra={"path": entry["path"]})
            continue

        targets[entry["path"]] = path

    return targets


@cache(expire=CACHE_EXPIRE_SECONDS)
def list_github(system: str, image_folder: str) -> dict[str, str]:
    """
    List the images for a system from the libretro-thumbnails github repositories.

    Returns a mapping of thumbnail name to image url.
    """
    repo =github_repo_name(system)
    repo_url = f"{GITHUB_API_URL}/repos/{GITHUB_ORG}/{quote_path(repo)}"
    logger.info("listing images from github", extra={"repo": repo})

    root = github_get(f"{repo_url}/git/trees/{GITHUB_BRANCH}")
    folder_sha = next(
        (
            entry.get("sha")
            for entry in root.get("tree", [])
            if entry.get("path") == image_folder and entry.get("type") == "tree"
        ),
        None,
    )
    if not folder_sha:
        raise ThumbnailSourceError(f"{repo} does not contain {image_folder}")

    folder = github_get(f"{repo_url}/git/trees/{folder_sha}")
    if folder.get("truncated"):
        logger.warning(
            "github tree listing truncated",
            extra={"repo": repo, "image_folder": image_folder},
        )

    base_url = (
        f"{GITHUB_RAW_URL}/{GITHUB_ORG}/{quote_path(repo)}/{GITHUB_BRANCH}/"
        f"{quote_path(image_folder)}/"
    )
    entries = [
        entry
        for entry in folder.get("tree", [])
        if entry.get("type") == "blob" and entry.get("path", "").endswith(".png")
    ]
    game_mapping = {
        thumbnail_stem(path): f"{base_url}{quote_path(target)}"
        for path, target in resolve_symlinks(entries).items()
    }

    if not game_mapping:
        raise ThumbnailSourceError(f"{repo}/{image_folder} does not contain any images")

    return game_mapping


def parse_dat(text: str) -> dict[str, str]:
    """
    Parse a clrmamepro dat into a mapping of rom set short name to game title.
    """
    titles = {}
    for game in DAT_GAME.findall(text):
        name = DAT_GAME_NAME.search(game)
        rom = DAT_ROM_NAME.search(game)
        if name and rom:
            titles[rom.group(1)] = name.group(1).replace('\\"', '"')

    return titles


@cache(expire=CACHE_EXPIRE_SECONDS)
def list_fbneo_dat() -> dict[str, str]:
    """
    Get the FinalBurn Neo rom set short names and their game titles.
    """
    logger.info("fetching dat", extra={"url": FBNEO_DAT_URL})
    response = requests.get(FBNEO_DAT_URL, timeout=REQUEST_TIMEOUT_SECONDS)
    if response.status_code != 200:
        raise ThumbnailSourceError(
            f"{FBNEO_DAT_URL} returned status code {response.status_code}"
        )

    titles = parse_dat(response.text)
    if not titles:
        raise ThumbnailSourceError(f"{FBNEO_DAT_URL} did not list any games")

    return titles


async def get_dat_titles() -> dict[str, str]:
    """
    Get the FinalBurn Neo dat titles, or an empty mapping when it is unavailable.
    """
    try:
        return dict(await list_fbneo_dat())
    except (ThumbnailSourceError, requests.RequestException) as e:
        logger.warning("dat unavailable", extra={"error": str(e)})

    return {}


def is_short_name(game_name: str) -> bool:
    """
    Check whether a rom filename is an arcade short name such as "sf2.zip".
    """
    stem = strip_extension(game_name)
    return " " not in stem and "(" not in stem


async def list_libretro_layout(
    host: str, system: str, image_folder: str
) -> typing.Optional[dict[str, str]]:
    """
    List the images from a libretro-layout host, or None when it is unavailable.
    """
    try:
        return dict(await list_libretro_layout_host(host, system, image_folder))
    except (ThumbnailSourceError, requests.RequestException) as e:
        logger.warning(
            "thumbnail host unavailable",
            extra={"host": host, "system": system, "error": str(e)},
        )

    return None


async def get_game_mapping(system: str, image_folder: str) -> dict[str, str]:
    """
    Get the images for a system from the first thumbnail source that lists any.

    Sources are tried in order: THUMBNAIL_HOSTS, the libretro-thumbnails github
    repositories, then the libretro thumbnails server.
    """
    hosts = thumbnail_hosts()
    for host in hosts:
        mapping = await list_libretro_layout(host, system, image_folder)
        if mapping:
            return mapping

    try:
        return dict(await list_github(system, image_folder))
    except (ThumbnailSourceError, requests.RequestException, ValueError) as e:
        logger.warning(
            "github thumbnails unavailable",
            extra={"system": system, "error": str(e)},
        )

    if LIBRETRO_HOST not in hosts:
        mapping = await list_libretro_layout(LIBRETRO_HOST, system, image_folder)
        if mapping:
            return mapping

    return {}


def console_systems(console: str) -> list[str]:
    """
    Get the thumbnail systems for a rom folder tag.
    """
    systems = rom_mapping.get(console) or []
    if isinstance(systems, str):
        systems = [systems]

    return [system for system in systems if system]


def extension_system(game_name: str, systems: list[str]) -> typing.Optional[str]:
    """
    Get the system of a rom's file extension when a tag maps to several systems.
    """
    if len(systems) < 2:
        return None

    match = re.search(r"\.\w+$", game_name)
    system = EXTENSION_SYSTEMS.get(match.group(0).lower()) if match else None
    return system if system in systems else None


def match_games(
    games: list[str], names: typing.Iterable[str], fuzzy: bool = True
) -> dict[str, str]:
    """
    Match rom filenames to thumbnail names.

    Returns a mapping of rom filename to the matched thumbnail name. Fuzzy
    matching is skipped when fuzzy is False.
    """
    matches: dict[str, str] = {}
    thumbnails = dict.fromkeys(names)

    fuzzers = [
        fuzz.ratio,
        fuzz.token_sort_ratio,
        fuzz.token_set_ratio,
    ]

    titles: dict[str, list[str]] = {}
    title_keys: dict[str, list[str]] = {}
    for name in thumbnails:
        title = match_title(name)
        titles.setdefault(title, []).append(name)
        title_keys.setdefault(title_key(title), []).append(name)

    # match the thumbnail names RetroArch looks up, then the closest variant of
    # the same title. titles matched here are left out of fuzzy matching.
    claimed_titles = set()
    unmatched_games = []
    for game in games:
        name = thumbnail_name(game)
        short_name = short_thumbnail_name(game)
        key = title_key(rom_title(game))
        if name in thumbnails:
            match = name
        elif short_name in thumbnails:
            match = short_name
        elif key in title_keys:
            match = best_variant(game, title_keys[key])
        else:
            unmatched_games.append(game)
            continue

        matches[game] = match
        claimed_titles.add(match_title(match))

    if not fuzzy:
        return matches

    games = unmatched_games

    # titles with different numbers are different games in a series, so only
    # titles with the same numbers are fuzzy matched
    titles_by_numbers: dict[tuple[str, ...], list[str]] = {}
    for title in titles:
        if title not in claimed_titles and is_fuzzy_candidate(title):
            titles_by_numbers.setdefault(title_numbers(title), []).append(title)

    for game in games:
        scrubbed_game = rom_title(game)
        game_names = titles_by_numbers.get(title_numbers(scrubbed_game), [])

        best_match = None
        for fuzzer in fuzzers:
            best_match = process.extractOne(scrubbed_game, game_names, scorer=fuzzer)
            if not best_match:
                break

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

            # token_set_ratio scores a title contained in another as a perfect
            # match, so only accept it for alternate names of the same game
            if fuzzer is fuzz.token_set_ratio and not is_alternate_title(
                scrubbed_game, best_match[0]
            ):
                logger.warning(
                    "not an alternate title",
                    extra={
                        "game": game,
                        "scrubbed_game": scrubbed_game,
                        "best_match": best_match[0],
                    },
                )
                best_match = None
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

        matches[game] = best_variant(game, titles[best_match[0]])

    return matches


async def match_dat_games(
    games: list[str], game_mapping: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    """
    Match arcade short names through the titles in the FinalBurn Neo dat.

    Short names are only matched exactly through their dat title, as fuzzy
    matching a short name picks unrelated games. Returns the matches and the
    roms that are not short names, which are matched as usual.
    """
    dat_titles = await get_dat_titles()
    titles: dict[str, str] = {}
    remaining = []
    for game in games:
        if not is_short_name(game):
            remaining.append(game)
        elif strip_extension(game) in dat_titles:
            titles[game] = dat_titles[strip_extension(game)]
        else:
            logger.warning("short name not in dat", extra={"game": game})

    # thumbnails of titles with a colon use either an underscore or a dash
    matches: dict[str, str] = {}
    for colon in (": ", " - "):
        aliases: dict[str, list[str]] = {}
        for game, title in titles.items():
            if game not in matches:
                aliases.setdefault(f"{title.replace(': ', colon)}.zip", []).append(game)

        for alias, name in match_games(list(aliases), game_mapping, fuzzy=False).items():
            for game in aliases[alias]:
                matches[game] = game_mapping[name]

    return matches, remaining


async def process_game_list(
    console: str, body: bytes, image_type: str
) -> tuple[dict[str, str], list[str]]:
    """
    Process the game list.
    """
    games = [game.strip() for game in body.decode("utf-8").split("\n") if game.strip()]
    games = [
        game
        for game in games
        if not game.startswith(".")
        and game not in IGNORED_FILES
        and not game.endswith(IGNORED_SUFFIXES)
    ]

    systems = console_systems(console)
    if not systems:
        logger.warning("no mapped console found", extra={"console": console})
        return {}, []

    image_folder = IMAGE_FOLDERS.get(image_type, None)
    if not image_folder:
        logger.warning("no image folder found", extra={"image_type": image_type})
        return {}, []

    # list every system of the tag. a name listed by several systems uses the
    # image of the first system.
    system_mappings = {
        system: await get_game_mapping(system, image_folder) for system in systems
    }
    game_mapping: dict[str, str] = {}
    for system_mapping in system_mappings.values():
        for name, url in system_mapping.items():
            game_mapping.setdefault(name, url)

    if len(game_mapping) == 0:
        logger.warning("no games found", extra={"console": console})
        return {}, []

    matches = {}
    remaining = games
    if console in DAT_CONSOLES:
        matches, remaining = await match_dat_games(games, game_mapping)

    # when a tag maps to several systems, roms are first matched against the
    # system of their file extension, then against every system
    by_system: dict[str, list[str]] = {}
    for game in remaining:
        system = extension_system(game, systems)
        if system:
            by_system.setdefault(system, []).append(game)

    for system, system_games in by_system.items():
        system_mapping = system_mappings[system]
        for game, name in match_games(system_games, system_mapping).items():
            matches[game] = system_mapping[name]

    unmatched_games = [game for game in remaining if game not in matches]
    for game, name in match_games(unmatched_games, game_mapping).items():
        matches[game] = game_mapping[name]

    return matches, games
