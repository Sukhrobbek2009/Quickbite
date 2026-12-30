"""Simulated chats with the bot. They need no token and no internet.

FakeBot records what the bot would send to Telegram. Every test gets its own
empty database, so your real quickbite.db is never touched.
"""

import asyncio
import itertools
import sqlite3
from collections import defaultdict
from datetime import datetime

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Contact, Message, Update, User

import bot
import messages
import rules
import storage

CUSTOMER, STRANGER, ADMIN, OWNER = 7, 8, 99, 100
numbers = itertools.count(1000)


class FakeBot(Bot):
    def __init__(self):
        super().__init__("123:fake")
        self.calls = []
        self.blocked_by = set()

    async def __call__(self, method, request_timeout=None):
        await asyncio.sleep(0)
        if getattr(method, "chat_id", None) in self.blocked_by:
            raise TelegramForbiddenError(method=method, message="blocked")
        self.calls.append(method)
        if isinstance(method, SendMessage):
            chat = Chat(id=method.chat_id, type="private")
            return Message(message_id=next(numbers), date=datetime.now(), chat=chat, text=method.text).as_(self)
        return True


class Telegram:
    """Plays the part of the users."""

    def __init__(self):
        self.bot = FakeBot()

    def message(self, user, message_id=1, group=False, **content):
        chat = Chat(id=-5, type="group") if group else Chat(id=user, type="private")
        sender = User(id=user, is_bot=False, first_name="Ali")
        return Message(message_id=message_id, date=datetime.now(), chat=chat, from_user=sender, **content)

    async def say(self, text=None, user=CUSTOMER, group=False, **content):
        message = self.message(user, group=group, text=text, **content)
        await bot.dp.feed_update(self.bot, Update(update_id=next(numbers), message=message))

    async def tap(self, action, user=CUSTOMER, message_id=1, group=False):
        message = self.message(user, message_id, group, text="old text")
        query = CallbackQuery(id="1", from_user=message.from_user, chat_instance="x", data=action, message=message)
        await bot.dp.feed_update(self.bot, Update(update_id=next(numbers), callback_query=query))

    def texts(self, user):
        return [c.text for c in self.bot.calls if isinstance(c, (SendMessage, EditMessageText)) and c.chat_id == user]

    def screen(self, user=CUSTOMER):
        """The newest text this user can see."""
        return self.texts(user)[-1]

    def buttons(self, user=CUSTOMER):
        screens = [c for c in self.bot.calls if isinstance(c, (SendMessage, EditMessageText)) and c.chat_id == user]
        return [b.callback_data for row in screens[-1].reply_markup.inline_keyboard for b in row]

    def popup(self):
        return [c.text for c in self.bot.calls if isinstance(c, AnswerCallbackQuery)][-1]

    async def checkout(self, user=CUSTOMER):
        """Go from a full cart to the final check. Return its message ID."""
        await self.tap("checkout", user)
        await self.say("Navoiy 12", user)
        if not storage.get_phone(user):
            await self.say("90 123 45 67", user)
        message_id = storage.get_data(f"123:{user}:{user}")["checkout_message"]
        await self.tap("pay:cash", user, message_id)
        return message_id

    async def order(self, user=CUSTOMER):
        storage.save_cart(user, {"margherita": 1})
        message_id = await self.checkout(user)
        await self.tap("place", user, message_id)
        return storage.last_orders(user)[0]["id"]

    async def deliver(self, order_id):
        for status in rules.STATUS_STEPS[1:]:
            await self.tap(f"move:{order_id}:{status}", ADMIN)


