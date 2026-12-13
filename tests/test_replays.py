"""Replay analysis: reading uploads, deciding winners, the report card and the hub file path.

Set AOE2_TEST_REPLAY to an .aoe2record (or the aoe2companion .zip) to also check a real replay.
"""
import asyncio
import io
import os
import zipfile
from collections import Counter
from types import SimpleNamespace

import pytest

from bot.hub_bridge import HubBridge, bind_arguments
from bot.learn_commands import LearningCommands, replay_files
from bot.learn_formatting import analysis_embed, replay_debug_embed
from manager.replays import reader
from manager.replays import header as patched_header
from manager.replays.analysis import ReplayAnalyzer, apply_match_info, clock, decide_winners
from manager.replays.debug import diagnose, format_text
from manager.replays.reader import Event, Player, Replay, ReplayError, read_replay, unpack_upload


def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_clock():
    assert clock(0) == '0:00'
    assert clock(65_000) == '1:05'
    assert clock(49 * 60_000 + 14_000) == '49:14'


def test_unpack_upload_handles_zips_and_limits(monkeypatch):
    assert unpack_upload(b'raw', 'a.aoe2record') == (b'raw', 'a.aoe2record')
    data = _zip({'readme.txt': b'x', 'AgeIIDE_Replay_526959250.aoe2record': b'replay'})
    assert unpack_upload(data, 'r.zip') == (b'replay', 'AgeIIDE_Replay_526959250.aoe2record')
    with pytest.raises(ReplayError, match='no .aoe2record'):
        unpack_upload(_zip({'readme.txt': b'x'}), 'r.zip')
    with pytest.raises(ReplayError, match='damaged'):
        unpack_upload(b'PK\x03\x04 not really a zip', 'r.zip')
    monkeypatch.setattr(reader, 'MAX_REPLAY_BYTES', 3)
    with pytest.raises(ReplayError, match='too big'):
        unpack_upload(b'abcd', 'a.aoe2record')
    with pytest.raises(ReplayError, match='too big'):
        unpack_upload(_zip({'a.aoe2record': b'abcd'}), 'r.zip')


def test_read_replay_rejects_other_files():
    with pytest.raises(ReplayError):
        read_replay(b'definitely not a replay' * 10, 'notes.aoe2record')


def _two_player_replay(**kwargs):
    players = [Player(number=1, name='Ann', civ='Britons', team=1),
               Player(number=2, name='Bob', civ='Franks', team=1)]
    return Replay(source='patched', players=players, **kwargs)


def test_decide_winners_from_resignations():
    replay = _two_player_replay(events=[Event(time=600_000, player=2, kind='resign')])
    decide_winners(replay)
    assert [p.winner for p in replay.players] == [True, False]

    team_game = Replay(source='patched', players=[Player(number=n, name=str(n), team=2 if n < 3 else 3)
                                                  for n in (1, 2, 3, 4)],
                       events=[Event(time=1, player=3, kind='resign')])
    decide_winners(team_game)                      # one player of team 3 is still playing
    assert all(p.winner is None for p in team_game.players)
    team_game.events.append(Event(time=2, player=4, kind='resign'))
    decide_winners(team_game)
    assert [p.winner for p in team_game.players] == [True, True, False, False]


def test_match_info_fills_backup_mode_players():
    replay = Replay(source='backup', players=[Player(number=1, name='Player 1'), Player(number=2, name='Player 2')])
    match = {'mapName': 'Arabia', 'teams': [
        {'players': [{'slot': 0, 'name': 'Ann', 'civName': 'Britons', 'profileId': 11, 'rating': 1200,
                      'won': False, 'team': 1}]},
        {'players': [{'slot': 1, 'name': 'Bob', 'civName': 'Franks', 'profileId': 22, 'rating': 1250,
                      'won': True, 'team': 2}]},
    ]}
    apply_match_info(replay, match)
    assert replay.map_name == 'Arabia'
    ann, bob = replay.players
    assert (ann.name, ann.civ, ann.rating, ann.winner) == ('Ann', 'Britons', 1200, False)
    assert (bob.name, bob.civ, bob.profile_id, bob.winner) == ('Bob', 'Franks', 22, True)

    named = _two_player_replay()
    apply_match_info(named, {'teams': [{'players': [{'slot': 0, 'name': 'Other', 'civName': 'Huns'}]}]})
    assert (named.players[0].name, named.players[0].civ) == ('Ann', 'Britons')   # the replay wins
    apply_match_info(named, None)


