# Libretro Image Matching Server

A FastAPI-based server that matches game ROM names with their corresponding thumbnail images from the Libretro thumbnails database. This service is particularly useful for MinUI and other retro gaming interfaces that need to match ROM filenames with their corresponding box art or screenshots.

## Features

- Matches ROM filenames with Libretro thumbnails using fuzzy string matching
- Supports multiple retro gaming consoles and systems
- Returns results in both JSON and plain text formats
- Handles various ROM naming conventions and formats

## Prerequisites

- Python 3.8 or higher
- pip (Python package installer)

## Installation

1. Clone the repository:

```bash
git clone https://github.com/josegonzalez/minui-image-matching-server.git
cd minui-image-matching-server
```

2. Install the required dependencies:

```bash
pip install -r requirements.txt
```

## Usage

### Starting the Server

Run the server using uvicorn:

```bash
uvicorn main:app --reload
```

The server will start on `http://localhost:8000` by default.

### Thumbnail sources

Image listings are fetched from the first source that returns any images for the requested console and image type, in the following order:

1. Each host in the comma-separated `THUMBNAIL_HOSTS` environment variable, if set. A host must use the same layout as the official server (`<host>/<System Name>/<Named_Boxarts|Named_Snaps|Named_Titles>/<file>.png`) and serve a directory listing for each folder.
2. The [`libretro-thumbnails`](https://github.com/libretro-thumbnails) GitHub repositories, using each repository's default branch, with images served from `raw.githubusercontent.com`.
3. The official [Libretro Thumbnails Server](https://thumbnails.libretro.com/).

Successful listings are cached for a day. Failed listings are not cached, so a source that comes back online is used again on the next request.

The GitHub API allows 60 unauthenticated requests per hour. Set the `GITHUB_TOKEN` environment variable to a GitHub token to raise that limit. A warning is logged when GitHub refuses a request and no token is set.

### Matching

Each ROM filename is matched to a thumbnail in the following order. Hidden files, `map.txt` and files ending in `.disabled` are ignored.

1. The thumbnail RetroArch would look up for the ROM: the filename without its extension, with any of ``& * / : ` " < > ? \ |`` replaced by `_`. For example, `Sonic & Knuckles (USA).md` matches `Sonic _ Knuckles (USA).png`. The `.1` romm adds to duplicate files is removed along with the extension, so `Mega Man X4 (USA).1.chd` matches `Mega Man X4 (USA).png`.
2. The title-only thumbnail RetroArch falls back to: the same name cut at the first ` (`, such as `Final Fantasy II.png` for `Final Fantasy II (USA) (Rev A).sfc`.
3. The closest variant of the same title, ignoring the tags in parentheses and brackets, case and punctuation. For example, `SEGA Rally Championship (USA).gba` matches `Sega Rally Championship (USA).png`, and `Sonic & Knuckles (World) (Lock-on).bin` matches `Sonic _ Knuckles (World).png`. Variants sharing the most tags (region, languages, revision) with the ROM win, then those with the fewest tags the ROM does not have. For example, `Donkey Kong Country (USA) (Rev A).sfc` matches `Donkey Kong Country (USA).png`. Standalone uppercase Roman numerals from `I` to `XXXIX` are treated as the same as their Arabic numbers, so `Final Fantasy 2 (USA).sfc` matches `Final Fantasy II (USA).png`.
4. A fuzzy match on the title, using the closest variant of the matched title. Titles already matched by another ROM in the first three steps are skipped. Only titles with the same numbers are fuzzy matched, so a ROM never matches a different game in the same series. For example, `Final Fantasy 7 (USA).sfc` does not match `Final Fantasy V (Japan).png`. A title contained in a longer one only matches when it is one of the longer title's alternate names, separated by ` _ `, ` ~ ` or ` / `. For example, `World Soccer (World).sms` matches `World Soccer _ Great Soccer _ Super Futebol (World).png`, but `Pokemon - Evolved Version (USA, Europe).gba` does not match `Pokemon (USA).png`. Titles with fewer than 4 letters and digits, such as `R (Japan).png`, are never fuzzy matched.

#### Arcade short names

Arcade ROM sets in an `FBN` folder are usually named by their short name, such as `sf2.zip`, while thumbnails are named after the full title. A short name is matched through its title in the [FinalBurn Neo dat](https://github.com/libretro/libretro-database/blob/master/metadat/fbneo-split/FBNeo%20-%20Arcade%20Games.dat), which is downloaded and cached for a day. For example, `88games.zip` matches `'88 Games.png`. Short names are only matched to the thumbnail of their title or a variant of it, never fuzzy matched, and a short name missing from the dat is not matched. Arcade ROMs named by their full title, such as `Metal Slug - Super Vehicle-001 (NGM-2010).zip`, are matched like any other ROM.

### Testing

```bash
poetry install
make test
```

### API Endpoints

#### POST /matches/{console}

Matches a list of ROM filenames with their corresponding thumbnail images.

Example request:

```bash
curl -X POST http://localhost:8000/matches/GB/snap \
  -d "Pokemon Red (USA).gb
Pokemon Blue (USA).gb"
```

The response will be in JSON format:

```json
{
  "console": "GB",
  "matches": {
    "Pokemon Red (USA).gb": "https://thumbnails.libretro.com/...",
    "Pokemon Blue (USA).gb": "https://thumbnails.libretro.com/..."
  }
}
```

Or in plain text format (when `Content-Type` is `text/plain`):

```
Pokemon Red (USA).gb    https://thumbnails.libretro.com/...
Pokemon Blue (USA).gb   https://thumbnails.libretro.com/...
```

### Supported Consoles

The console in the url is the tag of a NextUI or MinUI rom folder, such as `SFC` for `Super Nintendo Entertainment System (SFC)`. The tags of the emulators NextUI ships, and of the emulators in the NextUI Pak Store, are supported, including:

- Nintendo: FC, FDS, SFC, SUPA, GB, GBC, SGB, GBA, MGBA, N64, NDS, DSP, VB, PKM
- Sega: MD, SMS, GG, SG1000, 32X, SEGACD, GPGX, SMSU, DC, DC-DEADCAST, SS
- Sony: PS, SWAN, PS-DEADSTATION-1, PSP, PSP-DEADSTATION-PORTABLE
- NEC: PCE, SGFX, SGX, SUPERGRAFX
- SNK: FBN, NEOCD, NGP, NGPC
- Atari: A2600, A5200, A7800, A800, JAGUAR, LYNX
- And many more...

A tag whose emulator runs several systems, such as `GPGX` (Mega Drive, Master System, Game Gear, SG-1000 and Sega CD), `WSC`, `NGPC`, `A800` and `SGB`, matches against all of them. Each ROM is first matched against the system of its file extension, so `Sonic The Hedgehog (USA, Europe, Brazil).sms` gets the Master System art rather than the Game Gear art.

For a complete list of supported consoles, see the `rom_mapping` dictionary in the source code.

## License

This project is open source and available under the MIT License.
