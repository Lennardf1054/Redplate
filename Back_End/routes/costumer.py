from functools import wraps
import os
import uuid

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

from Back_End import service

customer_bp = Blueprint("customer", __name__)


def student_required(view):
    """Put this under @route to send anyone who is not signed in to the login page."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("student"):
            flash("Please sign in with your school Google account first")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapper


def _email():
    return session["student"]


SPECIAL_PROOF_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp"}
MAX_SPECIAL_PROOF_BYTES = 5 * 1024 * 1024


def _save_special_account_proof(upload):
    if not upload or not upload.filename:
        raise ValueError("Please upload proof of your eligibility.")
    safe_name = secure_filename(upload.filename)
    extension = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if extension not in SPECIAL_PROOF_EXTENSIONS:
        raise ValueError("Upload a PDF, JPG, PNG, or WEBP document.")
    data = upload.read(MAX_SPECIAL_PROOF_BYTES + 1)
    if not data:
        raise ValueError("The selected proof file is empty.")
    if len(data) > MAX_SPECIAL_PROOF_BYTES:
        raise ValueError("Proof documents must be 5 MB or smaller.")
    signatures = {
        "pdf": data.startswith(b"%PDF-"),
        "jpg": data.startswith(b"\xff\xd8\xff"),
        "jpeg": data.startswith(b"\xff\xd8\xff"),
        "png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    }
    if not signatures.get(extension, False):
        raise ValueError("The file content does not match its extension.")
    filename = f"{uuid.uuid4().hex}.{extension}"
    relative_path = os.path.join("special_account_proofs", filename)
    upload_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                              "instance", "special_account_proofs")
    os.makedirs(upload_dir, exist_ok=True)
    with open(os.path.join(upload_dir, filename), "wb") as proof_file:
        proof_file.write(data)
    return relative_path


def _shop_or_404(shop_id):
    try:
        return service.get_shop(shop_id)
    except ValueError:
        return None


def _is_ajax():
    """The page's JavaScript sends this header so we reply with just the cart box."""
    return request.headers.get("X-Requested-With") == "fetch"


def _global_cart_box(show_flashes=False):
    return render_template("costumer/_global_cart.html",
                          cart_groups=service.customer_cart_view(_email()),
                          show_flashes=show_flashes)


def _after_cart_change(shop):
    if _is_ajax():
        return _global_cart_box(show_flashes=True)
    return redirect(url_for("customer.shop", shop_id=shop["id"]))


def _cart_action(shop_id, action, *args):
    shop = _shop_or_404(shop_id)
    if shop is None:
        return "Shop not found", 404
    try:
        action(_email(), shop_id, *args)
    except ValueError as error:
        flash(str(error))
    return _after_cart_change(shop)


def _my_order(order_no):
    """The order, but only if it belongs to the signed-in student."""
    order = service.find_order(order_no)
    if order is None or order["customer_email"] != _email():
        return None
    return order


@customer_bp.route("/menu")
@student_required
def menu():
    return redirect(url_for("customer.shops"))


@customer_bp.route("/account-settings", methods=["GET", "POST"])
@student_required
def account_settings():
    if request.method == "POST":
        try:
            service.update_student_profile(
                _email(),
                request.form.get("full_name", ""),
                request.form.get("contact_number", ""),
                request.form.get("current_password", ""),
                request.form.get("new_password", ""),
            )
            flash("Account settings saved successfully.", "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("customer.account_settings"))
    return render_template("costumer/account_settings.html", profile=service.student_profile(_email()))


@customer_bp.route("/account-settings/special-account", methods=["POST"])
@student_required
def apply_special_account():
    proof_path = None
    try:
        proof_path = _save_special_account_proof(request.files.get("proof"))
        service.submit_special_account_request(_email(), request.form.get("account_type", ""), proof_path)
        flash("Your special account application has been submitted for manager review.", "success")
    except ValueError as error:
        if proof_path:
            upload_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                                      "instance", "special_account_proofs")
            try:
                os.remove(os.path.join(upload_dir, os.path.basename(proof_path)))
            except OSError:
                pass
        flash(str(error), "error")
    return redirect(url_for("customer.account_settings"))


@customer_bp.route("/shops")
@student_required
def shops():
    favorites = service.customer_favorites(_email())
    return render_template("costumer/shops.html", shops=service.shop_cards(), best_sellers=service.top_best_sellers(), favorite_shop_ids=[shop["id"] for shop in favorites["shops"]])


