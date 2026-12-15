"""
Learning commands: ?vs (1v1 calculator), ?matchup (civ vs civ), ?map (civ picks per map),
?analyze (replay analysis), ?quiz (spaced repetition) and ?lastgame (your last match via aoe2companion).
"""
import asyncio
import logging
import os
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from bot.learn_formatting import (analysis_embed, lastgame_embed, map_civ_embed, map_embed, map_pool_embed, matchup_embed,
                                  quiz_question_embed, quiz_result_embed, quiz_stats_embed, replay_debug_embed,
                                  vs_embed)
from config import Config
from manager.maps import MAP_LADDERS, MapSources, map_key
from manager.players import PlayerLookup, PlayerLookupError
from manager.quiz import CATEGORIES, LETTERS, Quiz
from manager.replays.analysis import ReplayAnalyzer, apply_match_info
from manager.replays.debug import diagnose
from manager.replays.reader import MATCH_ID, MAX_REPLAY_BYTES, ReplayError, read_replay

log = logging.getLogger(__name__)

LEADERBOARDS = {'1v1': 'rm_1v1', 'team': 'rm_team', 'ew': 'ew_1v1'}
REPLAY_EXTENSIONS = ('.aoe2record', '.zip')
ANALYZE_TIMEOUT = 60


def _file_name(attachment):
    """Discord attachments have .filename, Bot Hub attachments have .name."""
    return getattr(attachment, 'filename', None) or getattr(attachment, 'name', '') or ''


def replay_files(ctx, replay=None):
    """Attached files that look like replays: the slash option, the message's files on Discord,
    or the files sent with a Bot Hub message."""
    files = [replay] if replay else []
    message = getattr(ctx, 'message', None)
    files += list(getattr(message, 'attachments', None) or [])
    files += list(getattr(ctx, 'attachments', None) or [])
    seen, result = set(), []
    for file in files:
        if id(file) not in seen and _file_name(file).lower().endswith(REPLAY_EXTENSIONS):
            seen.add(id(file))
            result.append(file)
    return result


def _retriever(interaction):
    cog = interaction.client.get_cog('AoE2Commands')
    return cog.retriever if cog else None


def _choices(names):
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]


async def vs_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    if not retriever:
        return []
    head, sep, tail = current.rpartition(' vs ')
    if sep:
        return _choices([f"{head} vs {s}" for s in retriever.suggest_units(tail)])
    return _choices([f"{s} vs " for s in retriever.suggest_units(current)])


async def civ_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    return _choices(retriever.suggest_civs(current)) if retriever else []


async def map_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    return _choices(retriever.suggest_map_query(current)) if retriever else []


async def quiz_autocomplete(interaction, current):
    options = list(CATEGORIES) + ['stats']
    return _choices([o for o in options if o.startswith((current or '').lower())])


def user_key(ctx_or_interaction):
    hub_user = getattr(ctx_or_interaction, 'hub_user', None)
    if hub_user:
        return f'web:{hub_user}'
    user = getattr(ctx_or_interaction, 'author', None) or getattr(ctx_or_interaction, 'user', None)
    return f'discord:{user.id}'


# ----------------------------------------------------------------------
# Quiz buttons. Every button also carries `hub_command`, the text command that does the same
# thing, so the web hub can show the buttons too.
# ----------------------------------------------------------------------

class _AnswerButton(discord.ui.Button):
    def __init__(self, view_, index, option, token):
        super().__init__(label=f"{LETTERS[index]}. {option}"[:80], style=discord.ButtonStyle.secondary)
        self.index = index
        self.hub_command = f"{Config.COMMAND_PREFIX}quiz answer {token} {LETTERS[index]}"
        self.quiz_view = view_

    async def callback(self, interaction):
        await self.quiz_view.on_answer(interaction, self.index)


