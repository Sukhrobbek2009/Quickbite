# Quick Bite

A Telegram food delivery bot, built with Python and aiogram 3. Customers pay the
courier in cash or by card. Nothing is paid in the bot.

## What it does

- Menu with 3 categories, plus and minus buttons, and a cart
- Minimum order 40 000 so'm; delivery 12 000 so'm, free from 150 000 so'm
- Promo code `BITE15`: 15% off the food, at most 30 000 so'm
- Checkout: address with a house number, then cash or card to the courier
- Live order status on an emoji road; cancelling is possible until cooking starts
- Last 5 orders, "same again", and 1 to 5 stars after delivery
- Kitchen screen for the admin, who also receives complaints after 1 to 3 stars

## Set up (once)

You need Python 3.10 or newer and a bot token from @BotFather (send `/newbot`).
In Terminal:

```
cd ~/Desktop/Quickbite
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp -n .env.example .env
open -e .env
```

`cp -n` does not replace a `.env` that you already have. In `.env`, set
`BOT_TOKEN` to your token and save. Never share this file.

## Run

```
cd ~/Desktop/Quickbite
.venv/bin/python bot.py
```

Send `/start` to your bot in Telegram. The bot works only while this command is
running. Press Ctrl+C to stop it. Run only one copy at a time.

## Turn on the kitchen screen (once)

1. Send `/admin` to the bot. It replies with your Telegram ID.
2. Put the number in `.env`, for example `ADMIN_ID=123456789`, and save.
3. Stop the bot with Ctrl+C and run it again.

## Commands

| Command | Who | What it does |
|---|---|---|
| `/start` | Everyone | Menu |
| `/orders` | Everyone | Last 5 orders and "same again" |
| `/admin` | `ADMIN_ID` only | Active orders and their status |

## Test

```
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

The tests check `rules.py` and `menu.json`. They need no token and no internet.

## Files

| File | What it is for |
|---|---|
| `bot.py` | Messages, buttons and checkout steps |
| `rules.py` | Limits, prices, promo code, address and status rules, without Telegram code |
| `storage.py` | Saves orders in `quickbite.db` |
| `menu.json` | Categories, dishes and prices in so'm |
| `test_rules.py` | Tests for the rules |
| `old/` | The first version, not used any more |

Restart the bot after changing `menu.json`, `rules.py` or `.env`.

## Good to know

- Orders are kept after a restart. Carts and unfinished checkouts are not.
- `quickbite.db` holds customer names and addresses. Git ignores it.

## If something goes wrong

| Message in Terminal | What to do |
|---|---|
| `No token found` | Check that `.env` is in this folder and has `BOT_TOKEN=...` |
| `Unauthorized` or `Token is invalid` | Copy the token from @BotFather again |
| `Conflict: terminated by other getUpdates request` | Another copy is running. Stop it. |
| `ADMIN_ID in .env is missing or not a number` | Follow "Turn on the kitchen screen" |
