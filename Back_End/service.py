import math
import re
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from werkzeug.security import check_password_hash, generate_password_hash

import config
from Back_End import database as db
from Back_End.algorithm import binary_search, merge_sort
from Back_End.Structures.bst import BST
from Back_End.Structures.hash_table import HashTable
from Back_End.Structures.heap import PriorityHeap
from Back_End.Structures.queue import Queue
from Back_End.Structures.stack import Stack

STATUSES = ["Pending", "Preparing", "Ready", "Served"]
MAX_QTY_PER_ITEM = 10
MIN_PASSWORD_LENGTH = 6


def _valid_contact_number(value):
    """Accept common phone formatting while requiring 7–15 actual digits."""
    value = str(value or "").strip()
    digits = re.sub(r"\\D", "", value)
    return bool(re.fullmatch(r"[+()0-9 .-]+", value) and 7 <= len(digits) <= 15)

class Lanes:
    """Each shop has a priority max-heap and a regular FIFO lane."""

    def __init__(self):
        self.priority = PriorityHeap()
        self.normal = Queue()


# The in-memory structures. init() fills them from the database.
_shops = None           # Hash Table: shop id -> shop dict (id, name, password_hash)
_lanes = None           # Hash Table: shop id -> Lanes
_menu = None            # Hash Table: item id -> item dict (every shop's items)
_orders = None          # BST: order number -> order dict (the record store, every shop)
_order_list = None      # the same order dicts as a list sorted by order number (binary search)
_carts = None           # Hash Table: "email|shop id" -> Cart
_next_order_no = 1


# ---------- STARTUP ----------

def init():
    """Create the database if needed, then load everything into the structures."""
    global _shops, _lanes, _menu, _orders, _order_list, _carts, _next_order_no
    db.create_tables()
    _prepare_shops()
    ensure_admin()

    _shops = HashTable()
    _lanes = HashTable()
    for shop in db.load_shops():
        _register_shop(shop)

    _menu = HashTable()
    for item in db.load_menu_items():
        item["price"] = _tidy(item["price"])
        item["prep_time_varies"] = bool(item.get("prep_time_varies", 0))
        _menu.put(item["id"], item)

    _orders = BST()
    _carts = HashTable()
    for order in db.load_orders():                     # oldest first
        order["total"] = _tidy(order["total"])
        order.setdefault("queue_no", order["order_no"])
        for line in order["items"]:
            line["price"] = _tidy(line["price"])
            line["name"] = _menu.get(line["menu_item_id"])["name"]
        _orders.insert(order["order_no"], order)
        if order["status"] == "Pending" and _lanes.contains(order["shop_id"]):
            _enqueue_pending(order)

    _order_list = [order for _, order in _orders.inorder()]   # the BST hands them over sorted
    _next_order_no = db.get_max_order_no() + 1


def _prepare_shops():
    """Migrate data from the old one-shop database; never seed demo shops."""
    if db.load_shops():
        return
    if db.has_unassigned_rows():                       # data from the old one-shop version
        password_hash = generate_password_hash(config.DEFAULT_SHOP_PASSWORD, method="pbkdf2:sha256")
        shop_id = db.add_shop("Main Canteen", password_hash)
        db.assign_unassigned_rows(shop_id)


def ensure_admin():
    """Create the canteen manager account if none exists. Only the hash is stored."""
    if db.get_admin(config.ADMIN_USERNAME) is None:
        db.add_admin(
            config.ADMIN_USERNAME,
            generate_password_hash(config.ADMIN_PASSWORD, method="pbkdf2:sha256"),
        )


def check_admin(username, password):
    """The canteen manager login (the one that adds shops)."""
    admin = db.get_admin(username)
    return admin is not None and check_password_hash(admin["password_hash"], password)


def register_student(email, password=None, full_name="", contact_number=""):
    email = check_student_email(email)
    password_hash = _check_new_password(password) if password is not None else None
    full_name = " ".join(str(full_name).split())
    contact_number = str(contact_number).strip()
    if password is not None:
        if not full_name or len(full_name) > 100:
            raise ValueError("Enter your full name (100 characters or fewer).")
        if not _valid_contact_number(contact_number):
            raise ValueError("Enter a valid contact number with 7 to 15 digits. Spaces, +, hyphens, and parentheses are allowed.")
    db.register_student(email, password_hash, full_name, contact_number)
    return email


def authenticate_student(email, password):
    email = check_student_email(email)
    account = db.get_student_account(email)
    if not account or not account["password_hash"] or not check_password_hash(account["password_hash"], password):
        return None
    return email


def student_profile(email):
    account = db.get_student_account(email)
    if account is None:
        raise ValueError("Student account not found.")
    special_request = db.get_special_account_request(email)
    return {"email": account["email"], "full_name": account.get("full_name", ""),
            "contact_number": account.get("contact_info", ""), "has_password": bool(account.get("password_hash")),
            "special_request": special_request}


def submit_special_account_request(email, account_type, proof_path):
    email = check_student_email(email)
    allowed_types = ("Professor", "PWD", "Special Guest")
    if account_type not in allowed_types:
        raise ValueError("Choose Professor, PWD, or Special Guest.")
    if not db.get_student_account(email):
        raise ValueError("Student account not found.")
    db.submit_special_account_request(email, account_type, proof_path)


