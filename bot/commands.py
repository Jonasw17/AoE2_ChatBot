"""
Discord bot commands for AoE2 information.

Every command works both as a prefix command (?civ Britons) and as a slash command
(/civ with autocomplete). A background task keeps the game data in sync with
aoe2techtree and announces new patches.
"""
import asyncio
import logging
from datetime import datetime

import discord
import requests
from discord import app_commands
from discord.ext import commands, tasks

from bot.formatting import civ_embed, counter_embed, unit_embed
from bot.help import build_overview_embed
from config import Config
from manager.retriever import DataRetriever

log = logging.getLogger(__name__)

DATA_SOURCE_URL = f"https://github.com/{Config.GITHUB_REPO}"
PATCH_NOTES_FALLBACK_URL = "https://www.ageofempires.com/news/"


def _cost_str(cost):
    """Format {'Food': 60, 'Gold': 75} into '60F, 75G'."""
    if isinstance(cost, dict):
        parts = []
        if cost.get('Food'):
            parts.append(f"{cost['Food']}F")
        if cost.get('Wood'):
            parts.append(f"{cost['Wood']}W")
        if cost.get('Gold'):
            parts.append(f"{cost['Gold']}G")
        if cost.get('Stone'):
            parts.append(f"{cost['Stone']}S")
        return ", ".join(parts) if parts else "0"
    return str(cost)


def _date(iso_string, style='D'):
    """ISO timestamp -> Discord timestamp markup (renders in the reader's timezone)."""
    if not iso_string:
        return "Unknown"
    try:
        return discord.utils.format_dt(datetime.fromisoformat(iso_string.replace('Z', '+00:00')),
                                       style)
    except ValueError:
        return iso_string


def _truncate(text, limit=1024):
    return text if len(text) <= limit else text[:limit - 3] + "..."


def is_bot_admin():
    """Server administrators, or user IDs listed in BOT_ADMIN_IDS."""
    async def predicate(ctx):
        if ctx.author.id in Config.BOT_ADMIN_IDS:
            return True
        permissions = getattr(ctx.author, 'guild_permissions', None)
        if permissions and permissions.administrator:
            return True
        raise commands.CheckFailure("This command is for bot admins only.")
    return commands.check(predicate)


# ----------------------------------------------------------------------
# Slash command autocomplete
# ----------------------------------------------------------------------

def _retriever(interaction):
    cog = interaction.client.get_cog('AoE2Commands')
    return cog.retriever if cog else None


def _choices(names):
    return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names]


async def civ_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    return _choices(retriever.suggest_civs(current)) if retriever else []


async def unit_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    return _choices(retriever.suggest_units(current)) if retriever else []


async def tech_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    return _choices(retriever.suggest_techs(current)) if retriever else []


async def building_autocomplete(interaction, current):
    retriever = _retriever(interaction)
    return _choices(retriever.suggest_buildings(current)) if retriever else []


