"""The Telegram side of Quick Bite: messages and buttons."""

import asyncio
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    ReplyParameters,
)
from dotenv import load_dotenv

import rules
import storage

menu = rules.load_menu()
order_locks = defaultdict(asyncio.Lock)  # order number -> lock, see update_customer


class SQLiteStorage(BaseStorage):
    """Keeps the FSM states in our database, so a restart does not stop a checkout."""

    @staticmethod
    def name(key):
        return f"{key.bot_id}:{key.chat_id}:{key.user_id}"

    async def set_state(self, key, state=None):
        storage.save_state(self.name(key), state.state if isinstance(state, State) else state)

    async def get_state(self, key):
        return storage.get_state(self.name(key))

    async def set_data(self, key, data):
        storage.save_data(self.name(key), dict(data))

    async def get_data(self, key):
        return storage.get_data(self.name(key))

    async def close(self):
        pass


# SimpleEventIsolation handles one tap at a time for each user,
# so fast tapping cannot show an old quantity.
dp = Dispatcher(storage=SQLiteStorage(), events_isolation=SimpleEventIsolation())
dp["admin_id"] = None  # main() fills these in from .env
dp["owner_id"] = None


class Checkout(StatesGroup):
    """The question the bot is waiting for. No state means normal browsing."""
    promo = State()
    address = State()
    phone = State()
    payment = State()
    confirm = State()


class Feedback(StatesGroup):
    """Waiting for the answer to "What went wrong?"."""
    comment = State()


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
        try:
            try:
                await bot.edit_message_text(
                    text=text, chat_id=order["user_id"], message_id=order["message_id"], reply_markup=keyboard
                )
            except TelegramBadRequest as error:
                if "not modified" not in str(error).lower():
                    # The customer deleted the message, so send a new one.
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
        await send_safely(bot, order["user_id"], (text, None), reply_to=order["message_id"])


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


# --- Handlers: aiogram uses the first one that matches, so the order matters ---

# Groups: anyone there can tap any button, and addresses are private.
# These handlers come first, so nothing in a group reaches a cart or an order.

@dp.message(F.chat.type != "private", CommandStart())
async def group_start(message):
    await message.answer("Please open a private chat with me to order.")


@dp.message(F.chat.type != "private")
async def group_message(message):
    pass  # stay silent, also for commands meant for another bot, such as /start@other_bot


@dp.callback_query(F.message.chat.type != "private")
async def group_tapped(callback):
    await answer(callback, "Please open a private chat with me to order.", alert=True)


# Kitchen. Every handler here checks is_admin, so nobody else can use these buttons.

async def is_admin(event, admin_id):
    return admin_id is not None and event.from_user.id == admin_id


def order_from(callback):
    """Find the order whose number is in the button, such as "admin:5"."""
    return storage.get_order(int(callback.data.split(":")[1]))


@dp.message(Command("admin"), is_admin)
async def admin_command(message):
    await send(message, admin_list_screen())


@dp.message(Command("admin"))
async def not_admin(message):
    await message.answer(f"This screen is only for the kitchen. Your Telegram ID is {message.from_user.id}.")


@dp.callback_query(F.data == "admin", is_admin)
async def admin_list_tapped(callback):
    await show(callback, admin_list_screen())


@dp.callback_query(F.data.regexp(r"^(admin|admin_ask):\d{1,9}$"), is_admin)
async def admin_order_tapped(callback):
    order = order_from(callback)
    if order is None:
        await answer(callback, "This order does not exist.")
        return
    await show(callback, admin_order_screen(order, asking=callback.data.startswith("admin_ask")))


@dp.callback_query(F.data.regexp(r"^move:\d{1,9}:[a-z_]+$"), is_admin)
async def move_tapped(callback):
    order = order_from(callback)
    if order is None:
        await answer(callback, "This order does not exist.")
        return
    # The button names the step it leads to, so a double tap cannot skip a step.
    target = callback.data.split(":")[2]
    notice = None
    if rules.next_status(order["status"]) == target and storage.change_status(order["id"], order["status"], target):
        if not await update_customer(callback.bot, order["id"]):
            notice = "Status saved, but the customer's message could not be updated."
        if target == "delivered":
            await send_safely(callback.bot, order["user_id"], rating_screen(order))
        else:
            await send_news(callback.bot, order["id"])
    elif order["status"] != target:
        notice = "This order has already changed. Here is its current status."
    await show(callback, admin_order_screen(storage.get_order(order["id"])), notice)


@dp.callback_query(F.data.regexp(r"^admin_cancel:\d{1,9}$"), is_admin)
async def admin_cancel_tapped(callback):
    order = order_from(callback)
    if order is None:
        await answer(callback, "This order does not exist.")
        return
    notice = None
    if cancel_order(order):
        if not await update_customer(callback.bot, order["id"]):
            notice = "Order cancelled, but the customer's message could not be updated."
        await send_news(callback.bot, order["id"])
    elif order["status"] != "cancelled":
        notice = "Too late to cancel: cooking has started."
    await show(callback, admin_order_screen(storage.get_order(order["id"])), notice)