@customer_bp.route("/customer-cart")
@student_required
def customer_cart():
    return _global_cart_box()


@customer_bp.route("/shop/<int:shop_id>")
@student_required
def shop(shop_id):
    the_shop = _shop_or_404(shop_id)
    if the_shop is None:
        return "Shop not found", 404
    q = request.args.get("q", "")
    sort_by = request.args.get("sort", "name")
    if sort_by not in ("name", "price"):
        sort_by = "name"
    items = service.get_menu(shop_id, search=q, sort_by=sort_by)
    favorites = service.customer_favorites(_email())
    return render_template("costumer/shop.html", shop=the_shop, items=items, q=q, sort_by=sort_by,
                           my_orders=[order for order in service.my_orders(_email()) if order["shop_id"] == shop_id and order["status"] not in ("Completed", "Served", "Cancelled")][:8], favorite_item_ids=[item["id"] for item in favorites["foods"]])


@customer_bp.route("/shop/<int:shop_id>/stock")
@student_required
def shop_stock(shop_id):
    if _shop_or_404(shop_id) is None:
        return jsonify(ok=False, message="Shop not found"), 404
    items = service.get_menu(shop_id, include_hidden=True)
    return jsonify(ok=True, items=[{"id": item["id"], "stock": item["stock"], "available": bool(item["is_available"])} for item in items])


@customer_bp.route("/shop/<int:shop_id>/orders-box")
@student_required
def orders_box(shop_id):
    if _shop_or_404(shop_id) is None:
        return "Shop not found", 404
    return render_template("costumer/_orders_box.html",
                           my_orders=[order for order in service.my_orders(_email()) if order["shop_id"] == shop_id and order["status"] not in ("Completed", "Served", "Cancelled")][:8])


@customer_bp.route("/shop/<int:shop_id>/cart/add/<int:item_id>", methods=["POST"])
@student_required
def cart_add(shop_id, item_id):
    return _cart_action(shop_id, service.cart_add, item_id)


@customer_bp.route("/shop/<int:shop_id>/cart/decrease/<int:item_id>", methods=["POST"])
@student_required
def cart_decrease(shop_id, item_id):
    return _cart_action(shop_id, service.cart_decrease, item_id)


@customer_bp.route("/shop/<int:shop_id>/cart/remove/<int:item_id>", methods=["POST"])
@student_required
def cart_remove(shop_id, item_id):
    return _cart_action(shop_id, service.cart_remove, item_id)


@customer_bp.route("/shop/<int:shop_id>/cart/undo", methods=["POST"])
@student_required
def cart_undo(shop_id):
    return _cart_action(shop_id, service.cart_undo)


@customer_bp.route("/shop/<int:shop_id>/checkout", methods=["POST"])
@student_required
def checkout(shop_id):
    shop = _shop_or_404(shop_id)
    if shop is None:
        return "Shop not found", 404
    try:
        # Ignore any forged legacy priority field; checkout is always FIFO.
        order_no = service.place_order(_email(), shop_id)
        flash(f"Order #{order_no} placed!")
    except ValueError as error:
        flash(str(error))
    return _after_cart_change(shop)



@customer_bp.route("/trending/<int:item_id>/add")
@student_required
def add_trending_item(item_id):
    try:
        shop_id = service.add_trending_item_to_cart(_email(), item_id)
        flash("Added to your cart.")
        return redirect(url_for("customer.shop", shop_id=shop_id) + "#menu")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("customer.shops"))


@customer_bp.route("/favorites")
@student_required
def favorites():
    saved = service.customer_favorites(_email())
    return render_template("costumer/favorites.html", favorites=saved)


@customer_bp.route("/favorite/shop/<int:shop_id>/<action>", methods=["POST"])
@student_required
def favorite_shop(shop_id, action):
    if action not in ("add", "remove"):
        return "Invalid action", 400
    try:
        if action == "add":
            service.add_customer_favorite(_email(), "shop", shop_id)
            flash("Shop added to favorites!")
        else:
            service.remove_customer_favorite(_email(), "shop", shop_id)
            flash("Shop removed from favorites.")
    except ValueError as error:
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=False, message=str(error)), 400
        flash(str(error))
    if request.headers.get("X-Requested-With") == "fetch":
        favorites = service.customer_favorites(_email())
        is_favorite = any(shop["id"] == shop_id for shop in favorites["shops"])
        return jsonify(ok=True, favorite=is_favorite, message="Favorite updated")
    return redirect("/favorites" if request.form.get("return_to") == "favorites" else url_for("customer.shops"))


