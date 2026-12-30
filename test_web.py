"""Tests for the mini app's server. They need no token and no internet."""

import asyncio
import json
import time
from urllib.parse import parse_qsl, urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer

import messages
import preview
import rules
import storage
import web
from test_bot import ADMIN, CUSTOMER, STRANGER, FakeBot, Telegram, telegram  # noqa: F401


class App:
    def __init__(self, client, telegram):
        self.client, self.telegram = client, telegram

    async def call(self, path, body=None, user=CUSTOMER, login=None):
        """Return the HTTP status and the answer."""
        if login is None:
            login = preview.sign_in({"id": user, "first_name": "Ali"})
        send = self.client.get if body is None else self.client.post
        extra = {} if body is None else {"json": body}
        response = await send(f"/api/{path}", headers={"X-Telegram-Init-Data": login}, **extra)
        return response.status, await response.json()

    async def order(self, total=67_000):
        storage.save_cart(CUSTOMER, {"margherita": 1})
        storage.save_phone(CUSTOMER, "+998901234567")
        return await self.call("order", {"address": "Navoiy 12", "payment": "cash", "total": total})


def web_test(test):
    def run(telegram, monkeypatch):  # noqa: F811
        monkeypatch.setattr(preview, "TOKEN", "123:fake")

        async def start():
            app = web.create_app(telegram.bot, ADMIN, ADMIN)
            async with TestClient(TestServer(app)) as client:
                await test(App(client, telegram))
        asyncio.run(start())
    run.__name__ = test.__name__
    return run


@web_test
async def test_only_telegram_users_get_in(app):
    login = preview.sign_in({"id": CUSTOMER, "first_name": "Ali"})
    fields = dict(parse_qsl(login))
    fields["user"] = json.dumps({"id": STRANGER, "first_name": "Fake"})
    for bad in ("", "nonsense", urlencode(fields)):
        assert (await app.call("state", login=bad))[0] == 401
    assert (await app.call("state", login=login))[0] == 200


@web_test
async def test_old_login_is_refused(app):
    real = time.time
    try:
        preview.time.time = lambda: real() - 25 * 3600
        login = preview.sign_in({"id": CUSTOMER, "first_name": "Ali"})
    finally:
        preview.time.time = real
    assert (await app.call("state", login=login))[0] == 401


@web_test
async def test_cart_limits_and_bad_requests(app):
    status, state = await app.call("cart", {"dish": "cola", "quantity": 20})
    assert status == 200 and state["cart"] == {"cola": 20}
    for body in ({"dish": "cola", "quantity": 21}, {"dish": "cola", "quantity": -1}, {"dish": "gone", "quantity": 1},
                 {"dish": "cola", "quantity": True}, {"dish": "cola"}, [], {"dish": 5, "quantity": 1}):
        assert (await app.call("cart", body))[0] == 400
    assert storage.get_cart(CUSTOMER) == {"cola": 20}


@web_test
async def test_order_reaches_chat_and_kitchen(app):
    status, state = await app.order()
    assert status == 200 and state["cart"] == {}
    order = storage.get_order(state["placed"])
    assert order["message_id"] > 0 and "Placed" in app.telegram.screen(CUSTOMER)
    assert "New order" in app.telegram.screen(ADMIN)
    await app.telegram.tap(f"move:{order['id']}:accepted", ADMIN)  # the chat kitchen moves it
    assert (await app.call("state"))[1]["orders"][0]["status"] == "accepted"


@web_test
async def test_double_tap_makes_one_order(app):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    storage.save_phone(CUSTOMER, "+998901234567")
    body = {"address": "Navoiy 12", "payment": "cash", "total": 67_000}
    answers = await asyncio.gather(*(app.call("order", body) for _ in range(5)))
    assert sorted(status for status, _ in answers) == [200, 409, 409, 409, 409]
    assert len(storage.last_orders(CUSTOMER)) == 1


