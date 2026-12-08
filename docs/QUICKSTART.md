# Quick Start Guide

Get your AoE2 Discord bot running in 5 minutes!

## Step 1: Get Your Discord Bot Token

1. Go to https://discord.com/developers/applications
2. Click "New Application"
3. Give it a name (e.g., "AoE2 Bot")
4. Go to "Bot" section
5. Click "Add Bot"
6. Under "Token", click "Copy" to copy your bot token
7. Enable "Message Content Intent" under "Privileged Gateway Intents"

## Step 2: Install Python

### Windows
1. Download Python from https://www.python.org/downloads/
2. Run installer
3. **Important:** Check "Add Python to PATH"
4. Click "Install Now"

### Raspberry Pi
```bash
sudo apt update
sudo apt install python3 python3-pip
```

## Step 3: Setup Bot

### Windows
```bash
# Open Command Prompt in the bot folder
# Install dependencies
pip install -r requirements.txt

# Copy example config
copy .env.example .env

# Edit .env with Notepad
notepad .env
```

### Raspberry Pi
```bash
# Navigate to bot folder
cd ~/aoe2_bot

# Install dependencies
pip3 install -r requirements.txt

# Copy example config
cp .env.example .env

# Edit .env
nano .env
```

## Step 4: Configure

In the `.env` file, add your Discord bot token:

```
DISCORD_TOKEN=paste_your_token_here
```

Save and close the file.

## Step 5: Test (optional)

Test that everything works:

```bash
pip install -r requirements-dev.txt
pytest
```

You should see all tests pass.

## Step 6: Run the Bot

### Windows
```bash
python run.py

# Or just double-click run_bot.bat
```

### Raspberry Pi
```bash
python3 run.py
```

You should see something like:
```
Loaded cached AoE2 data (e56728e)   <- or "Downloading AoE2 data..." on first start
Commands loaded
Synced 15 slash commands globally
Bot is ready! Logged in as AoE2 Bot
```

## Step 7: Invite Bot to Your Server

1. Go back to https://discord.com/developers/applications
2. Select your bot application
3. Go to "OAuth2" > "URL Generator"
4. Select scopes:
   - bot
   - applications.commands (for slash commands)
5. Select bot permissions:
   - Send Messages
   - Embed Links
   - Read Message History
6. Copy the generated URL
7. Paste in browser and select your server

## Step 8: Test in Discord

In your Discord server, try these commands:

```
?ping
?info
?civs
?civ Britons
?unit Knight
?compare Britons Franks
?patch
```

Slash commands work too: type `/unit` and pick a unit from the autocomplete list.

## Troubleshooting

### "DISCORD_TOKEN is required"
- Make sure you edited `.env` and added your token
- Make sure the file is named `.env` not `.env.txt`

### "Module not found"
- Run: `pip install -r requirements.txt`
- Make sure you're using Python 3.8 or higher

### Bot connects but doesn't respond
- Check you enabled "Message Content Intent" in Discord Developer Portal
- Make sure bot has permission to read/send messages in the channel
- Try mentioning the bot to see if it's online

### "Data not loading"
- Check your internet connection
- The bot needs to download data from GitHub on first run
- Wait a minute for the download to complete

## Next Steps

- Read `README.md` for full documentation
- Adjust settings in `.env` as needed
- Set up auto-start on Raspberry Pi (see README.md)

## Common Configurations

### Change Command Prefix
In `.env`:
```
COMMAND_PREFIX=!
```
Now use `!civ Britons` instead of `?civ Britons`

### Announce New Patches
In `.env`, set the ID of the channel to post in (right-click the channel > Copy Channel ID,
with Developer Mode enabled in Discord's settings):
```
UPDATE_CHANNEL_ID=123456789012345678
```
Is the bot in several servers? List one channel per server, separated by commas:
```
UPDATE_CHANNEL_ID=123456789012345678,876543210987654321
```
When aoe2techtree publishes new data, the bot posts the patch, a link to the patch notes and
what changed.

### Check For Updates More Often
In `.env`:
```
UPDATE_CHECK_MINUTES=30
```
Each check is a single small GitHub request; data is only downloaded when it changed.

## That's It!

Your bot should now be running. Enjoy!

For help, questions, or issues, check the README.md file.
