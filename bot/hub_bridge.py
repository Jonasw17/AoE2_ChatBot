"""
Bot Hub bridge: answer messages from the web hub with the same commands and cards as Discord.

The hub sends plain text like "?unit knight". The bridge finds the command, runs its callback
with a stand-in context that collects whatever the command sends, and returns those messages
and embeds (as embed dicts) to the hub. No command needs to know whether it runs for Discord
or the web.
"""
import inspect
import logging
import typing
from types import SimpleNamespace

import discord

from bot.help import ADMIN_ONLY, SECTIONS, _signature, _split_doc, build_command_embed, build_overview_embed
from bot.hub_client import HubClient
from bot.hub_client import embed as embed_reply
from bot.hub_client import text as text_reply
from config import Config

log = logging.getLogger(__name__)

HUB_COLOR = 0x5865F2
SUGGESTERS = {
    'civ': 'suggest_civs',
    'compare': 'suggest_civs',
    'unit': 'suggest_units',
    'counter': 'suggest_units',
    'tech': 'suggest_techs',
    'building': 'suggest_buildings',
    'matchup': 'suggest_civs',
    'vs': 'suggest_units',
    'map': 'suggest_map_query',
}
QUIZ_OPTIONS = ['civs', 'counters', 'units', 'matchups', 'stats']


class _Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class HubContext:
    """Just enough of commands.Context for the AoE2 commands: send(), defer(), typing()."""

    def __init__(self, bot, hub_user='web', attachments=None):
        self.bot = bot
        self.hub_user = hub_user      # identifies the web visitor (quiz progress)
        self.attachments = list(attachments or [])   # hub files: .name .size .type, await read()
        self.prefix = Config.COMMAND_PREFIX
        self.clean_prefix = Config.COMMAND_PREFIX
        self.author = SimpleNamespace(id=0, name='web', guild_permissions=None)
        self.guild = None
        self.interaction = None
        self.replies = []

    async def send(self, content=None, *, embed=None, embeds=None, view=None, **_ignored):
        if content:
            self.replies.append(text_reply(content))
        for item in ([embed] if embed is not None else []) + list(embeds or []):
            self.replies.append(embed_reply(item.to_dict()))
        buttons = view_buttons(view)
        if buttons:
            self.replies.append({'type': 'buttons', 'buttons': buttons})

    reply = send

    async def defer(self, **_ignored):
        pass

    def typing(self, **_ignored):
        return _Typing()


def view_buttons(view):
    """Discord buttons that also carry a text command (`hub_command`) -> hub buttons."""
    if view is None:
        return []
    buttons = []
    for item in getattr(view, 'children', []):
        command = getattr(item, 'hub_command', None)
        if command:
            buttons.append({'label': str(item.label or command)[:80], 'value': command})
    view.stop()   # the web never clicks the Discord view itself
    return buttons


def _split_args(rest, count):
    """Split off `count` leading words (quotes group words), returning (words, remainder)."""
    words = []
    rest = rest.strip()
    for _ in range(count):
        if not rest:
            break
        if rest[0] in '"\'' and rest.find(rest[0], 1) > 0:
            end = rest.find(rest[0], 1)
            words.append(rest[1:end])
            rest = rest[end + 1:].strip()
        else:
            word, _, rest = rest.partition(' ')
            words.append(word)
            rest = rest.strip()
    return words, rest


def _is_attachment(param):
    """A discord.Attachment parameter: filled from uploaded files, never from text."""
    annotation = param.annotation
    return annotation is discord.Attachment or discord.Attachment in typing.get_args(annotation)


def bind_arguments(command, rest):
    """Map 'Britons Franks' onto the callback's parameters like discord.py's prefix parser.
    File parameters are skipped; commands read hub files from ctx.attachments.

    Returns (args, kwargs), or None when a required argument is missing.
    """
    params = list(inspect.signature(command.callback).parameters.values())
    if params and params[0].name == 'self':
        params = params[1:]
    params = [p for p in params[1:] if not _is_attachment(p)]   # [1:]: ctx
    positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    keyword_only = [p for p in params if p.kind == p.KEYWORD_ONLY]

    words, rest = _split_args(rest, len(positional))
    args = []
    for param, value in zip(positional, words + [None] * len(positional)):
        if value is None:
            if param.default is param.empty:
                return None
            break
        args.append(value)

    kwargs = {}
    if keyword_only:
        param = keyword_only[0]
        if rest:
            kwargs[param.name] = rest
        elif param.default is param.empty:
            return None
    return args, kwargs


