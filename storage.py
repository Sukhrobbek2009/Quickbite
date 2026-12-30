"""Saves orders in one SQLite file, quickbite.db, so they survive a restart."""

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
    """Create the table, and add columns that an older version did not have."""
    run(TABLE)
    with closing(sqlite3.connect(DB_PATH)) as db, db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(orders)")]
        if "rating" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN rating INTEGER")  # 1 to 5 stars
        if "comment" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN comment TEXT")  # what went wrong


def add_order(user_id, customer, message_id, summary, address, payment):
    """Save a new order and return its number."""
    return run(
        "INSERT INTO orders (user_id, customer, message_id, summary, address, payment)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, customer, message_id, json.dumps(summary), address, payment),
    ).lastrowid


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
    """Save the stars of a delivered order. Only the first rating counts."""
    run(
        "UPDATE orders SET rating = ? WHERE id = ? AND rating IS NULL AND status = 'delivered'",
        (stars, order_id),
    )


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
