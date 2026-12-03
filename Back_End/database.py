import sqlite3
import json
from contextlib import closing
from datetime import datetime

from config import DB_PATH

_db_path = DB_PATH


def use_database(path):
    """Switch to another database file (the tests use this)."""
    global _db_path
    _db_path = path


def get_connection():
    conn = sqlite3.connect(_db_path)
    conn.row_factory = sqlite3.Row            # rows can be read like dicts
    conn.execute("PRAGMA foreign_keys = ON")  # enforce links between tables
    return conn


def _execute(sql, params=()):
    """Run one INSERT/UPDATE/DELETE and save it."""
    with closing(get_connection()) as conn:
        with conn:                            # commits, or rolls back on error
            return conn.execute(sql, params)


def _query(sql, params=()):
    """Run a SELECT and return a list of dicts."""
    with closing(get_connection()) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


# ---------- TABLES ----------

def create_tables():
    with closing(get_connection()) as conn:
        with conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS shops (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    image_path TEXT NOT NULL DEFAULT '',
                    banner_path TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS menu_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    price REAL NOT NULL CHECK (price > 0),
                    stock INTEGER NOT NULL CHECK (stock >= 0),
                    is_available INTEGER NOT NULL DEFAULT 1,
                    shop_id INTEGER NOT NULL DEFAULT 0,
                    queue_no INTEGER NOT NULL DEFAULT 0,
                    image_path TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_no INTEGER NOT NULL UNIQUE,
                    table_no TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending',
                    priority INTEGER NOT NULL DEFAULT 0,
                    total REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    customer_email TEXT NOT NULL DEFAULT '',
                    shop_id INTEGER NOT NULL DEFAULT 0,
                    customer_name TEXT NOT NULL DEFAULT '',
                    contact_number TEXT NOT NULL DEFAULT '',
                    order_source TEXT NOT NULL DEFAULT 'Online'
                );
                CREATE TABLE IF NOT EXISTS order_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL REFERENCES orders(id),
                    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    price REAL NOT NULL,
                    prep_time_varies INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS item_ratings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
                    customer_email TEXT NOT NULL,
                    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                    created_at TEXT NOT NULL,
                    UNIQUE(order_id, menu_item_id, customer_email)
                );
                CREATE TABLE IF NOT EXISTS favorites (
                    customer_email TEXT NOT NULL,
                    favorite_type TEXT NOT NULL CHECK (favorite_type IN ('shop', 'item')),
                    target_id INTEGER NOT NULL,
                    PRIMARY KEY (customer_email, favorite_type, target_id)
                );
                CREATE TABLE IF NOT EXISTS shop_settings (
                    shop_id INTEGER PRIMARY KEY,
                    schedule_json TEXT NOT NULL,
                    pause_orders INTEGER NOT NULL DEFAULT 0,
                    prep_minutes INTEGER NOT NULL DEFAULT 15,
                    pickup_instructions TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS admins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS student_accounts (
                    email TEXT PRIMARY KEY COLLATE NOCASE,
                    password_hash TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS staff_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS special_account_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE REFERENCES student_accounts(email) ON DELETE CASCADE,
                    account_type TEXT NOT NULL CHECK (account_type IN ('Professor', 'PWD', 'Special Guest')),
                    proof_path TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Approved', 'Rejected')),
                    manager_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT
                );
            """)
            _add_missing_columns(conn)


def _add_missing_columns(conn):
    """Upgrade a database made by an older version of the app."""
    wanted = {
        "orders": [("customer_email", "TEXT NOT NULL DEFAULT ''"),
                   ("shop_id", "INTEGER NOT NULL DEFAULT 0"),
                   ("queue_no", "INTEGER NOT NULL DEFAULT 0"),
                   ("customer_name", "TEXT NOT NULL DEFAULT ''"),
                   ("contact_number", "TEXT NOT NULL DEFAULT ''"),
                   ("order_source", "TEXT NOT NULL DEFAULT 'Online'")],
        "menu_items": [("shop_id", "INTEGER NOT NULL DEFAULT 0"), ("image_path", "TEXT NOT NULL DEFAULT ''"),
                       ("prep_time_varies", "INTEGER NOT NULL DEFAULT 0")],
        "order_items": [("prep_time_varies", "INTEGER NOT NULL DEFAULT 0")],
        "shops": [("image_path", "TEXT NOT NULL DEFAULT ''"), ("banner_path", "TEXT NOT NULL DEFAULT ''")],
    }
    wanted["student_accounts"] = [("password_hash", "TEXT"), ("full_name", "TEXT NOT NULL DEFAULT ''"), ("contact_info", "TEXT NOT NULL DEFAULT ''")]
    wanted["staff_accounts"] = [("display_name", "TEXT NOT NULL DEFAULT ''")]
    for table, columns in wanted.items():
        existing = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]
        for name, definition in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    # Assign legacy orders stable shop-local queue numbers in chronological order.
    conn.execute("""
        UPDATE orders AS current_order
        SET queue_no = (
            SELECT COUNT(*) FROM orders AS earlier
            WHERE earlier.shop_id = current_order.shop_id
              AND earlier.order_no <= current_order.order_no
        )
    """)


# ---------- SHOPS (each shop is also a login account) ----------

def add_shop(name, password_hash, image_path=''):
    """Creates the shop and its login in one go. Returns the new shop id."""
    cur = _execute("INSERT INTO shops (name, password_hash, image_path) VALUES (?, ?, ?)", (name, password_hash, image_path))
    return cur.lastrowid


def load_shops():
    return _query("SELECT id, name, password_hash, image_path, banner_path FROM shops")


def update_shop_image(shop_id, image_path):
    cur = _execute("UPDATE shops SET image_path=? WHERE id=?", (image_path, shop_id))
    if cur.rowcount == 0:
        raise KeyError(shop_id)


def update_shop_banner(shop_id, banner_path):
    cur = _execute("UPDATE shops SET banner_path=? WHERE id=?", (banner_path, shop_id))
    if cur.rowcount == 0:
        raise KeyError(shop_id)


def update_shop_password(shop_id, password_hash):
    cur = _execute("UPDATE shops SET password_hash=? WHERE id=?", (password_hash, shop_id))
    if cur.rowcount == 0:
        raise KeyError(shop_id)

def delete_shop(shop_id):
    """Remove a shop with its menu items, its orders and their lines, all or nothing."""
    with closing(get_connection()) as conn:
        with conn:
            conn.execute("DELETE FROM order_items WHERE order_id IN "
                         "(SELECT id FROM orders WHERE shop_id=?)", (shop_id,))
            conn.execute("DELETE FROM orders WHERE shop_id=?", (shop_id,))
            conn.execute("DELETE FROM menu_items WHERE shop_id=?", (shop_id,))
            conn.execute("DELETE FROM shop_settings WHERE shop_id=?", (shop_id,))
            cur = conn.execute("DELETE FROM shops WHERE id=?", (shop_id,))
            if cur.rowcount == 0:
                raise KeyError(shop_id)           # undoes the deletes above

def rename_shop(shop_id, name):
    cur = _execute("UPDATE shops SET name=? WHERE id=?", (name, shop_id))
    if cur.rowcount == 0:
        raise KeyError(shop_id)

# ---------- SHOP SETTINGS ----------

_DEFAULT_SHOP_SCHEDULE = {
    day: {"open": False, "opening": "07:00", "closing": "16:00"}
    for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
}
for _weekday in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"):
    _DEFAULT_SHOP_SCHEDULE[_weekday]["open"] = True


def get_shop_settings(shop_id):
    rows = _query(
        "SELECT schedule_json, pause_orders, prep_minutes, pickup_instructions "
        "FROM shop_settings WHERE shop_id=?", (shop_id,)
    )
    if not rows:
        return {
            "schedule": {day: dict(value) for day, value in _DEFAULT_SHOP_SCHEDULE.items()},
            "pause_orders": False,
            "prep_minutes": 15,
            "pickup_instructions": "",
        }
    row = rows[0]
    try:
        schedule = json.loads(row["schedule_json"])
    except (TypeError, ValueError):
        schedule = {day: dict(value) for day, value in _DEFAULT_SHOP_SCHEDULE.items()}
    return {
        "schedule": schedule,
        "pause_orders": bool(row["pause_orders"]),
        "prep_minutes": row["prep_minutes"],
        "pickup_instructions": row["pickup_instructions"],
    }


def save_shop_settings(shop_id, schedule, pause_orders, prep_minutes, pickup_instructions):
    _execute(
        "INSERT INTO shop_settings (shop_id, schedule_json, pause_orders, prep_minutes, pickup_instructions) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(shop_id) DO UPDATE SET "
        "schedule_json=excluded.schedule_json, pause_orders=excluded.pause_orders, "
        "prep_minutes=excluded.prep_minutes, pickup_instructions=excluded.pickup_instructions",
        (shop_id, json.dumps(schedule), int(bool(pause_orders)), prep_minutes, pickup_instructions),
    )


def has_unassigned_rows():
    """True if there are menu items or orders from the old one-shop version."""
    rows = _query(
        "SELECT (SELECT COUNT(*) FROM menu_items WHERE shop_id=0) + "
        "(SELECT COUNT(*) FROM orders WHERE shop_id=0) AS n"
    )
    return rows[0]["n"] > 0


def assign_unassigned_rows(shop_id):
    with closing(get_connection()) as conn:
        with conn:
            conn.execute("UPDATE menu_items SET shop_id=? WHERE shop_id=0", (shop_id,))
            conn.execute("UPDATE orders SET shop_id=? WHERE shop_id=0", (shop_id,))


# ---------- MENU ITEMS ----------

def load_menu_items():
    return _query(
        "SELECT id, shop_id, name, category, price, stock, is_available, image_path, prep_time_varies FROM menu_items"
    )


def add_menu_item(shop_id, name, category, price, stock, image_path='', prep_time_varies=False):
    cur = _execute(
        "INSERT INTO menu_items (shop_id, name, category, price, stock, image_path, prep_time_varies) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (shop_id, name, category, price, stock, image_path, 1 if prep_time_varies else 0),
    )
    return cur.lastrowid                      # the new item's id


def update_menu_item(item_id, name, category, price, stock, is_available=1, image_path=None, prep_time_varies=False):
    cur = _execute(
        "UPDATE menu_items SET name=?, category=?, price=?, stock=?, is_available=?, "
        "image_path=COALESCE(?, image_path), prep_time_varies=? WHERE id=?",
        (name, category, price, stock, is_available, image_path, 1 if prep_time_varies else 0, item_id),
    )
    if cur.rowcount == 0:
        raise KeyError(item_id)


def update_stock(item_id, stock):
    cur = _execute("UPDATE menu_items SET stock=? WHERE id=?", (stock, item_id))
    if cur.rowcount == 0:
        raise KeyError(item_id)


def delete_menu_item(item_id):
    cur = _execute("DELETE FROM menu_items WHERE id=?", (item_id,))
    if cur.rowcount == 0:
        raise KeyError(item_id)


# ---------- ORDERS ----------

def get_max_order_no():
    rows = _query("SELECT COALESCE(MAX(order_no), 0) AS max_no FROM orders")
    return rows[0]["max_no"]


def get_max_shop_queue_no(shop_id):
    """Return the highest queue number still in the active queue for this shop.
    Served and cancelled orders no longer reserve a queue number.
    """
    rows = _query(
        "SELECT COALESCE(MAX(queue_no), 0) AS max_no FROM orders "
        "WHERE shop_id=? AND priority != 2 AND status IN ('Pending', 'Preparing', 'Ready')",
        (shop_id,),
    )
    return rows[0]["max_no"]


def save_order(order_no, queue_no, table_no, status, priority, total, items, customer_email="", shop_id=0, customer_name="", contact_number="", order_source="Online"):
    """items = list of {"menu_item_id", "quantity", "price"}. Returns created_at."""
    created_at = datetime.now().isoformat(timespec="seconds")
    with closing(get_connection()) as conn:
        with conn:                            # both inserts succeed or neither does
            # Reserve every line atomically so simultaneous checkouts cannot oversell stock.
            for item in items:
                reserved = conn.execute("UPDATE menu_items SET stock=stock-? WHERE id=? AND is_available=1 AND stock>=?",
                                        (item["quantity"], item["menu_item_id"], item["quantity"]))
                if reserved.rowcount != 1:
                    raise ValueError("Stock changed while you were checking out. Please review your cart and try again.")
            cur = conn.execute(
                "INSERT INTO orders (order_no, table_no, status, priority, total, created_at, "
                "customer_email, shop_id, queue_no, customer_name, contact_number, order_source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (order_no, str(table_no), status, priority, total, created_at,
                 customer_email, shop_id, queue_no, customer_name, contact_number, order_source),
            )
            order_id = cur.lastrowid
            for item in items:
                conn.execute(
                    "INSERT INTO order_items (order_id, menu_item_id, quantity, price, prep_time_varies) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (order_id, item["menu_item_id"], item["quantity"], item["price"],
                     1 if item.get("prep_time_varies") else 0),
                )
    return created_at


def get_daily_order_sequence(order_no):
    rows = _query("SELECT created_at FROM orders WHERE order_no=?", (order_no,))
    if not rows:
        return 1
    order_date = rows[0]["created_at"][:10]
    count = _query("SELECT COUNT(*) AS n FROM orders WHERE substr(created_at, 1, 10)=? AND order_no<=?",
                   (order_date, order_no))
    return count[0]["n"]


def get_order_id(order_no):
    rows = _query("SELECT id FROM orders WHERE order_no=?", (order_no,))
    return rows[0]["id"] if rows else None


def update_order_status(order_no, status):
    cur = _execute("UPDATE orders SET status=? WHERE order_no=?", (status, order_no))
    if cur.rowcount == 0:
        raise KeyError(order_no)


def cancel_pending_order(shop_id, order_no):
    """Atomically cancel a Pending order and restore stock."""
    with closing(get_connection()) as conn:
        with conn:
            order = conn.execute("SELECT id, status FROM orders WHERE order_no=? AND shop_id=?", (order_no, shop_id)).fetchone()
            if order is None:
                raise ValueError("Order not found")
            if order["status"] != "Pending":
                raise ValueError("Only Pending orders can be cancelled")
            cur = conn.execute("UPDATE orders SET status='Cancelled' WHERE order_no=? AND shop_id=? AND status='Pending'", (order_no, shop_id))
            if cur.rowcount != 1:
                raise ValueError("This order can no longer be cancelled")
            lines = conn.execute("SELECT menu_item_id, quantity FROM order_items WHERE order_id=?", (order["id"],)).fetchall()
            restored = {}
            for line in lines:
                item_id, quantity = line["menu_item_id"], line["quantity"]
                conn.execute("UPDATE menu_items SET stock=stock+? WHERE id=?", (quantity, item_id))
                row = conn.execute("SELECT stock FROM menu_items WHERE id=?", (item_id,)).fetchone()
                if row is not None:
                    restored[item_id] = row["stock"]
            return restored

def save_item_rating(order_id, menu_item_id, customer_email, rating):
    _execute("INSERT INTO item_ratings (order_id, menu_item_id, customer_email, rating, created_at) VALUES (?, ?, ?, ?, ?)",
             (order_id, menu_item_id, customer_email, rating, datetime.now().isoformat(timespec="seconds")))


def get_order_item_rating(order_id, menu_item_id, customer_email):
    rows = _query("SELECT rating FROM item_ratings WHERE order_id=? AND menu_item_id=? AND customer_email=?",
                  (order_id, menu_item_id, customer_email))
    return rows[0]["rating"] if rows else None


def load_item_rating_averages():
    return _query("SELECT menu_item_id AS item_id, AVG(rating) AS average_rating, COUNT(*) AS rating_count "
                  "FROM item_ratings GROUP BY menu_item_id")


def load_orders():
    """Every order, each with its 'items' list. Used once at startup."""
    orders = _query(
        "SELECT id, order_no, table_no, status, priority, total, created_at, customer_email, "
        "shop_id, queue_no, customer_name, contact_number, order_source FROM orders"
    )
    for order in orders:
        order["items"] = _query(
            "SELECT menu_item_id, quantity, price, prep_time_varies FROM order_items WHERE order_id=?",
            (order["id"],),
        )
    return orders


# ---------- CUSTOMER FAVORITES ----------

def load_favorites(customer_email):
    return _query("SELECT favorite_type, target_id FROM favorites WHERE customer_email=?",
                  (customer_email,))


def add_favorite(customer_email, favorite_type, target_id):
    _execute("INSERT OR IGNORE INTO favorites (customer_email, favorite_type, target_id) VALUES (?, ?, ?)",
             (customer_email, favorite_type, target_id))


def remove_favorite(customer_email, favorite_type, target_id):
    _execute("DELETE FROM favorites WHERE customer_email=? AND favorite_type=? AND target_id=?",
             (customer_email, favorite_type, target_id))


# ---------- ADMINS (the canteen manager) ----------

def add_admin(username, password_hash):
    _execute(
        "INSERT INTO admins (username, password_hash) VALUES (?, ?)",
        (username, password_hash),
    )


def get_admin(username):
    rows = _query(
        "SELECT id, username, password_hash FROM admins WHERE username=?", (username,)
    )
    return rows[0] if rows else None


# ---------- STUDENT AND INDIVIDUAL STAFF ACCOUNTS ----------

def register_student(email, password_hash=None, full_name="", contact_info=""):
    _execute("INSERT INTO student_accounts (email, password_hash, created_at, full_name, contact_info) "
             "VALUES (?, ?, ?, ?, ?) ON CONFLICT(email) DO UPDATE SET "
             "password_hash=COALESCE(excluded.password_hash, student_accounts.password_hash), "
             "full_name=CASE WHEN excluded.full_name!='' THEN excluded.full_name ELSE student_accounts.full_name END, "
             "contact_info=CASE WHEN excluded.contact_info!='' THEN excluded.contact_info ELSE student_accounts.contact_info END",
             (email, password_hash, datetime.now().isoformat(timespec="seconds"), full_name, contact_info))


def get_student_account(email):
    rows = _query("SELECT email, password_hash, full_name, contact_info FROM student_accounts WHERE email=? COLLATE NOCASE", (email,))
    return rows[0] if rows else None


def get_special_account_request(email):
    rows = _query(
        "SELECT id, email, account_type, proof_path, status, manager_note, created_at, reviewed_at "
        "FROM special_account_requests WHERE email=? COLLATE NOCASE", (email,)
    )
    return rows[0] if rows else None


def get_special_account_request_by_id(request_id):
    rows = _query(
        "SELECT r.id, r.email, r.account_type, r.proof_path, r.status, r.manager_note, "
        "r.created_at, r.reviewed_at, COALESCE(s.full_name, '') AS full_name, "
        "COALESCE(s.contact_info, '') AS contact_info "
        "FROM special_account_requests r LEFT JOIN student_accounts s ON s.email=r.email "
        "WHERE r.id=?", (request_id,)
    )
    return rows[0] if rows else None


def list_special_account_requests():
    return _query(
        "SELECT r.id, r.email, r.account_type, r.proof_path, r.status, r.manager_note, "
        "r.created_at, r.reviewed_at, COALESCE(s.full_name, '') AS full_name, "
        "COALESCE(s.contact_info, '') AS contact_info "
        "FROM special_account_requests r LEFT JOIN student_accounts s ON s.email=r.email "
        "ORDER BY CASE r.status WHEN 'Pending' THEN 0 ELSE 1 END, r.created_at DESC"
    )


def submit_special_account_request(email, account_type, proof_path):
    current = get_special_account_request(email)
    if current and current["status"] in ("Pending", "Approved"):
        raise ValueError("You already have a pending application or approved priority access.")
    now = datetime.now().isoformat(timespec="seconds")
    if current:
        _execute(
            "UPDATE special_account_requests SET account_type=?, proof_path=?, status='Pending', "
            "manager_note='', created_at=?, reviewed_at=NULL WHERE email=? COLLATE NOCASE",
            (account_type, proof_path, now, email),
        )
    else:
        _execute(
            "INSERT INTO special_account_requests "
            "(email, account_type, proof_path, status, manager_note, created_at) "
            "VALUES (?, ?, ?, 'Pending', '', ?)",
            (email, account_type, proof_path, now),
        )


def review_special_account_request(request_id, status, manager_note=""):
    if status not in ("Approved", "Rejected"):
        raise ValueError("Choose approve or reject.")
    with closing(get_connection()) as conn:
        with conn:
            row = conn.execute(
                "SELECT email FROM special_account_requests WHERE id=? AND status='Pending'",
                (request_id,),
            ).fetchone()
            if row is None:
                raise ValueError("This application has already been reviewed or no longer exists.")
            conn.execute(
                "UPDATE special_account_requests SET status=?, manager_note=?, reviewed_at=? "
                "WHERE id=? AND status='Pending'",
                (status, manager_note, datetime.now().isoformat(timespec="seconds"), request_id),
            )
            if status == "Approved":
                conn.execute(
                    "UPDATE orders SET priority=2, queue_no=0 WHERE customer_email=? COLLATE NOCASE AND status='Pending'",
                    (row["email"],),
                )
            return row["email"]


def is_special_account_approved(email):
    rows = _query(
        "SELECT 1 FROM special_account_requests WHERE email=? COLLATE NOCASE AND status='Approved'",
        (email,),
    )
    return bool(rows)


def update_student_profile(email, full_name, contact_info):
    cur = _execute("UPDATE student_accounts SET full_name=?, contact_info=? WHERE email=? COLLATE NOCASE",
                   (full_name, contact_info, email))
    if cur.rowcount == 0:
        raise KeyError(email)


def load_student_accounts():
    return _query("SELECT email, created_at, CASE WHEN password_hash IS NULL THEN 0 ELSE 1 END AS has_password "
                  "FROM student_accounts ORDER BY email COLLATE NOCASE")


def set_student_password(email, password_hash):
    cur = _execute("UPDATE student_accounts SET password_hash=? WHERE email=? COLLATE NOCASE", (password_hash, email))
    if cur.rowcount == 0:
        raise KeyError(email)


def set_staff_password(staff_id, password_hash):
    cur = _execute("UPDATE staff_accounts SET password_hash=? WHERE id=?", (password_hash, staff_id))
    if cur.rowcount == 0:
        raise KeyError(staff_id)


def add_staff_account(username, display_name, password_hash, shop_id):
    cur = _execute("INSERT INTO staff_accounts (username, display_name, password_hash, shop_id, created_at) VALUES (?, ?, ?, ?, ?)",
                   (username, display_name, password_hash, shop_id, datetime.now().isoformat(timespec="seconds")))
    return cur.lastrowid


def get_staff_account(username):
    rows = _query("SELECT id, username, display_name, password_hash, shop_id, is_active FROM staff_accounts WHERE username=? COLLATE NOCASE",
                  (username,))
    return rows[0] if rows else None


def load_staff_accounts():
    return _query("SELECT a.id, a.username, a.display_name, a.shop_id, a.is_active, a.created_at, s.name AS shop_name "
                  "FROM staff_accounts a JOIN shops s ON s.id=a.shop_id ORDER BY a.username COLLATE NOCASE")


def set_staff_active(staff_id, is_active):
    cur = _execute("UPDATE staff_accounts SET is_active=? WHERE id=?", (int(bool(is_active)), staff_id))
    if cur.rowcount == 0:
        raise KeyError(staff_id)
