"""
Read an .aoe2record file into plain Python data, with fallbacks.

1. The header (map, players, civs) is parsed with our patched copy of the mgz header parser
   (manager/replays/header.py), then with the installed mgz if ours fails, in case a newer mgz
   release already supports a game version we haven't patched yet.
2. If neither can read it, the replay is still useful: the body (every player's actions) is read on
   its own, and names, civs and the map come from aoe2companion afterwards (see analysis.py).
   `Replay.source` is then 'backup' and `header_error` says what went wrong.

Replays are untrusted uploads: everything here only reads bytes, and any parser error becomes a
fallback or a ReplayError, never a crash.
"""
import io
import json
import pkgutil
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field

from mgz import fast
from mgz.fast import Action, Operation
from mgz.fast import header as upstream_header

from manager.replays import header as patched_header

MAX_REPLAY_BYTES = 40 * 1024 * 1024        # unzipped
MATCH_ID = re.compile(r'(\d{6,})')
# Actions that are an order from the player (for APM); others are automatic or UI noise
NOT_PLAYER_ACTIONS = {Action.POSTGAME, Action.ERROR}
# Sent by the game itself (AI players, autoscout), not clicks: left out of APM like mgz does
AUTOMATIC_ACTIONS = {Action.AI_ORDER, Action.AI_COMMAND}
HUMAN, COMPUTER = 2, 4         # DE header player types (1 = closed slot)


class ReplayError(Exception):
    """The file isn't a replay we can read at all."""


@dataclass
class Player:
    number: int
    name: str = ''
    civ_id: int = None
    civ: str = ''
    team: int = None
    color_id: int = None
    profile_id: int = None
    winner: bool = None
    rating: int = None
    ai: bool = False


@dataclass
class Event:
    time: int          # game time in milliseconds
    player: int
    kind: str          # 'queue' | 'build' | 'research' | 'resign'
    id: int = None
    amount: int = 1


@dataclass
class Replay:
    source: str                     # 'patched' | 'mgz' | 'backup'
    save_version: float = None
    game_version: str = ''
    header_error: str = ''
    players: list = field(default_factory=list)
    map_name: str = ''
    duration: int = 0               # milliseconds of game time
    events: list = field(default_factory=list)
    actions: dict = field(default_factory=dict)     # player number -> count of player actions
    match_id: int = None
    filename: str = ''

    def player(self, number):
        return next((p for p in self.players if p.number == number), None)


def unpack_upload(data, filename=''):
    """The .aoe2record bytes from an upload: the file itself or a zip with one inside."""
    if data[:2] == b'PK':
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as e:
            raise ReplayError("That zip file is damaged") from e
        names = [i for i in archive.infolist() if i.filename.lower().endswith('.aoe2record')]
        if not names:
            raise ReplayError("There's no .aoe2record file in that zip")
        if names[0].file_size > MAX_REPLAY_BYTES:
            raise ReplayError("That replay is too big")
        return archive.read(names[0]), names[0].filename
    if len(data) > MAX_REPLAY_BYTES:
        raise ReplayError("That replay is too big")
    return data, filename


def _reference():
    """aocref (installed with mgz): civ and map names by the ids replays use."""
    try:
        return json.loads(pkgutil.get_data('aocref', 'data/datasets/100.json'))
    except (OSError, ValueError, TypeError):
        return {}


_REFERENCE = None


def reference():
    global _REFERENCE
    if _REFERENCE is None:
        _REFERENCE = _reference()
    return _REFERENCE


def save_version(data):
    """(save version, game version string) from the start of the header, or (None, '')."""
    try:
        handle = io.BytesIO(data)
        decompressed = patched_header.decompress(handle)
        _, game, save, _ = patched_header.parse_version(decompressed, handle)
        return save, game
    except Exception:       # noqa: BLE001 - anything here means "unknown version"
        return None, ''


def parse_header(data):
    """(source, header dict) from the first parser that reads it. Raises ReplayError with the
    errors of all parsers when none can."""
    errors = []
    for source, module in (('patched', patched_header), ('mgz', upstream_header)):
        try:
            return source, module.parse(io.BytesIO(data))
        except Exception as e:      # noqa: BLE001 - the parsers raise many kinds of errors
            errors.append(f"{source}: {type(e).__name__} {e}".strip())
    raise ReplayError('; '.join(errors))