class AoE2Commands(commands.Cog):
    """AoE2 information commands"""

    def __init__(self, bot):
        self.bot = bot
        # Data is loaded in cog_load (in a worker thread), not here.
        self.retriever = DataRetriever(
            fuzzy_threshold=Config.FUZZY_MATCH_THRESHOLD,
            data_dir=Config.DATA_CACHE_DIR,
            repo=Config.GITHUB_REPO,
            branch=Config.GITHUB_BRANCH,
            github_token=Config.GITHUB_TOKEN,
            auto_load=False,
        )
        self.update_loop.change_interval(minutes=max(5, Config.UPDATE_CHECK_MINUTES))

    async def cog_load(self):
        try:
            await asyncio.to_thread(self.retriever.data_manager.ensure_loaded)
        except Exception as e:
            log.error("Could not load AoE2 data (will retry on the next update check): %s", e)
        self.update_loop.start()

    async def cog_unload(self):
        self.update_loop.cancel()

    # --------------------------------------------------------
    # Background data updates
    # --------------------------------------------------------

    @tasks.loop(minutes=60)
    async def update_loop(self):
        """Check aoe2techtree for new data; download and announce it if there is any."""
        try:
            result = await asyncio.to_thread(self.retriever.refresh_data)
        except requests.RequestException as e:
            log.warning("Update check failed: %s", e)
            return
        except Exception:
            log.exception("Downloading new AoE2 data failed; keeping the current data")
            return

        if result.downloaded and result.changed:
            await self._announce_update(result)

    @update_loop.before_loop
    async def _before_update_loop(self):
        await self.bot.wait_until_ready()

    async def _announce_update(self, result):
        if not Config.UPDATE_CHANNEL_IDS:
            return
        embed = self._update_embed(result)
        # One failing channel (deleted, bot kicked, no permission) must not stop the others.
        for channel_id in Config.UPDATE_CHANNEL_IDS:
            try:
                channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
                await channel.send(embed=embed)
            except discord.DiscordException as e:
                log.warning("Could not announce the data update in channel %s: %s", channel_id, e)

    def _update_embed(self, result):
        version = result.version
        embed = discord.Embed(
            title="AoE2 data updated",
            description=version.get('message') or "New game data is live.",
            color=discord.Color.green(),
            url=self.retriever.data_manager.commit_url(version.get('sha')) or None,
        )
        if version.get('patch'):
            patch = version['patch']
            if version.get('patch_notes_url'):
                patch = f"[{patch}]({version['patch_notes_url']})"
            embed.add_field(name="Latest patch", value=patch, inline=True)
        embed.add_field(name="Data commit", value=_date(version.get('date')), inline=True)

        if result.new_civs:
            embed.add_field(name="New civilizations", value=", ".join(result.new_civs),
                            inline=False)
        if result.removed_civs:
            embed.add_field(name="Removed civilizations", value=", ".join(result.removed_civs),
                            inline=False)

        changes = [
            f"{key.title()}: {result.previous_counts.get(key, 0)} → {count}"
            for key, count in result.counts.items()
            if result.previous_counts and result.previous_counts.get(key) != count
        ]
        if changes:
            embed.add_field(name="Changes", value="\n".join(changes), inline=False)

        embed.set_footer(text="Stats, bonuses and counters now reflect this version")
        return embed

    # --------------------------------------------------------
    # ?civ
    # --------------------------------------------------------

    @commands.hybrid_command(name="civ")
    @app_commands.describe(civ_name="Civilization name")
    @app_commands.autocomplete(civ_name=civ_autocomplete)
    async def civ_info(self, ctx, *, civ_name: str):
        """Get information about a civilization.  Usage: ?civ Britons"""
        try:
            civ = self.retriever.get_civ_info(civ_name)
            if not civ:
                await ctx.send(
                    f"Could not find civilization: {civ_name}\n"
                    f"Use `?civs` to see all available civs."
                )
                return
            await ctx.send(embed=civ_embed(civ, Config.COMMAND_PREFIX))

        except Exception as e:
            log.exception("Error in civ_info")
            await ctx.send(f"Error retrieving civilization info: {e}")

    # --------------------------------------------------------
    # ?civs
    # --------------------------------------------------------

    @commands.hybrid_command(name="civs")
    async def list_civs(self, ctx):
        """List all available civilizations.  Usage: ?civs"""
        try:
            civs = self.retriever.get_all_civs()
            if not civs:
                await ctx.send("No civilizations found.")
                return

            chunk_size = 24
            chunks = [civs[i:i + chunk_size] for i in range(0, len(civs), chunk_size)]
            for i, chunk in enumerate(chunks):
                embed = discord.Embed(
                    title=f"Age of Empires 2 Civilizations ({i + 1}/{len(chunks)})",
                    description=", ".join(chunk),
                    color=discord.Color.blue(),
                )
                embed.set_footer(text=f"Total: {len(civs)} civilizations | Use ?civ <name> for details")
                await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in list_civs")
            await ctx.send(f"Error retrieving civilizations: {e}")

    # --------------------------------------------------------
    # ?unit
    # --------------------------------------------------------

    @commands.hybrid_command(name="unit")
    @app_commands.describe(unit_name="Unit, optionally followed by a civ, e.g. arbalester britons")
    @app_commands.autocomplete(unit_name=unit_autocomplete)
    async def unit_info(self, ctx, *, unit_name: str):
        """Unit stats, upgrade line and which civs get it.  Usage: ?unit Arbalester Britons"""
        try:
            unit = self.retriever.get_unit_report(unit_name)
            if not unit:
                await ctx.send(
                    f"Could not find unit: {unit_name}\n"
                    f"Use `?units` to browse all units."
                )
                return
            await ctx.send(embed=unit_embed(unit, Config.COMMAND_PREFIX))

        except Exception as e:
            log.exception("Error in unit_info")
            await ctx.send(f"Error retrieving unit info: {e}")

    # --------------------------------------------------------
    # ?units
    # --------------------------------------------------------

    @commands.hybrid_command(name="units")
    async def list_units(self, ctx):
        """List all units.  Usage: ?units"""
        try:
            units = self.retriever.get_all_units()
            if not units:
                await ctx.send("No units found.")
                return

            chunk_size = 30
            chunks = [units[i:i + chunk_size] for i in range(0, len(units), chunk_size)]
            for i, chunk in enumerate(chunks):
                embed = discord.Embed(
                    title=f"Age of Empires 2 Units ({i + 1}/{len(chunks)})",
                    description=", ".join(chunk),
                    color=discord.Color.green(),
                )
                embed.set_footer(text=f"Total: {len(units)} units | Use ?unit <name> for details")
                await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in list_units")
            await ctx.send(f"Error retrieving units: {e}")

    # --------------------------------------------------------
    # ?counter
    # --------------------------------------------------------

    @commands.hybrid_command(name="counter")
    @app_commands.describe(unit_name="Unit, optionally with your civ: knight or knight britons")
    @app_commands.autocomplete(unit_name=unit_autocomplete)
    async def counter_info(self, ctx, *, unit_name: str):
        """What counters a unit (add your civ for your options).  Usage: ?counter Knight britons"""
        try:
            unit = self.retriever.get_counter_report(unit_name)
            if not unit:
                await ctx.send(
                    f"Could not find unit: {unit_name}\n"
                    f"Use `?units` to browse all units."
                )
                return
            await ctx.send(embed=counter_embed(unit, Config.COMMAND_PREFIX))

        except Exception as e:
            log.exception("Error in counter_info")
            await ctx.send(f"Error retrieving counter info: {e}")

    # --------------------------------------------------------
    # ?tech
    # --------------------------------------------------------

    @commands.hybrid_command(name="tech")
    @app_commands.describe(tech_name="Technology name, e.g. Ballistics")
    @app_commands.autocomplete(tech_name=tech_autocomplete)
    async def tech_info(self, ctx, *, tech_name: str):
        """Get technology information.  Usage: ?tech Ballistics"""
        try:
            tech = self.retriever.get_tech_info(tech_name)
            if not tech:
                await ctx.send(
                    f"Could not find technology: **{tech_name}**\n"
                    f"Use `?techs` to browse all technologies."
                )
                return

            embed = discord.Embed(title=tech["name"], color=discord.Color.purple())

            desc_info = tech.get('Description_Info', {})
            flavour = desc_info.get('description', '')
            if flavour:
                embed.description = f"*{flavour}*"

            effect = desc_info.get('effect', '')
            if effect:
                embed.add_field(name="Effect", value=_truncate(effect, 200), inline=False)

            cost = tech.get("Cost")
            if cost:
                embed.add_field(name="Cost", value=_cost_str(cost), inline=True)

            research_time = tech.get("ResearchTime") or tech.get("ResearchDuration")
            if research_time is not None:
                embed.add_field(name="Research Time", value=f"{research_time}s", inline=True)

            age = tech.get("Age") or tech.get("RequiredAge")
            if age:
                age_names = {1: "Dark Age", 2: "Feudal Age", 3: "Castle Age", 4: "Imperial Age"}
                embed.add_field(name="Age", value=age_names.get(age, str(age)), inline=True)

            embed.set_footer(text="Use ?techs to browse all technologies")
            await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in tech_info")
            await ctx.send(f"Error retrieving technology info: {e}")

    # --------------------------------------------------------
    # ?techs
    # --------------------------------------------------------

    @commands.hybrid_command(name="techs")
    async def list_techs(self, ctx):
        """List all technologies.  Usage: ?techs"""
        try:
            techs = self.retriever.get_all_techs()
            if not techs:
                await ctx.send("No technologies found.")
                return

            chunk_size = 30
            chunks = [techs[i:i + chunk_size] for i in range(0, len(techs), chunk_size)]
            for i, chunk in enumerate(chunks):
                embed = discord.Embed(
                    title=f"Age of Empires 2 Technologies ({i + 1}/{len(chunks)})",
                    description=", ".join(chunk),
                    color=discord.Color.purple(),
                )
                embed.set_footer(text=f"Total: {len(techs)} technologies | Use ?tech <name> for details")
                await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in list_techs")
            await ctx.send(f"Error retrieving technologies: {e}")

    # --------------------------------------------------------
    # ?building
    # --------------------------------------------------------

    @commands.hybrid_command(name="building")
    @app_commands.describe(building_name="Building name, e.g. Castle or tc")
    @app_commands.autocomplete(building_name=building_autocomplete)
    async def building_info(self, ctx, *, building_name: str):
        """Get information about a building.  Usage: ?building Castle"""
        try:
            building = self.retriever.get_building_info(building_name)
            if not building:
                await ctx.send(
                    f"Could not find building: **{building_name}**\n"
                    f"Use `?buildings` to browse all buildings."
                )
                return

            embed = discord.Embed(
                title=building["name"],
                color=discord.Color.dark_gold()
            )

            desc_info = building.get('Description_Info', {})
            flavour = desc_info.get('description', '')
            if flavour:
                embed.description = f"*{flavour}*"

            stats_lines = []

            hp = building.get("HP")
            if hp is not None:
                stats_lines.append(f"**HP:** {hp}")

            armor_parsed = building.get("Armor_Parsed", {})
            if armor_parsed:
                melee  = armor_parsed.get('Melee', 0)
                pierce = armor_parsed.get('Pierce', 0)
                stats_lines.append(f"**Armor:** {melee}/{pierce} (melee/pierce)")

            los = building.get("LineOfSight") or building.get("LOS")
            if los is not None:
                stats_lines.append(f"**Line of Sight:** {los}")

            garrison = building.get("GarrisonCapacity") or building.get("Garrison")
            if garrison:
                stats_lines.append(f"**Garrison:** {garrison}")

            population = building.get("Population") or building.get("PopulationCapacity")
            if population:
                stats_lines.append(f"**Population:** +{population}")

            if stats_lines:
                embed.add_field(name="Stats", value="\n".join(stats_lines), inline=False)

            cost = building.get("Cost")
            if cost:
                embed.add_field(name="Cost", value=_cost_str(cost), inline=True)

            build_time = building.get("TrainTime") or building.get("BuildTime")
            if build_time is not None:
                embed.add_field(name="Build Time", value=f"{build_time}s", inline=True)

            attack = building.get("Attack")
            if attack:
                rng = building.get("Range")
                atk_str = str(attack)
                if rng:
                    atk_str += f" (range {rng})"
                embed.add_field(name="Attack", value=atk_str, inline=True)

            strong_vs = desc_info.get('strong_vs', [])
            weak_vs   = desc_info.get('weak_vs', [])

            if strong_vs:
                embed.add_field(name="Strong Against", value=_truncate(", ".join(strong_vs)),
                                inline=False)
            if weak_vs:
                embed.add_field(name="Weak Against", value=_truncate(", ".join(weak_vs)),
                                inline=False)

            embed.set_footer(text="Use ?buildings to see all buildings")
            await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in building_info")
            await ctx.send(f"Error retrieving building info: {e}")

    # --------------------------------------------------------
    # ?buildings
    # --------------------------------------------------------

    @commands.hybrid_command(name="buildings")
    async def list_buildings(self, ctx):
        """List all buildings.  Usage: ?buildings"""
        try:
            buildings = self.retriever.get_all_buildings()
            if not buildings:
                await ctx.send("No buildings found.")
                return

            chunk_size = 30
            chunks = [buildings[i:i + chunk_size] for i in range(0, len(buildings), chunk_size)]
            for i, chunk in enumerate(chunks):
                embed = discord.Embed(
                    title=f"Age of Empires 2 Buildings ({i + 1}/{len(chunks)})",
                    description=", ".join(chunk),
                    color=discord.Color.dark_gold(),
                )
                embed.set_footer(text=f"Total: {len(buildings)} buildings | Use ?building <name> for details")
                await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in list_buildings")
            await ctx.send(f"Error retrieving buildings: {e}")

    # --------------------------------------------------------
    # ?compare
    # --------------------------------------------------------

    @commands.hybrid_command(name="compare")
    @app_commands.describe(civ1="First civilization", civ2="Second civilization")
    @app_commands.autocomplete(civ1=civ_autocomplete, civ2=civ_autocomplete)
    async def compare_civs(self, ctx, civ1: str, *, civ2: str):
        """Compare two civilizations.  Usage: ?compare Britons Franks"""
        try:
            comp = self.retriever.compare_civs(civ1, civ2)
            if not comp:
                await ctx.send(
                    "Could not find one or both civilizations. "
                    "Use `?civs` to see all names."
                )
                return

            c1, c2 = comp["civ1"], comp["civ2"]
            await ctx.send(
                content=f"## {c1['name']}  vs  {c2['name']}",
                embeds=[civ_embed(c1, Config.COMMAND_PREFIX, compact=True),
                        civ_embed(c2, Config.COMMAND_PREFIX, compact=True)],
            )

        except Exception as e:
            log.exception("Error in compare_civs")
            await ctx.send(f"Error comparing civilizations: {e}")

    # --------------------------------------------------------
    # ?patch
    # --------------------------------------------------------

    @commands.hybrid_command(name="patch")
    async def patch_info(self, ctx):
        """Show which game patch the bot's data is from.  Usage: ?patch"""
        info = self.retriever.get_data_info()
        patch = info.get('version_patch') or "Unknown"
        notes_url = info.get('patch_notes_url') or PATCH_NOTES_FALLBACK_URL

        embed = discord.Embed(
            title=f"Game data: {patch}",
            description=f"[Official patch notes]({notes_url})",
            color=discord.Color.blue(),
        )
        if info.get('patch_date'):
            embed.add_field(name="Patch added to data", value=_date(info['patch_date']),
                            inline=True)
        if info.get('version_sha'):
            commit = self.retriever.data_manager.commit_url(info['version_sha'])
            embed.add_field(
                name="Latest data commit",
                value=f"[{info['version_message'] or info['version_sha'][:7]}]({commit})\n"
                      f"{_date(info.get('version_date'))}",
                inline=True,
            )
        embed.set_footer(text=f"New data is picked up automatically within "
                              f"{max(5, Config.UPDATE_CHECK_MINUTES)} minutes of an aoe2techtree update")
        await ctx.send(embed=embed)

    # --------------------------------------------------------
    # ?datainfo
    # --------------------------------------------------------

    @commands.hybrid_command(name="datainfo")
    async def data_info(self, ctx):
        """Show loaded data statistics.  Usage: ?datainfo"""
        try:
            info = self.retriever.get_data_info()
            embed = discord.Embed(title="AoE2 Data Info", color=discord.Color.blue())
            embed.add_field(name="Civilizations", value=info.get("civs_count", 0), inline=True)
            embed.add_field(name="Units", value=info.get("units_count", 0), inline=True)
            embed.add_field(name="Technologies", value=info.get("techs_count", 0), inline=True)
            embed.add_field(name="Buildings", value=info.get("buildings_count", 0), inline=True)
            embed.add_field(name="Civ Trees", value=info.get("trees_count", 0), inline=True)
            if info.get("version_patch"):
                embed.add_field(name="Patch", value=info["version_patch"], inline=True)
            if info.get("version_sha"):
                commit = self.retriever.data_manager.commit_url(info["version_sha"])
                embed.add_field(name="Data Version",
                                value=f"[`{info['version_sha'][:7]}`]({commit})", inline=True)
            embed.add_field(name="Downloaded", value=_date(info.get("downloaded_at"), 'R'),
                            inline=True)
            embed.add_field(name="Last Checked", value=_date(info.get("last_checked"), 'R'),
                            inline=True)
            if info.get("last_check_error"):
                embed.add_field(name="Last Check Error",
                                value=_truncate(info["last_check_error"], 200), inline=False)
            if info.get("unknown_armor_classes"):
                embed.add_field(name="Unknown Armor Classes",
                                value=", ".join(map(str, info["unknown_armor_classes"])),
                                inline=False)
            embed.set_footer(text=f"Data source: {DATA_SOURCE_URL}")
            await ctx.send(embed=embed)

        except Exception as e:
            log.exception("Error in data_info")
            await ctx.send(f"Error retrieving data info: {e}")

    # --------------------------------------------------------
    # ?updatedata (admin only)
    # --------------------------------------------------------

    @commands.hybrid_command(name="updatedata")
    @is_bot_admin()
    async def force_update(self, ctx):
        """Re-download all data from GitHub now. Admin only.  Usage: ?updatedata"""
        await ctx.defer()
        try:
            result = await asyncio.to_thread(self.retriever.force_data_update)
        except Exception as e:
            log.exception("Forced data update failed")
            await ctx.send(f"Update failed, keeping the current data: {e}")
            return

        if result.changed:
            await ctx.send(embed=self._update_embed(result))
            await self._announce_update(result)
        else:
            counts = result.counts
            await ctx.send(
                f"Data re-downloaded; it was already the latest version "
                f"(`{result.version.get('sha', 'unknown')[:7]}`).\n"
                f"Civs: {counts['civs']} | Units: {counts['units']} | "
                f"Techs: {counts['techs']} | Buildings: {counts['buildings']}"
            )

    # --------------------------------------------------------
    # ?checkupdates
    # --------------------------------------------------------

    @commands.hybrid_command(name="checkupdates")
    async def check_updates(self, ctx):
        """Check GitHub for new data and download it if there is any.  Usage: ?checkupdates"""
        await ctx.defer()
        try:
            result = await asyncio.to_thread(self.retriever.refresh_data)
        except requests.RequestException as e:
            await ctx.send(f"Could not reach GitHub: {e}")
            return
        except Exception as e:
            log.exception("Data update failed")
            await ctx.send(f"Update failed, keeping the current data: {e}")
            return

        if result.downloaded and result.changed:
            await ctx.send(embed=self._update_embed(result))
            await self._announce_update(result)
        else:
            version = result.version
            await ctx.send(
                f"Data is up to date ({version.get('patch') or 'unknown patch'}, "
                f"commit `{version.get('sha', 'unknown')[:7]}`)."
            )

    # --------------------------------------------------------
    # ?commands - AoE2 command summary
    # --------------------------------------------------------

    @commands.hybrid_command(name="commands")
    async def list_commands(self, ctx):
        """Show all AoE2 bot commands.  Usage: ?commands"""
        await ctx.send(embed=build_overview_embed(self.bot, Config.COMMAND_PREFIX))


async def setup(bot):
    await bot.add_cog(AoE2Commands(bot))
