"""Build the synthetic company database the crew analyzes.

Deterministic (seeded), so every machine gets identical data and the tests can
assert exact numbers. The interesting design choice is that the database and
the policy documents in data/docs/ INTERLOCK: the docs state business rules
(free-shipping threshold, refund window, VIP tier) and the database holds the
transactions those rules apply to. Questions like "how many May orders
qualified for free shipping?" are therefore impossible to answer from either
source alone, which is exactly what a multi-agent crew is for.

Run:  python data/generate.py
"""

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

SEED = 7
ANCHOR = date(2026, 6, 1)          # "today" for the sample data
HISTORY_DAYS = 365
N_CUSTOMERS = 120
N_ORDERS = 1200

DB_PATH = Path(__file__).resolve().parent / "company.db"

COUNTRIES = ["United States", "Canada", "United Kingdom", "Germany", "Brazil"]

PRODUCTS = [
    ("Atlas Standing Desk", "Furniture", 549.00),
    ("Atlas Desk Mat", "Furniture", 39.00),
    ("Ridge Ergonomic Chair", "Furniture", 429.00),
    ("Ridge Footrest", "Furniture", 49.00),
    ("Beacon LED Desk Lamp", "Lighting", 79.00),
    ("Beacon Floor Lamp", "Lighting", 129.00),
    ("Crisp 4K Webcam", "Electronics", 159.00),
    ("Crisp Ring Light", "Electronics", 45.00),
    ("Hum USB Microphone", "Electronics", 119.00),
    ("Hum Boom Arm", "Electronics", 35.00),
    ("Slate Laptop Stand", "Accessories", 59.00),
    ("Slate Cable Kit", "Accessories", 19.00),
    ("Slate Monitor Riser", "Accessories", 42.00),
    ("Nook Bookshelf", "Furniture", 189.00),
]

STATUSES = (["completed"] * 82) + (["shipped"] * 7) + \
           (["pending"] * 5) + (["cancelled"] * 4) + (["refunded"] * 2)

FIRST = ["Maya", "Owen", "Lena", "Caleb", "Ana", "Felix", "Nora", "Diego",
         "Ivy", "Marcus", "Tessa", "Jonas", "Priya", "Cole", "Rita", "Sam"]
LAST = ["Alves", "Becker", "Carter", "Diaz", "Evans", "Fischer", "Gomes",
        "Hayes", "Ito", "Jensen", "Klein", "Lopes", "Mason", "Novak"]


def main() -> None:
    rng = random.Random(SEED)
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(
        """
        CREATE TABLE customers (
            id          INTEGER PRIMARY KEY,
            name        TEXT NOT NULL,
            email       TEXT NOT NULL UNIQUE,
            country     TEXT NOT NULL,
            signup_date TEXT NOT NULL          -- ISO date, YYYY-MM-DD
        );
        CREATE TABLE products (
            id        INTEGER PRIMARY KEY,
            name      TEXT NOT NULL,
            category  TEXT NOT NULL,
            price     REAL NOT NULL             -- list price, USD
        );
        CREATE TABLE orders (
            id          INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            order_date  TEXT NOT NULL,          -- ISO date, YYYY-MM-DD
            status      TEXT NOT NULL           -- completed/shipped/pending/cancelled/refunded
        );
        CREATE TABLE order_items (
            id         INTEGER PRIMARY KEY,
            order_id   INTEGER NOT NULL REFERENCES orders(id),
            product_id INTEGER NOT NULL REFERENCES products(id),
            quantity   INTEGER NOT NULL,
            unit_price REAL NOT NULL             -- price charged at order time
        );
        """
    )

    customers = []
    for cid in range(1, N_CUSTOMERS + 1):
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        email = f"{name.replace(' ', '.').lower()}{cid}@example.com"
        signup = ANCHOR - timedelta(days=rng.randint(20, HISTORY_DAYS + 120))
        customers.append((cid, name, email, rng.choice(COUNTRIES), signup.isoformat()))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    conn.executemany(
        "INSERT INTO products VALUES (?,?,?,?)",
        [(pid, n, c, p) for pid, (n, c, p) in enumerate(PRODUCTS, start=1)],
    )
    price = {pid: p for pid, (_, _, p) in enumerate(PRODUCTS, start=1)}

    orders, items, item_id = [], [], 1
    for oid in range(1, N_ORDERS + 1):
        cid, _, _, _, signup_iso = rng.choice(customers)
        earliest = max(date.fromisoformat(signup_iso), ANCHOR - timedelta(days=HISTORY_DAYS))
        span = max((ANCHOR - earliest).days, 1)
        order_dt = earliest + timedelta(days=int((rng.random() ** 0.7) * span))
        orders.append((oid, cid, order_dt.isoformat(), rng.choice(STATUSES)))
        for pid in rng.sample(range(1, len(PRODUCTS) + 1), rng.randint(1, 3)):
            qty = rng.randint(1, 2)
            unit = round(price[pid] * rng.choice([1.0, 1.0, 1.0, 0.9]), 2)
            items.append((item_id, oid, pid, qty, unit))
            item_id += 1
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
    conn.commit()

    n_items = conn.execute("SELECT COUNT(*) FROM order_items").fetchone()[0]
    conn.close()
    print(f"wrote {DB_PATH}")
    print(f"  customers={N_CUSTOMERS}  products={len(PRODUCTS)}  "
          f"orders={N_ORDERS}  order_items={n_items}")


if __name__ == "__main__":
    main()
