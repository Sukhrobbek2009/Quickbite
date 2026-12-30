"""Texts, buttons and order actions, shared by the chat (bot.py) and the mini app (web.py)."""

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyParameters,
    WebAppInfo,
)

import rules
import storage

menu = rules.load_menu()
order_locks = defaultdict(asyncio.Lock)  # order number -> lock, see update_customer
web_app_url = None  # the https address of the mini app; main() fills it in from .env

PAYMENTS = {"cash": "💵 Cash to courier", "card": "💳 Card to courier"}


BACK_TO_CART = "⬅ Cart"

# Editing a message makes no sound, so these steps also send a short new message.
STATUS_NEWS = {
    "accepted": "✅ The kitchen accepted order #{id}.",
    "on_the_way": "🛵 Order #{id} is on the way. To pay: {total}, {payment}.",
    "cancelled": "❌ The kitchen cancelled order #{id}. We are sorry.",
}


def button(text, action):
    """A button. `action` is what Telegram sends back to us when it is tapped."""
    return InlineKeyboardButton(text=text, callback_data=action)


# --- Screens: each returns (text, buttons) ---

def home_screen():
    rows = [[button(c["name"], f"category:{c['id']}")] for c in menu["categories"]]
    if web_app_url:
        rows.insert(0, [InlineKeyboardButton(text="✨ Open the app", web_app=WebAppInfo(url=web_app_url))])
    rows.append([button("🛒 Cart", "cart"), button("📦 My orders", "orders")])
    return "Welcome to Quick Bite!\nChoose a category:", InlineKeyboardMarkup(inline_keyboard=rows)


def category_screen(category, cart):
    text = [category["name"], ""]
    rows = []
    for dish in category["dishes"]:
        text.append(f"{dish['name']}: {rules.money(dish['price'])}")
        quantity = cart.get(dish["id"], 0)
        rows.append([
            button("➖", f"minus:{dish['id']}"),
            button(f"{dish['name']} × {quantity}", "nothing"),
            button("➕", f"plus:{dish['id']}"),
        ])
    rows.append([button("⬅ Categories", "home"), button("🛒 Cart", "cart")])
    return "\n".join(text), InlineKeyboardMarkup(inline_keyboard=rows)


def price_lines(summary):
    """The dishes and prices, used in the cart and in the final check."""
    text = [f"{line['quantity']} × {line['name']}: {rules.money(line['cost'])}" for line in summary["lines"]]
    text.append("")
    if summary["discount"]:
        text.append(f"Discount: -{rules.money(summary['discount'])}")
    text.append(f"Delivery: {rules.money(summary['delivery']) if summary['delivery'] else 'free'}")
    text.append(f"Total: {rules.money(summary['total'])}")
    return text


def cart_screen(cart, promo):
    summary = rules.cart_summary(menu, cart, promo)
    rows = [[button("⬅ Categories", "home")]]
    if not summary["lines"]:
        return "🛒 Your cart is empty.", InlineKeyboardMarkup(inline_keyboard=rows)
    text = ["🛒 Your cart", "", *price_lines(summary)]
    if promo:
        text.append(f"Promo code: {promo}")
    rows.insert(0, [button("🎟 Promo code", "promo")])
    if summary["missing"]:
        text += ["", f"Minimum order: {rules.money(rules.MIN_ORDER)}. Please add {rules.money(summary['missing'])} more."]
    else:
        rows.insert(0, [button("✅ Checkout", "checkout")])
    return "\n".join(text), InlineKeyboardMarkup(inline_keyboard=rows)


def question_screen(text):
    """A question that the user answers by typing."""
    return text, InlineKeyboardMarkup(inline_keyboard=[[button("⬅ Cart", "cart")]])


def payment_screen(address):
    rows = [[button(name, f"pay:{key}")] for key, name in PAYMENTS.items()]
    rows.append([button("⬅ Cart", "cart")])
    text = f"Address: {address}\n\nHow will you pay the courier?"
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def order_lines(summary, address, payment, phone):
    text = [*price_lines(summary), "", f"Address: {address}"]
    if phone:  # the first saved orders have no phone
        text.append(f"Phone: {phone}")
    return [*text, f"Payment: {PAYMENTS[payment]}"]


