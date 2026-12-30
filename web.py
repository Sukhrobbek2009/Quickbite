"""The mini app's server: sends the pages in webapp/ and answers their requests.

Telegram signs who the user is. We check that signature on every request, so
nobody can see or change another person's cart or orders.
"""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import web

import messages
import rules
import storage

FOLDER = Path(__file__).parent / "webapp"
LOGIN_LASTS = timedelta(hours=24)
SECURITY = (
    "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https: data:; object-src 'none'; base-uri 'none'"
)
BOT, ADMIN, OWNER = web.AppKey("bot", object), web.AppKey("admin", object), web.AppKey("owner", object)
USER = web.RequestKey("user", object)

routes = web.RouteTableDef()


class Problem(Exception):
    """Something the user should read, such as "Your cart is empty."."""

    def __init__(self, text, status=400):
        super().__init__(text)
        self.status = status


@web.middleware
async def check_request(request, handler):
    """Find out who is asking, and turn every Problem into a readable answer."""
    if not request.path.startswith("/api/"):
        response = await handler(request)
        response.headers["Content-Security-Policy"] = SECURITY
        response.headers["Cache-Control"] = "max-age=86400" if request.path.startswith("/static/img/") else "no-cache"
        return response
    try:
        try:
            login = safe_parse_webapp_init_data(
                request.app[BOT].token, request.headers.get("X-Telegram-Init-Data", "")
            )
        except ValueError:
            raise Problem("Please open this app from the bot in Telegram.", 401) from None
        if login.user is None or datetime.now(timezone.utc) - login.auth_date > LOGIN_LASTS:
            raise Problem("This page is too old. Please close the app and open it again.", 401)
        request[USER] = login.user
        response = await handler(request)
    except Problem as problem:
        response = web.json_response({"error": str(problem)}, status=problem.status)
    response.headers["Cache-Control"] = "no-store"
    return response


async def read(request, **fields):
    """Read the JSON body and check the type of every field, e.g. read(request, stars=int)."""
    try:
        body = await request.json()
        values = [body[name] for name in fields]
    except (ValueError, KeyError, TypeError):
        raise Problem("The request is not complete.") from None
    for value, kind in zip(values, fields.values()):
        if type(value) is not kind:
            raise Problem("The request is not correct.")
    return values


def chat_key(request):
    """The same key as in bot.SQLiteStorage, so chat and app share the promo code."""
    user_id = request[USER].id
    return f"{request.app[BOT].id}:{user_id}:{user_id}"


def get_promo(request):
    return storage.get_data(chat_key(request)).get("promo")


def set_promo(request, promo):
    data = storage.get_data(chat_key(request))
    data.pop("promo", None)
    if promo:
        data["promo"] = promo
    storage.save_data(chat_key(request), data)


def own_order(request):
    order = storage.get_order(int(request.match_info["id"]))
    if order is None or order["user_id"] != request[USER].id:
        raise Problem("This is not your order.", 404)
    return order


def order_view(order):
    fields = ("id", "status", "created_at", "summary", "address", "phone", "payment", "rating", "comment")
    view = {name: order[name] for name in fields}
    view["can_cancel"] = rules.can_cancel(order["status"])
    view["needs_comment"] = rules.needs_comment(order)
    return view


def state(request, **extra):
    """Everything the app shows. Every answer contains it, so the screen is never out of date."""
    user = request[USER]
    cart = storage.get_cart(user.id)
    promo = get_promo(request)
    orders = storage.last_orders(user.id)
    code, offer = next(iter(rules.PROMO_CODES.items()))
    return web.json_response({
        "user": {"name": user.first_name, "full_name": " ".join(filter(None, (user.first_name, user.last_name))),
                 "username": user.username, "photo": user.photo_url},
        "menu": messages.menu["categories"],
        "cart": cart,
        "summary": rules.cart_summary(messages.menu, cart, promo),
        "promo": promo,
        "offer": {"code": code, **offer, "used": storage.promo_used(user.id, code)},
        "phone": storage.get_phone(user.id),
        "address": orders[0]["address"] if orders else None,
        "limits": {"dish": rules.MAX_PER_DISH, "min_order": rules.MIN_ORDER, "delivery": rules.DELIVERY_FEE,
                   "free_from": rules.FREE_DELIVERY_FROM, "comment": rules.MAX_COMMENT},
        "orders": [order_view(order) for order in orders],
        "order_count": storage.count_orders(user.id),
        **extra,
    })


@routes.get("/")
async def page(request):
    return web.FileResponse(FOLDER / "index.html")


@routes.get("/api/state")
async def get_state(request):
    return state(request)


