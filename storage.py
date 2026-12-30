"""Saves orders, carts, phones and checkout steps in one SQLite file, quickbite.db."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

DB_PATH = Path(__file__).parent / "quickbite.db"

# `summary` keeps the dishes and prices as they were when the order was placed,
# so changing menu.json later does not change old orders.
TABLE = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    customer TEXT NOT NULL,
    message_id INTEGER NOT NULL,          -- the customer's order message
    summary TEXT NOT NULL,
    address TEXT NOT NULL,
    payment TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


def run(sql, values=()):
    """Run one command, save the result and return the cursor."""
    with closing(sqlite3.connect(DB_PATH)) as db, db:
        return db.execute(sql, values)


def find(sql, values=()):
    """Return the matching orders as a list of dictionaries."""
    with closing(sqlite3.connect(DB_PATH)) as db:
        db.row_factory = sqlite3.Row
        orders = [dict(row) for row in db.execute(sql, values)]
    for order in orders:
        order["summary"] = json.loads(order["summary"])
    return orders


def setup():
    """Create the tables, and add columns that an older version did not have."""
    run(TABLE)
    run("CREATE TABLE IF NOT EXISTS carts (user_id INTEGER PRIMARY KEY, dishes TEXT NOT NULL)")
    run("CREATE TABLE IF NOT EXISTS phones (user_id INTEGER PRIMARY KEY, phone TEXT NOT NULL)")
    run("CREATE TABLE IF NOT EXISTS steps (chat TEXT PRIMARY KEY, state TEXT, data TEXT NOT NULL DEFAULT '{}')")
    new_columns = {
        "rating": "INTEGER",  # 1 to 5 stars
        "comment": "TEXT",  # what went wrong
        "phone": "TEXT",
        "promo": "TEXT",
        "reminded": "INTEGER NOT NULL DEFAULT 0",  # 1 = the kitchen got a reminder
    }
    with closing(sqlite3.connect(DB_PATH)) as db, db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(orders)")]
        for name, kind in new_columns.items():
            if name not in columns:
                db.execute(f"ALTER TABLE orders ADD COLUMN {name} {kind}")


# --- Carts, phones and checkout steps ---

def value(sql, values=()):
    """Return the first column of the first row, or None."""
    with closing(sqlite3.connect(DB_PATH)) as db:
        row = db.execute(sql, values).fetchone()
    return row[0] if row else None


def get_cart(user_id):
    return json.loads(value("SELECT dishes FROM carts WHERE user_id = ?", (user_id,)) or "{}")


def save_cart(user_id, cart):
    run("INSERT OR REPLACE INTO carts (user_id, dishes) VALUES (?, ?)", (user_id, json.dumps(cart)))


def get_phone(user_id):
    return value("SELECT phone FROM phones WHERE user_id = ?", (user_id,))


def save_phone(user_id, phone):
    run("INSERT OR REPLACE INTO phones (user_id, phone) VALUES (?, ?)", (user_id, phone))


def get_state(chat):
    return value("SELECT state FROM steps WHERE chat = ?", (chat,))


def save_state(chat, state):
    run("INSERT INTO steps (chat, state) VALUES (?, ?) ON CONFLICT (chat) DO UPDATE SET state = excluded.state", (chat, state))


def get_data(chat):
    return json.loads(value("SELECT data FROM steps WHERE chat = ?", (chat,)) or "{}")


def save_data(chat, data):
    run(
        "INSERT INTO steps (chat, data) VALUES (?, ?) ON CONFLICT (chat) DO UPDATE SET data = excluded.data",
        (chat, json.dumps(data)),
    )


# --- Orders ---

def add_order(user_id, customer, message_id, summary, address, payment, phone=None, promo=None):
    """Save a new order, empty the customer's cart and return the order number.

    Both happen together, so a crash cannot leave a full cart that is ordered twice.
    """
    with closing(sqlite3.connect(DB_PATH)) as db, db:
        order_id = db.execute(
            "INSERT INTO orders (user_id, customer, message_id, summary, address, payment, phone, promo)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, customer, message_id, json.dumps(summary), address, payment, phone, promo),
        ).lastrowid
        db.execute("DELETE FROM carts WHERE user_id = ?", (user_id,))
    return order_id


def promo_used(user_id, promo):
    """True if the customer has an order with this code that was not cancelled."""
    return value(
        "SELECT 1 FROM orders WHERE user_id = ? AND promo = ? AND status != 'cancelled'", (user_id, promo)
    ) is not None


def count_active(user_id):
    return value(
        "SELECT count(*) FROM orders WHERE user_id = ? AND status NOT IN ('delivered', 'cancelled')", (user_id,)
    )


def count_orders(user_id):
    return value("SELECT count(*) FROM orders WHERE user_id = ? AND status != 'cancelled'", (user_id,))


def orders_to_remind(minutes):
    """Return orders that nobody accepted for this long and that had no reminder yet."""
    return find(
        "SELECT * FROM orders WHERE status = 'new' AND reminded = 0 AND created_at <= datetime('now', ?)",
        (f"-{minutes} minutes",),
    )


def mark_reminded(order_id):
    run("UPDATE orders SET reminded = 1 WHERE id = ?", (order_id,))


def get_order(order_id):
    """Return the order, or None if it does not exist."""
    orders = find("SELECT * FROM orders WHERE id = ?", (order_id,))
    return orders[0] if orders else None


def order_in_message(user_id, message_id):
    """Return the order shown in this message of the customer, or None."""
    orders = find("SELECT * FROM orders WHERE user_id = ? AND message_id = ?", (user_id, message_id))
    return orders[0] if orders else None


def active_orders():
    return find("SELECT * FROM orders WHERE status NOT IN ('delivered', 'cancelled') ORDER BY id")


def last_orders(user_id, count=5):
    """Return the customer's newest orders, newest first."""
    return find("SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, count))


def save_rating(order_id, stars):
    """Save the stars of a delivered order. Return False if it already had a rating."""
    return run(
        "UPDATE orders SET rating = ? WHERE id = ? AND rating IS NULL AND status = 'delivered'",
        (stars, order_id),
    ).rowcount == 1


def save_comment(order_id, comment):
    """Save what went wrong. Return False if there already was an answer."""
    return run("UPDATE orders SET comment = ? WHERE id = ? AND comment IS NULL", (comment, order_id)).rowcount == 1


def change_status(order_id, old, new):
    """Change the status only if it is still `old`. Return True if it changed."""
    return run(
        "UPDATE orders SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = ?",
        (new, order_id, old),
    ).rowcount == 1


def set_message(order_id, message_id):
    run("UPDATE orders SET message_id = ? WHERE id = ?", (message_id, order_id))
