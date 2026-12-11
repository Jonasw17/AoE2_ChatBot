"""
Find where a game update broke the replay header parser (?replaydebug and scripts/replay_debug.py).

The header sections of manager/replays/header.py run one by one; for the one that fails, the
report has the byte position, the last DE strings before it and the bytes around it. The usual
fix is a new field in that section behind `if save >= <version>:` (an extra de_string, or a few
bytes to skip). Compare with the bytes in the report, then raise PATCHED_UP_TO.

DE strings start with the marker 60 0a and a 2-byte length; the distance to the next marker
after the failure point often shows how many bytes were added.

Only reads bytes from the upload, like reader.py; it never changes the parser module, so it can
run while ?analyze reads other replays.
"""
import io
import struct

from manager.replays import header as H
from manager.replays.reader import Replay, ReplayError, parse_body, parse_header, unpack_upload

STAGES = ['parse_de', 'parse_hd', 'parse_metadata', 'parse_map', 'parse_players', 'parse_scenario',
          'parse_lobby']
MARKER = b'\x60\x0a'
BYTES_BEFORE, BYTES_AFTER = 32, 64


def _strings_before(raw, pos, count=4, named=2):
    """The last DE strings (position, text) that end before pos, found by their marker: the last
    `count` ones, plus the last `named` ones with text (player names etc.) to see where you are."""
    found, start = [], 0
    while True:
        at = raw.find(MARKER, start, pos)
        if at < 0:
            break
        start = at + 1
        if at + 4 > len(raw):
            break
        length = struct.unpack_from('<H', raw, at + 2)[0]
        if at + 4 + length <= pos:
            found.append((at, raw[at + 4:at + 4 + length][:40].decode('utf-8', 'replace')))
    last = found[-count:]
    with_text = [item for item in found[:-count] if item[1]][-named:]
    return with_text + last


def _run_stage(stage, header, version, save, num_players):
    if stage == 'parse_metadata':
        return H.parse_metadata(header, save)[1]
    if stage in ('parse_players', 'parse_scenario'):
        getattr(H, stage)(header, num_players, version, save)
    else:
        getattr(H, stage)(header, version, save)
    return num_players


def diagnose(data, filename=''):
    """A report (dict) of how far each parser gets with this replay."""
    data, filename = unpack_upload(data, filename)
    handle = io.BytesIO(data)
    try:
        header = H.decompress(handle)
        version, game, save, log_version = H.parse_version(header, handle)
    except Exception as e:      # noqa: BLE001 - not even the version is readable
        raise ReplayError("That doesn't look like an AoE2: DE replay (.aoe2record)") from e
    raw = header.getvalue()
    report = {
        'filename': filename, 'game_version': game, 'save_version': save, 'log_version': log_version,
        'patched_up_to': H.PATCHED_UP_TO, 'newer': save > H.PATCHED_UP_TO, 'header_bytes': len(raw),
        'stages': [], 'failure': None,
    }

    num_players = None
    for stage in STAGES:
        start = header.tell()
        try:
            num_players = _run_stage(stage, header, version, save, num_players)
        except Exception as e:      # noqa: BLE001 - this is what we're looking for
            pos = header.tell()
            nxt = raw.find(MARKER, pos)
            report['failure'] = {
                'stage': stage, 'start': start, 'pos': pos,
                'error': f"{type(e).__name__} {e}".strip(),
                'strings': _strings_before(raw, pos),
                'before': raw[max(0, pos - BYTES_BEFORE):pos].hex(' '),
                'at': raw[pos:pos + BYTES_AFTER].hex(' '),
                'next_marker': (nxt, nxt - pos) if nxt >= 0 else None,
            }
            break
        report['stages'].append((stage, start, header.tell()))
    report['players'] = num_players

    try:
        report['parser'] = parse_header(data)[0]        # which parser ?analyze would use
    except ReplayError as e:
        report['parser'] = 'backup'
        report['parser_errors'] = str(e)

    replay = Replay(source='debug')
    try:
        parse_body(data, replay)
        report['body'] = {'actions': sum(replay.actions.values()), 'minutes': replay.duration / 60000}
    except ReplayError as e:
        report['body'] = {'error': str(e)}
    return report


def format_text(report):
    """The report as plain text (for the script)."""
    lines = [f"{report['filename'] or 'replay'}: game {report['game_version']}, save version "
             f"{report['save_version']}, log version {report['log_version']}",
             f"patches checked up to save version {report['patched_up_to']}"
             + ("  <-- this replay is newer" if report['newer'] else '')]
    for stage, start, end in report['stages']:
        lines.append(f"ok   {stage:15} bytes {start}-{end}")
    failure = report['failure']
    if failure:
        lines.append(f"\nFAILED in {failure['stage']} (started at byte {failure['start']}, stopped at "
                     f"{failure['pos']}): {failure['error']}")
        if failure['strings']:
            lines.append("  last DE strings before it (position: start of text):")
            lines += [f"    {pos}: {text!r}" for pos, text in failure['strings']]
        lines.append(f"  bytes before {failure['pos']}: {failure['before']}")
        lines.append(f"  bytes at     {failure['pos']}: {failure['at']}")
        if failure['next_marker']:
            nxt, offset = failure['next_marker']
            lines.append(f"  next DE string marker at {nxt} (+{offset} bytes)")
    else:
        lines.append("\nThe whole header parses.")
    parser = report['parser']
    lines.append(f"?analyze reads it with: {parser}"
                 + (f" ({report.get('parser_errors', '')})" if parser == 'backup' else ''))
    body = report['body']
    lines.append(f"Body: {body['error']}" if 'error' in body else
                 f"Body: {body['actions']} player actions, {body['minutes']:.1f} min game time")
    return '\n'.join(lines)
