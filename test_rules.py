"""Tests for rules.py. Run them with: .venv/bin/python -m pytest

They need no token and no internet. The small MENU below is used instead of
menu.json, so changing your real prices does not break the price tests.
"""

import subprocess
import sys

import pytest

import rules

MENU = {
    "categories": [
        {"id": "food", "name": "Food", "dishes": [
            {"id": "burger", "name": "Burger", "price": 32_000},
            {"id": "wrap", "name": "Wrap", "price": 30_000},
            {"id": "snack", "name": "Snack", "price": 39_999},
        ]},
        {"id": "drinks", "name": "Drinks", "dishes": [
            {"id": "cola", "name": "Cola", "price": 8_000},
            {"id": "water", "name": "Water", "price": 1},
        ]},
    ]
}


# --- The real menu.json ---

def test_real_menu_is_correct():
    menu = rules.load_menu()
    assert len(menu["categories"]) == 3
    category_ids = [category["id"] for category in menu["categories"]]
    dishes = [dish for category in menu["categories"] for dish in category["dishes"]]
    dish_ids = [dish["id"] for dish in dishes]
    assert len(set(category_ids)) == len(category_ids), "two categories have the same id"
    assert len(set(dish_ids)) == len(dish_ids), "two dishes have the same id"
    for dish in dishes:
        assert type(dish["price"]) is int and dish["price"] > 0, dish
    for some_id in category_ids + dish_ids:
        # Telegram allows 64 bytes in a button, and ":" separates its parts.
        assert ":" not in some_id and len(f"category:{some_id}".encode()) <= 64


def test_rules_do_not_import_aiogram():
    code = "import sys, rules; sys.exit('aiogram' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=rules.Path(rules.__file__).parent).returncode == 0


def test_find_category_and_dish():
    assert rules.find_category(MENU, "drinks")["name"] == "Drinks"
    assert rules.find_category(MENU, "gone") is None
    assert rules.category_of_dish(MENU, "cola")["id"] == "drinks"
    assert rules.category_of_dish(MENU, "gone") is None


# --- Plus and minus ---

def test_plus_and_minus():
    cart = {}
    assert rules.change_quantity(cart, "cola", 1)
    assert rules.change_quantity(cart, "cola", 1)
    assert cart == {"cola": 2}
    assert rules.change_quantity(cart, "cola", -1)
    assert cart == {"cola": 1}
    assert rules.change_quantity(cart, "cola", -1)
    assert cart == {}


def test_minus_cannot_go_below_zero():
    cart = {}
    assert not rules.change_quantity(cart, "cola", -1)
    assert cart == {}


def test_at_most_20_of_one_dish():
    cart = {"cola": 19}
    assert rules.change_quantity(cart, "cola", 1)
    assert not rules.change_quantity(cart, "cola", 1)
    assert cart == {"cola": 20}
    assert rules.change_quantity(cart, "burger", 1)  # the limit is for each dish


# --- Prices ---

def test_empty_cart_costs_nothing():
    summary = rules.cart_summary(MENU, {}, "BITE15")
    assert (summary["food"], summary["discount"], summary["delivery"], summary["total"]) == (0, 0, 0, 0)


@pytest.mark.parametrize("cart, missing", [
    ({"snack": 1}, 1),               # 39 999
    ({"burger": 1, "cola": 1}, 0),   # exactly 40 000
    ({}, 40_000),
])
def test_minimum_order(cart, missing):
    assert rules.cart_summary(MENU, cart)["missing"] == missing


@pytest.mark.parametrize("cart, delivery", [
    ({"cola": 1}, 12_000),
    ({"snack": 3, "wrap": 1, "water": 2}, 12_000),   # 149 999
    ({"wrap": 5}, 0),                                # exactly 150 000
])
def test_delivery(cart, delivery):
    assert rules.cart_summary(MENU, cart)["delivery"] == delivery


def test_promo_code_lowers_food_but_not_delivery():
    summary = rules.cart_summary(MENU, {"burger": 1, "cola": 1}, "BITE15")
    assert summary["discount"] == 6_000
    assert summary["total"] == 40_000 - 6_000 + 12_000
    assert summary["missing"] == 0  # the discount does not break the minimum


def test_free_delivery_uses_the_price_before_the_discount():
    summary = rules.cart_summary(MENU, {"wrap": 5}, "BITE15")
    assert (summary["delivery"], summary["total"]) == (0, 127_500)


