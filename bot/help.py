"""
Embed-based help: `?help` / `/commands` show a grouped overview, `?help <command>` shows details.
"""
import re

import discord
from discord.ext import commands

# Overview layout. Commands not listed here are added under "Other" automatically.
SECTIONS = [
    ("🏰 Civilizations", ["civs", "civ", "compare"]),
    ("⚔️ Units", ["units", "unit", "counter"]),
    ("🎓 Learn", ["vs", "matchup", "map", "analyze", "quiz", "lastgame"]),
    ("📜 Technologies & Buildings", ["techs", "tech", "buildings", "building"]),
    ("🔄 Game Data", ["patch", "datainfo", "checkupdates", "updatedata", "replaydebug"]),
    ("ℹ️ Other", ["commands", "info", "ping", "help"]),
]

ADMIN_ONLY = {"updatedata"}
COLOR = discord.Color.blurple()


def _split_doc(command):
    """'Get civ info.  Usage: ?civ Britons' -> ('Get civ info', '?civ Britons')"""
    doc = (command.help or command.short_doc or "").strip()
    summary, _, usage = doc.partition("Usage:")
    summary = summary.strip().rstrip(".")
    summary = re.sub(r"\s*Admin only$", "", summary.rstrip(".")).rstrip(".")
    return summary, usage.strip()


def _signature(command):
    """`<civ_name>` -> `<civ>` so the overview reads naturally."""
    return re.sub(r"_name\b", "", command.signature)


def _usage_line(command, prefix):
    signature = _signature(command)
    return f"`{prefix}{command.name}{' ' + signature if signature else ''}`"


def _example(command, prefix):
    _, usage = _split_doc(command)
    return re.sub(r"^\?", prefix, usage) if usage else ""


def build_overview_embed(bot, prefix):
    by_name = {c.name: c for c in bot.commands if not c.hidden}
    listed = set()
    embed = discord.Embed(
        title="AoE2 Companion: Commands",
        description=(f"Use the `{prefix}` prefix or slash commands with autocomplete.\n"
                     f"Typos and shorthand work: `{prefix}unit skirms`, `{prefix}civ brits`."),
        color=COLOR,
    )

    sections = [(title, list(names)) for title, names in SECTIONS]
    leftovers = sorted(set(by_name) - {n for _, names in SECTIONS for n in names})
    if leftovers:
        sections[-1][1].extend(leftovers)

    for title, names in sections:
        lines = []
        for name in names:
            command = by_name.get(name)
            if not command or name in listed:
                continue
            listed.add(name)
            summary, _ = _split_doc(command)
            admin = " *(admin)*" if name in ADMIN_ONLY else ""
            lines.append(f"{_usage_line(command, prefix)}: {summary}{admin}")
        if lines:
            embed.add_field(name=title, value="\n".join(lines), inline=False)

    embed.set_footer(text=f"{prefix}help <command> for details and examples")
    return embed


def build_command_embed(command, prefix):
    summary, _ = _split_doc(command)
    embed = discord.Embed(title=_usage_line(command, prefix).strip("`"),
                          description=summary + ("." if summary else ""), color=COLOR)
    example = _example(command, prefix)
    if example:
        embed.add_field(name="Example", value=f"`{example}`", inline=False)
    if command.aliases:
        embed.add_field(name="Aliases",
                        value=", ".join(f"`{prefix}{a}`" for a in command.aliases), inline=False)
    if isinstance(command, commands.HybridCommand):
        embed.add_field(name="Slash command", value=f"`/{command.name}`", inline=True)
    if command.name in ADMIN_ONLY:
        embed.add_field(name="Access", value="Server admins and BOT_ADMIN_IDS", inline=True)
    return embed


class AoE2Help(commands.HelpCommand):
    """Replaces the default plain-text help."""

    async def send_bot_help(self, mapping):
        await self.context.send(embed=build_overview_embed(self.context.bot,
                                                           self.context.clean_prefix))

    async def send_cog_help(self, cog):
        await self.send_bot_help(None)

    async def send_command_help(self, command):
        await self.context.send(embed=build_command_embed(command, self.context.clean_prefix))

    async def send_group_help(self, group):
        await self.send_command_help(group)

    def command_not_found(self, string):
        return (f"No command called `{string}`. "
                f"Use `{self.context.clean_prefix}help` to see all commands.")

    async def send_error_message(self, error):
        await self.context.send(error)
