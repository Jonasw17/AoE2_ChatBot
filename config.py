import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()


def _int_list(value):
    return [int(part.strip()) for part in (value or '').split(',') if part.strip().isdigit()]


def _int_or_none(value):
    value = (value or '').strip()
    return int(value) if value.isdigit() else None


class Config:
    """Configuration settings for the bot"""

    # Discord Settings
    DISCORD_TOKEN = os.getenv('DISCORD_TOKEN')
    COMMAND_PREFIX = os.getenv('COMMAND_PREFIX', '?')
    BOT_ADMIN_IDS = [int(id.strip()) for id in os.getenv('BOT_ADMIN_IDS', '').split(',') if id.strip()]

    # Optional: a guild (server) ID to sync slash commands to instantly while developing.
    # Without it, slash commands are synced globally.
    DEV_GUILD_ID = _int_or_none(os.getenv('DEV_GUILD_ID'))

    # Data Settings
    DATA_CACHE_DIR = os.getenv('DATA_CACHE_DIR', 'data')

    # How often the bot asks GitHub whether aoe2techtree has new data.
    # One check costs a single GitHub API request.
    UPDATE_CHECK_MINUTES = int(os.getenv('UPDATE_CHECK_MINUTES', '60'))

    # Optional: channel ID(s) where the bot announces data updates (new patches).
    # Comma-separated for several servers: one channel per server.
    UPDATE_CHANNEL_IDS = _int_list(os.getenv('UPDATE_CHANNEL_ID'))

    # Optional: GitHub token. Raises the API limit from 60 to 5000 requests per hour.
    # Not needed for normal use; only the update check uses the API.
    GITHUB_TOKEN = os.getenv('GITHUB_TOKEN') or None

    # Bot Behavior
    MAX_RESPONSE_LENGTH = 2000  # Discord message limit
    FUZZY_MATCH_THRESHOLD = int(os.getenv('FUZZY_MATCH_THRESHOLD', '80'))

    # GitHub Data Source
    GITHUB_REPO = os.getenv('GITHUB_REPO', 'SiegeEngineers/aoe2techtree')
    GITHUB_BRANCH = os.getenv('GITHUB_BRANCH', 'master')

    # Optional: Bot Hub web page (the separate bot-hub project). Both must be set to connect.
    HUB_URL = os.getenv('HUB_URL') or None          # e.g. wss://bots.example.com/bot
    HUB_TOKEN = os.getenv('HUB_TOKEN') or None      # this bot's token from the hub's BOT_TOKENS

    # Quiz progress (SQLite). Defaults to <DATA_CACHE_DIR>/quiz.sqlite3, which the Docker
    # volume keeps across rebuilds.
    QUIZ_DB_PATH = os.getenv('QUIZ_DB_PATH') or None

    # ?lastgame uses the aoe2companion API, which asks clients to identify themselves with
    # their project's URL as User-Agent. Set it to your repo URL if you like.
    PLAYER_API_USER_AGENT = os.getenv('PLAYER_API_USER_AGENT') or None

    # ?map shows per-map civ win rates from this community stats file (aoe2-guide), but only
    # while it's recent: older data than this many days is hidden.
    MAP_STATS_URL = os.getenv('MAP_STATS_URL', 'https://aoe2-guide.vercel.app/data/ranked_data.json')
    MAP_STATS_MAX_AGE_DAYS = int(os.getenv('MAP_STATS_MAX_AGE_DAYS', '30'))

    @classmethod
    def validate(cls):
        """Validate required configuration"""
        if not cls.DISCORD_TOKEN:
            raise ValueError("DISCORD_TOKEN is required in .env file")
        return True