def _report(source='patched', match_info=False):
    def player(number, name, civ, winner):
        return {'number': number, 'name': name, 'civ': civ, 'color_id': number, 'team': None,
                'winner': winner, 'rating': None, 'resigned': None if winner else 1_800_000,
                'ages': {'Feudal': (400_000, 530_000), 'Castle': (1_200_000, 1_360_000)},
                'build_order': [(1_000, 'House'), (400_000, 'Feudal Age ↑')],
                'opening': 'scouts', 'opening_label': 'Scout Cavalry', 'castle_army': Counter(Knight=20),
                'imperial_army': Counter(), 'army': Counter(Knight=20), 'villagers': 90,
                'eco': [('Loom', 300_000)], 'apm': 55}
    return {'players': [player(1, 'Ann', 'Britons', False), player(2, 'Bob', 'Franks', True)],
            'map': 'Arabia', 'duration': 1_800_000, 'source': source, 'save_version': 68.9,
            'header_error': '', 'match_id': None, 'match_info': match_info, 'plan_check': []}


def test_analysis_embed_fits_discord_and_names_the_parser():
    embed = analysis_embed(_report())
    assert 'Ann' in embed.title and 'Bob' in embed.title
    assert '**Bob** won' in embed.description and '30:00' in embed.description
    assert len(embed) <= 6000 and len(embed.fields) == 2
    assert 'patched parser' in embed.footer.text

    backup = analysis_embed(_report('backup')).footer.text
    assert 'Backup mode' in backup and 'unknown' in backup
    assert 'aoe2companion' in analysis_embed(_report('backup', match_info=True)).footer.text
    assert 'mgz' in analysis_embed(_report('mgz')).footer.text


def test_analyze_takes_files_not_text():
    by_name = {c.name: c for c in LearningCommands.__cog_commands__}
    assert bind_arguments(by_name['analyze'], '526959250') == ([], {'match': '526959250'})
    assert bind_arguments(by_name['analyze'], '') == ([], {})          # match keeps its default
    link = 'https://www.aoe2companion.com/match/526959250'
    assert bind_arguments(by_name['replaydebug'], link) == ([], {'match': link})

    replay = SimpleNamespace(filename='game.aoe2record')
    hub_file = SimpleNamespace(name='AgeIIDE_Replay_1.zip')
    ctx = SimpleNamespace(message=SimpleNamespace(attachments=[replay, SimpleNamespace(filename='cat.png')]),
                          attachments=[hub_file])
    assert replay_files(ctx, replay) == [replay, hub_file]
    assert replay_files(SimpleNamespace()) == []


def test_hub_routes_a_lone_replay_to_analyze(monkeypatch):
    seen = {}

    async def fake_analyze(self, ctx, replay=None, *, match=''):
        seen['files'] = [f.name for f in ctx.attachments]
        seen['match'] = match
        await ctx.send('analysed')

    from discord.ext import commands
    import discord
    bot = commands.Bot(command_prefix='?', intents=discord.Intents.default())
    command = commands.Command(fake_analyze, name='analyze')
    command.cog = SimpleNamespace()
    bridge = HubBridge(bot, 'ws://unused/bot', 'token')
    monkeypatch.setattr(bot, 'get_command', lambda name: command if name == 'analyze' else None)

    file = SimpleNamespace(name='game.aoe2record', size=10)
    replies = asyncio.run(bridge.on_message('', {'name': 'web'}, [file]))
    assert seen == {'files': ['game.aoe2record'], 'match': ''}
    assert replies and 'analysed' in str(replies[0])


