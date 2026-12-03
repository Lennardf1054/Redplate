"""Special-account admission and priority FIFO integration tests.

Run from the Redplate folder with:
    python -m tests.test_special_accounts
"""
import io
import os
import tempfile

import config
from Back_End import database as db


def page(response):
    return response.get_data(as_text=True)


def test_special_accounts():
    config.DEMO_LOGIN = True
    domain = config.ALLOWED_EMAIL_DOMAIN
    manager_password = config.ADMIN_PASSWORD

    with tempfile.TemporaryDirectory() as folder:
        db.use_database(os.path.join(folder, "special-accounts-test.db"))
        import app as app_module
        from Back_End import service

        # Reinitialize even if another test imported app.py earlier in this process.
        service.init()
        flask_app = app_module.app

        # Create an isolated shop/menu fixture; production no longer seeds demo shops.
        shop_id = service.add_shop("Priority Test Shop", config.DEFAULT_SHOP_PASSWORD)
        menu_item_id = service.add_menu_item(shop_id, "Priority Test Meal", "Meals", 60, 10)
        always_open = {
            day: {"open": True, "opening": "00:00", "closing": "23:59"}
            for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        }
        db.save_shop_settings(shop_id, always_open, False, 15, "")

        # New student registration captures profile details up front and saves them.
        new_student = flask_app.test_client()
        registration = new_student.post("/register", data={
            "full_name": "Alex Student",
            "contact_number": "09171234567",
            "email": "alex@" + domain,
            "password": "student123",
        })
        assert registration.status_code == 302
        profile_page = page(new_student.get("/account-settings"))
        assert 'value="Alex Student"' in profile_page
        assert 'value="09171234567"' in profile_page
        saved_profile = service.student_profile("alex@" + domain)
        assert saved_profile["full_name"] == "Alex Student"
        assert saved_profile["contact_number"] == "09171234567"

        professor_email = "professor@" + domain
        regular_email = "regular@" + domain

        professor = flask_app.test_client()
        regular = flask_app.test_client()
        manager = flask_app.test_client()

        assert professor.post("/auth/demo", data={"email": professor_email}).status_code == 302
        assert regular.post("/auth/demo", data={"email": regular_email}).status_code == 302
        assert "Not submitted" in page(professor.get("/account-settings"))

        # A student must not be able to review applications or retrieve private proof.
        assert manager.get("/admin/special-accounts").status_code == 302

        proof_bytes = b"%PDF-1.4\nRedplate eligibility proof\n"
        response = professor.post(
            "/account-settings/special-account",
            data={
                "account_type": "Professor",
                "proof": (io.BytesIO(proof_bytes), "faculty-proof.pdf"),
            },
            content_type="multipart/form-data",
        )
        assert response.status_code == 302
        assert "Pending review" in page(professor.get("/account-settings"))

        application = db.get_special_account_request(professor_email)
        assert application and application["status"] == "Pending"
        proof_path = os.path.join(config.BASE_DIR, "instance", "special_account_proofs",
                                  os.path.basename(application["proof_path"]))
        try:
            # The Canteen Manager can see the queue and preview the uploaded proof.
            login = manager.post("/admin/manager/login", data={
                "username": config.ADMIN_USERNAME,
                "password": manager_password,
            })
            assert login.status_code == 302
            assert "professor@" in page(manager.get("/admin/special-accounts"))
            proof_response = manager.get(f"/admin/special-accounts/{application['id']}/proof")
            assert proof_response.status_code == 200
            assert proof_response.data == proof_bytes

            # Place both orders before approval. The professor's existing order
            # must be promoted when the manager approves the application.
            assert regular.post(f"/shop/{shop_id}/cart/add/{menu_item_id}").status_code == 302
            regular_checkout = regular.post(f"/shop/{shop_id}/checkout", follow_redirects=True)
            assert "Order #1 placed" in page(regular_checkout)

            assert professor.post(f"/shop/{shop_id}/cart/add/{menu_item_id}").status_code == 302
            professor_checkout = professor.post(f"/shop/{shop_id}/checkout", follow_redirects=True)
            assert "Order #2 placed" in page(professor_checkout)

            professor_order = next(
                order for order in service.my_orders(professor_email)
                if order["order_no"] == 2
            )
            assert professor_order["urgent"] is False

            # Approval activates access, updates the status box, and promotes
            # the professor's already-pending order in persistent storage.
            approved = manager.post(
                f"/admin/special-accounts/{application['id']}/review",
                data={"decision": "Approved"},
            )
            assert approved.status_code == 302
            approved_page = page(professor.get("/account-settings"))
            assert "Approved" in approved_page
            assert "priority queue" in approved_page.lower()

            stored_professor_order = next(
                order for order in db.load_orders()
                if order["order_no"] == 2
            )
            assert stored_professor_order["priority"] == 2
            assert stored_professor_order["queue_no"] == 0
            assert service.find_shop_order(shop_id, 2)["queue_no"] is None
            assert service.find_shop_order(shop_id, 1)["queue_no"] == 1

            # Simulate an application restart: queues are rebuilt from SQLite.
            service.init()
            next_order, _ = service.dashboard(shop_id)
            assert next_order is not None, "Expected a pending order after service reinitialization."
            assert next_order["order_no"] == 2
            assert next_order["urgent"] is True

            # A student cannot access the manager-only proof endpoint.
            assert professor.get(f"/admin/special-accounts/{application['id']}/proof").status_code == 302

            # Shop staff can create a walk-in order for this shop only.
            shop_login = manager.post(f"/admin/shop/{shop_id}/login", data={
                "account_type": "manager",
                "password": config.DEFAULT_SHOP_PASSWORD,
            })
            assert shop_login.status_code == 302
            walk_in_page = manager.get("/admin/walk-in")
            assert walk_in_page.status_code == 200
            assert "Priority Test Meal" in page(walk_in_page)
            created_walk_in = manager.post("/admin/walk-in", data={
                "customer_name": "Walk-in Customer",
                "contact_number": "09181234567",
                f"quantity[{menu_item_id}]": "2",
            })
            assert created_walk_in.status_code == 302
            walk_in_order = next(order for order in db.load_orders() if order["order_no"] == 3)
            assert walk_in_order["order_source"] == "Walk-in"
            assert walk_in_order["customer_name"] == "Walk-in Customer"
            assert walk_in_order["contact_number"] == "09181234567"
            assert walk_in_order["items"][0]["quantity"] == 2
            assert walk_in_order["priority"] == 1
            assert walk_in_order["queue_no"] == 2, "VIP orders must not consume a regular queue number"
            assert service.find_shop_order(shop_id, 3)["customer_name"] == "Walk-in Customer"
        finally:
            try:
                os.remove(proof_path)
            except OSError:
                pass

    print("Special-account admission and priority queue tests passed")


if __name__ == "__main__":
    test_special_accounts()
