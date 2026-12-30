"""The chat side of Quick Bite: what happens when a user writes or taps. Run this file."""

import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import MenuButtonDefault, MenuButtonWebApp, ReplyKeyboardRemove, WebAppInfo
from dotenv import load_dotenv

import messages
import rules
import storage
import web
from messages import (
    BACK_TO_CART,
    admin_list_screen,
    admin_order_screen,
    announce_order,
    answer,
    cancel_order,
    cancel_by_customer,
    cart_screen,
    category_screen,
    comment_order,
    confirm_screen,
    home_screen,
    menu,
    orders_screen,
    payment_screen,
    phone_question,
    question_screen,
    rate_order,
    rating_screen,
    reminder_loop,
    replace_cart_screen,
    save_order,
    send,
    send_news,
    send_safely,
    show,
    skipped_screen,
    update_customer,
)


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
    if action == "cancel":
        await cancel_by_customer(callback.bot, admin_id, order)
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
        await rate_order(callback.bot, owner_id or admin_id, order["id"], int(callback.data.split(":")[2]))
        order = storage.get_order(order["id"])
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
    await comment_order(message.bot, owner_id or admin_id, order_id, comment)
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
    await state.update_data(total=total, cart=cart)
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
    if summary["missing"]:
        await state.set_state(None)
        await show(callback, cart_screen(cart, promo), "The menu has changed. Please check your cart.")
        return
    # The cart or the prices may also have changed in the mini app or after a restart.
    if (cart, summary["total"]) != (data.get("cart"), data["total"]):
        await show_confirm(callback, state, "Your cart or the prices have changed. Please check your order again.")
        return
    if storage.count_active(user.id) >= rules.MAX_ACTIVE_ORDERS:  # others came from the mini app
        await answer(callback, f"You already have {rules.MAX_ACTIVE_ORDERS} active orders.", alert=True)
        return
    order_id = save_order(user, callback.message.message_id, summary, data["address"], data["payment"], promo)
    # The cart is empty now. Leave the checkout too, so a second tap cannot order again.
    await state.clear()
    await announce_order(callback.bot, admin_id, order_id)
    await answer(callback)


# Everything else

@dp.callback_query()
async def old_button_tapped(callback):
    order = storage.order_in_message(callback.from_user.id, callback.message.message_id)
    if order:  # for example, a double tap on "Place order"
        await update_customer(callback.bot, order["id"])
        await answer(callback)
        return
    await answer(callback, "This button is no longer active. Send /start for a new menu.")


@dp.message(F.contact)
async def contact_shared(message):
    """The "Share from Telegram" button in the mini app sends the contact to this chat."""
    phone = rules.clean_phone("+" + message.contact.phone_number.lstrip("+"))
    if message.contact.user_id != message.from_user.id or phone is None:
        await message.answer("Please share your own number.")
        return
    storage.save_phone(message.from_user.id, phone)
    await message.answer(f"Saved: {phone}", reply_markup=ReplyKeyboardRemove())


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


async def set_menu_button(bot):
    """Put the mini app on the button next to the text box, or remove an old one."""
    url = messages.web_app_url
    menu_button = MenuButtonWebApp(text="Order", web_app=WebAppInfo(url=url)) if url else MenuButtonDefault()
    try:
        await bot.set_chat_menu_button(menu_button=menu_button)
    except TelegramAPIError as error:
        logging.warning("Could not set the menu button: %s", type(error).__name__)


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
    url = os.getenv("WEBAPP_URL", "").strip()
    if url.startswith("https://"):
        messages.web_app_url = url
    else:
        logging.warning("WEBAPP_URL is not an https:// address, so the mini app is off. The chat works as usual.")
    bot = Bot(token)
    server = None
    if messages.web_app_url:
        app = web.create_app(bot, dp["admin_id"], dp["owner_id"] or dp["admin_id"])
        server = await web.start_server(app, int(os.getenv("PORT", "8080")))
    await set_menu_button(bot)
    reminders = asyncio.create_task(reminder_loop(bot, dp["admin_id"]))
    try:
        await dp.start_polling(bot)
    finally:
        reminders.cancel()
        if server:
            await server.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
