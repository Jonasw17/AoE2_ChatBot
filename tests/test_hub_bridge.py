"""The Bot Hub bridge runs the real commands and returns their cards as embed dicts."""
import asyncio

import discord
import pytest
from discord.ext import commands

from bot.commands import AoE2Commands
from bot.hub_bridge import HubBridge, bind_arguments


def test_bind_arguments_matches_prefix_parsing():
    by_name = {c.name: c for c in AoE2Commands.__cog_commands__}
    assert bind_arguments(by_name['unit'], 'elite skirmisher britons') == ([], {'unit_name': 'elite skirmisher britons'})
    assert bind_arguments(by_name['compare'], 'Britons Franks') == (['Britons'], {'civ2': 'Franks'})
    assert bind_arguments(by_name['compare'], '"Britons" Franks') == (['Britons'], {'civ2': 'Franks'})
    assert bind_arguments(by_name['compare'], 'Britons') is None
    assert bind_arguments(by_name['unit'], '') is None
    assert bind_arguments(by_name['civs'], 'ignored') == ([], {})


@pytest.fixture
def bridge(live_retriever, monkeypatch):
    async def no_background_work(self):
        pass
    monkeypatch.setattr(AoE2Commands, 'cog_load', no_background_work)

    async def build():
        bot = commands.Bot(command_prefix='?', intents=discord.Intents.default())
        cog = AoE2Commands(bot)
        cog.retriever = live_retriever
        await bot.add_cog(cog)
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


def test_bot_info_lists_commands(bridge):
    info = bridge.bot_info()
    names = {c['name'] for c in info['commands']}
    assert {'civ', 'unit', 'counter', 'compare', 'help'} <= names
    assert 'updatedata' not in names
    assert info['prefix'] == '?' and info['name']