def phone_question():
    """Telegram can share a phone only through a keyboard below the text box."""
    keyboard = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Share my phone", request_contact=True)], [KeyboardButton(text=BACK_TO_CART)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    return "What is your phone number? The courier may need to call you.\nTap the button, or type it.", keyboard


def confirm_screen(cart, data, phone):
    summary = rules.cart_summary(menu, cart, data.get("promo"))
    text = ["Please check your order:", "", *order_lines(summary, data["address"], data["payment"], phone)]
    rows = [
        [button("✅ Place order", "place")],
        [button("📞 Change phone", "phone"), button("⬅ Cart", "cart")],
    ]
    return "\n".join(text), InlineKeyboardMarkup(inline_keyboard=rows)


def customer_order_screen(order, asking=False):
    """The customer's live order message. `asking` shows the cancel question."""
    text = [f"Order #{order['id']}", rules.STATUS_NAMES[order["status"]]]
    if order["status"] in rules.ROADS:
        text += ["", rules.ROADS[order["status"]]]
    text += ["", *order_lines(order["summary"], order["address"], order["payment"], order["phone"])]
    rows = [[button("🍔 New order", "home")]]
    if rules.can_cancel(order["status"]):
        if asking:
            text += ["", "Cancel this order?"]
            rows = [
                [button("↩ No, keep it", f"keep:{order['id']}")],
                [button("❌ Yes, cancel", f"cancel:{order['id']}")],
            ]
        else:
            rows.append([button("❌ Cancel order", f"ask_cancel:{order['id']}")])
    elif rules.next_status(order["status"]) is None:  # delivered or cancelled
        rows.append([button("🔁 Same again", f"again:{order['id']}")])
    return "\n".join(text), InlineKeyboardMarkup(inline_keyboard=rows)


def orders_screen(orders):
    if not orders:
        return "📦 You have no orders yet.", InlineKeyboardMarkup(inline_keyboard=[[button("⬅ Categories", "home")]])
    text = ["📦 Your last orders"]
    rows = []
    for order in orders:
        # SQLite saves the time in UTC. astimezone() changes it to this computer's time.
        placed = datetime.fromisoformat(order["created_at"]).replace(tzinfo=timezone.utc).astimezone()
        dishes = ", ".join(f"{line['quantity']} × {line['name']}" for line in order["summary"]["lines"])
        text += [
            "",
            f"#{order['id']}, {placed:%d.%m.%Y %H:%M}",
            f"{rules.STATUS_NAMES[order['status']]} {'⭐' * (order['rating'] or 0)}".strip(),
            dishes,
            f"Total: {rules.money(order['summary']['total'])}",
        ]
        rows.append([button(f"🔁 Same again: #{order['id']}", f"again:{order['id']}")])
    rows.append([button("⬅ Categories", "home")])
    return "\n".join(text), InlineKeyboardMarkup(inline_keyboard=rows)


def replace_cart_screen(order_id):
    rows = [[button("↩ Keep my cart", "cart")], [button("🔁 Replace it", f"again_yes:{order_id}")]]
    text = f"Your cart already has dishes. Replace them with order #{order_id}?"
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def rating_screen(order):
    """The stars question, then the thanks or "What went wrong?"."""
    if order["rating"] is None:
        text = f"Order #{order['id']} was delivered. How was it?"
        rows = [[button(f"{stars} ⭐", f"rate:{order['id']}:{stars}") for stars in range(1, 6)]]
        return text, InlineKeyboardMarkup(inline_keyboard=rows)
    text = f"Order #{order['id']}: {'⭐' * order['rating']}\n"
    if rules.needs_comment(order):
        text += "We are sorry. What went wrong? Please type your answer."
        # "Write answer" helps if the customer opened another screen or the bot restarted.
        rows = [[button("✍️ Write answer", f"why:{order['id']}"), button("Skip", f"skip:{order['id']}")]]
        return text, InlineKeyboardMarkup(inline_keyboard=rows)
    return text + "Thank you for your rating!", None


