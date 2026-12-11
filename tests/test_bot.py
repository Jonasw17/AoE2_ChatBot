"""Offline smoke test: the cog module imports and registers the expected commands."""
from bot.commands import AoE2Commands


def test_cog_registers_hybrid_commands():
    names = {command.name for command in AoE2Commands.__cog_commands__}
    assert {'civ', 'civs', 'unit', 'units', 'counter', 'tech', 'techs', 'building',
            'buildings', 'compare', 'patch', 'datainfo', 'updatedata', 'checkupdates',
            'commands'} <= names


def test_slash_commands_have_autocomplete():
    commands = {command.name: command for command in AoE2Commands.__cog_commands__}
    for name, param in [('civ', 'civ_name'), ('unit', 'unit_name'), ('counter', 'unit_name'),
                        ('tech', 'tech_name'), ('building', 'building_name'),
                        ('compare', 'civ1'), ('compare', 'civ2')]:
        app_command = commands[name].app_command
        assert app_command is not None, name
        assert app_command._params[param].autocomplete is not None, (name, param)


def test_learning_cog_registers_commands():
    from bot.learn_commands import LearningCommands
    names = {command.name for command in LearningCommands.__cog_commands__}
    assert {'vs', 'matchup', 'map', 'analyze', 'replaydebug', 'quiz', 'lastgame'} <= names


def test_slash_command_texts_fit_discord_limits():
    from bot.learn_commands import LearningCommands
    for cog in (AoE2Commands, LearningCommands):
        for command in cog.__cog_commands__:
            app_command = command.app_command
            assert len(str(app_command.description)) <= 100, command.name
            for param in app_command._params.values():
                assert len(str(param.description)) <= 100, (command.name, param.name)


def test_update_channel_ids_accept_a_comma_separated_list():
    from config import _int_list
    assert _int_list('') == []
    assert _int_list('123') == [123]
    assert _int_list(' 111, 222 ,,abc,333 ') == [111, 222, 333]


def test_update_is_announced_in_every_channel_even_if_one_fails(monkeypatch):
    import asyncio
    import discord
    from types import SimpleNamespace
    from config import Config

    sent = []

    class Channel:
        def __init__(self, channel_id):
            self.id = channel_id

        async def send(self, embed):
            if self.id == 222:
                raise discord.DiscordException('missing permissions')
            sent.append(self.id)

    bot = SimpleNamespace(get_channel=Channel)
    cog = SimpleNamespace(bot=bot, _update_embed=lambda result: discord.Embed(title='x'))
    monkeypatch.setattr(Config, 'UPDATE_CHANNEL_IDS', [111, 222, 333])
    asyncio.run(AoE2Commands._announce_update(cog, result=None))
    assert sent == [111, 333]