@customer_bp.route("/favorite/item/<int:item_id>/<action>", methods=["POST"])
@student_required
def favorite_item(item_id, action):
    if action not in ("add", "remove"):
        return "Invalid action", 400
    try:
        if action == "add":
            service.add_customer_favorite(_email(), "item", item_id)
            flash("Food added to favorites!")
        else:
            service.remove_customer_favorite(_email(), "item", item_id)
            flash("Food removed from favorites.")
    except ValueError as error:
        flash(str(error))
    if request.form.get("return_to") == "favorites":
        return redirect(url_for("customer.favorites"))
    referrer = request.referrer
    if referrer and referrer.startswith(request.host_url):
        return redirect(referrer)
    return redirect(url_for("customer.shops"))


@customer_bp.route("/my-orders")
@student_required
def my_orders():
    email = _email()
    orders = [order for order in service.my_orders(email) if order["status"] != "Cancelled"]
    profile = service.student_profile(email)
    special_request = profile.get("special_request")
    return render_template("costumer/my_orders.html", orders=orders, special_request=special_request,
                           customer_name=profile.get("full_name") or email)


@customer_bp.route("/my-orders/live")
@student_required
def my_orders_live():
    email = _email()
    orders = [order for order in service.my_orders(email) if order["status"] != "Cancelled"]
    special_request = service.student_profile(email).get("special_request")
    return render_template("costumer/_my_orders_table.html", orders=orders, special_request=special_request)


@customer_bp.route("/purchase-history")
@student_required
def purchase_history():
    completed_orders = [order for order in service.my_orders(_email()) if order["status"] in ("Completed", "Served")]
    return render_template("costumer/purchase_history.html", orders=completed_orders)


@customer_bp.route("/order/<int:order_no>/cancel", methods=["POST"])
@student_required
def cancel_order(order_no):
    order = _my_order(order_no)
    if order is None:
        return "Order not found", 404
    try:
        service.cancel_order(_email(), order_no)
        flash(f"Order #{order_no} cancelled. Stock has been restored.")
    except ValueError as error:
        flash(str(error))
    if request.form.get("return_to") == "my-orders":
        return redirect(url_for("customer.my_orders"))
    return redirect(url_for("customer.order_status", order_no=order_no))


@customer_bp.route("/order/<int:order_no>/rate/<int:item_id>", methods=["POST"])
@student_required
def rate_order_item(order_no, item_id):
    try:
        service.rate_order_item(_email(), order_no, item_id, request.form.get("rating", ""))
        flash("Thank you for rating this food!", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("customer.purchase_history"))


@customer_bp.route("/orders/<int:order_no>/again", methods=["POST"])
@student_required
def order_again(order_no):
    order = _my_order(order_no)
    if order is None:
        return "Order not found", 404
    if order["status"] not in ("Completed", "Served"):
        flash("Only served orders can be added again.")
        return redirect(url_for("customer.purchase_history"))
    try:
        result = service.order_again(_email(), order_no)
        if result["added"]:
            summary = ", ".join(f'{line["quantity"]}x {line["name"]}' for line in result["added"])
            flash(f'Added to your cart at {result["shop_name"]}: {summary}.')
        else:
            flash(f'Nothing was added from {result["shop_name"]}.')
        for note in result["skipped"]:
            flash(note)
        for note in result["price_changes"]:
            flash(note)
    except ValueError as error:
        flash(str(error))
    return redirect(url_for("customer.purchase_history"))


@customer_bp.route("/payment-details")
@student_required
def payment_details():
    return redirect(url_for("customer.shops"))


@customer_bp.route("/order/<int:order_no>")
@student_required
def order_status(order_no):
    order = _my_order(order_no)
    if order is None:
        return "Order not found", 404
    return render_template("costumer/status.html", order=order)


@customer_bp.route("/order/<int:order_no>/receipt")
@student_required
def order_receipt(order_no):
    order = _my_order(order_no)
    if order is None:
        return "Order not found", 404
    return render_template("costumer/receipt.html", order=service.find_order(order_no))


@customer_bp.route("/order/<int:order_no>/live")
@student_required
def order_status_live(order_no):
    order = _my_order(order_no)
    if order is None:
        return "Order not found", 404
    return render_template("costumer/_order_card.html", order=order)