class QuizView(discord.ui.View):
    def __init__(self, cog, token, question, owner, category):
        super().__init__(timeout=600)
        self.cog, self.token, self.owner, self.category = cog, token, owner, category
        for index, option in enumerate(question.options):
            self.add_item(_AnswerButton(self, index, option, token))

    async def on_answer(self, interaction, index):
        if user_key(interaction) != self.owner:
            await interaction.response.send_message(
                f"That's someone else's question. Start your own with `{Config.COMMAND_PREFIX}quiz`.",
                ephemeral=True)
            return
        result = self.cog.quiz.answer(self.token, index, self.owner)
        if isinstance(result, str):
            await interaction.response.send_message(result, ephemeral=True)
            return
        self.stop()
        await interaction.response.edit_message(embed=quiz_result_embed(result),
                                                view=NextView(self.cog, self.owner, self.category))


class _NextButton(discord.ui.Button):
    def __init__(self, view_, category):
        super().__init__(label='Next question', style=discord.ButtonStyle.primary, emoji='➡️')
        self.hub_command = f"{Config.COMMAND_PREFIX}quiz {category}"
        self.next_view = view_

    async def callback(self, interaction):
        await self.next_view.on_next(interaction)


class _StatsButton(discord.ui.Button):
    def __init__(self, view_):
        super().__init__(label='My progress', style=discord.ButtonStyle.secondary, emoji='📈')
        self.hub_command = f"{Config.COMMAND_PREFIX}quiz stats"
        self.next_view = view_

    async def callback(self, interaction):
        stats = self.next_view.cog.quiz.stats(user_key(interaction))
        await interaction.response.send_message(
            embed=quiz_stats_embed(stats, interaction.user.display_name, Config.COMMAND_PREFIX),
            ephemeral=True)


class NextView(discord.ui.View):
    def __init__(self, cog, owner, category):
        super().__init__(timeout=600)
        self.cog, self.owner, self.category = cog, owner, category
        self.add_item(_NextButton(self, category))
        self.add_item(_StatsButton(self))

    async def on_next(self, interaction):
        if user_key(interaction) != self.owner:
            await interaction.response.send_message(
                f"Start your own quiz with `{Config.COMMAND_PREFIX}quiz`.", ephemeral=True)
            return
        token, question = self.cog.quiz.next_question(self.owner, self.category)
        if not question:
            await interaction.response.send_message("No questions available right now.", ephemeral=True)
            return
        self.stop()
        await interaction.response.edit_message(
            embed=quiz_question_embed(question, self.cog.quiz.pending[token]['category']),
            view=QuizView(self.cog, token, question, self.owner, self.category))