def _ref_name(section, key):
    """A name from aocref: entries are either {'name': ...} or the name itself."""
    entry = reference().get(section, {}).get(str(key))
    if isinstance(entry, dict):
        return entry.get('name', '')
    return entry if isinstance(entry, str) else ''


def _text(value):
    return value.decode('utf-8', 'replace').strip() if isinstance(value, bytes) else str(value or '').strip()


def _players_from_header(header):
    players = []
    for entry in (header.get('de') or {}).get('players', []):
        ai = entry.get('type') == COMPUTER
        name = _text(entry.get('name'))
        if entry.get('number', -1) < 1 or not (name or ai):
            continue                # closed slot
        civ_id = entry.get('civilization_id')
        civ = _ref_name('civilizations', civ_id)
        profile_id = entry.get('profile_id')
        players.append(Player(
            number=entry['number'], name=name or (f'AI ({civ})' if civ else 'AI'), civ_id=civ_id, civ=civ,
            team=entry.get('team_id'), color_id=entry.get('color_id'), ai=ai,
            profile_id=profile_id if profile_id and profile_id != 0xFFFFFFFF and not ai else None))
    return players


def _map_name(header):
    de = header.get('de') or {}
    name = _ref_name('maps', de.get('rms_map_id'))
    if not name and de.get('rms_filename'):
        name = re.sub(r'\.rms$', '', str(de['rms_filename'])).replace('_', ' ').title()
    return name


def parse_body(data, replay):
    """Fill replay.events, .actions and .duration from the body (after the header)."""
    try:
        header_length, = struct.unpack('<I', data[:4])
    except struct.error as e:
        raise ReplayError("That file is too short to be a replay") from e
    if not 8 <= header_length < len(data):
        raise ReplayError("That doesn't look like an AoE2 replay")
    body = io.BytesIO(data[header_length:])
    try:
        fast.meta(body)
    except Exception as e:      # noqa: BLE001
        raise ReplayError("Couldn't read the replay's game data") from e

    time = 0
    events, actions = [], {}
    while True:
        try:
            op, payload = fast.operation(body)
        except EOFError:
            break
        except Exception:       # noqa: BLE001 - a damaged tail: keep what we have
            break
        if op is Operation.SYNC:
            time += payload[0]
            continue
        if op is not Operation.ACTION:
            continue
        kind, details = payload
        if kind in NOT_PLAYER_ACTIONS or not isinstance(details, dict):
            continue
        player = details.get('player_id')
        if player is None:
            continue
        if kind not in AUTOMATIC_ACTIONS:
            actions[player] = actions.get(player, 0) + 1
        if kind is Action.DE_QUEUE:
            events.append(Event(time, player, 'queue', details.get('unit_id'), details.get('amount') or 1))
        elif kind is Action.MAKE:             # how AI players train units
            events.append(Event(time, player, 'queue', details.get('unit_id'), 1))
        elif kind is Action.BUILD:
            events.append(Event(time, player, 'build', details.get('building_id')))
        elif kind is Action.RESEARCH:
            events.append(Event(time, player, 'research', details.get('technology_id')))
        elif kind is Action.RESIGN:
            events.append(Event(time, player, 'resign'))
    if not actions:
        raise ReplayError("The replay has no player actions in it")
    replay.events, replay.actions, replay.duration = events, actions, time


def read_replay(data, filename=''):
    """Parse uploaded bytes (an .aoe2record or a zip with one) into a Replay."""
    data, filename = unpack_upload(data, filename)
    match = MATCH_ID.search(filename or '')
    version, game = save_version(data)
    try:
        source, header = parse_header(data)
        replay = Replay(source=source, save_version=version, game_version=game,
                        players=_players_from_header(header), map_name=_map_name(header))
    except ReplayError as e:
        if version is None:
            raise ReplayError("That doesn't look like an AoE2: DE replay (.aoe2record)") from e
        replay = Replay(source='backup', save_version=version, game_version=game, header_error=str(e))
    except (zlib.error, MemoryError) as e:
        raise ReplayError("That replay is damaged") from e
    replay.filename = filename
    replay.match_id = int(match.group(1)) if match else None
    parse_body(data, replay)

    numbers = {p.number for p in replay.players}
    for number in sorted(replay.actions):
        if number not in numbers and number > 0:
            replay.players.append(Player(number=number, name=f'Player {number}'))
    replay.players.sort(key=lambda p: p.number)
    return replay