# The customer's order message

@dp.callback_query(F.data.regexp(r"^(ask_cancel|keep|cancel):\d{1,9}$"))
async def customer_order_tapped(callback, admin_id):
    order = order_from(callback)
    if order is None or order["user_id"] != callback.from_user.id:
        await answer(callback, "This is not your order.")
        return
    action = callback.data.split(":")[0]
    notice = None
    if action == "cancel" and cancel_order(order):
        await send_safely(callback.bot, admin_id, (f"❌ The customer cancelled order #{order['id']}. Do not cook it.", None))
    if action != "keep" and order["status"] not in ("new", "accepted", "cancelled"):
        notice = "Too late to cancel: cooking has started."
    await update_customer(callback.bot, order["id"], asking=action == "ask_cancel")
    await answer(callback, notice, alert=notice is not None)


# Browsing. set_state(None) leaves the checkout but keeps the cart and promo code.

@dp.message(CommandStart())
async def start(message, state: FSMContext):
    await state.set_state(None)
    await send(message, home_screen())


@dp.message(F.text == BACK_TO_CART)
async def back_to_cart_typed(message, state: FSMContext):
    """The button on the phone keyboard. It sends its text as a normal message."""
    await state.set_state(None)
    await message.answer("Back to your cart.", reply_markup=ReplyKeyboardRemove())
    promo = (await state.get_data()).get("promo")
    await send(message, cart_screen(storage.get_cart(message.from_user.id), promo))


@dp.callback_query(F.data == "home")
async def home_tapped(callback, state: FSMContext):
    await state.set_state(None)
    await show(callback, home_screen())


@dp.callback_query(F.data == "cart")
async def cart_tapped(callback, state: FSMContext):
    await state.set_state(None)
    promo = (await state.get_data()).get("promo")
    await show(callback, cart_screen(storage.get_cart(callback.from_user.id), promo))


@dp.callback_query(F.data.startswith("category:"))
async def category_tapped(callback, state: FSMContext):
    category = rules.find_category(menu, callback.data.partition(":")[2])
    if category is None:
        await answer(callback, "The menu has changed. Send /start.")
        return
    await state.set_state(None)
    await show(callback, category_screen(category, storage.get_cart(callback.from_user.id)))


@dp.callback_query(F.data.startswith("plus:") | F.data.startswith("minus:"))
async def quantity_tapped(callback, state: FSMContext):
    action, _, dish_id = callback.data.partition(":")
    category = rules.category_of_dish(menu, dish_id)
    if category is None:
        await answer(callback, "The menu has changed. Send /start.")
        return
    # Changing the cart ends the checkout, so a confirmed total is never out of date.
    await state.set_state(None)
    cart = storage.get_cart(callback.from_user.id)
    changed = rules.change_quantity(cart, dish_id, 1 if action == "plus" else -1)
    if changed:
        storage.save_cart(callback.from_user.id, cart)
    if not changed and action == "plus":
        await answer(callback, f"You can order at most {rules.MAX_PER_DISH} of one dish.", alert=True)
        return
    await show(callback, category_screen(category, cart))


@dp.callback_query(F.data == "nothing")
async def quantity_label_tapped(callback):
    await answer(callback)


# My orders and "same again"

@dp.message(Command("orders"))
async def orders_command(message, state: FSMContext):
    await state.set_state(None)
    await send(message, orders_screen(storage.last_orders(message.from_user.id)))


@dp.callback_query(F.data == "orders")
async def orders_tapped(callback, state: FSMContext):
    await state.set_state(None)
    await show(callback, orders_screen(storage.last_orders(callback.from_user.id)))


@dp.callback_query(F.data.regexp(r"^(again|again_yes):\d{1,9}$"))
async def again_tapped(callback, state: FSMContext):
    user_id = callback.from_user.id
    order = order_from(callback)
    if order is None or order["user_id"] != user_id:
        await answer(callback, "This is not your order.")
        return
    cart, missing = rules.cart_from_order(menu, order["summary"])
    if not cart:
        await answer(callback, "These dishes are no longer on the menu.", alert=True)
        return
    await state.set_state(None)
    # The cart is replaced, not added to, so a double tap cannot double the order.
    old_cart = storage.get_cart(user_id)
    if callback.data.startswith("again:") and old_cart and old_cart != cart:
        await show(callback, replace_cart_screen(order["id"]))
        return
    storage.save_cart(user_id, cart)
    text, keyboard = cart_screen(cart, (await state.get_data()).get("promo"))
    if missing:
        text = f"No longer on the menu: {', '.join(missing)}\n\n{text}"
    await show(callback, (text, keyboard))


