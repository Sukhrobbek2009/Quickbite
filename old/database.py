"""Everything that touches the database (one file: quickbite.db)."""

import sqlite3
from contextlib import closing
from pathlib import Path

DB_PATH = Path(__file__).parent / "quickbite.db"

# Prices are whole cents: 650 means $6.50.
TABLES = """
CREATE TABLE IF NOT EXISTS restaurants (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    staff_group_id INTEGER,               -- used later, for orders
    is_open INTEGER NOT NULL DEFAULT 1    -- 1 = open, 0 = closed
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id),
    name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0   -- display order
);
CREATE TABLE IF NOT EXISTS dishes (
    id INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    is_available INTEGER NOT NULL DEFAULT 1
);
"""

# Sample data, added only when the database is empty.
SAMPLE_RESTAURANTS = [
    ("Burger House", "+1 555 0101", {
        "Burgers": [
            ("Cheeseburger", "Beef, cheddar, pickles, house sauce", 600),
            ("Chicken Burger", "Crispy chicken, lettuce, mayo", 650),
        ],
        "Drinks": [
            ("Cola", "0.5 l, cold", 200),
            ("Lemonade", "Homemade, 0.4 l", 300),
        ],
    }),
    ("Pizza Roma", "+1 555 0102", {
        "Pizza": [
            ("Margherita", "Tomato, mozzarella, basil", 900),
            ("Pepperoni", "Tomato, mozzarella, pepperoni", 1100),
        ],
        "Desserts": [
            ("Tiramisu", "Coffee, mascarpone, cocoa", 550),
        ],
    }),
]


def connect():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row  # lets us write row["name"]
    db.execute("PRAGMA foreign_keys = ON")
    return db


def setup():
    """Create the tables, and add the sample restaurants the first time."""
    with closing(connect()) as db, db:
        db.executescript(TABLES)
        if db.execute("SELECT 1 FROM restaurants").fetchone():
            return
        for name, phone, categories in SAMPLE_RESTAURANTS:
            restaurant_id = db.execute(
                "INSERT INTO restaurants (name, phone) VALUES (?, ?)", (name, phone)
            ).lastrowid
            for position, (category, dishes) in enumerate(categories.items()):
                category_id = db.execute(
                    "INSERT INTO categories (restaurant_id, name, position) VALUES (?, ?, ?)",
                    (restaurant_id, category, position),
                ).lastrowid
                db.executemany(
                    "INSERT INTO dishes (category_id, name, description, price_cents)"
                    " VALUES (?, ?, ?, ?)",
                    [(category_id, *dish) for dish in dishes],
                )


def get_all(sql, *values):
    with closing(connect()) as db:
        return db.execute(sql, values).fetchall()


def get_one(sql, *values):
    with closing(connect()) as db:
        return db.execute(sql, values).fetchone()


def open_restaurants():
    return get_all("SELECT * FROM restaurants WHERE is_open = 1 ORDER BY name")


def restaurant(restaurant_id):
    return get_one("SELECT * FROM restaurants WHERE id = ?", restaurant_id)


def categories(restaurant_id):
    return get_all(
        "SELECT * FROM categories WHERE restaurant_id = ? ORDER BY position, id",
        restaurant_id,
    )


def category(category_id):
    return get_one("SELECT * FROM categories WHERE id = ?", category_id)


def available_dishes(category_id):
    return get_all(
        "SELECT * FROM dishes WHERE category_id = ? AND is_available = 1 ORDER BY id",
        category_id,
    )


def dish(dish_id):
    return get_one("SELECT * FROM dishes WHERE id = ?", dish_id)
