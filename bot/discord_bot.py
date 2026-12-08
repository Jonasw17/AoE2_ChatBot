"""
Discord bot main file
"""
import asyncio
import logging
import sys
from pathlib import Path

import discord
from discord.ext import commands

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import Config
from bot.help import AoE2Help
from bot.hub_bridge import bind_hub

log = logging.getLogger('aoe2bot')


class AoE2Bot(commands.Bot):
    hub = None
    _hub_task = None

    async def setup_hook(self):
        """Runs once before connecting (unlike on_ready, which fires on every reconnect)."""
        await self.load_extension('bot.commands')
        await self.load_extension('bot.learn_commands')
        log.info("Commands loaded")

        # The web hub connection runs alongside Discord and keeps working if Discord is down.
        self.hub = bind_hub(self)
        if self.hub:
            self._hub_task = asyncio.create_task(self.hub.client.run(), name='bot-hub')

        try:
            if Config.DEV_GUILD_ID:
                guild = discord.Object(id=Config.DEV_GUILD_ID)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %d slash commands to guild %s", len(synced), Config.DEV_GUILD_ID)
            else:
                synced = await self.tree.sync()
                log.info("Synced %d slash commands globally", len(synced))
        except discord.DiscordException as e:
            log.warning("Could not sync slash commands: %s", e)

    async def close(self):
        if self._hub_task:
            self._hub_task.cancel()
        await super().close()


# Bot setup
intents = discord.Intents.default()
intents.message_content = True
intents.messages = True

bot = AoE2Bot(
    command_prefix=Config.COMMAND_PREFIX,
    intents=intents,
    help_command=AoE2Help(command_attrs={
        "help": "Show all commands, or details for one.  Usage: ?help unit"}),
)


@bot.event
async def on_ready():
    """Event triggered when bot is ready"""
    log.info("Bot is ready! Logged in as %s (ID: %s)", bot.user.name, bot.user.id)
    log.info("Connected to %d server(s)", len(bot.guilds))

    activity = discord.Game(name=f"Age of Empires 2 | {Config.COMMAND_PREFIX}help")
    await bot.change_presence(activity=activity)

    if bot.hub:
        try:
            await bot.hub.refresh_info()   # show the real bot name and avatar in the hub
        except Exception as e:
            log.warning("Could not update Bot Hub info: %s", e)


@bot.event
async def on_command_error(ctx, error):
    """Handle command errors (prefix and slash)"""
    if isinstance(error, commands.CommandNotFound):
        await ctx.send(f"Command not found. Use `{Config.COMMAND_PREFIX}help` to see available commands.")
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"Missing required argument: {error.param.name}")
    elif isinstance(error, (commands.MissingPermissions, commands.CheckFailure)):
        await ctx.send(str(error) or "You don't have permission to use this command.")
    else:
        log.error("Error in command %s", ctx.command, exc_info=error)
        await ctx.send("An error occurred while processing your command.")


@bot.command(name='ping')
async def ping(ctx):
    """Check bot latency"""
    latency = round(bot.latency * 1000)
    await ctx.send(f'Pong! Latency: {latency}ms')


@bot.command(name='info')
async def bot_info(ctx):
    """Get bot information"""
    p = Config.COMMAND_PREFIX
    embed = discord.Embed(
        title="AoE2 Discord Bot",
        description="A bot for Age of Empires 2: Definitive Edition information",
        color=discord.Color.blue()
    )

    embed.add_field(name="Servers", value=str(len(bot.guilds)), inline=True)
    embed.add_field(name="Prefix", value=p, inline=True)
    embed.add_field(
        name="Commands",
        value=f"Use `{p}commands` or type `/` to see all available commands",
        inline=False
    )
    embed.add_field(
        name="Data Source",
        value=f"[GitHub - aoe2techtree](https://github.com/{Config.GITHUB_REPO}) "
              f"(updates automatically after each patch)",
        inline=False
    )
    embed.add_field(
        name="Key Commands",
        value=f"`{p}civ <name>` - Get civ info\n`{p}unit <name>` - Get unit stats\n"
              f"`{p}civs` - List all civs\n`{p}patch` - Current game patch",
        inline=False
    )

    await ctx.send(embed=embed)


def main():
    """Main function to run the bot"""
    discord.utils.setup_logging(level=logging.INFO)

    try:
        Config.validate()
    except ValueError as e:
        log.error("Configuration error: %s", e)
        log.error("Please check your .env file and ensure DISCORD_TOKEN is set.")
        return

    try:
        log.info("Starting bot... data cached in %s/, update check every %d minutes",
                 Config.DATA_CACHE_DIR, max(5, Config.UPDATE_CHECK_MINUTES))
        bot.run(Config.DISCORD_TOKEN, log_handler=None)
    except discord.LoginFailure:
        log.error("Failed to login. Please check your DISCORD_TOKEN.")


if __name__ == '__main__':
    main()