def _debug_report(failure=None):
    return {'filename': 'r.aoe2record', 'game_version': 'VER 9.5', 'save_version': 69.1,
            'log_version': 5, 'patched_up_to': 68.9, 'newer': True, 'header_bytes': 9000,
            'stages': [('parse_de', 16, 1760)], 'failure': failure, 'players': None,
            'parser': 'backup' if failure else 'patched', 'body': {'actions': 7000, 'minutes': 40.0}}


def test_replay_debug_embed():
    ok = replay_debug_embed(_debug_report())
    assert 'patched parser' in ok.description and len(ok.fields) == 2
    failure = {'stage': 'parse_hd', 'start': 1760, 'pos': 1800, 'error': 'AssertionError',
               'strings': [(1700, 'Ann'), (1750, '')], 'before': '00 ' * 32, 'at': 'ff ' * 64,
               'next_marker': (1817, 17)}
    broken = replay_debug_embed(_debug_report(failure))
    text = str(broken.to_dict())
    assert 'backup mode' in broken.description and 'newer game version' in broken.description
    assert 'parse_hd' in text and '+17 bytes' in text and 'save >= 69.1' in text
    assert len(broken) <= 6000 and all(len(f.value) <= 1024 for f in broken.fields)
    assert 'FAILED in parse_hd' in format_text(_debug_report(failure))
    older = _debug_report(failure)
    older.update(save_version=67.2, newer=False)
    hint = str(replay_debug_embed(older).to_dict())
    assert 'older than the patches' in hint and 'PATCHED_UP_TO = 67.2' not in hint


def test_diagnose_rejects_other_files():
    with pytest.raises(ReplayError):
        diagnose(b'definitely not a replay' * 10, 'notes.aoe2record')


@pytest.mark.network
def test_analyzer_on_events(live_retriever):
    """Age-ups, opening and build order from a hand-made event list (Britons archers into knights)."""
    minute = 60_000
    events = [
        Event(time=1_000, player=1, kind='build', id=70),                       # House
        Event(time=6 * minute, player=1, kind='research', id=101),              # Feudal click
        Event(time=9 * minute, player=1, kind='queue', id=4, amount=5),         # Archers
        Event(time=10 * minute, player=1, kind='queue', id=7, amount=3),        # Skirmishers
        Event(time=15 * minute, player=1, kind='research', id=102),             # Castle click
        Event(time=19 * minute, player=1, kind='queue', id=38, amount=10),      # Knights
        Event(time=25 * minute, player=2, kind='resign'),
    ]
    replay = _two_player_replay(events=events, duration=25 * minute, actions={1: 1000, 2: 900})
    report = ReplayAnalyzer(live_retriever.data_manager, live_retriever.planner).analyze(replay)
    ann = report['players'][0]
    assert ann['winner'] is True and report['players'][1]['winner'] is False
    assert ann['ages']['Feudal'][0] == 6 * minute
    assert ann['opening'] == 'archers'
    assert dict(ann['castle_army'])['Knight'] == 10
    assert ann['build_order'][0][1] == 'House'
    assert report['plan_check']                   # 1v1 with known civs: compared to ?matchup


@pytest.mark.network
@pytest.mark.skipif(not os.getenv('AOE2_TEST_REPLAY'), reason='set AOE2_TEST_REPLAY to a replay file')
def test_real_replay(live_retriever):
    path = os.environ['AOE2_TEST_REPLAY']
    with open(path, 'rb') as handle:
        replay = read_replay(handle.read(), os.path.basename(path))
    assert replay.source in ('patched', 'mgz'), replay.header_error
    assert len(replay.players) >= 2 and all(p.civ for p in replay.players)
    report = ReplayAnalyzer(live_retriever.data_manager, live_retriever.planner).analyze(replay)
    assert len(analysis_embed(report)) <= 6000


