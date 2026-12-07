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