def skipped_screen(order):
    text = f"Order #{order['id']}: {'⭐' * order['rating']}\nThank you for your rating!"
    rows = [[button("✍️ Tell us what went wrong", f"why:{order['id']}")]]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def admin_list_screen():
    orders = storage.active_orders()
    text = f"👨‍🍳 Kitchen\nActive orders: {len(orders)}"
    rows = [
        [button(
            f"#{order['id']} {rules.STATUS_NAMES[order['status']]}, {rules.money(order['summary']['total'])}",
            f"admin:{order['id']}",
        )]
        for order in orders[:50]  # oldest first; Telegram limits the number of buttons
    ]
    rows.append([button("🔄 Refresh", "admin")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def admin_order_screen(order, asking=False):
    text = [
        f"👨‍🍳 Order #{order['id']}",
        rules.STATUS_NAMES[order["status"]],
        f"Customer: {order['customer']}",
        "",
        *order_lines(order["summary"], order["address"], order["payment"], order["phone"]),
    ]
    rows = []
    if asking and rules.can_cancel(order["status"]):
        text += ["", "Cancel this order?"]
        rows.append([button("↩ No, keep it", f"admin:{order['id']}")])
        rows.append([button("❌ Yes, cancel", f"admin_cancel:{order['id']}")])
    else:
        following = rules.next_status(order["status"])
        if following:
            rows.append([button(f"Move to: {rules.STATUS_NAMES[following]}", f"move:{order['id']}:{following}")])
        rows.append([button("⬅ Orders", "admin")])
        if rules.can_cancel(order["status"]):
            rows.append([button("❌ Cancel order", f"admin_ask:{order['id']}")])
    return "\n".join(text), InlineKeyboardMarkup(inline_keyboard=rows)


# --- Sending ---

async def send(message, screen):
    text, keyboard = screen
    return await message.answer(text, reply_markup=keyboard)


async def answer(callback, text=None, alert=False):
    """Stop the loading animation on the button, with an optional popup."""
    try:
        await callback.answer(text, show_alert=alert)
    except TelegramBadRequest:
        pass  # the tap is too old to answer, for example after a restart


async def show(callback, screen, notice=None):
    """Replace the message that was tapped. Return the ID of the message shown.

    `notice` is an optional popup. An order message is never replaced by another
    screen, because it shows the live status: the new screen is sent below it.
    """
    text, keyboard = screen
    message_id = callback.message.message_id
    edited = False
    is_order = storage.order_in_message(callback.from_user.id, message_id) is not None
    if isinstance(callback.message, Message) and not is_order:  # very old messages cannot be edited
        try:
            await callback.message.edit_text(text, reply_markup=keyboard)
            edited = True
        except TelegramBadRequest as error:
            # "Not modified" means the screen is already correct.
            edited = "not modified" in str(error).lower()
    if not edited:
        sent = await callback.bot.send_message(callback.from_user.id, text, reply_markup=keyboard)
        message_id = sent.message_id
    await answer(callback, notice, alert=notice is not None)
    return message_id


async def update_customer(bot, order_id, asking=False):
    """Make the customer's order message match the saved order. Return True if it worked.

    The lock allows one update of an order at a time, and the order is read inside
    it, so the message always ends up with the newest status.
    """
    async with order_locks[order_id]:
        order = storage.get_order(order_id)
        text, keyboard = customer_order_screen(order, asking)
        needs_new = order["message_id"] == 0  # an order from the mini app has no message yet
        try:
            if not needs_new:
                try:
                    await bot.edit_message_text(
                        text=text, chat_id=order["user_id"], message_id=order["message_id"], reply_markup=keyboard
                    )
                except TelegramBadRequest as error:
                    # Any other problem means that the customer deleted the message.
                    needs_new = "not modified" not in str(error).lower()
            if needs_new:
                sent = await bot.send_message(order["user_id"], text, reply_markup=keyboard)
                storage.set_message(order_id, sent.message_id)
        except TelegramAPIError as error:  # for example, the customer blocked the bot
            logging.warning("Could not update the message of order #%s: %s", order_id, type(error).__name__)
            return False
        return True


async def send_safely(bot, user_id, screen, reply_to=None):
    """Send a message to someone who may have blocked the bot. Return True if it worked.

    `reply_to` links to an earlier message, if that message still exists.
    """
    if user_id is None:  # ADMIN_ID is not set
        return False
    text, keyboard = screen
    reply = ReplyParameters(message_id=reply_to, allow_sending_without_reply=True) if reply_to else None
    try:
        await bot.send_message(user_id, text, reply_markup=keyboard, reply_parameters=reply)
        return True
    except TelegramAPIError as error:
        logging.warning("Could not send a message: %s", type(error).__name__)
        return False


async def send_news(bot, order_id):
    """Tell the customer about the new status with a sound."""
    order = storage.get_order(order_id)
    if order["status"] in STATUS_NEWS:
        text = STATUS_NEWS[order["status"]].format(
            id=order_id, total=rules.money(order["summary"]["total"]), payment=PAYMENTS[order["payment"]]
        )
        await send_safely(bot, order["user_id"], (text, None), reply_to=order["message_id"] or None)


async def alert_kitchen(bot, admin_id, order_id, title):
    """Send the order to the kitchen with its buttons. Return True if it worked."""
    text, keyboard = admin_order_screen(storage.get_order(order_id))
    return await send_safely(bot, admin_id, (f"{title}\n\n{text}", keyboard))


async def remind_kitchen(bot, admin_id):
    """Remind the kitchen once about every order that nobody accepted."""
    for order in storage.orders_to_remind(rules.REMIND_AFTER_MINUTES):
        if await alert_kitchen(bot, admin_id, order["id"], "⏰ This order is still waiting!"):
            storage.mark_reminded(order["id"])


async def reminder_loop(bot, admin_id):
    while True:
        try:
            await remind_kitchen(bot, admin_id)
        except Exception:  # one problem must not stop all later reminders
            logging.exception("The kitchen reminder failed")
        await asyncio.sleep(60)


def cancel_order(order):
    """Cancel the order if the rules allow it. Return True if it was cancelled."""
    return rules.can_cancel(order["status"]) and storage.change_status(order["id"], order["status"], "cancelled")


# --- Order actions ---

def customer_name(user):
    name = " ".join(part for part in (user.first_name, user.last_name) if part)
    return f"{name} (@{user.username})" if user.username else name


def save_order(user, message_id, summary, address, payment, promo):
    """Save the order and return its number. `message_id` is 0 if it has no message yet."""
    return storage.add_order(
        user.id, customer_name(user), message_id, summary, address, payment,
        storage.get_phone(user.id), promo if summary["discount"] else None,
    )


async def announce_order(bot, admin_id, order_id):
    """Show a new order to the customer and to the kitchen."""
    print(f"New order #{order_id}. Open /admin in Telegram to see it.", flush=True)
    await update_customer(bot, order_id)
    if not await alert_kitchen(bot, admin_id, order_id, "🔔 New order!"):
        logging.warning("The kitchen did not get a message about order #%s. It is in /admin.", order_id)


async def cancel_by_customer(bot, admin_id, order):
    """Cancel if it is not too late, and tell the kitchen. Return True if it was cancelled."""
    if not cancel_order(order):
        return False
    await send_safely(bot, admin_id, (f"❌ The customer cancelled order #{order['id']}. Do not cook it.", None))
    return True


async def rate_order(bot, owner_id, order_id, stars):
    """Save the first rating of a delivered order and tell the owner."""
    if storage.save_rating(order_id, stars):
        order = storage.get_order(order_id)
        text = f"Order #{order_id}: {'⭐' * order['rating']}\nCustomer: {order['customer']}"
        await send_safely(bot, owner_id, (text, None))


async def comment_order(bot, owner_id, order_id, comment):
    """Save what went wrong and send it to the owner. Only the first answer counts."""
    if not storage.save_comment(order_id, comment):
        return
    order = storage.get_order(order_id)
    text = "\n".join([
        f"⚠️ Order #{order_id}: {'⭐' * order['rating']}",
        f"Customer: {order['customer']}",
        "",
        "What went wrong:",
        comment,
        "",
        *order_lines(order["summary"], order["address"], order["payment"], order["phone"]),
    ])
    if not await send_safely(bot, owner_id, (text, None)):
        logging.warning("The answer about order #%s is saved, but the owner did not get it.", order_id)
