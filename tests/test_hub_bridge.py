"""The Bot Hub bridge runs the real commands and returns their cards as embed dicts."""
import asyncio

import discord
import pytest
from discord.ext import commands

from bot.commands import AoE2Commands
from bot.hub_bridge import HubBridge, bind_arguments
from config import Config


def test_bind_arguments_matches_prefix_parsing():
    by_name = {c.name: c for c in AoE2Commands.__cog_commands__}
    assert bind_arguments(by_name['unit'], 'elite skirmisher britons') == ([], {'unit_name': 'elite skirmisher britons'})
    assert bind_arguments(by_name['compare'], 'Britons Franks') == (['Britons'], {'civ2': 'Franks'})
    assert bind_arguments(by_name['compare'], '"Britons" Franks') == (['Britons'], {'civ2': 'Franks'})
    assert bind_arguments(by_name['compare'], 'Britons') is None
    assert bind_arguments(by_name['unit'], '') is None
    assert bind_arguments(by_name['civs'], 'ignored') == ([], {})


@pytest.fixture
def bridge(live_retriever, monkeypatch, tmp_path):
    async def no_background_work(self):
        pass
    monkeypatch.setattr(AoE2Commands, 'cog_load', no_background_work)
    monkeypatch.setattr(Config, 'QUIZ_DB_PATH', str(tmp_path / 'quiz.sqlite3'))

    async def build():
        bot = commands.Bot(command_prefix='?', intents=discord.Intents.default())
        cog = AoE2Commands(bot)
        cog.retriever = live_retriever
        await bot.add_cog(cog)
        await bot.load_extension('bot.learn_commands')
        return bot

    loop = asyncio.new_event_loop()
    bot = loop.run_until_complete(build())
    bridge = HubBridge(bot, 'ws://unused/bot', 'token')
    bridge.run = loop.run_until_complete
    yield bridge
    loop.close()


@pytest.mark.network
def test_bridge_runs_commands(bridge):
    def ask(message):
        return bridge.run(bridge.on_message(message, {'name': 'web'}))

    [card] = ask('?unit knight')
    assert card['type'] == 'embed' and 'Knight' in card['embed']['title']
    assert ask('unit Knight')[0]['embed']['title'] == card['embed']['title']     # prefix optional
    assert ask('/counter knight')[0]['type'] == 'embed'

    heading, first, second = ask('?compare britons franks')
    assert heading['type'] == 'text' and 'Britons' in heading['text'] and 'Franks' in heading['text']
    assert first['type'] == second['type'] == 'embed'

    assert 'Missing an argument' in ask('?unit')[0]['text']
    assert 'admin-only' in ask('?updatedata')[0]['text']
    assert "don't know" in ask('?nonsense')[0]['text']
    assert ask('?help')[0]['type'] == 'embed'
    assert ask('?help unit')[0]['embed']['title'].startswith('?unit')
    [not_found] = ask('?unit qwertyuiopasdf')
    assert not_found['type'] == 'text'


@pytest.mark.network
def test_bridge_suggestions(bridge):
    def suggest(message):
        return bridge.run(bridge.on_suggest(message))

    assert {'?unit ', '?units '} <= set(suggest('?uni'))
    assert '?updatedata ' not in suggest('?up')
    assert '?unit Knight' in suggest('?unit kni')
    assert any(s.startswith('?compare britons Fr') for s in suggest('?compare britons fr'))
    assert suggest('?compare  ') is not None
    assert suggest('?ping x') == []


class _NoMapSources:
    def ranked_pool(self, ladder='1v1'):
        return None

    def map_descriptions(self):
        return None

    def win_rates(self, map_name, ladder='1v1'):
        return None


@pytest.mark.network
def test_bridge_map_command(bridge):
    bridge.bot.get_cog('LearningCommands').maps = _NoMapSources()     # no third-party calls

    def ask(message):
        return bridge.run(bridge.on_message(message, {'name': 'web'}))

    assert ask('?map arabia')[0]['embed']['title'] == '🗺️ Arabia: best civs (1v1)'
    team = ask('?map black forest team')[0]['embed']
    assert team['title'] == '🗺️ Black Forest: best civs (team)'
    assert [f['name'] for f in team['fields']][:2] == ['🛡️ Pocket', '🏹 Flank']
    assert 'Couldn' in ask('?map')[0]['embed']['description']
    assert "don't know a map" in ask('?map qwertyuiop')[0]['text']
    assert '?map Arabia' in bridge.run(bridge.on_suggest('?map ara'))
    franks = ask('?map arabia team franks')[0]['embed']
    assert franks['title'] == '🗺️ Franks on Arabia (team)' and 'Pocket' in franks['description']
    assert ask('?map franks arena')[0]['embed']['title'] == '🗺️ Franks on Arena (1v1)'
    assert '?map arabia Franks' in bridge.run(bridge.on_suggest('?map arabia fra'))
    arena = ask('?matchup franks britons arena')[0]['embed']
    assert arena['title'] == 'Franks  vs  Britons on Arena: game plan'
    assert "don't know a map" in ask('?matchup franks britons qwertyuiop')[0]['text']
    assert ask('?matchup franks britons')[0]['embed']['title'] == 'Franks  vs  Britons: game plan'
    assert '?matchup franks britons Arabia' in bridge.run(bridge.on_suggest('?matchup franks britons ara'))
    assert '?matchup franks Britons' in bridge.run(bridge.on_suggest('?matchup franks bri'))


def test_bot_info_lists_commands(bridge):
    info = bridge.bot_info()
    names = {c['name'] for c in info['commands']}
    assert {'civ', 'unit', 'counter', 'compare', 'help'} <= names
    assert 'updatedata' not in names
    assert info['prefix'] == '?' and info['name']


@pytest.mark.network
def test_bridge_quiz_buttons_and_learning_commands(bridge):
    def ask(message, visitor='browser-one-123'):
        return bridge.run(bridge.on_message(message, {'name': 'web', 'id': visitor}))

    question = ask('?quiz civs')
    assert [r['type'] for r in question] == ['embed', 'buttons']
    buttons = question[1]['buttons']
    assert len(buttons) == 4 and all(b['value'].startswith('?quiz answer ') for b in buttons)

    # another browser can't answer it
    assert "someone else" in ask(buttons[0]['value'], visitor='browser-two-456')[0]['text']
    result = ask(buttons[0]['value'])
    assert result[0]['type'] == 'embed' and result[0]['embed']['title'].startswith(('✅', '❌'))
    assert [b['label'] for b in result[1]['buttons']] == ['Next question', 'My progress']
    stats = ask('?quiz stats')
    assert '1' in stats[0]['embed']['description']

    assert ask('?vs knight vs halberdier')[0]['embed']['title'] == 'Knight  vs  Halberdier'
    assert ask('?matchup britons franks')[0]['embed']['title'] == 'Britons  vs  Franks: game plan'
    assert 'Britons' in ask('?counter knight britons')[0]['embed']['title']
    assert 'I need two units' in ask('?vs knight')[0]['text']

    suggestions = bridge.run(bridge.on_suggest('?vs knight vs hal'))
    assert '?vs knight vs Halberdier' in suggestions
    assert bridge.run(bridge.on_suggest('?quiz co')) == ['?quiz counters']
    assert bridge.run(bridge.on_suggest('?quiz ma')) == ['?quiz matchups']