@pytest.mark.parametrize("food, discount", [(100_000, 15_000), (199_999, 29_999), (200_000, 30_000), (900_000, 30_000)])
def test_discount_is_at_most_30000(food, discount):
    assert rules.discount_for(food, "BITE15") == discount


def test_no_discount_without_a_valid_code():
    assert rules.discount_for(100_000, None) == 0
    assert rules.discount_for(100_000, "OTHER") == 0


@pytest.mark.parametrize("text, code", [
    ("BITE15", "BITE15"), ("  bite15 ", "BITE15"), ("BITE", None), ("BITE150", None), ("", None),
])
def test_find_promo(text, code):
    assert rules.find_promo(text) == code


def test_money():
    assert rules.money(0) == "0 so'm"
    assert rules.money(1_250_000) == "1 250 000 so'm"


# --- Address ---

@pytest.mark.parametrize("text", [
    "Amir Temur street 12, apt 5",
    "Navoiy 12 apt 5",
    "Navoiy 12A",
    "Навои 12Б, кв 7",
    "Chilonzor 9/3",
    "Bobur ko'chasi, 7-uy, 3-qavat",
    "5-xonadon, Guliston 14-uy",
    "Chilonzor 5-mavze, 12-uy",
    "Amir Temur 107, 100084",
    "Navoiy 12, +998 90 123 45 67",
])
def test_good_address(text):
    assert rules.clean_address(text) == text


@pytest.mark.parametrize("text", [
    "", "12", "Amir Temur street", "9th street", "BITE15", "+998901234567",
    "Amir Temur street, apt 5",         # only an apartment number
    "Навои, кв. 7",
    "Bobur ko'chasi, 5-xonadon",
    "Bobur ko'chasi, 3-qavat",
    "Chilonzor 5-mavze",                # only a district number
    "Navoiy street, +998 90 123 45 67",  # only a phone number
    "a" * 200 + " 12",
])
def test_bad_address(text):
    assert rules.clean_address(text) is None


def test_address_is_tidied():
    assert rules.clean_address("  Navoiy \n  12 ") == "Navoiy 12"


# --- Phone ---

@pytest.mark.parametrize("text, phone", [
    ("+998 90 123 45 67", "+998901234567"),
    ("998901234567", "+998901234567"),
    ("(90) 123-45-67", "+998901234567"),
    ("+7 916 123 45 67", "+79161234567"),
    ("12345", None), ("+998 90 123", None), ("Navoiy 12", None), ("", None), ("+" + "1" * 16, None),
])
def test_clean_phone(text, phone):
    assert rules.clean_phone(text) == phone


# --- Order status ---

def test_status_steps():
    seen = ["new"]
    while rules.next_status(seen[-1]):
        seen.append(rules.next_status(seen[-1]))
    assert seen == ["new", "accepted", "cooking", "on_the_way", "delivered"]
    assert rules.next_status("cancelled") is None


def test_cancel_only_before_cooking():
    assert [status for status in rules.STATUS_NAMES if rules.can_cancel(status)] == ["new", "accepted"]


def test_every_step_has_a_name_and_a_road():
    for status in rules.STATUS_STEPS:
        assert rules.STATUS_NAMES[status]
        assert rules.ROADS[status].count("🛵") == 1


# --- Same again ---

def test_same_again_gives_the_same_cart():
    cart = {"burger": 2, "cola": 1}
    assert rules.cart_from_order(MENU, rules.cart_summary(MENU, cart)) == (cart, [])


def test_same_again_with_old_orders_and_missing_dishes():
    summary = {"lines": [
        {"name": "Cola", "quantity": 3},                 # saved before dishes had an ID
        {"id": "soup", "name": "Soup", "quantity": 1},   # no longer on the menu
        {"id": "burger", "name": "Old name", "quantity": 99},
    ]}
    assert rules.cart_from_order(MENU, summary) == ({"cola": 3, "burger": 20}, ["Soup"])


# --- Stars ---

@pytest.mark.parametrize("rating, comment, expected", [
    (None, None, False), (1, None, True), (3, None, True), (4, None, False), (5, None, False), (2, "Cold", False),
])
def test_needs_comment(rating, comment, expected):
    assert rules.needs_comment({"rating": rating, "comment": comment}) is expected