@web_test
async def test_order_is_checked_again(app):
    assert (await app.order(total=1))[0] == 409  # not the total the user saw
    for change in ({"address": "Navoiy"}, {"payment": "bitcoin"}):
        body = {"address": "Navoiy 12", "payment": "cash", "total": 67_000, **change}
        assert (await app.call("order", body))[0] == 400
    storage.save_cart(CUSTOMER, {"cola": 1})
    assert (await app.call("order", {"address": "Navoiy 12", "payment": "cash", "total": 20_000}))[0] == 409
    assert storage.last_orders(CUSTOMER) == []
    assert (await app.order())[0] == 200 and (await app.order())[0] == 200
    assert (await app.order())[0] == 409  # at most 2 active orders


@web_test
async def test_other_peoples_orders_are_closed(app):
    order_id = (await app.order())[1]["placed"]
    for action, body in (("cancel", {}), ("again", {}), ("rate", {"stars": 1}), ("comment", {"comment": "x"})):
        assert (await app.call(f"orders/{order_id}/{action}", body, STRANGER))[0] == 404
    assert (await app.call("state", user=STRANGER))[1]["orders"] == []
    assert storage.get_order(order_id)["status"] == "new"


@web_test
async def test_cancel_only_before_cooking(app):
    order_id = (await app.order())[1]["placed"]
    assert (await app.call(f"orders/{order_id}/cancel", {}))[0] == 200
    assert "customer cancelled" in app.telegram.screen(ADMIN)
    order_id = (await app.order())[1]["placed"]
    for status in ("accepted", "cooking"):
        await app.telegram.tap(f"move:{order_id}:{status}", ADMIN)
    assert (await app.call(f"orders/{order_id}/cancel", {}))[0] == 409
    assert storage.get_order(order_id)["status"] == "cooking"


@web_test
async def test_promo_is_shared_with_the_chat_and_works_once(app):
    assert (await app.call("promo", {"code": "WRONG"}))[0] == 400
    storage.save_cart(CUSTOMER, {"margherita": 1})
    assert (await app.call("promo", {"code": "bite15"}))[1]["summary"]["discount"] == 8_250
    await app.telegram.tap("cart")
    assert "Discount" in app.telegram.screen()
    status, state = await app.order(total=58_750)
    assert status == 200 and state["promo"] is None and state["offer"]["used"]
    assert (await app.call("promo", {"code": "BITE15"}))[0] == 400


@web_test
async def test_cart_changed_in_the_app_stops_the_chat_checkout(app):
    storage.save_cart(CUSTOMER, {"margherita": 1})
    message_id = await app.telegram.checkout()
    await app.call("cart", {"dish": "cola", "quantity": 1})
    await app.telegram.tap("place", message_id=message_id)
    assert storage.last_orders(CUSTOMER) == [] and "Cola" in app.telegram.screen()


@web_test
async def test_stars_and_comment(app):
    order_id = (await app.order())[1]["placed"]
    assert (await app.call(f"orders/{order_id}/rate", {"stars": 5}))[0] == 400  # not delivered yet
    await app.telegram.deliver(order_id)
    assert (await app.call(f"orders/{order_id}/rate", {"stars": 6}))[0] == 400
    assert (await app.call(f"orders/{order_id}/rate", {"stars": 2}))[1]["orders"][0]["needs_comment"]
    await app.call(f"orders/{order_id}/rate", {"stars": 5})
    await app.call(f"orders/{order_id}/comment", {"comment": "Cold food"})
    assert storage.get_order(order_id)["rating"] == 2
    assert "Cold food" in app.telegram.screen(ADMIN)


@web_test
async def test_only_app_files_are_public(app):
    assert (await app.client.get("/")).status == 200
    assert (await app.client.get("/static/app.js")).status == 200
    for path in ("/.env", "/quickbite.db", "/static/../.env", "/static/%2e%2e/.env", "/static/..%2f.env"):
        assert (await app.client.get(path)).status in (403, 404)


def test_every_picture_in_the_menu_exists():
    for category in rules.load_menu()["categories"]:
        for thing in [category, *category["dishes"]]:
            for key in ("image", "accent"):
                if key in thing:
                    assert (web.FOLDER / "img" / f"{thing[key]}.png").exists(), thing[key]


def test_open_app_button_needs_an_address(monkeypatch):
    assert "web_app" not in messages.home_screen()[1].model_dump_json(exclude_none=True)
    monkeypatch.setattr(messages, "web_app_url", "https://example.com")
    assert messages.home_screen()[1].inline_keyboard[0][0].web_app.url == "https://example.com"
