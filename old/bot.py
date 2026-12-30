"""Quick Bite, piece 1: /start, restaurants, categories, dishes and prices."""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler

import database

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
# At INFO level httpx prints web addresses that contain the secret token.
logging.getLogger("httpx").setLevel(logging.WARNING)


def money(cents):
    return f"${cents // 100}.{cents % 100:02d}"


def button(text, action):
    """A button. `action` is what Telegram sends back to us when it is tapped."""
    return InlineKeyboardButton(text, callback_data=action)


# --- Screens: each returns (text, rows of buttons) ---

def home_screen():
    return "Welcome to Quick Bite! 🍔\nWhat would you like to do?", [
        [button("🍔 Menu", "restaurants"), button("🛒 Cart", "soon")],
        [button("📦 My order", "soon"), button("❓ Help", "help")],
    ]


def help_screen():
    lines = ["Tap Menu, choose a restaurant, then choose a dish.", "", "Restaurant phones:"]
    lines += [f"{r['name']}: {r['phone']}" for r in database.open_restaurants()]
    return "\n".join(lines), [[button("🍔 Menu", "restaurants")]]


def restaurants_screen():
    restaurants = database.open_restaurants()
    text = "Choose a restaurant:" if restaurants else "Sorry, all restaurants are closed now."
    rows = [[button(r["name"], f"restaurant:{r['id']}")] for r in restaurants]
    return text, rows + [[button("⬅ Main menu", "home")]]


def restaurant_screen(restaurant_id):
    restaurant = database.restaurant(restaurant_id)
    if not restaurant or not restaurant["is_open"]:
        return "Sorry, this restaurant is closed now.", [[button("⬅ Restaurants", "restaurants")]]
    rows = [[button(c["name"], f"category:{c['id']}")] for c in database.categories(restaurant_id)]
    return f"{restaurant['name']}\nChoose a category:", rows + [[button("⬅ Restaurants", "restaurants")]]


def category_screen(category_id):
    category = database.category(category_id)
    if not category:
        return "Sorry, this category is gone.", [[button("⬅ Restaurants", "restaurants")]]
    dishes = database.available_dishes(category_id)
    text = f"{category['name']}\nChoose a dish:" if dishes else "Sorry, everything here is sold out."
    rows = [[button(f"{d['name']} - {money(d['price_cents'])}", f"dish:{d['id']}")] for d in dishes]
    return text, rows + [[button("⬅ Back", f"restaurant:{category['restaurant_id']}")]]


def dish_screen(dish_id):
    dish = database.dish(dish_id)
    if not dish:
        return "Sorry, this dish is gone.", [[button("⬅ Restaurants", "restaurants")]]
    back = [[button("⬅ Back", f"category:{dish['category_id']}")]]
    if not dish["is_available"]:
        return f"Sorry, {dish['name']} is sold out.", back
    return f"{dish['name']}\n{dish['description']}\n\nPrice: {money(dish['price_cents'])}", back


SCREENS = {
    "home": home_screen,
    "help": help_screen,
    "restaurants": restaurants_screen,
    "restaurant": restaurant_screen,
    "category": category_screen,
    "dish": dish_screen,
}


# --- Handlers: Telegram calls these when the user does something ---

async def send_screen(update, screen):
    text, rows = screen
    await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(rows))


async def start_command(update, context):
    await send_screen(update, home_screen())


async def menu_command(update, context):
    await send_screen(update, restaurants_screen())


async def help_command(update, context):
    await send_screen(update, help_screen())


async def button_tapped(update, context):
    query = update.callback_query
    if query.data == "soon":
        await query.answer("Coming in the next version!", show_alert=True)
        return
    await query.answer()  # stops the loading animation on the button

    # "dish:5" becomes name "dish" and number "5"; "home" has no number.
    name, _, number = query.data.partition(":")
    text, rows = SCREENS[name](int(number)) if number else SCREENS[name]()
    try:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))
    except BadRequest as error:
        # A double tap asks for the screen that is already shown. That is fine.
        if "not modified" not in str(error).lower():
            raise


async def on_error(update, context):
    logging.error("Something went wrong", exc_info=context.error)


async def set_commands(app):
    """Fill the command list that Telegram shows next to the text box."""
    await app.bot.set_my_commands([
        ("start", "Main menu"),
        ("menu", "Restaurants and food"),
        ("help", "How to order"),
    ])


def build_app(token):
    app = Application.builder().token(token).post_init(set_commands).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("menu", menu_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(button_tapped))
    app.add_error_handler(on_error)
    return app


def main():
    load_dotenv(Path(__file__).parent / ".env")
    token = os.getenv("BOT_TOKEN", "")
    if not token or token == "paste-your-token-here":
        raise SystemExit("No token found. Put your BotFather token in the .env file (see README.md).")
    database.setup()
    print("Quick Bite is running. Press Ctrl+C to stop.")
    build_app(token).run_polling()


if __name__ == "__main__":
    main()