@pytest.fixture
def telegram(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setitem(bot.dp.workflow_data, "admin_id", ADMIN)
    monkeypatch.setitem(bot.dp.workflow_data, "owner_id", None)
    monkeypatch.setattr(messages, "order_locks", defaultdict(asyncio.Lock))
    monkeypatch.setattr(bot.dp.fsm, "events_isolation", bot.SimpleEventIsolation())
    storage.setup()
    return Telegram()


def chat(test):
    """Lets pytest run an async test."""
    def run(telegram):
        asyncio.run(test(telegram))
    run.__name__ = test.__name__
    return run


def status(order_id):
    return storage.get_order(order_id)["status"]


# --- Cart and checkout ---

@chat
async def test_menu_and_cart(t):
    await t.say("/start")
    assert t.buttons() == ["category:burgers", "category:pizza", "category:drinks", "cart", "orders"]
    await asyncio.gather(*(t.tap("plus:cola") for _ in range(25)))
    assert storage.get_cart(CUSTOMER) == {"cola": 20}
    assert "at most 20" in t.popup()


@chat
async def test_checkout_needs_the_minimum(t):
    await t.tap("plus:cola")
    await t.tap("checkout")
    assert "Minimum order" in t.screen() and "checkout" not in t.buttons()


@chat
async def test_phone_is_asked_once(t):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    await t.tap("checkout")
    await t.say("Navoiy")
    assert "house number" in t.screen()
    await t.say("Navoiy 12")
    assert "phone number" in t.screen()
    await t.say(contact=Contact(phone_number="998900000000", first_name="Other", user_id=STRANGER))
    assert "another person" in t.screen() and storage.get_phone(CUSTOMER) is None
    await t.say("hello")
    assert "not a phone number" in t.screen()
    await t.say(contact=Contact(phone_number="998901234567", first_name="Ali", user_id=CUSTOMER))
    assert storage.get_phone(CUSTOMER) == "+998901234567" and "pay:cash" in t.buttons()
    await t.tap("checkout")
    await t.say("Navoiy 14")
    assert "pay:cash" in t.buttons()


@chat
async def test_change_phone_and_back_to_cart(t):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    message_id = await t.checkout()
    await t.tap("phone", message_id=message_id)
    await t.tap("place", message_id=message_id)  # an old button now
    assert storage.last_orders(CUSTOMER) == []
    await t.say(bot.BACK_TO_CART)
    assert "Your cart" in t.screen()
    message_id = await t.checkout()
    await t.tap("phone", message_id=message_id)
    await t.say("+998 91 000 00 00")
    assert storage.get_phone(CUSTOMER) == "+998910000000" and "pay:cash" in t.buttons()


@chat
async def test_double_tap_places_one_order(t):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    message_id = await t.checkout()
    await asyncio.gather(*(t.tap("place", message_id=message_id) for _ in range(5)))
    assert len(storage.last_orders(CUSTOMER)) == 1 and storage.get_cart(CUSTOMER) == {}


@chat
async def test_changed_prices_must_be_confirmed_again(t):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    message_id = await t.checkout()
    dish = bot.menu["categories"][1]["dishes"][0]
    old_price = dish["price"]
    try:
        dish["price"] = 60_000
        await t.tap("place", message_id=message_id)
        assert "prices have changed" in t.popup() and storage.last_orders(CUSTOMER) == []
        assert "72 000" in t.screen()
        await t.tap("place", message_id=message_id)
        assert storage.last_orders(CUSTOMER)[0]["summary"]["total"] == 72_000
    finally:
        dish["price"] = old_price


@chat
async def test_at_most_two_active_orders(t):
    first = await t.order()
    await t.order()
    storage.save_cart(CUSTOMER, {"margherita": 1})
    await t.tap("checkout")
    assert "active orders" in t.popup()
    await t.deliver(first)
    await t.tap("checkout")
    assert "Where should we deliver" in t.screen()


@chat
async def test_promo_code_works_once(t):
    async def type_code():
        storage.save_cart(CUSTOMER, {"margherita": 1})
        await t.tap("promo")
        await t.say("bite15")

    await type_code()
    assert "Discount" in t.screen()
    await t.tap("place", message_id=await t.checkout())
    order_id = storage.last_orders(CUSTOMER)[0]["id"]
    await t.tap(f"again:{order_id}")
    assert "Your cart" in t.screen() and "Discount" not in t.screen()
    await type_code()
    assert "already used" in t.screen()
    await t.tap(f"cancel:{order_id}")  # a cancelled order gives the code back
    await type_code()
    assert "Discount" in t.screen()


# --- Restart ---

@chat
async def test_checkout_survives_a_restart(t):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    await t.tap("checkout")
    bot.dp.fsm.events_isolation = bot.SimpleEventIsolation()
    storage.setup()  # runs at every start
    await t.say("Navoiy 12")
    assert "phone number" in t.screen() and storage.get_cart(CUSTOMER) == {"margherita": 1}


def test_older_database_is_upgraded(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "old.db")
    db = sqlite3.connect(storage.DB_PATH)
    db.execute(storage.TABLE)
    db.execute(
        "INSERT INTO orders (user_id, customer, message_id, summary, address, payment)"
        " VALUES (7, 'Ali', 1, '{\"lines\": [], \"discount\": 0, \"delivery\": 0, \"total\": 0}', 'Navoiy 12', 'cash')"
    )
    db.commit()
    db.close()
    storage.setup()
    storage.setup()
    order = storage.get_order(1)
    assert order["phone"] is None and order["rating"] is None
    assert "Navoiy 12" in bot.admin_order_screen(order)[0]


# --- Kitchen ---

@chat
async def test_kitchen_gets_the_order_and_customer_gets_news(t):
    order_id = await t.order()
    assert "New order" in t.screen(ADMIN) and "+998901234567" in t.screen(ADMIN)
    assert f"move:{order_id}:accepted" in t.buttons(ADMIN)
    await asyncio.gather(*(t.tap(f"move:{order_id}:accepted", ADMIN) for _ in range(3)))
    assert status(order_id) == "accepted"
    assert sum("kitchen accepted" in text for text in t.texts(CUSTOMER)) == 1
    await t.tap(f"move:{order_id}:cooking", ADMIN)
    await t.tap(f"cancel:{order_id}")
    assert status(order_id) == "cooking" and "Too late" in t.popup()
    await t.tap(f"move:{order_id}:on_the_way", ADMIN)
    assert "To pay: 67 000 so'm" in t.screen()


@chat
async def test_cancelling_tells_the_other_side(t):
    order_id = await t.order()
    await asyncio.gather(t.tap(f"cancel:{order_id}"), t.tap(f"cancel:{order_id}"))
    assert status(order_id) == "cancelled"
    assert sum("customer cancelled" in text for text in t.texts(ADMIN)) == 1
    order_id = await t.order()
    await t.tap(f"admin_cancel:{order_id}", ADMIN)
    assert "kitchen cancelled" in t.screen()


@chat
async def test_reminder_is_sent_once(t):
    order_id = await t.order()
    await messages.remind_kitchen(t.bot, ADMIN)
    assert "still waiting" not in t.screen(ADMIN)
    storage.run("UPDATE orders SET created_at = datetime('now', '-6 minutes')")
    t.bot.blocked_by = {ADMIN}
    await messages.remind_kitchen(t.bot, ADMIN)  # not delivered, so it is tried again
    t.bot.blocked_by = set()
    await messages.remind_kitchen(t.bot, ADMIN)
    await messages.remind_kitchen(t.bot, ADMIN)
    assert sum("still waiting" in text for text in t.texts(ADMIN)) == 1
    assert status(order_id) == "new"


@chat
async def test_wrong_person(t):
    order_id = await t.order()
    for action in ("admin", f"admin:{order_id}", f"move:{order_id}:accepted", f"admin_cancel:{order_id}",
                   f"cancel:{order_id}", f"again:{order_id}", f"rate:{order_id}:1"):
        await t.tap(action, STRANGER)
    await t.tap(f"move:{order_id}:accepted", ADMIN, group=True)
    assert status(order_id) == "new" and storage.get_cart(STRANGER) == {}
    await t.say("/admin", STRANGER)
    assert "only for the kitchen" in t.screen(STRANGER)


@chat
async def test_blocked_bot_does_not_stop_the_kitchen(t):
    order_id = await t.order()
    t.bot.blocked_by = {CUSTOMER}
    await t.deliver(order_id)
    assert status(order_id) == "delivered"


# --- Old buttons ---

@chat
async def test_old_buttons(t):
    order_id = await t.order()
    message_id = storage.get_order(order_id)["message_id"]
    for action in ("place", "pay:cash", "phone", "cart", "home", "plus:gone", "category:3", "dish:5", "soon", "zzz"):
        await t.tap(action, message_id=message_id)
    edits = [c.text for c in t.bot.calls if isinstance(c, EditMessageText) and c.message_id == message_id]
    assert f"Order #{order_id}" in edits[-1]
    assert len(storage.last_orders(CUSTOMER)) == 1


# --- Stars ---

@chat
async def test_low_rating_goes_to_the_owner(t):
    bot.dp["owner_id"] = OWNER
    order_id = await t.order()
    await t.tap(f"rate:{order_id}:1")
    assert storage.get_order(order_id)["rating"] is None  # not delivered yet
    await t.deliver(order_id)
    await asyncio.gather(t.tap(f"rate:{order_id}:2"), t.tap(f"rate:{order_id}:2"))
    assert len(t.texts(OWNER)) == 1 and "What went wrong" in t.screen()
    await t.say("Cold food")
    await t.say("More")
    assert len(t.texts(OWNER)) == 2 and "Cold food" in t.screen(OWNER)


@chat
async def test_high_rating_goes_to_the_admin_without_an_owner(t):
    order_id = await t.order()
    await t.deliver(order_id)
    await t.tap(f"rate:{order_id}:5")
    assert "⭐⭐⭐⭐⭐" in t.screen(ADMIN) and "Thank you" in t.screen()