@pytest.mark.skipif(not os.getenv('AOE2_TEST_REPLAY'), reason='set AOE2_TEST_REPLAY to a replay file')
def test_replay_debug_finds_the_broken_section(monkeypatch):
    with open(os.environ['AOE2_TEST_REPLAY'], 'rb') as handle:
        data = handle.read()
    report = diagnose(data, 'replay.aoe2record')
    assert report['failure'] is None and report['parser'] in ('patched', 'mgz')

    def broken(*args):
        raise AssertionError('new field')
    monkeypatch.setattr(patched_header, 'parse_lobby', broken)     # as if an update changed the lobby
    report = diagnose(data, 'replay.aoe2record')
    assert report['failure']['stage'] == 'parse_lobby'
    assert [s[0] for s in report['stages']][-1] == 'parse_scenario'
    assert len(replay_debug_embed(report)) <= 6000


@pytest.mark.skipif(not os.getenv('AOE2_TEST_REPLAY'), reason='set AOE2_TEST_REPLAY to a replay file')
def test_layout_is_detected_from_the_bytes(monkeypatch):
    """Versions between upstream mgz and 68.0 (e.g. 67.2) pick the header layout from the bytes."""
    with open(os.environ['AOE2_TEST_REPLAY'], 'rb') as handle:
        data = handle.read()
    expected = [(p.name, p.civ) for p in read_replay(data, 'r.zip').players]
    monkeypatch.setattr(patched_header, 'NEW_LAYOUT_FROM', 99)
    monkeypatch.setattr(patched_header, 'LAST_UPSTREAM', 0)
    replay = read_replay(data, 'r.zip')
    assert replay.source == 'patched' and [(p.name, p.civ) for p in replay.players] == expected


def test_ai_players_come_from_the_header():
    from manager.replays.reader import _players_from_header
    header = {'de': {'players': [
        {'number': 1, 'name': b'DenBompa', 'type': 2, 'civilization_id': 1, 'profile_id': 123},
        {'number': 2, 'name': b'', 'ai_name': b'', 'type': 4, 'civilization_id': 1, 'profile_id': 0xFFFFFFFF},
        {'number': -1, 'name': b'', 'type': 1, 'civilization_id': 1},
    ]}}
    human, ai = _players_from_header(header)
    assert (human.name, human.ai, human.profile_id) == ('DenBompa', False, 123)
    assert ai.ai and ai.name.startswith('AI') and ai.profile_id is None and ai.civ == human.civ


def test_plural_keeps_cavalry():
    from manager.gameplan import plural
    assert plural('Scout Cavalry') == 'Scout Cavalry'
    assert plural('Crossbowman') == 'Crossbowmen' and plural('Knight') == 'Knights'


@pytest.mark.network
def test_ai_ages_are_estimated_from_what_it_built(live_retriever):
    minute = 60_000
    events = [
        Event(time=2 * minute, player=2, kind='build', id=12),             # Barracks: Dark Age
        Event(time=12 * minute, player=2, kind='build', id=87),            # Archery Range: Feudal
        Event(time=24 * minute, player=2, kind='build', id=104),           # Monastery: Castle
        Event(time=25 * minute, player=2, kind='queue', id=83, amount=1),  # Villager (MAKE)
    ]
    replay = _two_player_replay(events=events, duration=30 * minute, actions={1: 900, 2: 50_000})
    replay.players[1].ai = True
    report = ReplayAnalyzer(live_retriever.data_manager, live_retriever.planner).analyze(replay)
    ai = report['players'][1]
    assert {age: reached for age, (_, reached) in ai['ages'].items()} == {'Feudal': 12 * minute, 'Castle': 24 * minute}
    assert ai['ages_estimated'] == ['Feudal', 'Castle'] and ai['apm'] is None and ai['villagers'] == 1
    value = analysis_embed(report).fields[1].value
    assert 'Feudal by 12:00 · Castle by 24:00' in value and 'AI player' in value
