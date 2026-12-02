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

            # Approval activates priority access and updates the customer's status box.
            approved = manager.post(
                f"/admin/special-accounts/{application['id']}/review",
                data={"decision": "Approved"},
            )
            assert approved.status_code == 302
            approved_page = page(professor.get("/account-settings"))
            assert "Approved" in approved_page
            assert "priority queue" in approved_page.lower()

            # An ordinary customer orders first; the approved professor orders second.
            assert regular.post("/shop/1/cart/add/1").status_code == 302
            regular.post("/shop/1/checkout")
            assert professor.post("/shop/1/cart/add/1").status_code == 302
            professor.post("/shop/1/checkout")

            next_order, _ = service.dashboard(1)
            assert next_order is not None
            assert next_order["order_no"] == 2
            assert next_order["urgent"] is True

            # A student cannot access the manager-only proof endpoint.
            assert professor.get(f"/admin/special-accounts/{application['id']}/proof").status_code == 302
        finally:
            try:
                os.remove(proof_path)
            except OSError:
                pass

    print("Special-account admission and priority queue tests passed")


if __name__ == "__main__":
    test_special_accounts()
