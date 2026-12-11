"""
Find where a game update broke the replay header parser. Same report as the ?replaydebug command.

    python scripts/replay_debug.py AgeIIDE_Replay_123456789.aoe2record   (or the .zip)

See manager/replays/debug.py for how to read the report and patch manager/replays/header.py.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from manager.replays.debug import diagnose, format_text  # noqa: E402
from manager.replays.reader import ReplayError  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('replay')
    args = parser.parse_args()
    try:
        print(format_text(diagnose(Path(args.replay).read_bytes(), Path(args.replay).name)))
    except ReplayError as e:
        sys.exit(f"Can't read {args.replay}: {e}")


if __name__ == '__main__':
    main()
