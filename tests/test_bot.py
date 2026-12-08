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
    assert {'vs', 'matchup', 'quiz', 'lastgame'} <= names


def test_slash_command_texts_fit_discord_limits():
    from bot.learn_commands import LearningCommands
    for cog in (AoE2Commands, LearningCommands):
        for command in cog.__cog_commands__:
            app_command = command.app_command
            assert len(str(app_command.description)) <= 100, command.name
            for param in app_command._params.values():
                assert len(str(param.description)) <= 100, (command.name, param.name)