@routes.post("/api/cart")
async def set_quantity(request):
    """The app sends the new quantity, not "+1", so a repeated request changes nothing."""
    dish_id, quantity = await read(request, dish=str, quantity=int)
    if rules.category_of_dish(messages.menu, dish_id) is None:
        raise Problem("This dish is no longer on the menu.")
    cart = storage.get_cart(request[USER].id)
    if not rules.change_quantity(cart, dish_id, quantity - cart.get(dish_id, 0)):
        raise Problem(f"You can order at most {rules.MAX_PER_DISH} of one dish.")
    storage.save_cart(request[USER].id, cart)
    return state(request)


@routes.post("/api/promo")
async def use_promo(request):
    """An empty code removes the promo code."""
    [text] = await read(request, code=str)
    promo = rules.find_promo(text) if text else None
    if text and promo is None:
        raise Problem("This promo code is not valid.")
    if promo and storage.promo_used(request[USER].id, promo):
        raise Problem("You have already used this promo code.")
    set_promo(request, promo)
    return state(request)


@routes.post("/api/address")
async def check_address(request):
    [text] = await read(request, address=str)
    address = rules.clean_address(text)
    if address is None:
        raise Problem("Please write a street and a house number, for example Amir Temur street 12.")
    return state(request, clean_address=address)


@routes.post("/api/phone")
async def save_phone(request):
    [text] = await read(request, phone=str)
    phone = rules.clean_phone(text)
    if phone is None:
        raise Problem("This is not a phone number. Example: +998 90 123 45 67")
    storage.save_phone(request[USER].id, phone)
    return state(request)


@routes.post("/api/order")
async def place_order(request):
    """Nothing here waits between reading the cart and saving, so a double tap finds an empty cart."""
    text, payment, total = await read(request, address=str, payment=str, total=int)
    user = request[USER]
    address = rules.clean_address(text)
    promo = get_promo(request)
    summary = rules.cart_summary(messages.menu, storage.get_cart(user.id), promo)
    if address is None or payment not in messages.PAYMENTS or not storage.get_phone(user.id):
        raise Problem("Please check your address, phone and payment.")
    if not summary["lines"]:
        raise Problem("Your cart is empty.", 409)
    if summary["missing"]:
        raise Problem(f"The minimum order is {rules.money(rules.MIN_ORDER)}.", 409)
    if summary["total"] != total:
        raise Problem("Your cart or the prices have changed. Please check the new total.", 409)
    if storage.count_active(user.id) >= rules.MAX_ACTIVE_ORDERS:
        raise Problem(f"You already have {rules.MAX_ACTIVE_ORDERS} active orders. Please wait for one to arrive.", 409)
    order_id = messages.save_order(user, 0, summary, address, payment, promo)
    set_promo(request, None)
    await messages.announce_order(request.app[BOT], request.app[ADMIN], order_id)
    return state(request, placed=order_id)


@routes.post(r"/api/orders/{id:\d{1,9}}/cancel")
async def cancel(request):
    order = own_order(request)
    done = await messages.cancel_by_customer(request.app[BOT], request.app[ADMIN], order)
    if not done and storage.get_order(order["id"])["status"] != "cancelled":
        raise Problem("Too late to cancel: cooking has started.", 409)
    await messages.update_customer(request.app[BOT], order["id"])
    return state(request)


@routes.post(r"/api/orders/{id:\d{1,9}}/again")
async def same_again(request):
    cart, missing = rules.cart_from_order(messages.menu, own_order(request)["summary"])
    if not cart:
        raise Problem("These dishes are no longer on the menu.")
    storage.save_cart(request[USER].id, cart)
    return state(request, missing_dishes=missing)


@routes.post(r"/api/orders/{id:\d{1,9}}/rate")
async def rate(request):
    [stars] = await read(request, stars=int)
    order = own_order(request)
    if order["status"] != "delivered" or not 1 <= stars <= 5:
        raise Problem("You can give 1 to 5 stars after delivery.")
    await messages.rate_order(request.app[BOT], request.app[OWNER], order["id"], stars)
    return state(request)


@routes.post(r"/api/orders/{id:\d{1,9}}/comment")
async def comment(request):
    [text] = await read(request, comment=str)
    order = own_order(request)
    text = text.strip()
    if not text or len(text) > rules.MAX_COMMENT:
        raise Problem(f"Please write 1 to {rules.MAX_COMMENT} characters.")
    if rules.needs_comment(order):
        await messages.comment_order(request.app[BOT], request.app[OWNER], order["id"], text)
    return state(request)


def create_app(bot, admin_id, owner_id):
    app = web.Application(middlewares=[check_request], client_max_size=16 * 1024)
    app[BOT], app[ADMIN], app[OWNER] = bot, admin_id, owner_id
    app.add_routes(routes)
    app.router.add_static("/static", FOLDER)
    return app


async def start_server(app, port):
    """Start the server on this computer only. The https tunnel connects to it."""
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
    except OSError:
        logging.warning("Port %s is busy, so the mini app is off. Is another copy of the bot running?", port)
    return runner