class HubBridge:
    def __init__(self, bot, url, token):
        self.bot = bot
        self.client = HubClient(url, token, self.bot_info(), self.on_message, self.on_suggest)

    # ---------------- info shown in the hub ----------------

    def bot_info(self):
        prefix = Config.COMMAND_PREFIX
        by_name = {c.name: c for c in self.bot.commands if not c.hidden}
        listed, entries = set(), []
        sections = [(title, list(names)) for title, names in SECTIONS]
        sections[-1][1].extend(sorted(set(by_name) - {n for _, names in SECTIONS for n in names}))
        for title, names in sections:
            group = title.split(' ', 1)[-1]
            for name in names:
                command = by_name.get(name)
                if name == 'help' and name not in listed:
                    entries.append({'name': 'help', 'usage': '[command]', 'group': group,
                                    'description': 'Show all commands, or details for one'})
                    listed.add(name)
                if not command or name in listed or name in ADMIN_ONLY:
                    continue
                listed.add(name)
                summary, usage = _split_doc(command)
                entries.append({'name': name, 'usage': _signature(command), 'group': group,
                                'description': summary + (f' (e.g. {usage})' if usage else '')})

        user = self.bot.user
        return {
            'name': user.display_name if user else 'AoE2 Companion',
            'description': 'Age of Empires II: DE civs, units, counters and techs',
            'avatar': str(user.display_avatar.url) if user else '',
            'color': HUB_COLOR,
            'prefix': prefix,
            'placeholder': f'Ask about a civ, unit or tech, e.g. {prefix}unit knight',
            'commands': entries,
        }

    async def refresh_info(self):
        """Call after logging in to Discord, so the hub shows the bot's real name and avatar."""
        await self.client.update_info(self.bot_info())

    # ---------------- messages ----------------

    @staticmethod
    def _strip_prefix(message):
        message = message.strip()
        for prefix in (Config.COMMAND_PREFIX, '/'):
            if prefix and message.startswith(prefix):
                return message[len(prefix):].lstrip()
        return message

    async def on_message(self, message, user, attachments=None):
        """Answer one hub message. The hub client passes attachments (files people attached)
        when the hub supports them; a replay sent without a command is analysed."""
        prefix = Config.COMMAND_PREFIX
        body = self._strip_prefix(message or '')
        if not body and any(getattr(a, 'name', '').lower().endswith(('.aoe2record', '.zip'))
                            for a in attachments or []):
            body = 'analyze'
        name, _, rest = body.partition(' ')
        name = name.lower()

        if not name or name == 'help':
            target = self.bot.get_command(rest.strip().lower()) if rest.strip() else None
            if rest.strip() and not target:
                return [text_reply(f"No command called `{rest.strip()}`. Use `{prefix}help` to see all commands.")]
            return [embed_reply((build_command_embed(target, prefix) if target
                           else build_overview_embed(self.bot, prefix)).to_dict())]

        command = self.bot.get_command(name)
        if command is None or command.hidden:
            return [text_reply(f"I don't know `{prefix}{name}`. Use `{prefix}help` to see all commands.")]
        if command.checks or command.name in ADMIN_ONLY:
            return [text_reply(f"`{prefix}{command.name}` is admin-only. Run it in Discord.")]

        bound = bind_arguments(command, rest)
        if bound is None:
            usage = f"{prefix}{command.name} {_signature(command)}".strip()
            return [text_reply(f"Missing an argument. Usage: `{usage}`")]
        args, kwargs = bound

        hub_user = str((user or {}).get('id') or (user or {}).get('name') or 'web')[:64]
        ctx = HubContext(self.bot, hub_user, attachments)
        if command.cog is not None:
            await command.callback(command.cog, ctx, *args, **kwargs)
        else:
            await command.callback(ctx, *args, **kwargs)
        return ctx.replies

    # ---------------- autocomplete ----------------

    async def on_suggest(self, message):
        prefix = Config.COMMAND_PREFIX
        body = self._strip_prefix(message)
        if ' ' not in body:
            names = sorted(c.name for c in self.bot.commands
                           if not c.hidden and c.name not in ADMIN_ONLY and c.name.startswith(body.lower()))
            if 'help'.startswith(body.lower()) and 'help' not in names:
                names.append('help')
            return [f'{prefix}{name} ' for name in names][:15]

        name, _, rest = body.partition(' ')
        name = name.lower()
        if name == 'quiz':
            return [f'{prefix}quiz {o}' for o in QUIZ_OPTIONS if o.startswith(rest.strip().lower())]
        cog = self.bot.get_cog('AoE2Commands')
        method = SUGGESTERS.get(name)
        if not cog or not method:
            return []
        lead = ''
        civs, after = _split_args(rest, 2)
        if name == 'matchup' and len(civs) == 2 and (rest.endswith(' ') or after):
            # ?matchup britons franks ara -> maps
            lead, rest, method = f"{civs[0]} {civs[1]} ", after, 'suggest_maps'
        elif name in ('compare', 'matchup'):
            words, remainder = _split_args(rest, 1)
            if words and (rest.endswith(' ') or remainder):
                lead, rest = words[0] + ' ', remainder
        elif name == 'vs':
            head, sep, tail = rest.rpartition(' vs ')
            if sep:
                lead, rest = head + ' vs ', tail
        items = getattr(cog.retriever, method)(rest)
        return [f'{prefix}{name} {lead}{item}' for item in items[:15]]


def bind_hub(bot):
    """Start the hub connection when HUB_URL and HUB_TOKEN are set. Returns the bridge or None."""
    if not (Config.HUB_URL and Config.HUB_TOKEN):
        return None
    bridge = HubBridge(bot, Config.HUB_URL, Config.HUB_TOKEN)
    log.info("Bot Hub enabled: connecting to %s", Config.HUB_URL)
    return bridge