def special_account_requests():
    return db.list_special_account_requests()


def review_special_account_request(request_id, decision, manager_note=""):
    try:
        request_id = int(request_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid application.")
    decision = str(decision).strip().title()
    manager_note = str(manager_note).strip()[:500]
    if decision == "Rejected" and not manager_note:
        raise ValueError("Please provide a reason when rejecting an application.")
    email = db.review_special_account_request(request_id, decision, manager_note)
    if decision == "Approved":
        # Promote already-pending orders as well as future orders. Any old entry
        # left in the regular lane becomes harmless once the order is no longer Pending.
        for order in _order_list:
            if order.get("customer_email", "").lower() == email.lower() and order["status"] == "Pending":
                order["priority"] = 2
                order["queue_no"] = 0
                _lanes.get(order["shop_id"]).priority.enqueue(order["order_no"], priority=2)


def update_student_profile(email, full_name, contact_number, current_password="", new_password=""):
    account = db.get_student_account(email)
    if account is None:
        raise ValueError("Student account not found.")
    full_name = str(full_name).strip()
    contact_number = str(contact_number).strip()
    if len(full_name) > 100:
        raise ValueError("Name must be 100 characters or fewer.")
    if contact_number and not re.fullmatch(r"\+?[0-9]{7,15}", contact_number):
        raise ValueError("Enter a valid contact number using 7 to 15 digits, optionally starting with +.")
    if new_password:
        if account["password_hash"] and not check_password_hash(account["password_hash"], current_password):
            raise ValueError("Your current password is incorrect.")
        db.set_student_password(email, _check_new_password(new_password))
    db.update_student_profile(email, full_name, contact_number)


def student_accounts():
    return db.load_student_accounts()


def reset_student_password(email, password):
    email = check_student_email(email)
    try:
        db.set_student_password(email, _check_new_password(password))
    except KeyError:
        raise ValueError("Student account not found.")


def reset_staff_password(staff_id, password):
    password_hash = _check_new_password(password)
    try:
        db.set_staff_password(int(staff_id), password_hash)
    except (KeyError, ValueError, TypeError):
        raise ValueError("Staff account not found.")


def create_staff_account(username, display_name, password, shop_id):
    username = str(username).strip()
    display_name = str(display_name).strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", username):
        raise ValueError("Username must be 3–32 characters (letters, numbers, dots, underscores or hyphens).")
    if not display_name or len(display_name) > 80:
        raise ValueError("Enter the staff member's name (up to 80 characters).")
    password_hash = _check_new_password(password)
    try:
        shop_id = int(shop_id)
        _get_shop(shop_id)
    except (ValueError, TypeError):
        raise ValueError("Please select a valid shop.")
    try:
        return db.add_staff_account(username, display_name, password_hash, shop_id)
    except sqlite3.IntegrityError:
        raise ValueError("That staff username is already in use.")


def authenticate_staff(username, password):
    account = db.get_staff_account(str(username).strip())
    if not account or not account["is_active"] or not check_password_hash(account["password_hash"], password):
        return None
    try:
        _get_shop(account["shop_id"])
    except ValueError:
        return None
    return {"id": account["id"], "username": account["username"], "display_name": account.get("display_name") or account["username"], "shop_id": account["shop_id"]}


def authenticate_shop_staff(shop_id, username, password):
    account = authenticate_staff(username, password)
    if not account or account["shop_id"] != int(shop_id):
        return None
    return account


def staff_accounts():
    return db.load_staff_accounts()


def all_account_directory():
    students = [{"kind": "Student", "username": row["email"], "account_id": row["email"],
                 "status": "Password set" if row["has_password"] else "Google sign-in only",
                 "created_at": row["created_at"]} for row in db.load_student_accounts()]
    staff = [{"kind": "Staff", "username": row["username"], "display_name": row.get("display_name", ""), "account_id": row["id"],
              "status": "Active" if row["is_active"] else "Inactive",
              "shop_name": row["shop_name"], "created_at": row["created_at"] if "created_at" in row else ""}
             for row in db.load_staff_accounts()]
    return sorted(students + staff, key=lambda row: (row["kind"], row["username"].lower()))


def set_staff_account_active(staff_id, active):
    try:
        db.set_staff_active(int(staff_id), active)
    except (KeyError, ValueError):
        raise ValueError("Staff account not found.")


_EMAIL_NAME = re.compile(r"^[a-z0-9._%+-]{1,64}$")


def check_student_email(email):
    """Accept only school Google accounts. Returns the cleaned-up email."""
    email = str(email).strip().lower()
    domain = config.ALLOWED_EMAIL_DOMAIN.lower()
    name, _, host = email.rpartition("@")
    if not name or host != domain or not _EMAIL_NAME.match(name):
        raise ValueError(f"Please use your school Google account (@{domain})")
    return email


def _tidy(number):
    """60.0 -> 60, so prices don't show as 60.0 on the pages."""
    number = float(number)
    return int(number) if number.is_integer() else round(number, 2)


# ---------- SHOPS (Hash Table) ----------

def _register_shop(shop):
    _shops.put(shop["id"], {"id": shop["id"], "name": shop["name"],
                            "password_hash": shop["password_hash"], "image_path": shop.get("image_path", ""),
                            "banner_path": shop.get("banner_path", "")})
    _lanes.put(shop["id"], Lanes())


def _get_shop(shop_id):
    if not _shops.contains(shop_id):
        raise ValueError("That shop does not exist")
    return _shops.get(shop_id)


def _shop_status(shop_id, now=None):
    """Return customer-facing open/closed status based on saved shop hours."""
    settings = db.get_shop_settings(shop_id)
    if settings["pause_orders"]:
        return {"status": "Paused", "status_message": "Temporarily not accepting orders", "accepting_orders": False}
    now = now or datetime.now(ZoneInfo("Asia/Manila"))
    day_settings = settings["schedule"].get(now.strftime("%A"), {})
    if not day_settings.get("open"):
        return {"status": "Closed", "status_message": "Closed today", "accepting_orders": False}
    opening = day_settings.get("opening", "07:00")
    closing = day_settings.get("closing", "16:00")
    current_time = now.strftime("%H:%M")
    if opening <= current_time < closing:
        return {"status": "Open", "status_message": f"Open until {closing}", "accepting_orders": True}
    if current_time < opening:
        return {"status": "Closed", "status_message": f"Opens today at {opening}", "accepting_orders": False}
    return {"status": "Closed", "status_message": "Closed for today", "accepting_orders": False}


def get_shop(shop_id):
    """Public shop details and computed status (never the password hash)."""
    shop = _get_shop(shop_id)
    return {"id": shop["id"], "name": shop["name"], "image_path": shop.get("image_path", ""),
            "banner_path": shop.get("banner_path", ""), **_shop_status(shop_id)}


def list_shops():
    shops = [{"id": shop["id"], "name": shop["name"],
              "image_path": shop.get("image_path", "")} for _, shop in _shops.items()]
    return merge_sort(shops, "name")


def shop_cards():
    """The shops for the student page, each with how many items can be ordered right now."""
    cards = list_shops()
    for card in cards:
        card["image_path"] = _get_shop(card["id"]).get("image_path", "")
        card.update(_shop_status(card["id"]))
        card["item_count"] = sum(
            1 for _, item in _menu.items()
            if item["shop_id"] == card["id"] and item["is_available"] and item["stock"] > 0
        )
    return cards


def _check_new_password(password):
    password = str(password)
    if not MIN_PASSWORD_LENGTH <= len(password) <= 100:
        raise ValueError(f"Password must be {MIN_PASSWORD_LENGTH} to 100 characters")
    return generate_password_hash(password, method="pbkdf2:sha256")


def _clean_shop_name(name, own_id=None):
    """Tidy the name and make sure no other shop already uses it (any capitalization)."""
    name = " ".join(str(name).split())                 # trim and collapse extra spaces
    if not 2 <= len(name) <= 40:
        raise ValueError("Shop name must be 2 to 40 characters")
    for shop_id, shop in _shops.items():
        if shop_id != own_id and shop["name"].lower() == name.lower():
            raise ValueError("A shop with that name already exists")
    return name


def add_shop(name, password, image_path=''):
    """Create a shop and its login account in one step. Returns the new shop id."""
    name = _clean_shop_name(name)
    password_hash = _check_new_password(password)
    try:
        shop_id = db.add_shop(name, password_hash, image_path)     # save first
    except sqlite3.IntegrityError:
        raise ValueError("A shop with that name already exists")
    _register_shop({"id": shop_id, "name": name, "password_hash": password_hash, "image_path": image_path})
    return shop_id


def rename_shop(shop_id, new_name):
    shop = _get_shop(shop_id)
    new_name = _clean_shop_name(new_name, own_id=shop_id)   # its own old name does not count
    try:
        db.rename_shop(shop_id, new_name)              # save first
    except sqlite3.IntegrityError:
        raise ValueError("A shop with that name already exists")
    shop["name"] = new_name


def reset_shop_password(shop_id, new_password):
    shop = _get_shop(shop_id)
    password_hash = _check_new_password(new_password)
    db.update_shop_password(shop_id, password_hash)    # save first
    shop["password_hash"] = password_hash

def delete_shop(shop_id):
    """Delete a shop with its login, its menu and its order history."""
    global _orders, _order_list
    _get_shop(shop_id)
    if len(list_shops()) == 1:
        raise ValueError("You cannot delete the last shop")
    open_orders = [o for o in _order_list if o["shop_id"] == shop_id and o["status"] not in ("Completed", "Served", "Cancelled")]
    if open_orders:
        raise ValueError(f"Finish or complete its {len(open_orders)} open order(s) first")
    db.delete_shop(shop_id)                            # save first, then clean up memory
    for item_id, item in _menu.items():
        if item["shop_id"] == shop_id:
            _menu.remove(item_id)
    for key, _ in _carts.items():
        if key.endswith(f"|{shop_id}"):
            _carts.remove(key)
    _order_list = [o for o in _order_list if o["shop_id"] != shop_id]
    _orders = BST()                                    # the BST has no delete, so rebuild it
    for order in _order_list:
        _orders.insert(order["order_no"], order)
    _shops.remove(shop_id)
    _lanes.remove(shop_id)

def check_shop_login(shop_id, password):
    if not _shops.contains(shop_id):
        return False
    return check_password_hash(_shops.get(shop_id)["password_hash"], password)
   
# ---------- SCHEDULING (priority FIFO + regular FIFO per shop) ----------

def _enqueue_pending(order):
    lanes = _lanes.get(order["shop_id"])
    priority = int(order.get("priority", 1) or 1)
    if priority == 2:
        lanes.priority.enqueue(order["order_no"], priority=priority)
    else:
        lanes.normal.enqueue(order["order_no"])


def _is_pending(order_no, expected_priority=None):
    index = binary_search(_order_list, order_no)
    if index == -1:
        return False
    order = _order_list[index]
    if order["status"] != "Pending":
        return False
    return expected_priority is None or int(order.get("priority", 1) or 1) == expected_priority


def _next_pending_from_queue(queue, expected_priority=None):
    while not queue.is_empty():
        order_no = queue.peek()
        if _is_pending(order_no, expected_priority):
            return order_no
        queue.dequeue()
    return None


def _next_to_serve(shop_id):
    """Serve approved priority accounts by heap rank, then regular FIFO orders."""
    lanes = _lanes.get(shop_id)
    return (
        _next_pending_from_queue(lanes.priority, expected_priority=2)
        or _next_pending_from_queue(lanes.normal, expected_priority=1)
    )


# ---------- MENU (Hash Table) ----------

def _get_item(shop_id, item_id):
    """The item, but only if it belongs to this shop (a shop can never touch another's menu)."""
    if not _menu.contains(item_id) or _menu.get(item_id)["shop_id"] != shop_id:
        raise ValueError("That menu item does not exist")
    return _menu.get(item_id)


def get_menu(shop_id, search="", sort_by="name", include_hidden=False):
    search = search.strip().lower()
    if sort_by not in ("name", "price"):
        sort_by = "name"
    items = []
    for _, item in _menu.items():
        if item["shop_id"] != shop_id:
            continue
        if not include_hidden and not item["is_available"]:
            continue
        if search and search not in item["name"].lower():
            continue
        items.append(item)
    return merge_sort(items, sort_by)


def _clean_menu_input(name, category, price, stock):
    name = str(name).strip()
    category = str(category).strip() or "Meals"
    if not name or len(name) > 50:
        raise ValueError("Name is required (50 characters max)")
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise ValueError("Price must be a number")
    if not math.isfinite(price) or price <= 0:
        raise ValueError("Price must be greater than 0")
    try:
        stock = int(stock)
    except (TypeError, ValueError):
        raise ValueError("Stock must be a whole number")
    if stock < 0:
        raise ValueError("Stock cannot be negative")
    return name, category, _tidy(price), stock


def add_menu_item(shop_id, name, category, price, stock, image_path='', prep_time_varies=False):
    _get_shop(shop_id)
    name, category, price, stock = _clean_menu_input(name, category, price, stock)
    prep_time_varies = bool(prep_time_varies)
    item_id = db.add_menu_item(shop_id, name, category, price, stock, image_path, prep_time_varies)      # save first
    _menu.put(item_id, {"id": item_id, "shop_id": shop_id, "name": name, "category": category,
                        "price": price, "stock": stock, "is_available": 1, "image_path": image_path,
                        "prep_time_varies": prep_time_varies})
    return item_id


def update_menu_item(shop_id, item_id, name, category, price, stock, available=None, image_path=None, prep_time_varies=False):
    """available=None keeps the current setting; True or False shows or hides the item."""
    item = _get_item(shop_id, item_id)
    name, category, price, stock = _clean_menu_input(name, category, price, stock)
    is_available = item["is_available"] if available is None else (1 if available else 0)
    prep_time_varies = bool(prep_time_varies)
    db.update_menu_item(item_id, name, category, price, stock, is_available, image_path, prep_time_varies)
    item.update(name=name, category=category, price=price, stock=stock,
                is_available=is_available, prep_time_varies=prep_time_varies)
    if image_path is not None:
        item["image_path"] = image_path


def remove_menu_item(shop_id, item_id):
    """Delete the item. If past orders use it, hide it instead. Returns what happened."""
    item = _get_item(shop_id, item_id)
    try:
        db.delete_menu_item(item_id)
    except sqlite3.IntegrityError:                     # old orders still point to it
        db.update_menu_item(item_id, item["name"], item["category"],
                            item["price"], item["stock"], 0,
                            prep_time_varies=item.get("prep_time_varies", False))
        item["is_available"] = 0
        return "hidden"
    _menu.remove(item_id)
    return "deleted"


# ---------- CART (Hash Table + Stack), one cart per student per shop ----------

class Cart:
    """One cart. Hash Table = item id -> quantity. Stack = undo history."""

    def __init__(self):
        self.lines = HashTable()
        self.history = Stack()

    def is_empty(self):
        return self.lines.size() == 0

    def qty(self, item_id):
        return self.lines.get(item_id) if self.lines.contains(item_id) else 0

    def set_qty(self, item_id, new_qty):
        self.history.push((item_id, self.qty(item_id)))   # remember the OLD quantity
        self._apply(item_id, new_qty)

    def undo(self):
        if self.history.is_empty():
            raise IndexError("Nothing to undo")
        item_id, old_qty = self.history.pop()
        self._apply(item_id, old_qty)

    def _apply(self, item_id, qty):
        if qty > 0:
            self.lines.put(item_id, qty)
        elif self.lines.contains(item_id):
            self.lines.remove(item_id)


def _cart_key(email, shop_id):
    return f"{email}|{shop_id}"


def _get_cart(email, shop_id):
    key = _cart_key(email, shop_id)
    if not _carts.contains(key):
        _carts.put(key, Cart())
    return _carts.get(key)


def add_trending_item_to_cart(email, item_id):
    if not _menu.contains(item_id):
        raise ValueError("That food item is no longer available.")
    item = _menu.get(item_id)
    cart_add(email, item["shop_id"], item_id)
    return item["shop_id"]


def cart_add(email, shop_id, item_id):
    if not _shop_status(shop_id)["accepting_orders"]:
        raise ValueError("This shop is currently closed and cannot accept new orders.")
    item = _get_item(shop_id, item_id)
    cart = _get_cart(email, shop_id)
    new_qty = cart.qty(item_id) + 1
    if not item["is_available"] or item["stock"] <= 0:
        raise ValueError(f'{item["name"]} is out of stock')
    if new_qty > item["stock"]:
        raise ValueError(f'Only {item["stock"]} {item["name"]} left')
    if new_qty > MAX_QTY_PER_ITEM:
        raise ValueError(f"You can order at most {MAX_QTY_PER_ITEM} of one item")
    cart.set_qty(item_id, new_qty)


def cart_decrease(email, shop_id, item_id):
    cart = _get_cart(email, shop_id)
    qty = cart.qty(item_id)
    if qty == 0:
        raise ValueError("That item is not in your cart")
    cart.set_qty(item_id, qty - 1)


def cart_remove(email, shop_id, item_id):
    cart = _get_cart(email, shop_id)
    if cart.qty(item_id) == 0:
        raise ValueError("That item is not in your cart")
    cart.set_qty(item_id, 0)


def cart_undo(email, shop_id):
    try:
        _get_cart(email, shop_id).undo()
    except IndexError:
        raise ValueError("Nothing to undo")


def customer_cart_view(email):
    """Non-empty carts for one customer, grouped by shop for the persistent sidebar."""
    prefix = f"{email}|"
    groups = []
    for key, cart in _carts.items():
        if not key.startswith(prefix) or cart.is_empty():
            continue
        shop_id = int(key[len(prefix):])
        if not _shops.contains(shop_id):
            continue
        lines, total = cart_view(email, shop_id)
        if lines:
            shop = _shops.get(shop_id)
            groups.append({"shop": {"id": shop_id, "name": shop["name"]},
                          "items": lines, "total": total})
    return sorted(groups, key=lambda group: group["shop"]["name"].lower())


def cart_view(email, shop_id):
    """Returns (lines, total). Each line: id, name, price, qty."""
    cart = _get_cart(email, shop_id)
    lines = []
    total = 0
    for item_id, qty in cart.lines.items():
        if not _menu.contains(item_id):                # the shop deleted it meanwhile
            cart._apply(item_id, 0)
            continue
        item = _menu.get(item_id)
        lines.append({"id": item_id, "name": item["name"], "price": item["price"], "qty": qty})
        total += item["price"] * qty
    return merge_sort(lines, "id"), total


# ---------- ORDERS (Queue + Min-Heap per shop, BST, binary search) ----------

def place_order(email, shop_id):
    """Turn this student's cart for this shop into an order. Returns the new order number."""
    global _next_order_no
    _get_shop(shop_id)
    if not _shop_status(shop_id)["accepting_orders"]:
        raise ValueError("This shop is currently closed and cannot accept new orders.")
    # Table numbers are no longer part of the pickup workflow.
    table_no = ""
    key = _cart_key(email, shop_id)
    if not _carts.contains(key) or _carts.get(key).is_empty():
        raise ValueError("Your cart is empty")
    cart = _carts.get(key)

    lines = []                                         # re-check stock at the last moment
    total = 0
    for item_id, qty in cart.lines.items():
        item = _get_item(shop_id, item_id)
        if not item["is_available"] or qty > item["stock"]:
            raise ValueError(f'Not enough stock for {item["name"]}')
        lines.append({"menu_item_id": item_id, "name": item["name"],
                      "quantity": qty, "price": item["price"],
                      "prep_time_varies": bool(item.get("prep_time_varies", False))})
        total += item["price"] * qty

    order_no = _next_order_no
    priority = 2 if db.is_special_account_approved(email) else 1
    # VIP orders use the separate priority lane and do not consume a regular queue number.
    queue_no = 0 if priority == 2 else db.get_max_shop_queue_no(shop_id) + 1
    created_at = db.save_order(order_no, queue_no, table_no, "Pending", priority, total, lines,
                               email, shop_id)

    order = {"id": db.get_order_id(order_no), "order_no": order_no, "queue_no": queue_no, "table_no": table_no, "status": "Pending",
             "priority": priority, "total": total, "created_at": created_at,
             "items": lines, "customer_email": email, "shop_id": shop_id}
    _orders.insert(order_no, order)                    # BST: store the record
    _order_list.append(order)                          # still sorted: new numbers are the biggest
    _enqueue_pending(order)                            # FIFO queue for this shop

    for line in lines:                                 # mirror the committed database stock in memory
        item = _menu.get(line["menu_item_id"])
        item["stock"] -= line["quantity"]

    _next_order_no += 1
    _carts.remove(key)
    return order_no


def place_walk_in_order(shop_id, customer_name, contact_number, quantities):
    """Create a staff-entered walk-in order using the same stock and queue pipeline."""
    global _next_order_no
    _get_shop(shop_id)
    if not _shop_status(shop_id)["accepting_orders"]:
        raise ValueError("This shop is currently closed and cannot accept new orders.")
    customer_name = str(customer_name or "").strip()
    contact_number = str(contact_number or "").strip()
    if not customer_name or len(customer_name) > 100:
        raise ValueError("Enter the walk-in customer's name (100 characters max).")
    if not re.fullmatch(r"\+?[0-9]{7,15}", contact_number):
        raise ValueError("Enter a valid contact number with 7 to 15 digits. Spaces, +, hyphens, and parentheses are allowed.")
    if not isinstance(quantities, dict) or not quantities:
        raise ValueError("Choose at least one menu item.")
    lines, total = [], 0
    for raw_id, raw_qty in quantities.items():
        try:
            item_id, qty = int(raw_id), int(raw_qty)
        except (TypeError, ValueError):
            raise ValueError("Invalid item or quantity.")
        if qty <= 0:
            continue
        if qty > MAX_QTY_PER_ITEM:
            raise ValueError(f"Maximum quantity per item is {MAX_QTY_PER_ITEM}.")
        item = _get_item(shop_id, item_id)
        if not item["is_available"] or qty > item["stock"]:
            raise ValueError(f'Not enough stock for {item["name"]}.')
        lines.append({"menu_item_id": item_id, "name": item["name"], "quantity": qty,
                      "price": item["price"], "prep_time_varies": bool(item.get("prep_time_varies", False))})
        total += item["price"] * qty
    if not lines:
        raise ValueError("Choose at least one menu item.")
    order_no = _next_order_no
    queue_no = db.get_max_shop_queue_no(shop_id) + 1
    created_at = db.save_order(order_no, queue_no, "", "Pending", 1, total, lines, "",
                               shop_id, customer_name, contact_number, "Walk-in")
    order = {"id": db.get_order_id(order_no), "order_no": order_no, "queue_no": queue_no,
             "table_no": "", "status": "Pending", "priority": 1, "total": total,
             "created_at": created_at, "items": lines, "customer_email": "", "shop_id": shop_id,
             "customer_name": customer_name, "contact_number": contact_number, "order_source": "Walk-in"}
    _orders.insert(order_no, order)
    _order_list.append(order)
    _enqueue_pending(order)
    for line in lines:
        _menu.get(line["menu_item_id"])["stock"] -= line["quantity"]
    _next_order_no += 1
    return order_no


def cancel_order(email, order_no):
    """Cancel a customer's Pending order and restore its stock."""
    order = _find_record(order_no)
    if order["customer_email"] != email:
        raise ValueError("Order not found")
    if order["status"] != "Pending":
        raise ValueError("Only Pending orders can be cancelled")
    restored_stock = db.cancel_pending_order(order["shop_id"], order_no)
    for item_id, stock in restored_stock.items():
        if _menu.contains(item_id):
            _menu.get(item_id)["stock"] = stock
    order["status"] = "Cancelled"
    return _order_view(order)


def update_status(shop_id, order_no, new_status):
    order = _find_record(order_no)
    if order["shop_id"] != shop_id:                    # same message: do not reveal other shops' orders
        raise ValueError(f"Order #{order_no} not found")
    if new_status not in STATUSES:
        raise ValueError("Unknown status")
    if STATUSES.index(new_status) != STATUSES.index(order["status"]) + 1:
        raise ValueError(f'Cannot change {order["status"]} to {new_status}')
    db.update_order_status(order_no, new_status)       # save first
    order["status"] = new_status


def _find_record(order_no):
    index = binary_search(_order_list, order_no)       # our own binary search
    if index == -1:
        raise ValueError(f"Order #{order_no} not found")
    return _order_list[index]


def rate_order_item(email, order_no, item_id, rating):
    order = _find_record(order_no)
    if order.get("customer_email") != email:
        raise ValueError("Order not found")
    if order["status"] not in ("Completed", "Served"):
        raise ValueError("You can rate food only after the order is completed.")
    if not any(line["menu_item_id"] == int(item_id) for line in order["items"]):
        raise ValueError("That food item is not part of this order.")
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        raise ValueError("Choose a rating from 1 to 5.")
    if rating < 1 or rating > 5:
        raise ValueError("Choose a rating from 1 to 5.")
    try:
        db.save_item_rating(order["id"], int(item_id), email, rating)
    except sqlite3.IntegrityError:
        raise ValueError("You have already rated this item for this order.")


def _order_view(order):
    """The simple dict the HTML templates use, including a live shop-local queue position."""
    created = datetime.fromisoformat(order["created_at"])
    waiting = int((datetime.now() - created).total_seconds() // 60)
    weekday_letter = "MTWRFSU"[created.weekday()]
    display_order_id = weekday_letter + str(db.get_daily_order_sequence(order["order_no"]))
    parts = [f'{line["quantity"]}x {line["name"]}' for line in order["items"]]
    shop = _shops.get(order["shop_id"]) if _shops.contains(order["shop_id"]) else None
    customer = db.get_student_account(order.get("customer_email", "")) or {}
    customer_name = order.get("customer_name") or customer.get("full_name") or order.get("customer_email", "")
    subtotal = sum(float(line["price"]) * int(line["quantity"]) for line in order["items"])
    # Queue positions represent only orders already accepted and being prepared.
    # Pending orders are not in the active preparation line yet.
    urgent = int(order.get("priority", 1) or 1) == 2
    active = [candidate for candidate in _order_list
              if candidate["shop_id"] == order["shop_id"]
              and candidate["status"] == "Preparing"
              and int(candidate.get("priority", 1) or 1) != 2]
    active.sort(key=lambda candidate: candidate.get("queue_no", candidate["order_no"]))
    queue_position = None
    if order["status"] == "Preparing" and not urgent:
        queue_position = next((index + 1 for index, candidate in enumerate(active)
                               if candidate["order_no"] == order["order_no"]), None)
    return {
        "order_no": order["order_no"],
        "display_order_id": display_order_id,
        "queue_no": None if urgent else order.get("queue_no", order["order_no"]),
        "queue_position": queue_position,
        "table_no": order["table_no"],
        "items_text": ", ".join(parts),
        "status": order["status"],
        "total": order["total"],
        "minutes_waiting": waiting,
        "urgent": urgent,
        "customer_email": order.get("customer_email", ""),
        "order_source": order.get("order_source", "Online"),
        "shop_id": order["shop_id"],
        "shop_name": shop["name"] if shop else "",
        "items": [{"menu_item_id": line["menu_item_id"], "name": line["name"], "quantity": line["quantity"],
                   "price": _tidy(line["price"]), "line_total": _tidy(float(line["price"]) * int(line["quantity"])),
                   "rating": db.get_order_item_rating(order["id"], line["menu_item_id"], order.get("customer_email", ""))}
                  for line in order["items"]],
        "prep_time_varies": any(bool(line.get("prep_time_varies", 0)) for line in order["items"]),
        "customer_name": customer_name,
        "contact_number": order.get("contact_number") or customer.get("contact_info", ""),
        "created_at": order["created_at"],
        "subtotal": _tidy(subtotal),
        "tax": 0,
    }


def find_order(order_no):
    _sync_orders_from_database()
    index = binary_search(_order_list, order_no)
    return _order_view(_order_list[index]) if index != -1 else None


def find_shop_order(shop_id, order_no):
    """Like find_order, but only for an order that belongs to this shop."""
    _sync_orders_from_database()
    order = find_order(order_no)
    return order if order and order["shop_id"] == shop_id else None


def _sync_orders_from_database():
    """Merge orders created or updated by other app workers into this worker's memory."""
    global _next_order_no
    for order in db.load_orders():
        if not _shops.contains(order["shop_id"]):
            continue
        order["total"] = _tidy(order["total"])
        order.setdefault("queue_no", order["order_no"])
        for line in order["items"]:
            line["price"] = _tidy(line["price"])
            if _menu.contains(line["menu_item_id"]):
                line["name"] = _menu.get(line["menu_item_id"])["name"]
            else:
                line["name"] = "Unavailable item"
        if _orders.contains(order["order_no"]):
            current = _orders.search(order["order_no"])
            current["status"] = order["status"]
            if current.get("priority", 1) != order.get("priority", 1):
                current["priority"] = order.get("priority", 1)
                current["queue_no"] = order.get("queue_no", current.get("queue_no", 0))
                if current["status"] == "Pending":
                    if int(current["priority"] or 1) == 2:
                        _lanes.get(current["shop_id"]).priority.enqueue(current["order_no"], priority=2)
                    else:
                        _lanes.get(current["shop_id"]).normal.enqueue(current["order_no"])
            continue
        _orders.insert(order["order_no"], order)
        _order_list.append(order)
        if order["status"] == "Pending":
            _enqueue_pending(order)
    _next_order_no = max(_next_order_no, db.get_max_order_no() + 1)


def my_orders(email, limit=None):
    """One student's orders from every shop, newest first."""
    _sync_orders_from_database()
    mine = [order for order in _order_list if order["customer_email"] == email]
    views = [_order_view(order) for order in reversed(mine)]
    return views if limit is None else views[:limit]


def all_orders(shop_id):
    _sync_orders_from_database()
    return [_order_view(order) for _, order in _orders.inorder() if order["shop_id"] == shop_id]


def dashboard(shop_id):
    """Returns (next order to serve or None, list of active orders) for one shop."""
    _sync_orders_from_database()
    next_no = _next_to_serve(shop_id)
    next_view = find_order(next_no) if next_no is not None else None
    shop_orders = [_order_view(order) for _, order in _orders.inorder()
                   if order["shop_id"] == shop_id
                   and order["status"] in ("Pending", "Preparing", "Ready")]
    return next_view, shop_orders




def order_again(email, order_no):
    """Restore a completed order's lines to the student's existing cart, using current availability and prices."""
    order = _find_record(order_no)
    if order.get("customer_email") != email:
        raise ValueError("That order does not belong to you")
    if order["status"] not in ("Completed", "Served"):
        raise ValueError("Only served orders can be added again")
    shop_id = order["shop_id"]
    if not _shops.contains(shop_id):
        raise ValueError("The shop from this order no longer exists")
    shop = _shops.get(shop_id)
    if not _shop_status(shop_id)["accepting_orders"]:
        return {"shop_name": shop["name"], "added": [], "skipped": [f"{shop['name']} is currently closed. Nothing was added."], "price_changes": []}

    cart = _get_cart(email, shop_id)
    added, skipped, price_changes = [], [], []
    for old_line in order["items"]:
        item_id = old_line["menu_item_id"]
        old_qty = old_line["quantity"]
        if not _menu.contains(item_id):
            skipped.append(f"{old_line.get('name', 'An item')} is no longer available.")
            continue
        item = _menu.get(item_id)
        if item["shop_id"] != shop_id or not item["is_available"] or item["stock"] <= 0:
            skipped.append(f"{item['name']} is currently unavailable.")
            continue
        existing_qty = cart.qty(item_id)
        max_allowed = min(item["stock"], MAX_QTY_PER_ITEM)
        remaining = max(0, max_allowed - existing_qty)
        qty_to_add = min(old_qty, remaining)
        if qty_to_add <= 0:
            skipped.append(f"{item['name']}: cannot add more (cart limit or stock reached).")
            continue
        cart.set_qty(item_id, existing_qty + qty_to_add)
        added.append({"name": item["name"], "quantity": qty_to_add, "price": item["price"]})
        if qty_to_add < old_qty:
            skipped.append(f"{item['name']}: added {qty_to_add} of {old_qty} requested due to stock/cart limits.")
        if float(old_line.get("price", 0)) != float(item["price"]):
            price_changes.append(f"{item['name']}: old ₱{_tidy(old_line.get('price', 0))}, now ₱{_tidy(item['price'])}.")

    return {"shop_name": shop["name"], "added": added, "skipped": skipped, "price_changes": price_changes}


# ---------- CUSTOMER FAVORITES ----------

def add_customer_favorite(email, favorite_type, target_id):
    """Save one shop or food favorite for a customer."""
    if favorite_type == "shop":
        _get_shop(target_id)
    elif favorite_type == "item":
        if not _menu.contains(target_id):
            raise ValueError("That food item no longer exists")
    else:
        raise ValueError("Unknown favorite type")
    db.add_favorite(email, favorite_type, target_id)


def remove_customer_favorite(email, favorite_type, target_id):
    db.remove_favorite(email, favorite_type, target_id)


def customer_favorites(email):
    """Return the customer's saved shops and menu items, omitting deleted records."""
    saved = db.load_favorites(email)
    shops, foods = [], []
    for record in saved:
        target_id = record["target_id"]
        if record["favorite_type"] == "shop" and _shops.contains(target_id):
            shop = _shops.get(target_id)
            shops.append({"id": target_id, "name": shop["name"], "image_path": shop.get("image_path", ""), **_shop_status(target_id)})
        elif record["favorite_type"] == "item" and _menu.contains(target_id):
            item = _menu.get(target_id)
            shop_id = item["shop_id"]
            if _shops.contains(shop_id):
                shop = _shops.get(shop_id)
                foods.append({"id": target_id, "name": item["name"], "category": item["category"],
                             "price": item["price"], "stock": item["stock"],
                             "image_path": item.get("image_path", ""),
                             "is_available": bool(item["is_available"]), "shop_id": shop_id,
                             "shop_name": shop["name"], "shop_accepting_orders": _shop_status(shop_id)["accepting_orders"]})
    shops.sort(key=lambda entry: entry["name"].lower())
    foods.sort(key=lambda entry: (entry["name"].lower(), entry["shop_name"].lower()))
    return {"shops": shops, "foods": foods}

def top_best_sellers(limit=3):
    """Show up to three available foods, ranking rated foods first without hiding unrated items."""
    averages = {row["item_id"]: row for row in db.load_item_rating_averages()}
    ranked = []
    for item_id, item in _menu.items():
        if not item.get("is_available") or item.get("stock", 0) <= 0:
            continue
        shop = _shops.get(item["shop_id"]) if _shops.contains(item["shop_id"]) else None
        if shop is None:
            continue
        stats = averages.get(item_id, {})
        rating_count = int(stats.get("rating_count", 0) or 0)
        average_rating = round(float(stats["average_rating"]), 1) if rating_count else None
        ranked.append({"item_id": item_id, "name": item["name"], "shop_id": item["shop_id"],
                       "shop_name": shop["name"], "image_path": item.get("image_path", ""),
                       "average_rating": average_rating, "rating_count": rating_count})
    ranked.sort(key=lambda item: (
        item["rating_count"] == 0,
        -(item["average_rating"] or 0),
        -item["rating_count"],
        item["name"].lower()
    ))
    return ranked[:max(0, int(limit))]

def sales_report(shop_id, sort_by="order_no"):
    """Returns (completed orders, total sales, sort used) for one shop."""
    if sort_by not in ("order_no", "total"):
        sort_by = "order_no"
    completed = [_order_view(order) for _, order in _orders.inorder()
                 if order["shop_id"] == shop_id and order["status"] in ("Completed", "Served")]
    completed = merge_sort(completed, sort_by)
    total_sales = sum(order["total"] for order in completed)
    return completed, total_sales, sort_by
