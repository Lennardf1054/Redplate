from functools import wraps
import hmac
import mimetypes
import os
import uuid

from werkzeug.utils import secure_filename

from flask import Blueprint, flash, redirect, render_template, request, send_file, session, url_for

import config
from Back_End import database as db, service

admin_bp = Blueprint("admin", __name__)

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _save_uploaded_image(upload, folder):
    if not upload or not upload.filename:
        return None
    safe_name = secure_filename(upload.filename)
    extension = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("Please upload a JPG, PNG, or WEBP image.")
    data = upload.read(MAX_IMAGE_BYTES + 1)
    if not data:
        raise ValueError("The selected image is empty.")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Images must be 5 MB or smaller.")
    signatures = {
        "jpg": data.startswith(b"\xff\xd8\xff"),
        "jpeg": data.startswith(b"\xff\xd8\xff"),
        "png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    }
    if not signatures.get(extension, False):
        raise ValueError("The file content does not match its image extension.")
    filename = f"{uuid.uuid4().hex}.{extension}"
    upload_dir = os.path.join(config.BASE_DIR, "Front_End", "static", "uploads", folder)
    os.makedirs(upload_dir, exist_ok=True)
    with open(os.path.join(upload_dir, filename), "wb") as image_file:
        image_file.write(data)
    return f"uploads/{folder}/{filename}"


def staff_admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("staff_admin"):
            flash("Please log in as Staff Admin first")
            return redirect(url_for("admin.staff_login"))
        return view(*args, **kwargs)
    return wrapper


def shop_required(view):
    """Only a signed-in shop may open the page, and only for its own shop."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if session.get("shop_id") is None:
            if session.get("manager"):
                flash("Sign in as a shop to use that page")
                return redirect(url_for("admin.shops"))
            flash("Please log in to your shop first")
            return redirect(url_for("admin.staff_shops"))
        try:
            shop = service.get_shop(session["shop_id"])
        except ValueError:
            for key in ("shop_id", "shop_name"):
                session.pop(key, None)
            flash("That shop no longer exists")
            return redirect(url_for("admin.staff_shops"))
        session["shop_name"] = shop["name"]
        return view(session["shop_id"], *args, **kwargs)
    return wrapper


def manager_required(view):
    """Only the canteen manager may open the page."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("manager"):
            flash("Please log in as the canteen manager first")
            return redirect(url_for("admin.manager_login"))
        return view(*args, **kwargs)
    return wrapper


@admin_bp.route("/admin/login")
def login():
    return redirect(url_for("admin.staff_login"))


@admin_bp.route("/admin/staff/login", methods=["GET", "POST"])
def staff_login():
    if session.get("staff_admin"):
        return redirect(url_for("admin.staff_shops"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if hmac.compare_digest(username, str(config.STAFF_ADMIN_USERNAME)) and hmac.compare_digest(password, str(config.STAFF_ADMIN_PASSWORD)):
            session.clear()
            session["staff_admin"] = True
            return redirect(url_for("admin.staff_shops"))
        flash("Incorrect Staff Admin username or password")
    return render_template("admin/staff_login.html")


@admin_bp.route("/admin/staff/shops")
@staff_admin_required
def staff_shops():
    return render_template("admin/staff_shops.html", shops=service.list_shops())


@admin_bp.route("/admin/staff/accounts", methods=["GET", "POST"])
@staff_admin_required
def staff_accounts():
    if request.method == "POST":
        try:
            service.create_staff_account(request.form.get("username", ""), request.form.get("display_name", ""), request.form.get("password", ""),
                                         request.form.get("shop_id", ""))
            flash("Staff account created successfully.", "success")
        except (ValueError, TypeError) as error:
            flash(str(error), "error")
        return redirect(url_for("admin.staff_accounts"))
    return render_template("admin/staff_accounts.html", shops=service.list_shops(), accounts=service.staff_accounts(),
                           staff_admin_username=config.STAFF_ADMIN_USERNAME, manager_username=config.ADMIN_USERNAME)


@admin_bp.route("/admin/staff/accounts/<int:staff_id>/password", methods=["POST"])
@staff_admin_required
def reset_staff_account_password(staff_id):
    try:
        service.reset_staff_password(staff_id, request.form.get("password", ""))
        flash("Staff password reset successfully.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("admin.staff_accounts"))


@admin_bp.route("/admin/staff/accounts/<int:staff_id>/toggle", methods=["POST"])
@staff_admin_required
def toggle_staff_account(staff_id):
    try:
        service.set_staff_account_active(staff_id, request.form.get("active") == "1")
        flash("Staff account status updated.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("admin.staff_accounts"))


@admin_bp.route("/admin/staff/return")
def staff_return_from_shop():
    # Leave the shop dashboard while retaining the Staff Admin login.
    was_staff_admin = bool(session.get("staff_admin"))
    session.pop("shop_id", None)
    session.pop("shop_name", None)
    if was_staff_admin:
        return redirect(url_for("admin.staff_shops"))
    return redirect(url_for("admin.staff_login"))


@admin_bp.route("/admin/staff/return-from-manager")
def staff_return_from_manager():
    if not session.get("staff_admin"):
        return redirect(url_for("admin.staff_login"))
    session.pop("manager", None)
    session.pop("manager_username", None)
    session.pop("shop_id", None)
    session.pop("shop_name", None)
    return redirect(url_for("admin.staff_shops"))


@admin_bp.route("/admin/staff/logout")
def staff_logout():
    session.clear()
    return redirect(url_for("admin.staff_login"))


@admin_bp.route("/admin/staff/member/login", methods=["GET", "POST"])
def staff_member_login():
    if request.method == "POST":
        account = service.authenticate_staff(request.form.get("username", ""), request.form.get("password", ""))
        if account:
            session.clear()
            session["staff_account_id"] = account["id"]
            session["staff_username"] = account["username"]
            session["shop_id"] = account["shop_id"]
            session["shop_name"] = service.get_shop(account["shop_id"])["name"]
            return redirect(url_for("admin.dashboard"))
        flash("Incorrect username or password, or this account is inactive.")
    return render_template("admin/staff_member_login.html")


@admin_bp.route("/admin/manager/login", methods=["GET", "POST"])
def manager_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if service.check_admin(username, password):
            # Preserve Staff Admin access when opening the manager portal from it.
            was_staff_admin = bool(session.get("staff_admin"))
            session.clear()
            if was_staff_admin:
                session["staff_admin"] = True
            session["manager"] = True
            session["manager_username"] = username
            return redirect(url_for("admin.shops"))
        flash("Incorrect canteen manager username or password")
    return render_template("admin/manager_login.html")


@admin_bp.route("/admin/accounts/staff/create", methods=["GET", "POST"])
@manager_required
def create_staff_account():
    if request.method == "POST":
        try:
            service.create_staff_account(request.form.get("username", ""), request.form.get("display_name", ""),
                                         request.form.get("password", ""), request.form.get("shop_id", ""))
            flash("Staff account created successfully.", "success")
            return redirect(url_for("admin.create_staff_account"))
        except (ValueError, TypeError) as error:
            flash(str(error), "error")
    return render_template("admin/create_staff_account.html", shops=service.list_shops())


@admin_bp.route("/admin/accounts")
@manager_required
def account_directory():
    return render_template("admin/account_directory.html", accounts=service.all_account_directory(),
                           staff_admin_username=config.STAFF_ADMIN_USERNAME,
                           manager_username=config.ADMIN_USERNAME, shops=service.list_shops())


@admin_bp.route("/admin/special-accounts")
@manager_required
def special_accounts():
    applications = service.special_account_requests()
    pending_count = sum(1 for application in applications if application["status"] == "Pending")
    return render_template("admin/special_accounts.html", applications=applications,
                           pending_count=pending_count)


@admin_bp.route("/admin/special-accounts/<int:request_id>/proof")
@manager_required
def special_account_proof(request_id):
    application = db.get_special_account_request_by_id(request_id)
    if application is None:
        return "Application not found", 404
    filename = os.path.basename(application["proof_path"])
    proof_path = os.path.join(config.BASE_DIR, "instance", "special_account_proofs", filename)
    if not os.path.isfile(proof_path):
        return "Proof document not found", 404
    mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return send_file(proof_path, mimetype=mimetype, as_attachment=False, download_name=filename)


@admin_bp.route("/admin/special-accounts/<int:request_id>/review", methods=["POST"])
@manager_required
def review_special_account(request_id):
    decision = request.form.get("decision", "")
    try:
        service.review_special_account_request(request_id, decision, request.form.get("manager_note", ""))
        flash("Special account application " + decision.lower() + ".", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("admin.special_accounts"))


@admin_bp.route("/admin/accounts/student/<path:email>/password", methods=["POST"])
@manager_required
def reset_student_account_password(email):
    try:
        service.reset_student_password(email, request.form.get("password", ""))
        flash("Student password reset successfully.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("admin.account_directory"))

@admin_bp.route("/admin/accounts/staff/<int:staff_id>/password", methods=["POST"])
@manager_required
def manager_reset_staff_account_password(staff_id):
    try:
        service.reset_staff_password(staff_id, request.form.get("password", ""))
        flash("Staff password reset successfully.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("admin.account_directory"))


@admin_bp.route("/admin/shop/<int:shop_id>/login", methods=["GET", "POST"])
def shop_login(shop_id):
    try:
        shop = service.get_shop(shop_id)
    except ValueError:
        flash("That shop does not exist")
        return redirect(url_for("admin.staff_shops"))
    if request.method == "POST":
        account_type = request.form.get("account_type", "employee")
        password = request.form.get("password", "")
        if account_type == "manager":
            if service.check_shop_login(shop_id, password):
                was_staff_admin = bool(session.get("staff_admin"))
                session.clear()
                if was_staff_admin:
                    session["staff_admin"] = True
                session["shop_manager"] = True
                session["shop_id"] = shop_id
                session["shop_name"] = shop["name"]
                return redirect(url_for("admin.dashboard"))
            flash("Incorrect shop manager password.")
        else:
            username = request.form.get("username", "").strip()
            account = service.authenticate_shop_staff(shop_id, username, password)
            if account:
                was_staff_admin = bool(session.get("staff_admin"))
                session.clear()
                if was_staff_admin:
                    session["staff_admin"] = True
                session["staff_account_id"] = account["id"]
                session["staff_username"] = account["username"]
                session["staff_display_name"] = account["display_name"]
                session["shop_id"] = shop_id
                session["shop_name"] = shop["name"]
                return redirect(url_for("admin.dashboard"))
            flash("Incorrect staff username or password, or this account belongs to another shop.")
    return render_template("admin/shop_login.html", shop=shop)


@admin_bp.route("/admin/logout")
def logout():
    was_manager = bool(session.get("manager"))
    session.clear()
    return redirect(url_for("admin.manager_login" if was_manager else "admin.staff_login"))


@admin_bp.route("/admin/shops", methods=["GET"])
@manager_required
def shops():
    # This page is a live database-backed list of shops that currently exist.
    return render_template("admin/shops.html", shops=service.list_shops())


@admin_bp.route("/admin/shops/add", methods=["GET", "POST"])
def add_shop():
    if not (session.get("manager") or session.get("staff_admin")):
        flash("Please sign in as Staff Admin or Canteen Manager to create a shop.")
        return redirect(url_for("admin.staff_login"))
    weekdays = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    default_schedule = {
        day: {"open": day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"),
              "opening": "07:00", "closing": "16:00"}
        for day in weekdays
    }
    if request.method == "POST":
        try:
            schedule = {}
            for day in weekdays:
                is_open = request.form.get(f"{day}_enabled") == "on"
                opening = request.form.get(f"{day}_opening", "07:00")
                closing = request.form.get(f"{day}_closing", "16:00")
                if is_open and (not opening or not closing or opening >= closing):
                    raise ValueError(f"Please choose valid opening and closing times for {day}.")
                schedule[day] = {"open": is_open, "opening": opening, "closing": closing}
            prep_minutes = int(request.form.get("prep_minutes", "15"))
            if prep_minutes not in (5, 10, 15, 20, 25, 30, 45, 60):
                raise ValueError("Choose a valid preparation time.")
            pause_orders = request.form.get("pause_orders") == "on"
            pickup_instructions = request.form.get("pickup_instructions", "").strip()[:300]

            image_path = _save_uploaded_image(request.files.get("shop_image"), "shops") or ""
            banner_path = _save_uploaded_image(request.files.get("shop_banner"), "shops") or ""
            shop_id = service.add_shop(request.form.get("name", ""), request.form.get("password", ""), image_path)
            if banner_path:
                db.update_shop_banner(shop_id, banner_path)
                service._get_shop(shop_id)["banner_path"] = banner_path
            db.save_shop_settings(shop_id, schedule, pause_orders, prep_minutes, pickup_instructions)
            flash("Shop created with its login and initial store settings.", "success")
            return redirect(url_for("admin.shops"))
        except (ValueError, TypeError) as error:
            flash(str(error), "error")
    return render_template("admin/add_shop.html", weekdays=weekdays, default_schedule=default_schedule)


@admin_bp.route("/admin/shops/<int:shop_id>/rename", methods=["POST"])
@manager_required
def rename_shop(shop_id):
    try:
        service.rename_shop(shop_id, request.form.get("name", ""))
        flash("Shop renamed")
    except ValueError as error:
        flash(str(error))
    return redirect(url_for("admin.shops"))


@admin_bp.route("/admin/shops/<int:shop_id>/password", methods=["POST"])
@manager_required
def reset_shop_password(shop_id):
    try:
        service.reset_shop_password(shop_id, request.form.get("password", ""))
        flash("Password changed")
    except ValueError as error:
        flash(str(error))
    return redirect(url_for("admin.shops"))


@admin_bp.route("/admin/shops/<int:shop_id>/delete", methods=["POST"])
@manager_required
def delete_shop(shop_id):
    try:
        service.delete_shop(shop_id)
        flash("Shop deleted")
    except ValueError as error:
        flash(str(error))
    return redirect(url_for("admin.shops"))


@admin_bp.route("/admin/store-settings", methods=["GET", "POST"])
@shop_required
def store_settings(shop_id):
    weekdays = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    settings = db.get_shop_settings(shop_id)
    shop = service.get_shop(shop_id)
    can_manage_settings = bool(session.get("shop_manager"))
    if not can_manage_settings:
        return render_template("admin/store_settings.html", settings=settings, weekdays=weekdays,
                               shop=shop, can_manage_settings=False)
    if request.method == "POST":
        schedule = {}
        try:
            for day in weekdays:
                is_open = request.form.get(f"{day}_enabled") == "on"
                opening = request.form.get(f"{day}_opening", "07:00")
                closing = request.form.get(f"{day}_closing", "16:00")
                if is_open and (not opening or not closing or opening >= closing):
                    raise ValueError(f"Please choose valid opening and closing times for {day}.")
                schedule[day] = {"open": is_open, "opening": opening, "closing": closing}
            pause_orders = request.form.get("pause_orders") == "on"
            prep_minutes = int(request.form.get("prep_minutes", "15"))
            if prep_minutes not in (5, 10, 15, 20, 25, 30, 45, 60):
                raise ValueError("Choose a valid preparation time.")
            pickup_instructions = request.form.get("pickup_instructions", "").strip()[:300]
            image_path = _save_uploaded_image(request.files.get("shop_image"), "shops")
            banner_path = _save_uploaded_image(request.files.get("shop_banner"), "shops")
            if image_path is not None:
                db.update_shop_image(shop_id, image_path)
                service._get_shop(shop_id)["image_path"] = image_path
            if banner_path is not None:
                db.update_shop_banner(shop_id, banner_path)
                service._get_shop(shop_id)["banner_path"] = banner_path
            db.save_shop_settings(shop_id, schedule, pause_orders, prep_minutes, pickup_instructions)
            if banner_path:
                flash("Store settings saved and your shop banner was uploaded.", "success")
            elif image_path:
                flash("Store settings saved and your shop photo was uploaded.", "success")
            else:
                flash("Store settings saved successfully.", "success")
            return redirect(url_for("admin.store_settings"))
        except (ValueError, TypeError) as error:
            flash(str(error), "error")
            settings = {
                "schedule": schedule if "schedule" in locals() else settings["schedule"],
                "pause_orders": pause_orders if "pause_orders" in locals() else settings["pause_orders"],
                "prep_minutes": prep_minutes if "prep_minutes" in locals() else settings["prep_minutes"],
                "pickup_instructions": pickup_instructions if "pickup_instructions" in locals() else settings["pickup_instructions"],
            }
    return render_template("admin/store_settings.html", settings=settings, weekdays=weekdays, shop=shop,
                           can_manage_settings=True)


@admin_bp.route("/admin/dashboard")
@shop_required
def dashboard(shop_id):
    next_order, orders = service.dashboard(shop_id)
    return render_template("admin/dashboard.html", orders=orders, next_order=next_order)


@admin_bp.route("/admin/dashboard/live")
@shop_required
def dashboard_live(shop_id):
    next_order, orders = service.dashboard(shop_id)
    return render_template("admin/_dashboard_live.html", orders=orders, next_order=next_order)


@admin_bp.route("/admin/orders/<int:order_no>/status", methods=["POST"])
@shop_required
def update_status(shop_id, order_no):
    try:
        service.update_status(shop_id, order_no, request.form.get("status", ""))
    except ValueError as error:
        flash(str(error))
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/admin/walk-in", methods=["GET", "POST"])
@shop_required
def walk_in(shop_id):
    if request.method == "POST":
        try:
            quantities = {key[9:-1]: value for key, value in request.form.items()
                          if key.startswith("quantity[") and key.endswith("]")}
            order_no = service.place_walk_in_order(
                shop_id, request.form.get("customer_name", ""),
                request.form.get("contact_number", ""), quantities)
            flash(f"Walk-in order #{order_no} added to your queue.", "success")
            return redirect(url_for("admin.walk_in"))
        except ValueError as error:
            flash(str(error), "error")
    items = service.get_menu(shop_id)
    return render_template("admin/walk_in.html", items=items, shop=service.get_shop(shop_id))


@admin_bp.route("/admin/orders")
@shop_required
def orders(shop_id):
    search = request.args.get("order_id", "").strip()
    message = ""
    if not search:
        orders_to_show = service.all_orders(shop_id)
    else:
        shop_orders = service.all_orders(shop_id)
        order = next((item for item in shop_orders
                      if item["display_order_id"].lower() == search.lower()
                      or str(item["queue_no"]) == search), None)
        if order is None and search.isdecimal() and len(search) <= 9:
            order = service.find_shop_order(shop_id, int(search))
        orders_to_show = [order] if order else []
        if not order:
            message = "No order found. Search using its queue number or order ID."
    return render_template("admin/orders.html", orders=orders_to_show, message=message)


@admin_bp.route("/admin/orders/<int:order_no>/receipt")
@shop_required
def shop_order_receipt(shop_id, order_no):
    order = service.find_shop_order(shop_id, order_no)
    if order is None:
        return "Order not found", 404
    return render_template("admin/receipt.html", order=order)


@admin_bp.route("/admin/menu", methods=["GET", "POST"])
@shop_required
def menu(shop_id):
    if request.method == "POST":
        try:
            image_path = _save_uploaded_image(request.files.get("item_image"), "menu") or ""
            service.add_menu_item(shop_id, request.form.get("name", ""),
                request.form.get("category", ""), request.form.get("price", ""),
                request.form.get("stock", ""), image_path,
                prep_time_varies=request.form.get("prep_time_varies") == "on")
            flash("Menu item added and photo uploaded successfully." if image_path else "Menu item added successfully.", "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("admin.menu"))
    items = service.get_menu(shop_id, include_hidden=True)
    return render_template("admin/menu_manage.html", items=items)


@admin_bp.route("/admin/menu/<int:item_id>/update", methods=["POST"])
@shop_required
def update_item(shop_id, item_id):
    try:
        image_path = _save_uploaded_image(request.files.get("item_image"), "menu")
        service.update_menu_item(shop_id, item_id, request.form.get("name", ""),
            request.form.get("category", ""), request.form.get("price", ""),
            request.form.get("stock", ""), available="available" in request.form,
            image_path=image_path, prep_time_varies=request.form.get("prep_time_varies") == "on")
        flash("Menu item updated and photo uploaded successfully." if image_path else "Menu item updated successfully.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("admin.menu"))


@admin_bp.route("/admin/menu/<int:item_id>/delete", methods=["POST"])
@shop_required
def delete_item(shop_id, item_id):
    try:
        result = service.remove_menu_item(shop_id, item_id)
        if result == "deleted":
            flash("Item deleted")
        else:
            flash("This item is in past orders, so it was hidden from customers instead. Tick Shown and press Save to bring it back.")
    except ValueError as error:
        flash(str(error))
    return redirect(url_for("admin.menu"))


@admin_bp.route("/admin/reports")
@shop_required
def reports(shop_id):
    completed, total_sales, sort_by = service.sales_report(shop_id, request.args.get("sort", "order_no"))
    return render_template("admin/reports.html", orders=completed, total_sales=total_sales, sort_by=sort_by)