# Stars after delivery

@dp.callback_query(F.data.regexp(r"^(rate:\d{1,9}:[1-5]|(why|skip):\d{1,9})$"))
async def rating_tapped(callback, state: FSMContext, admin_id, owner_id):
    order = order_from(callback)
    if order is None or order["user_id"] != callback.from_user.id:
        await answer(callback, "This is not your order.")
        return
    action = callback.data.split(":")[0]
    if action == "rate":
        is_first = storage.save_rating(order["id"], int(callback.data.split(":")[2]))
        order = storage.get_order(order["id"])
        if is_first:
            text = f"Order #{order['id']}: {'⭐' * order['rating']}\nCustomer: {order['customer']}"
            await send_safely(callback.bot, owner_id or admin_id, (text, None))
    if not rules.needs_comment(order):
        await show(callback, rating_screen(order))
    elif action == "skip":
        if await state.get_state() == Feedback.comment.state:
            await state.set_state(None)
        await show(callback, skipped_screen(order))
    else:
        await state.set_state(Feedback.comment)
        await state.update_data(feedback_order=order["id"])
        await show(callback, rating_screen(order))


@dp.message(Feedback.comment, F.text, ~F.text.startswith("/"))
async def comment_typed(message, state: FSMContext, admin_id, owner_id):
    comment = message.text.strip()
    if len(comment) > rules.MAX_COMMENT:
        await message.answer(f"Please make it shorter, up to {rules.MAX_COMMENT} characters.")
        return
    order_id = (await state.get_data())["feedback_order"]
    await state.set_state(None)
    if storage.save_comment(order_id, comment):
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
        if not await send_safely(message.bot, owner_id or admin_id, (text, None)):
            logging.warning("The answer about order #%s is saved, but the owner did not get it.", order_id)
    await message.answer("Thank you. We have saved your answer and will use it to do better.")


# Promo code

@dp.callback_query(F.data == "promo")
async def promo_tapped(callback, state: FSMContext):
    await state.set_state(Checkout.promo)
    await show(callback, question_screen("Please type your promo code."))


@dp.message(Checkout.promo, F.text, ~F.text.startswith("/"))
async def promo_typed(message, state: FSMContext):
    promo = rules.find_promo(message.text)
    if promo is None:
        await send(message, question_screen("This promo code is not valid. Try again, or go back to the cart."))
        return
    if storage.promo_used(message.from_user.id, promo):
        await send(message, question_screen("You have already used this promo code. Try another one, or go back to the cart."))
        return
    await state.update_data(promo=promo)
    await state.set_state(None)
    await send(message, cart_screen(storage.get_cart(message.from_user.id), promo))


# Checkout: address, then payment, then a final check

@dp.callback_query(F.data == "checkout")
async def checkout_tapped(callback, state: FSMContext):
    cart = storage.get_cart(callback.from_user.id)
    if rules.cart_summary(menu, cart)["missing"]:  # an old button, the cart is smaller now
        await state.set_state(None)
        promo = (await state.get_data()).get("promo")
        await show(callback, cart_screen(cart, promo))
        return
    if storage.count_active(callback.from_user.id) >= rules.MAX_ACTIVE_ORDERS:
        await answer(
            callback, f"You already have {rules.MAX_ACTIVE_ORDERS} active orders. Please wait for one to arrive.", alert=True
        )
        return
    await state.set_state(Checkout.address)
    await show(callback, question_screen(
        "Where should we deliver? Type the street and house number.\nExample: Amir Temur street 12, apt 5"
    ))


@dp.message(Checkout.address, F.text, ~F.text.startswith("/"))
async def address_typed(message, state: FSMContext):
    address = rules.clean_address(message.text)
    if address is None:
        await send(message, question_screen(
            "I need a street and a house number, up to 200 characters.\nExample: Amir Temur street 12, apt 5"
        ))
        return
    await state.update_data(address=address)
    if storage.get_phone(message.from_user.id):
        await ask_payment(message, state)
    else:
        await state.set_state(Checkout.phone)
        await send(message, phone_question())


async def ask_payment(message, state):
    sent = await send(message, payment_screen((await state.get_data())["address"]))
    await state.update_data(checkout_message=sent.message_id)
    await state.set_state(Checkout.payment)


@dp.message(Checkout.phone, F.contact | (F.text & ~F.text.startswith("/")))
async def phone_given(message, state: FSMContext):
    if message.contact:
        if message.contact.user_id != message.from_user.id:
            await message.answer("This is another person's contact. Please share or type your own number.")
            return
        # Telegram sometimes leaves out the + of a shared number.
        phone = rules.clean_phone("+" + message.contact.phone_number.lstrip("+"))
    else:
        phone = rules.clean_phone(message.text)
    if phone is None:
        await message.answer("This is not a phone number. Example: +998 90 123 45 67")
        return
    storage.save_phone(message.from_user.id, phone)
    await message.answer(f"Saved: {phone}", reply_markup=ReplyKeyboardRemove())
    await ask_payment(message, state)


