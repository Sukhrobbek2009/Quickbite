# Quick Bite

A Telegram food delivery bot with a mini app, built with Python and aiogram 3. Customers pay the
courier in cash or by card. Nothing is paid in the bot.

## What it does

- A mini app with 3D cards, a cart, a 4-step checkout, live tracking, orders and a
  profile; everything also works in the chat, with the same cart and orders
- Menu with 3 categories, plus and minus buttons, and a cart
- Minimum order 40 000 so'm; delivery 12 000 so'm, free from 150 000 so'm
- Promo code `BITE15`: 15% off the food, at most 30 000 so'm, once per customer
- Checkout: address with a house number, phone (asked once), then cash or card
  to the courier; at most 2 active orders per customer
- Live order status on an emoji road, with a new message for the important steps
- Cancelling is possible until cooking starts, and the other side is told
- Last 5 orders, "same again", and 1 to 5 stars after delivery
- Kitchen screen for the admin, a message for every new order, and one reminder
  if nobody accepts it within 5 minutes
- Ratings and complaints go to the owner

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

To send ratings and complaints to someone else, also set `OWNER_ID`. That person
must send `/start` to the bot once.

## See the mini app without Telegram

```
.venv/bin/python preview.py
```

Open the address it prints. The user and the kitchen are pretend, and nothing is
saved or sent.

## Turn on the mini app

Telegram opens mini apps only from an `https://` address. The free program
cloudflared makes a temporary one that leads to your computer. Install it once
(for a Mac with an Apple chip; for an Intel Mac, write `amd64` instead of `arm64`):

```
cd ~/Desktop/Quickbite
mkdir -p tools
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-arm64.tgz | tar xz -C tools
```

Then start the bot with this command instead of `bot.py`:

```
.venv/bin/python start_app.py
```

Send `/start` and tap **Open the app**. While the command runs, anyone who knows
the address can load the page, but the server accepts only users signed in by
Telegram. The address changes at every start, so use the newest `/start` message.
For real customers, run `bot.py` on a server with its own address in `WEBAPP_URL`.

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

The tests check the rules and simulate chats with the bot. They need no token and
no internet, and they never touch `quickbite.db`.

## Files

| File | What it is for |
|---|---|
| `bot.py` | The chat: what happens when a user writes or taps |
| `messages.py` | Texts, buttons and order actions, shared by the chat and the app |
| `web.py` | The mini app's server |
| `webapp/` | The mini app: page, design, code, pictures and their licences |
| `start_app.py` | Starts the bot together with the mini app |
| `preview.py` | Shows the mini app in a browser |
| `rules.py` | Limits, prices, promo code, address and status rules, without Telegram code |
| `storage.py` | Saves orders, carts, phones and checkout steps in `quickbite.db` |
| `menu.json` | Categories, dishes, prices in so'm, descriptions and pictures |
| `test_rules.py` | Tests for the rules |
| `test_bot.py` | Simulated chats with the bot |
| `test_web.py` | Tests for the mini app's server |

Restart the bot after changing `menu.json`, `rules.py` or `.env`.

## Good to know

- Orders, carts and unfinished checkouts are kept after a restart.
- `quickbite.db` holds customer names, phones and addresses. Git ignores it.

## If something goes wrong

| Message in Terminal | What to do |
|---|---|
| `No token found` | Check that `.env` is in this folder and has `BOT_TOKEN=...` |
| `Unauthorized` or `Token is invalid` | Copy the token from @BotFather again |
| `Port 8080 is busy` | Another copy is running. Stop it. |
| `cloudflared is missing` | Follow "Turn on the mini app" |
| `Conflict: terminated by other getUpdates request` | Another copy is running. Stop it. |
| `ADMIN_ID in .env is missing or not a number` | Follow "Turn on the kitchen screen" |
