"""
Learning commands: ?vs (1v1 calculator), ?matchup (civ vs civ), ?map (civ picks per map),
?quiz (spaced repetition) and ?lastgame (your last match via aoe2companion).
"""
import asyncio
import logging
import os

import discord
from discord import app_commands
from discord.ext import commands

from bot.learn_formatting import (lastgame_embed, map_embed, map_pool_embed, matchup_embed,
                                  quiz_question_embed, quiz_result_embed, quiz_stats_embed, vs_embed)
from config import Config
from manager.maps import MapSources, map_key
from manager.players import PlayerLookup, PlayerLookupError
from manager.quiz import CATEGORIES, LETTERS, Quiz

log = logging.getLogger(__name__)

LEADERBOARDS = {'1v1': 'rm_1v1', 'team': 'rm_team', 'ew': 'ew_1v1'}
MAP_LADDERS = {'1v1': '1v1', 'team': 'team', 'tg': 'team', 'teams': 'team'}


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
    if not retriever:
        return []
    head, _, last = current.rpartition(' ')
    if head and last.lower() in MAP_LADDERS:
        return _choices([current])
    return _choices(retriever.suggest_maps(current))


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
    @app_commands.describe(civ1="Your civilization", civ2="The opponent's civilization")
    @app_commands.autocomplete(civ1=civ_autocomplete, civ2=civ_autocomplete)
    async def matchup(self, ctx, civ1: str, *, civ2: str):
        """Game plan vs a civ: opening, Castle Age and late-game army.  Usage: ?matchup Britons Franks"""
        report = self.retriever.get_matchup(civ1, civ2)
        if not report:
            await ctx.send(f"Could not find one or both civilizations. Use `{Config.COMMAND_PREFIX}civs`.")
            return
        await ctx.send(embed=matchup_embed(report, Config.COMMAND_PREFIX))

    # ------------------------------------------------------------------
    # ?map
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="map")
    @app_commands.describe(query="A map, optionally followed by team: arabia, black forest team. "
                                 "Empty: the current ranked pool")
    @app_commands.autocomplete(query=map_autocomplete)
    async def map_command(self, ctx, *, query: str = ''):
        """Best civs for a ranked map, 1v1 or team.  Usage: ?map arabia"""
        await ctx.defer()
        words = query.split()
        ladder = '1v1'
        if words and words[-1].lower() in MAP_LADDERS:
            ladder = MAP_LADDERS[words.pop().lower()]
        name = ' '.join(words)
        picker = self.retriever.map_picker

        if not name:
            solo, team = await asyncio.gather(asyncio.to_thread(self.maps.ranked_pool, '1v1'),
                                              asyncio.to_thread(self.maps.ranked_pool, 'team'))
            pools = {'1v1': solo, 'team': team}
            await ctx.send(embed=map_pool_embed(pools, picker.profile_for, Config.COMMAND_PREFIX))
            return

        descriptions = await asyncio.to_thread(self.maps.map_descriptions) or {}
        matched = self.retriever.match_map(name, [n for n, _ in descriptions.values()])
        if not matched:
            await ctx.send(f"I don't know a map called **{discord.utils.escape_markdown(name)}**. "
                           f"`{Config.COMMAND_PREFIX}map` lists the current ranked maps.")
            return
        description = descriptions.get(map_key(matched), (matched, ''))[1]
        profile = picker.profile_for(matched, description)
        picks = picker.picks(profile, ladder)
        stats = await asyncio.to_thread(self.maps.win_rates, profile['name'], ladder)
        await ctx.send(embed=map_embed(profile, picks, ladder, stats, Config.COMMAND_PREFIX,
                                       civ_names=self.retriever.get_all_civs()))

    # ------------------------------------------------------------------
    # ?quiz
    # ------------------------------------------------------------------

    @commands.hybrid_command(name="quiz")
    @app_commands.describe(option="civs, counters, units, or stats (empty: a random topic)")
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
