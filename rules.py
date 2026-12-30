"""The rules of Quick Bite: menu, cart, prices and order status.

This file knows nothing about Telegram, so it can be tested on its own.
A cart is a dictionary: {"cola": 2} means two colas.
All prices are whole so'm.
"""

import json
import re
from pathlib import Path

MAX_PER_DISH = 20
MIN_ORDER = 40_000
MAX_ACTIVE_ORDERS = 2  # unfinished orders one customer can have
REMIND_AFTER_MINUTES = 5  # remind the kitchen about an order nobody accepted
MAX_COMMENT = 1000  # characters in "what went wrong"
DELIVERY_FEE = 12_000
FREE_DELIVERY_FROM = 150_000
# The minimum and free delivery look at the food price before any discount.

PROMO_CODES = {"BITE15": {"percent": 15, "max_discount": 30_000}}

# Numbers in an address that are not the house number:
# "apt 5", "5-qavat", "5-mavze" or a phone number that starts with +.
NOT_A_HOUSE = re.compile(
    r"(?<!\w)(?:apt|apartment|flat|room|office|floor|entrance|kv|xonadon|кв|квартира|этаж|подъезд)\.?\s*№?\s*\d+\w?(?!\w)"
    r"|(?<!\w)\d+\s*-\s*(?:xonadon|qavat|podyezd|mavze|kvartal|daha)"
    r"|\+\d[\d\s()-]*",
    re.IGNORECASE,
)

# An order moves through these one step at a time.
STATUS_STEPS = ["new", "accepted", "cooking", "on_the_way", "delivered"]
STATUS_NAMES = {
    "new": "🆕 Placed",
    "accepted": "✅ Accepted",
    "cooking": "👨‍🍳 Cooking",
    "on_the_way": "🛵 On the way",
    "delivered": "🏁 Delivered",
    "cancelled": "❌ Cancelled",
}
# The 🛵 emoji faces left, so the courier drives from right to left.
ROADS = {
    "new": "🏠▫️▫️▫️▫️🛵🏪",
    "accepted": "🏠▫️▫️▫️▫️🛵🏪",
    "cooking": "🏠▫️▫️▫️▫️🛵🍳",
    "on_the_way": "🏠▫️▫️🛵▫️▫️🏪",
    "delivered": "🏠🛵▫️▫️▫️▫️🏪",
}


def load_menu(path=Path(__file__).parent / "menu.json"):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def find_category(menu, category_id):
    """Return the category, or None if it does not exist."""
    for category in menu["categories"]:
        if category["id"] == category_id:
            return category
    return None


def category_of_dish(menu, dish_id):
    """Return the category that contains this dish, or None."""
    for category in menu["categories"]:
        for dish in category["dishes"]:
            if dish["id"] == dish_id:
                return category
    return None


def change_quantity(cart, dish_id, change):
    """Add `change` (+1 or -1) to a dish. Return False if the limit stops it."""
    quantity = cart.get(dish_id, 0) + change
    if quantity < 0 or quantity > MAX_PER_DISH:
        return False
    if quantity == 0:
        cart.pop(dish_id, None)
    else:
        cart[dish_id] = quantity
    return True


def find_promo(text):
    """Return the promo code in its correct spelling, or None if it is not valid."""
    code = text.strip().upper()
    return code if code in PROMO_CODES else None


def discount_for(food, promo):
    """The promo code lowers the food price only, not the delivery."""
    if promo not in PROMO_CODES:
        return 0
    rule = PROMO_CODES[promo]
    return min(food * rule["percent"] // 100, rule["max_discount"])


def clean_address(text):
    """Return the tidy address, or None if it has no street name or house number.

    A house number is 1 to 4 digits standing alone, such as 12, 12A or 12/3.
    An apartment, floor, district or phone number alone is not enough.
    """
    address = " ".join(text.split())
    has_name = sum(letter.isalpha() for letter in address) >= 3
    has_number = re.search(r"(?<!\w)[1-9]\d{0,3}[^\W\d_]?(?!\w)", NOT_A_HOUSE.sub(" ", address))
    if has_name and has_number and len(address) <= 200:
        return address
    return None


def clean_phone(text):
    """Return the number as +998901234567, or None if it is not a phone number.

    Uzbek numbers may be written without +998. Other countries need the +.
    """
    number = re.sub(r"[\s().-]", "", text)
    if re.fullmatch(r"[0-9]{9}", number):
        return "+998" + number
    if re.fullmatch(r"998[0-9]{9}", number):
        return "+" + number
    if re.fullmatch(r"\+998[0-9]{9}|\+(?!998)[1-9][0-9]{8,14}", number):
        return number
    return None


def cart_summary(menu, cart, promo=None):
    """Work out every price in the cart. An empty cart costs nothing."""
    lines = []
    for category in menu["categories"]:
        for dish in category["dishes"]:
            quantity = cart.get(dish["id"], 0)
            if quantity:
                lines.append({
                    "id": dish["id"],
                    "name": dish["name"],
                    "quantity": quantity,
                    "cost": dish["price"] * quantity,
                })
    food = sum(line["cost"] for line in lines)
    discount = discount_for(food, promo)
    delivery = DELIVERY_FEE if 0 < food < FREE_DELIVERY_FROM else 0
    return {
        "lines": lines,
        "food": food,
        "discount": discount,
        "delivery": delivery,
        "total": food - discount + delivery,
        "missing": max(0, MIN_ORDER - food),  # how much more food is needed
    }


def cart_from_order(menu, summary):
    """Build a new cart from an old order, for "same again".

    Return the cart and the names of dishes that are no longer on the menu.
    """
    dishes = [dish for category in menu["categories"] for dish in category["dishes"]]
    known_ids = {dish["id"] for dish in dishes}
    ids_by_name = {dish["name"]: dish["id"] for dish in dishes}
    cart, missing = {}, []
    for line in summary["lines"]:
        # The first saved orders have no dish ID, so those are found by name.
        dish_id = line.get("id") or ids_by_name.get(line["name"])
        if dish_id in known_ids:
            cart[dish_id] = min(line["quantity"], MAX_PER_DISH)
        else:
            missing.append(line["name"])
    return cart, missing


def needs_comment(order):
    """After 1 to 3 stars we ask what went wrong, until there is an answer."""
    return order["rating"] is not None and order["rating"] <= 3 and order["comment"] is None


def next_status(status):
    """Return the next step, or None if the order is finished or cancelled."""
    if status not in STATUS_STEPS[:-1]:
        return None
    return STATUS_STEPS[STATUS_STEPS.index(status) + 1]


def can_cancel(status):
    """An order can be cancelled only before cooking starts."""
    return status in ("new", "accepted")


def money(amount):
    return f"{amount:,}".replace(",", " ") + " so'm"