class LearningCommands(commands.Cog):
    """Learn the game: matchups, a 1v1 calculator, a quiz and your last game."""

    def __init__(self, bot, retriever):
        self.bot = bot
        self.retriever = retriever
        db_path = Config.QUIZ_DB_PATH or os.path.join(Config.DATA_CACHE_DIR, 'quiz.sqlite3')
        self.quiz = Quiz(retriever, db_path)
        self.players = PlayerLookup(user_agent=Config.PLAYER_API_USER_AGENT)
        self.analyzer = ReplayAnalyzer(retriever.data_manager, retriever.planner)
        self._warned_versions = set()
        self.maps = MapSources(user_agent=Config.PLAYER_API_USER_AGENT, stats_url=Config.MAP_STATS_URL,
                               stats_max_age_days=Config.MAP_STATS_MAX_AGE_DAYS)

    # ------------------------------------------------------------------
    # ?vs
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="vs")
    @app_commands.describe(units="Two units, optionally with civs: knight vs halberdier britons")
    @app_commands.autocomplete(units=vs_autocomplete)
    async def versus(self, ctx, *, units: str):
        """Who wins a 1v1, and who wins for equal resources.  Usage: ?vs knight vs halberdier"""
        report = self.retriever.get_vs_report(units)
        if not report:
            await ctx.send(f"I need two units, e.g. `{Config.COMMAND_PREFIX}vs knight vs halberdier` or "
                           f"`{Config.COMMAND_PREFIX}vs paladin franks vs halberdier britons`.")
            return
        await ctx.send(embed=vs_embed(report, Config.COMMAND_PREFIX))

    # ------------------------------------------------------------------
    # ?matchup
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="matchup")
    @app_commands.describe(civ1="Your civilization", civ2="The opponent's civilization",
                           map_name="Optional: the map, for a plan that fits it and win rates there")
    @app_commands.rename(map_name='map')
    @app_commands.autocomplete(civ1=civ_autocomplete, civ2=civ_autocomplete, map_name=map_autocomplete)
    async def matchup(self, ctx, civ1: str, civ2: str, *, map_name: str = ''):
        """Game plan vs a civ, optionally on a map.  Usage: ?matchup Britons Franks arabia"""
        profile = None
        if map_name:
            await ctx.defer()
            descriptions = await asyncio.to_thread(self.maps.map_descriptions) or {}
            matched = self.retriever.match_map(map_name, [n for n, _ in descriptions.values()])
            if not matched:
                await ctx.send(f"I don't know a map called **{discord.utils.escape_markdown(map_name)}**. "
                               f"`{Config.COMMAND_PREFIX}map` lists the current ranked maps.")
                return
            profile = self.retriever.map_picker.profile_for(
                matched, descriptions.get(map_key(matched), (matched, ''))[1])
        report = self.retriever.get_matchup(civ1, civ2, profile)
        if not report:
            await ctx.send(f"Could not find one or both civilizations. Use `{Config.COMMAND_PREFIX}civs`.")
            return
        on_map = None
        if profile:
            stats = await asyncio.to_thread(self.maps.win_rates, profile['name'], '1v1')
            on_map = self._map_rows(profile, [report['civ1']['name'], report['civ2']['name']], stats)
        await ctx.send(embed=matchup_embed(report, Config.COMMAND_PREFIX, on_map))

    def _map_rows(self, profile, civs, stats):
        """{'profile', 'stats', 'rows': [(civ, fit, win rate)]} for civs on a map (1v1)."""
        picker = self.retriever.map_picker
        fresh = stats if stats and not stats['stale'] else None
        rows = [(civ, picker.civ_fit(profile, civ), fresh and MapSources.civ_win_rate(fresh, civ))
                for civ in civs]
        return {'profile': profile, 'stats': stats, 'rows': rows}

    # ------------------------------------------------------------------
    # ?map
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="map")
    @app_commands.describe(query="A map, optionally team and a civ: arabia, black forest team, arabia franks. "
                                 "Empty: the current ranked pool")
    @app_commands.autocomplete(query=map_autocomplete)
    async def map_command(self, ctx, *, query: str = ''):
        """Best civs for a ranked map, or how one civ does there.  Usage: ?map arabia  or  ?map arabia franks"""
        await ctx.defer()
        words = query.split()
        ladder = '1v1'
        if words and words[-1].lower() in MAP_LADDERS:
            ladder = MAP_LADDERS[words.pop().lower()]
        elif len(words) > 2 and words[-2].lower() in MAP_LADDERS:      # ?map arabia team franks
            ladder = MAP_LADDERS[words.pop(-2).lower()]
        name = ' '.join(words)
        picker = self.retriever.map_picker

        if not name:
            solo, team = await asyncio.gather(asyncio.to_thread(self.maps.ranked_pool, '1v1'),
                                              asyncio.to_thread(self.maps.ranked_pool, 'team'))
            pools = {'1v1': solo, 'team': team}
            await ctx.send(embed=map_pool_embed(pools, picker.profile_for, Config.COMMAND_PREFIX))
            return

        descriptions = await asyncio.to_thread(self.maps.map_descriptions) or {}
        matched, civ = self.retriever.split_map_and_civ(name, [n for n, _ in descriptions.values()])
        if not matched:
            await ctx.send(f"I don't know a map called **{discord.utils.escape_markdown(name)}**. "
                           f"`{Config.COMMAND_PREFIX}map` lists the current ranked maps.")
            return
        description = descriptions.get(map_key(matched), (matched, ''))[1]
        profile = picker.profile_for(matched, description)
        stats = await asyncio.to_thread(self.maps.win_rates, profile['name'], ladder)
        fit = civ and picker.civ_fit(profile, civ, ladder)
        if fit:
            plan = self.retriever.planner.map_plan(civ, profile)
            await ctx.send(embed=map_civ_embed(profile, fit, ladder, stats, Config.COMMAND_PREFIX, plan))
            return
        picks = picker.picks(profile, ladder)
        await ctx.send(embed=map_embed(profile, picks, ladder, stats, Config.COMMAND_PREFIX,
                                       civ_names=self.retriever.get_all_civs()))

    # ------------------------------------------------------------------
    # ?analyze
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="analyze", aliases=["analyse", "replay"])
    @app_commands.describe(replay="Your .aoe2record replay, or the .zip from aoe2companion",
                           match="Or an aoe2companion match link or match id")
    async def analyze(self, ctx, replay: Optional[discord.Attachment] = None, *, match: str = ''):
        """Analyse a replay: age-ups, build order, army, eco and the matchup plan.  Usage: ?analyze 526959250"""
        await ctx.defer()
        loaded = await self._replay_upload(ctx, replay, match, 'analyze')
        if loaded is None:
            return
        try:
            parsed = await asyncio.wait_for(asyncio.to_thread(read_replay, *loaded), ANALYZE_TIMEOUT)
        except ReplayError as e:
            await ctx.send(f"Couldn't read that replay: {e}.")
            return
        except asyncio.TimeoutError:
            await ctx.send("Reading that replay took too long.")
            return

        info = None
        if parsed.match_id:
            try:
                info = await asyncio.to_thread(self.players.match, parsed.match_id)
            except PlayerLookupError:
                info = None     # the replay alone is enough
        apply_match_info(parsed, info)
        report = self.analyzer.analyze(parsed, match_info=bool(info))
        if parsed.source == 'backup':
            await self._warn_admins(parsed)
        await ctx.send(embed=analysis_embed(report, Config.COMMAND_PREFIX))

    @commands.hybrid_command(name="replaydebug", aliases=["replaycheck"])
    @app_commands.describe(replay="The .aoe2record replay, or the .zip from aoe2companion",
                           match="Or an aoe2companion match link or match id")
    async def replaydebug(self, ctx, replay: Optional[discord.Attachment] = None, *, match: str = ''):
        """For after a game update: where the replay parser breaks, to patch it.  Usage: ?replaydebug 526959250"""
        await ctx.defer()
        loaded = await self._replay_upload(ctx, replay, match, 'replaydebug')
        if loaded is None:
            return
        try:
            report = await asyncio.wait_for(asyncio.to_thread(diagnose, *loaded), ANALYZE_TIMEOUT)
        except ReplayError as e:
            await ctx.send(f"Couldn't read that replay: {e}.")
            return
        except asyncio.TimeoutError:
            await ctx.send("Checking that replay took too long.")
            return
        await ctx.send(embed=replay_debug_embed(report, Config.COMMAND_PREFIX))

    async def _replay_upload(self, ctx, replay, match, command):
        """(bytes, filename) of the attached replay, or of the match's replay downloaded from the
        game's servers; None after telling the user why not."""
        prefix = Config.COMMAND_PREFIX
        files = replay_files(ctx, replay)
        match_id = MATCH_ID.search(match or '')
        if files:
            file = files[0]
            if (getattr(file, 'size', 0) or 0) > MAX_REPLAY_BYTES:
                await ctx.send(f"That file is too big for a replay (max {MAX_REPLAY_BYTES // 2**20} MB).")
                return None
            return await file.read(), _file_name(file)
        if match_id:
            try:
                data = await self._download_replay(ctx, int(match_id.group(1)))
            except PlayerLookupError as e:
                await ctx.send(f"Can't get that replay right now: {e}.")
                return None
            return (data, f'AgeIIDE_Replay_{match_id.group(1)}.zip') if data is not None else None
        await ctx.send(f"Attach a replay (`.aoe2record`, or the `.zip` from aoe2companion) to "
                       f"`{prefix}{command}`, or give a match: `{prefix}{command} 526959250` or an "
                       f"aoe2companion match link.")
        return None

    async def _download_replay(self, ctx, match_id):
        """Replay bytes for an aoe2companion match id, or None after telling the user why not."""
        info = await asyncio.to_thread(self.players.match, match_id)
        if not info:
            await ctx.send(f"No match **{match_id}** on aoe2companion.")
            return None
        profiles = [p.get('profileId') for team in info.get('teams') or [] for p in team.get('players') or []
                    if p.get('profileId')]
        data = await asyncio.to_thread(self.players.download_replay, match_id, profiles, MAX_REPLAY_BYTES)
        if data is None:
            await ctx.send("That match has no replay on the game's servers (they keep them for a few "
                           "weeks, and only when the game was recorded). Attach the `.aoe2record` instead.")
        return data

    async def _warn_admins(self, replay):
        """Tell the bot admins once per game version that the replay parser needs a patch."""
        version = replay.save_version
        if version in self._warned_versions:
            return
        self._warned_versions.add(version)
        message = (f"⚠️ The replay parser can't read the header of game version **{version}** "
                   f"({replay.game_version}) yet, so ?analyze runs in backup mode.\n"
                   f"Attach a replay to `{Config.COMMAND_PREFIX}replaydebug` (or run "
                   f"`python scripts/replay_debug.py <replay>`) to find the change, then patch "
                   f"`manager/replays/header.py`.\nError: `{replay.header_error[:300]}`")
        log.warning("Replay parser can't read game version %s: %s", version, replay.header_error)
        for admin_id in Config.BOT_ADMIN_IDS:
            try:
                user = self.bot.get_user(admin_id) or await self.bot.fetch_user(admin_id)
                await user.send(message)
            except Exception:       # noqa: BLE001 - a DM that can't be sent shouldn't break ?analyze
                log.exception("Couldn't DM bot admin %s about the replay parser", admin_id)

    # ------------------------------------------------------------------
    # ?quiz
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="quiz")
    @app_commands.describe(option="civs, counters, units, matchups, or stats (empty: a random topic)")
    @app_commands.autocomplete(option=quiz_autocomplete)
    async def quiz_command(self, ctx, *, option: str = ''):
        """Quiz yourself; missed questions come back sooner.  Usage: ?quiz civs"""
        words = option.lower().split()
        me = user_key(ctx)

        if words[:1] == ['answer'] and len(words) >= 3:
            result = self.quiz.answer(words[1], words[2], me)
            if isinstance(result, str):
                await ctx.send(result)
                return
            await ctx.send(embed=quiz_result_embed(result), view=NextView(self, me, result['category']))
            return

        if words[:1] in (['stats'], ['progress'], ['score']):
            name = getattr(ctx, 'hub_user', None) or ctx.author.display_name
            await ctx.send(embed=quiz_stats_embed(self.quiz.stats(me), name, Config.COMMAND_PREFIX))
            return

        category = words[0] if words and words[0] in CATEGORIES else None
        if words and not category:
            await ctx.send(f"Topics: {', '.join(f'`{c}`' for c in CATEGORIES)}, or `stats`.")
            return
        token, question = self.quiz.next_question(me, category)
        if not question:
            await ctx.send("No questions available right now; is the game data loaded?")
            return
        await ctx.send(embed=quiz_question_embed(question, self.quiz.pending[token]['category']),
                       view=QuizView(self, token, question, me, category))

    # ------------------------------------------------------------------
    # ?lastgame
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="lastgame")
    @app_commands.describe(player="Player name or aoe2companion profile id; add 1v1 or team to filter")
    async def lastgame(self, ctx, *, player: str):
        """A player's last game: civs, map, result and rating.  Usage: ?lastgame TheViper"""
        words = player.split()
        leaderboard = LEADERBOARDS.get(words[-1].lower()) if len(words) > 1 else None
        name = ' '.join(words[:-1]) if leaderboard else player
        try:
            profile = await asyncio.to_thread(self.players.find_profile, name)
            if not profile:
                await ctx.send(f"No player called **{discord.utils.escape_markdown(name)}** on aoe2companion.")
                return
            match = await asyncio.to_thread(self.players.last_match, profile['profileId'], leaderboard)
        except PlayerLookupError as e:
            await ctx.send(f"Can't look that up right now: {e}.")
            return
        if not match:
            await ctx.send(f"No recent games for **{discord.utils.escape_markdown(profile.get('name', name))}**.")
            return
        summary = self.players.summarize(match, profile['profileId'])
        await ctx.send(embed=lastgame_embed(summary, profile, self.players.profile_url(profile['profileId']),
                                            Config.COMMAND_PREFIX))


async def setup(bot):
    base = bot.get_cog('AoE2Commands')
    if base is None:
        raise RuntimeError("Load bot.commands before bot.learn_commands")
    await bot.add_cog(LearningCommands(bot, base.retriever))
