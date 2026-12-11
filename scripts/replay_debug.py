"""
Find where a game update broke the replay header parser.

    python scripts/replay_debug.py AgeIIDE_Replay_123456789.aoe2record   (or the .zip)

Runs the header sections of manager/replays/header.py one by one and, for the one that fails,
prints the byte position and the bytes around it. Typical fixes are a new field in a
`save >= <version>` branch (an extra string, or a few bytes to skip) in that section; compare
with the bytes printed here. Then raise PATCHED_UP_TO and check the replay with ?analyze.

DE strings start with the marker 60 0a followed by a 2-byte length; searching for the next
marker after the failure point often shows how many bytes were added.
"""
import argparse
import io
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from manager.replays import header as H  # noqa: E402
from manager.replays.reader import ReplayError, parse_body, Replay, unpack_upload  # noqa: E402

STAGES = ['parse_de', 'parse_hd', 'parse_metadata', 'parse_map', 'parse_players', 'parse_scenario',
          'parse_lobby']
MARKER = b'\x60\x0a'


def dump(raw, pos, before=48, after=96):
    print(f"  bytes before {pos}: {raw[max(0, pos - before):pos].hex(' ')}")
    print(f"  bytes at     {pos}: {raw[pos:pos + after].hex(' ')}")
    nxt = raw.find(MARKER, pos)
    if nxt >= 0:
        print(f"  next DE string marker at {nxt} (+{nxt - pos}): {raw[nxt:nxt + 40]!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('replay')
    args = parser.parse_args()
    data, _ = unpack_upload(Path(args.replay).read_bytes(), args.replay)

    handle = io.BytesIO(data)
    header = H.decompress(handle)
    version, game, save, log = H.parse_version(header, handle)
    raw = header.getvalue()
    print(f"game {game}, save version {save}, log version {log}, {version}")
    print(f"patches checked up to save version {H.PATCHED_UP_TO}"
          + ("  <-- this replay is newer" if save > H.PATCHED_UP_TO else ''))

    # Trace DE strings so a failing one shows the last ones that worked
    calls = []
    original = H.de_string

    def traced(stream):
        pos = stream.tell()
        value = original(stream)
        calls.append((pos, value[:40]))
        return value
    H.de_string = traced

    num_players = None
    for stage in STAGES:
        start = header.tell()
        try:
            if stage == 'parse_metadata':
                _, num_players = H.parse_metadata(header, save)
            elif stage in ('parse_players', 'parse_scenario'):
                getattr(H, stage)(header, num_players, version, save)
            else:
                getattr(H, stage)(header, version, save)
        except Exception as e:      # noqa: BLE001
            print(f"\nFAILED in {stage} (started at byte {start}, now at {header.tell()}): "
                  f"{type(e).__name__} {e}")
            if calls:
                print("  last DE strings read (position, start of value):")
                for pos, value in calls[-6:]:
                    print(f"    {pos}: {value!r}")
            dump(raw, header.tell())
            traceback.print_exc(limit=3)
            break
        print(f"ok   {stage:15} bytes {start}-{header.tell()}"
              + (f"  ({num_players} players incl. Gaia)" if stage == 'parse_metadata' else ''))
    else:
        print("\nThe whole header parses.")

    replay = Replay(source='debug')
    try:
        parse_body(data, replay)
        print(f"\nBody: {sum(replay.actions.values())} player actions, {replay.duration / 60000:.1f} min game time")
    except ReplayError as e:
        print(f"\nBody can't be read either: {e}")


if __name__ == '__main__':
    main()