async def is_current(callback, state: FSMContext):
    """True only for the newest checkout message, not for one from an earlier try."""
    return callback.message.message_id == (await state.get_data()).get("checkout_message")


# Checkout.confirm is allowed too: if the connection drops here, the customer still
# sees the payment buttons and must be able to tap one again.
@dp.callback_query(
    StateFilter(Checkout.payment, Checkout.confirm), F.data.in_({"pay:cash", "pay:card"}), is_current
)
async def payment_tapped(callback, state: FSMContext):
    await state.update_data(payment=callback.data.partition(":")[2])
    await show_confirm(callback, state)


async def show_confirm(callback, state, notice=None):
    """Show the final check and remember its total, see place_tapped."""
    user_id = callback.from_user.id
    cart = storage.get_cart(user_id)
    data = await state.get_data()
    total = rules.cart_summary(menu, cart, data.get("promo"))["total"]
    await state.update_data(total=total)
    await state.set_state(Checkout.confirm)
    message_id = await show(callback, confirm_screen(cart, data, storage.get_phone(user_id)), notice)
    await state.update_data(checkout_message=message_id)


@dp.callback_query(Checkout.confirm, F.data == "phone", is_current)
async def change_phone_tapped(callback, state: FSMContext):
    await state.set_state(Checkout.phone)
    await send(callback.message, phone_question())
    await answer(callback)


@dp.callback_query(Checkout.confirm, F.data == "place", is_current)
async def place_tapped(callback, state: FSMContext, admin_id):
    user = callback.from_user
    data = await state.get_data()
    promo = data.get("promo")
    cart = storage.get_cart(user.id)
    summary = rules.cart_summary(menu, cart, promo)
    # The bot may have restarted with a new menu.json since the customer saw the total.
    if summary["missing"]:
        await state.set_state(None)
        await show(callback, cart_screen(cart, promo), "The menu has changed. Please check your cart.")
        return
    if summary["total"] != data["total"]:
        await show_confirm(callback, state, "The prices have changed. Please check the new total.")
        return
    customer = f"{user.full_name} (@{user.username})" if user.username else user.full_name
    order_id = storage.add_order(
        user.id, customer, callback.message.message_id, summary, data["address"], data["payment"],
        storage.get_phone(user.id), promo if summary["discount"] else None,
    )
    # The cart is empty now. Leave the checkout too, so a second tap cannot order again.
    await state.clear()
    print(f"New order #{order_id}. Open /admin in Telegram to see it.", flush=True)
    await update_customer(callback.bot, order_id)
    await answer(callback)
    if not await alert_kitchen(callback.bot, admin_id, order_id, "🔔 New order!"):
        logging.warning("The kitchen did not get a message about order #%s. It is in /admin.", order_id)


# Everything else

@dp.callback_query()
async def old_button_tapped(callback):
    order = storage.order_in_message(callback.from_user.id, callback.message.message_id)
    if order:  # for example, a double tap on "Place order"
        await update_customer(callback.bot, order["id"])
        await answer(callback)
        return
    await answer(callback, "This button is no longer active. Send /start for a new menu.")


@dp.message(Checkout.promo)
@dp.message(Checkout.address)
@dp.message(Checkout.phone)
@dp.message(Feedback.comment)
async def not_text(message):
    await message.answer("Please type your answer as text, or send /start to go back to the menu.")


@dp.message()
async def other_message(message):
    # This also removes the phone keyboard if it is still open.
    await message.answer("Please use the buttons, or send /start for the menu.", reply_markup=ReplyKeyboardRemove())


async def main():
    load_dotenv(Path(__file__).parent / ".env")
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token or token == "paste-your-token-here":
        raise SystemExit("No token found. Put BOT_TOKEN in the .env file (see README.md).")
    logging.basicConfig(level=logging.INFO)
    admin_id = os.getenv("ADMIN_ID", "").strip()
    if admin_id.isdecimal():
        dp["admin_id"] = int(admin_id)
    else:
        logging.warning("ADMIN_ID in .env is missing or not a number, so nobody can use /admin or get complaints.")
    owner_id = os.getenv("OWNER_ID", "").strip()
    if owner_id.isdecimal():
        dp["owner_id"] = int(owner_id)
    storage.setup()
    bot = Bot(token)
    reminders = asyncio.create_task(reminder_loop(bot, dp["admin_id"]))
    try:
        await dp.start_polling(bot)
    finally:
        reminders.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
