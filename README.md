# Age of Empires 2: Definitive Edition Discord Bot

A Discord bot that provides information about AoE2 DE civilizations, units, technologies, and more. Data is sourced directly from the [aoe2techtree.net GitHub repository](https://github.com/SiegeEngineers/aoe2techtree), and the bot keeps itself up to date after every game patch.

## Features

- Civilization information (bonuses, team bonus, unique units, unique techs, fully upgraded unit lines)
- Unit statistics (cost, HP, attack with bonus damage, armor, range, accuracy, speed)
- Where a unit is trained, its upgrade line with upgrade costs, and which civs get it
- Civ-specific unit lookups: `?unit arbalester britons` shows whether Britons get it and which upgrades they miss
- Unit counters from the game's own "Strong vs. / Weak vs." text, plus every unit that deals bonus damage to it,
  or only the counters your civ can build (`?counter knight britons`)
- Learning tools: a 1v1 calculator (`?vs`), civ-vs-civ game plans (`?matchup`), civ picks per ranked map
  (`?map`), replay analysis (`?analyze`), a spaced-repetition quiz (`?quiz`) and your last game from
  aoe2companion (`?lastgame`)
- Technology and building information
- Compare two civilizations
- Prefix commands (`?civ Britons`) **and** slash commands (`/civ`) with autocomplete
- Typo-tolerant name matching plus community shorthand (`skirms`, `hca`, `xbow`, `brits`, `tc`)
- Automatic data updates: new patches are picked up within an hour, with an optional announcement
- Lightweight - JSON files plus one small SQLite file for quiz progress, no paid APIs

## Quick Start

### 1. Prerequisites

- Python 3.9 or higher
- A Discord bot token ([Get one here](https://discord.com/developers/applications))

### 2. Installation

```bash
cd AoE2_ChatBot

# Install dependencies
pip install -r requirements.txt

# Copy the example env file and add your Discord token
cp .env.example .env      # Windows: copy .env.example .env
```

### 3. Configuration

Edit `.env` and set your Discord bot token:

```
DISCORD_TOKEN=your_discord_bot_token_here
```

Optional settings:

| Setting | Default | What it does |
|---|---|---|
| `COMMAND_PREFIX` | `?` | Prefix for text commands |
| `BOT_ADMIN_IDS` | | Comma-separated user IDs allowed to run admin commands (server admins always can); they also get a DM when replays fall back to backup mode |
| `UPDATE_CHECK_MINUTES` | `60` | How often to check aoe2techtree for new data (minimum 5) |
| `UPDATE_CHANNEL_ID` | | Channel(s) where the bot announces new patches; comma-separated for several servers |
| `GITHUB_TOKEN` | | Optional; raises the GitHub API limit. Not needed for normal use |
| `DEV_GUILD_ID` | | Server ID to sync slash commands to instantly while developing |
| `DATA_CACHE_DIR` | `data` | Where downloaded data is stored |
| `FUZZY_MATCH_THRESHOLD` | `80` | How strict name matching is, 0-100 |
| `QUIZ_DB_PATH` | `data/quiz.sqlite3` | Where quiz progress is stored |
| `PLAYER_API_USER_AGENT` | `aoe2-discord-bot` | User-Agent for the aoe2companion API (`?lastgame`, `?map`, `?analyze`); they ask for your project's URL |
| `MAP_STATS_URL` | aoe2-guide `ranked_data.json` | Community stats file with per-map civ win rates for `?map` |
| `MAP_STATS_MAX_AGE_DAYS` | `30` | `?map` hides win rates older than this |
| `HUB_URL` / `HUB_TOKEN` | | Connect to a Bot Hub web page (see below) |

### 4. Running the Bot

```bash
python run.py
# or on Windows: double-click run_bot.bat
```

On first start the bot downloads the latest data (about 5 seconds), then connects to Discord and registers its slash commands.

## Commands

All commands work with the prefix (`?civ Britons`) or as slash commands (`/civ`).

### Civilizations

- `?civs` - List all civilizations
- `?civ <name>` - Civilization info, e.g. `?civ Britons`, `?civ brits`. Includes the unit lines the civ
  fully upgrades and the ones that are one upgrade short
- `?compare <civ1> <civ2>` - Compare two civilizations, e.g. `?compare Britons Franks`

### Units

- `?units` - List all units
- `?unit <name> [civ]` - Unit stats, upgrade line and availability, e.g. `?unit Knight`, `?unit skirms`
  - Add a civ for that civ's version: `?unit arbalester britons`, `?unit paladin brits`
- `?counter <unit> [civ]` - What counters a unit, including which units deal bonus damage to it, e.g. `?counter Knight`
  - Add your civ to see only what you can build, and how far you can upgrade it: `?counter knight britons`

### Learn

- `?vs <unit> [civ] vs <unit> [civ]` - Who wins a 1v1, how many hits it takes, and which unit is more
  cost-effective, e.g. `?vs knight vs halberdier`. With civs, their blacksmith upgrades and Bloodlines
  are applied: `?vs paladin franks vs halberdier britons`. Civ bonuses, unique techs and micro aren't
  counted.
- `?matchup <your civ> <enemy civ>` - A game plan against that civ: the Feudal Age opening (and what to
  do if they open differently), the Castle Age transition, and the Imperial Age army with trash units
  and siege, e.g. `?matchup britons franks`. Built from the tech trees, civ bonuses and unit counters,
  so it follows patches; it's a solid plan, not a pro build order. Also lists the tech tree edges of
  both civs. Add a map for a plan that fits it, e.g. `?matchup franks britons arena`: closed maps favour
  a Fast Castle, open maps early aggression, water maps start with the navy. It also shows how both
  civs rank on that map and their win rates there.
- `?quiz [civs|counters|units|matchups]` - Multiple-choice questions generated from the game data. Wrong
  answers come back within minutes, right ones after longer and longer breaks (spaced repetition).
  `matchups` asks civ-vs-civ questions with the same logic as `?matchup`: what counters a civ's main army
  or unique unit, which civ has the fully upgraded answer to it, and which key upgrades a civ misses.
  `?quiz stats` shows your progress and what to practice.
- `?map [map] [team] [civ]` - The best civs for a map, e.g. `?map arabia` or `?map black forest team` (team
  games get pocket and flank picks). Picks come from the map type (open, hybrid, closed, water) and the
  civs' strengths in the tech trees. When the community stats file
  ([aoe2-guide](https://aoe2-guide.vercel.app/data)) is recent, real ladder win rates are shown next to
  the picks. Add a civ to ask how good it is on that map: `?map arabia franks` or
  `?map black forest team britons` gives its rank among all civs (pocket and flank for team games), where
  it ranks in each thing the map rewards (early aggression, Castle Age army, late game, navy), a short
  game plan for that map and its win rate there. Without a map it lists the current ranked pool, found from recent ladder games on
  aoe2companion.
- `?analyze` + a replay file - Age-up times, opening, build order, Castle Age and Imperial army, eco
  upgrades, villagers and APM for every player, and for 1v1s how it compares to the `?matchup` plan.
  Attach the `.aoe2record` (or the `.zip` you download from aoe2companion), or give a match:
  `?analyze 526959250` or an aoe2companion match link downloads the replay from the game's servers
  (they keep them for a few weeks). On the web chat, sending a replay file on its own analyses it.
- `?lastgame <player> [1v1|team]` - A player's last game from aoe2companion: map, civs, ratings and the
  result, with a `?matchup` suggestion for 1v1s

#### When a game update breaks replays

Game updates sometimes change the replay format. Replays are read in three steps:

1. **Patched parser** (`manager/replays/header.py`): our copy of mgz's header parser, fixed for the
   newest game versions.
2. **mgz** as installed: picks up fixes when mgz releases them (`pip install -U mgz`).
3. **Backup mode**: if neither can read the header, the game actions (age-ups, build order, army,
   APM) are still read, and names, civs and the map come from aoe2companion when the file name holds
   the match id. The card says it's in backup mode and the bot DMs the `BOT_ADMIN_IDS` once per game
   version.

To fix the patched parser, attach a new replay to `?replaydebug` (or give it a match id), or run
`python scripts/replay_debug.py <replay>`; both give the same report. It shows
which header section fails and the bytes around it; the fix is usually an extra string or a few
bytes to skip behind a `save >= <version>` check in that section (see the `PATCH` comments).
Then raise `PATCHED_UP_TO` and test with `AOE2_TEST_REPLAY=<replay> pytest tests/test_replays.py`.

### Technologies and Buildings

- `?techs` / `?tech <name>` - e.g. `?tech Ballistics`, `?tech bl`
- `?buildings` / `?building <name>` - e.g. `?building Castle`, `?building tc`

### Data

- `?patch` - Which game patch the data is from, with a link to the official patch notes
- `?datainfo` - Data version, counts, and when it was last downloaded/checked
- `?checkupdates` - Check GitHub for new data now (downloads it if there is any)
- `?updatedata` - Force a full re-download (admin only)
- `?replaydebug` + a replay file (or a match id) - After a game update: where the replay parser breaks,
  with the bytes around it, to patch `manager/replays/header.py` (see "When a game update breaks replays" above)

### Other

- `?help`, `?commands`, `?ping`, `?info`

## How It Stays Up to Date

When a game patch comes out, the aoe2techtree maintainers update their data (usually within a few days). The bot follows that automatically:

1. Every `UPDATE_CHECK_MINUTES` (default 60) the bot makes **one** GitHub API request to get the latest commit that touched aoe2techtree's `data/` folder.
2. If that commit differs from the one the bot has, it downloads `data.json`, `strings.json` and every civilization's tech tree **pinned to that exact commit**, so all files belong together.
3. The download goes to a staging folder and is validated first. Only a complete, valid download replaces the current data, so a failed or broken update never takes the bot down.
4. The new data is swapped in while the bot keeps running; no restart is needed.
5. If `UPDATE_CHANNEL_ID` is set, the bot posts the new patch, a link to the official patch notes, new civilizations, and what changed.

A daily GitHub Actions job (`.github/workflows/upstream-data.yml`) runs the test suite against the latest upstream data. If aoe2techtree changes its format, or a patch adds an armor class the bot doesn't know yet, the job fails and you find out before your users do.

## Fuzzy Matching

The bot handles typos and shorthand:

- `?civ briton` / `?civ brits` match "Britons"
- `?unit knght` matches "Knight"
- `?unit skirms` matches "Skirmisher", `?unit e skirm` matches "Elite Skirmisher"
- `?unit hca` matches "Heavy Cavalry Archer"

Shorthand lives in `manager/retriever.py` (`UNIT_ALIASES`, `CIV_ALIASES`, ...). The tests check that every alias points at a real name.

## Development

```bash
pip install -r requirements-dev.txt
pytest                    # all tests (downloads live data, ~5 seconds)
pytest -m "not network"   # offline tests only
```

## Deployment

### Docker with automatic deploys (recommended)

On the server:

```bash
git clone https://github.com/Jonasw17/AoE2_ChatBot.git
cd AoE2_ChatBot
cp .env.example .env && nano .env     # add DISCORD_TOKEN
./deploy.sh --force                   # build and start the container
```

Then let the server pick up new commits on its own. `crontab -e` and add:

```
*/5 * * * * /path/to/AoE2_ChatBot/deploy.sh >> /path/to/AoE2_ChatBot/deploy.log 2>&1
```

Every 5 minutes `deploy.sh` runs `git fetch`; when `main` has new commits it pulls them and runs
`docker compose up -d --build`. Otherwise it does nothing. So the workflow is: push from your
desktop, and the server updates itself. Game data updates don't need a deploy; the bot fetches
them itself. Logs: `docker logs -f aoe2bot`, deploy history: `deploy.log`.

### Web chat (Bot Hub)

The bot can also answer on a web page through the separate **bot-hub** project. Commands and
cards are the same as in Discord. Add the bot to the hub's `BOT_TOKENS` (e.g. `aoe2:<token>`)
and set in this bot's `.env`:

```
HUB_URL=wss://bots.example.com/bot
HUB_TOKEN=<the same token>
```

Leave both empty to turn it off. The connection reconnects by itself and works even when
Discord is down. Admin commands (`?updatedata`) only work in Discord. Files sent in the web chat
reach commands as `ctx.attachments` (used by `?analyze`); the page shows an attach button for this bot.

### Running on Raspberry Pi / Linux without Docker

```bash
sudo apt update
sudo apt install python3 python3-pip
pip3 install -r requirements.txt
python3 run.py
```

#### Run on Startup

Create a systemd service:

```bash
sudo nano /etc/systemd/system/aoe2bot.service
```

Add this content (adjust paths):

```ini
[Unit]
Description=AoE2 Discord Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/AoE2_ChatBot
ExecStart=/usr/bin/python3 /home/pi/AoE2_ChatBot/run.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable and start:

```bash
sudo systemctl enable aoe2bot
sudo systemctl start aoe2bot
sudo journalctl -u aoe2bot -f   # view logs
```

## File Structure

```
AoE2_ChatBot/
├── run.py                    # Entry point
├── config.py                 # Configuration (reads .env)
├── bot/
│   ├── discord_bot.py        # Bot setup, slash command sync, error handling
│   ├── commands.py           # Commands + background update task
│   ├── learn_commands.py     # ?vs, ?matchup, ?map, ?analyze, ?quiz, ?lastgame
│   ├── formatting.py         # Cards for civs, units and counters
│   ├── learn_formatting.py   # Cards for the learning commands
│   ├── hub_bridge.py         # Answers web chat (Bot Hub) with the same commands
│   └── hub_client.py         # Bot Hub connection (copied from the bot-hub project)
├── manager/
│   ├── data_manager.py       # Download, validate, cache and parse the game data
│   ├── retriever.py          # Name matching, aliases, autocomplete
│   ├── insights.py           # Fully upgraded lines, civ counters, 1v1 math, matchups
│   ├── gameplan.py           # ?matchup game plans: opening, Castle Age, late game
│   ├── maps.py               # ?map: map types, civ picks, ranked pool, win rates
│   ├── quiz.py               # Quiz questions + spaced repetition (SQLite)
│   ├── players.py            # aoe2companion player lookups and replay downloads
│   └── replays/              # ?analyze: header.py (patched mgz header parser), reader.py
│                             # (patched -> mgz -> backup), analysis.py (ages, openings, armies),
│                             # debug.py (?replaydebug: where a game update breaks the parser)
├── tests/                    # pytest suite (offline + live-data tests)
├── scripts/diagnose_data.py  # Print the structure of the cached data.json
├── scripts/replay_debug.py   # Find where a game update broke the replay header parser
├── .github/workflows/        # Daily test run against the latest upstream data
└── data/                     # Downloaded data cache (auto-created, not in git)
```

## Troubleshooting

### Bot won't start

- Check your `DISCORD_TOKEN` in `.env`
- Make sure all dependencies are installed: `pip install -r requirements.txt`

### Slash commands don't show up

- Global slash commands can take a while to appear the first time. Set `DEV_GUILD_ID` to your server's ID for instant updates while testing.
- Make sure the bot was invited with the `applications.commands` scope.

### Prefix commands don't respond

- Enable "Message Content Intent" in the Discord Developer Portal
- Check the command prefix in `.env` (default is `?`)

### Data not loading or outdated

- Run `?datainfo` to see the data version and the last check (and any error)
- Run `?checkupdates` to check right away
- Delete the `data/` folder and restart the bot to force a fresh download

### "Civilization not found"

- Use `?civs` (or the slash command autocomplete) to see all names
- Try adjusting `FUZZY_MATCH_THRESHOLD` in `.env`

## Credits

This bot uses data from the excellent [aoe2techtree.net](https://aoe2techtree.net) project, maintained by the AoE2 community at https://github.com/SiegeEngineers/aoe2techtree.

## License

This bot is for educational purposes. Age of Empires 2 and all related content are property of Microsoft Corporation.
