from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from bson import ObjectId
from django.test import Client, SimpleTestCase
from django.utils import timezone
from pymongo.errors import OperationFailure


class BorrowingTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        activity_patcher = patch("accounts.activity.activity_logs_collection.insert_one")
        activity_patcher.start()
        self.addCleanup(activity_patcher.stop)
        self.owner_id = ObjectId("507f1f77bcf86cd799439011")
        self.borrower_id = ObjectId("507f1f77bcf86cd799439012")
        self.item_id = ObjectId("507f1f77bcf86cd799439013")
        self.request_id = ObjectId("507f1f77bcf86cd799439014")
        self.request_doc = {
            "_id": self.request_id, "item_id": self.item_id, "owner_id": self.owner_id,
            "borrower_id": self.borrower_id, "status": "pending",
        }

    def test_borrow_form_requires_return_after_start_and_no_past_start(self):
        from borrowing.forms import BorrowRequestForm
        start = timezone.localdate() + timedelta(days=1)
        form = BorrowRequestForm(data={
            "requested_start_date": start.isoformat(),
            "expected_return_date": start.isoformat(),
            "message": "Need it for class",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("expected_return_date", form.errors)

    @patch("borrowing.views.ensure_conversation")
    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.insert_one")
    @patch("borrowing.views.borrow_requests_collection.find_one", return_value=None)
    @patch("borrowing.views.items_collection.find_one")
    @patch("borrowing.views.users_collection.find_one", return_value={"_id": ObjectId("507f1f77bcf86cd799439011")})
    def test_create_request_uses_database_owner_and_rejects_submitted_ids(self, _owner, find_item, _pending, insert, current_user, _conversation):
        current_user.return_value = {"_id": self.borrower_id}
        find_item.return_value = {"_id": self.item_id, "owner_id": self.owner_id, "name": "Calculator", "status": "available"}
        start = timezone.localdate() + timedelta(days=2)
        end = start + timedelta(days=3)
        response = self.client.post(f"/items/{self.item_id}/borrow/", {
            "requested_start_date": start.isoformat(), "expected_return_date": end.isoformat(), "message": "For class",
            "borrower_id": str(self.owner_id), "owner_id": str(self.borrower_id), "item_id": str(self.owner_id),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/borrowing/history/")
        saved = insert.call_args.args[0]
        self.assertEqual(saved["borrower_id"], self.borrower_id)
        self.assertEqual(saved["owner_id"], self.owner_id)
        self.assertEqual(saved["item_id"], self.item_id)
        self.assertEqual(saved["status"], "pending")
        self.assertIsInstance(saved["requested_start_date"], datetime)
        self.assertIsInstance(saved["expected_return_date"], datetime)

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.insert_one")
    @patch("borrowing.views.borrow_requests_collection.find_one", return_value={"_id": ObjectId()})
    @patch("borrowing.views.items_collection.find_one")
    @patch("borrowing.views.users_collection.find_one", return_value={"_id": ObjectId("507f1f77bcf86cd799439011")})
    def test_duplicate_pending_request_is_rejected(self, _owner, find_item, _pending, insert, current_user):
        current_user.return_value = {"_id": self.borrower_id}
        find_item.return_value = {"_id": self.item_id, "owner_id": self.owner_id, "name": "Calculator", "status": "available"}
        start = timezone.localdate() + timedelta(days=1)
        response = self.client.post(f"/items/{self.item_id}/borrow/", {
            "requested_start_date": start.isoformat(), "expected_return_date": (start + timedelta(days=1)).isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already have a pending request")
        insert.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.insert_one")
    @patch("borrowing.views.items_collection.find_one", return_value={
        "_id": ObjectId("507f1f77bcf86cd799439013"),
        "owner_id": "507f1f77bcf86cd799439011", "name": "Calculator", "status": "available",
    })
    def test_request_rejects_non_objectid_owner_reference(self, find_item, insert, current_user):
        current_user.return_value = {"_id": self.borrower_id}
        response = self.client.post(f"/items/{self.item_id}/borrow/", {
            "requested_start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
            "expected_return_date": (timezone.localdate() + timedelta(days=2)).isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/items/")
        find_item.assert_called_once()
        insert.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.insert_one")
    @patch("borrowing.views.items_collection.find_one")
    @patch("borrowing.views.users_collection.find_one", return_value=None)
    def test_request_rejects_missing_owner_document(self, _owner_lookup, find_item, insert, current_user):
        current_user.return_value = {"_id": self.borrower_id}
        find_item.return_value = {"_id": self.item_id, "owner_id": self.owner_id, "status": "available"}
        response = self.client.post(f"/items/{self.item_id}/borrow/", {
            "requested_start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
            "expected_return_date": (timezone.localdate() + timedelta(days=2)).isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/items/")
        insert.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.logger.error")
    @patch("borrowing.views.borrow_requests_collection.insert_one", side_effect=OperationFailure("private detail", code=20))
    @patch("borrowing.views.borrow_requests_collection.find_one", return_value=None)
    @patch("borrowing.views.items_collection.find_one")
    @patch("borrowing.views.users_collection.find_one", return_value={"_id": ObjectId("507f1f77bcf86cd799439011")})
    def test_pymongo_write_failure_is_logged_without_document_data(
        self, _owner, find_item, _pending, _insert, logged_error, current_user,
    ):
        current_user.return_value = {"_id": self.borrower_id}
        find_item.return_value = {"_id": self.item_id, "owner_id": self.owner_id, "status": "available"}
        start = timezone.localdate() + timedelta(days=1)
        response = self.client.post(f"/items/{self.item_id}/borrow/", {
            "requested_start_date": start.isoformat(),
            "expected_return_date": (start + timedelta(days=1)).isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The borrow request could not be saved")
        logged_error.assert_called_once()
        message = logged_error.call_args.args[0]
        self.assertIn("exception_type=%s", message)
        self.assertNotIn("private detail", str(logged_error.call_args))

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.insert_one")
    @patch("borrowing.views.items_collection.find_one")
    def test_self_borrowing_is_denied(self, find_item, insert, current_user):
        current_user.return_value = {"_id": self.owner_id}
        find_item.return_value = {"_id": self.item_id, "owner_id": self.owner_id, "name": "Calculator", "status": "available"}
        response = self.client.get(f"/items/{self.item_id}/borrow/")
        self.assertEqual(response.status_code, 302)
        insert.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.update_many")
    @patch("borrowing.views.borrow_requests_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("borrowing.views.borrow_requests_collection.find_one")
    @patch("borrowing.views.items_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("borrowing.views.items_collection.find_one", return_value={"status": "available"})
    def test_owner_approval_reserves_item_before_approving(self, _item, reserve, _find_request, update_request, _update_others, current_user):
        current_user.return_value = {"_id": self.owner_id}
        _find_request.return_value = self.request_doc
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "approve"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/borrow-requests/")
        self.assertEqual(_item.call_args.args[0]["owner_id"], self.owner_id)
        self.assertEqual(reserve.call_args.args[0]["status"], "available")
        self.assertEqual(reserve.call_args.args[0]["owner_id"], self.owner_id)
        self.assertEqual(reserve.call_args.args[1]["$set"]["active_request_id"], self.request_id)
        self.assertEqual(update_request.call_args.args[0]["owner_id"], self.owner_id)
        self.assertEqual(update_request.call_args.args[0]["item_id"], self.item_id)
        self.assertEqual(update_request.call_args.args[0]["status"], "pending")
        self.assertEqual(update_request.call_args.args[1]["$set"]["status"], "approved")

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.find_one")
    @patch("borrowing.views.items_collection.update_one")
    def test_unrelated_student_cannot_approve(self, item_update, find_request, current_user):
        current_user.return_value = {"_id": self.borrower_id}
        find_request.return_value = None
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "approve"})
        self.assertEqual(response.status_code, 302)
        item_update.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("borrowing.views.borrow_requests_collection.find_one")
    @patch("borrowing.views.items_collection.find_one", return_value={"_id": ObjectId("507f1f77bcf86cd799439013")})
    def test_owner_can_reject_pending_request(self, _item, find_request, update_request, current_user):
        current_user.return_value = {"_id": self.owner_id}
        find_request.return_value = self.request_doc
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "reject"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(update_request.call_args.args[0]["owner_id"], self.owner_id)
        self.assertEqual(update_request.call_args.args[0]["status"], "pending")
        self.assertEqual(update_request.call_args.args[1]["$set"]["status"], "rejected")

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.items_collection.update_one")
    @patch("borrowing.views.borrow_requests_collection.find_one")
    def test_invalid_request_id_returns_not_found_without_updates(self, find_request, item_update, current_user):
        current_user.return_value = {"_id": self.owner_id}
        response = self.client.post("/borrow-requests/action/", {"request_id": "not-an-object-id", "action": "approve"})
        self.assertEqual(response.status_code, 404)
        find_request.assert_not_called()
        item_update.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.items_collection.update_one")
    @patch("borrowing.views.borrow_requests_collection.find_one")
    def test_already_processed_request_cannot_be_approved_again(self, find_request, item_update, current_user):
        current_user.return_value = {"_id": self.owner_id}
        find_request.return_value = {**self.request_doc, "status": "approved"}
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "approve"})
        self.assertEqual(response.status_code, 302)
        item_update.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    def test_borrower_can_request_return_only_for_their_borrowing(self, update_request, current_user):
        current_user.return_value = {"_id": self.borrower_id}
        response = self.client.post(f"/borrow-requests/{self.request_id}/return/")
        self.assertEqual(response.status_code, 302)
        query = update_request.call_args.args[0]
        self.assertEqual(query["borrower_id"], self.borrower_id)
        self.assertEqual(query["status"], "borrowed")
        self.assertEqual(update_request.call_args.args[1]["$set"]["status"], "return_requested")

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.items_collection.update_one", side_effect=[SimpleNamespace(modified_count=1), SimpleNamespace(modified_count=1)])
    @patch("borrowing.views.borrow_requests_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("borrowing.views.borrow_requests_collection.find_one")
    @patch("borrowing.views.items_collection.find_one", return_value={"status": "borrowed", "active_request_id": ObjectId("507f1f77bcf86cd799439014")})
    def test_owner_confirmation_returns_item_to_available(self, _item, find_request, update_request, update_item, current_user):
        current_user.return_value = {"_id": self.owner_id}
        find_request.return_value = {**self.request_doc, "status": "return_requested"}
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "confirm_return"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(update_item.call_args_list[0].args[0]["status"], "borrowed")
        self.assertEqual(update_item.call_args_list[1].args[0]["status"], "returning")
        self.assertEqual(update_item.call_args_list[1].args[1]["$set"]["status"], "available")
        self.assertEqual(update_request.call_args.args[1]["$set"]["status"], "returned")

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.items_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("borrowing.views.borrow_requests_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("borrowing.views.borrow_requests_collection.find_one")
    @patch("borrowing.views.items_collection.find_one", return_value={"status": "reserved", "active_request_id": ObjectId("507f1f77bcf86cd799439014")})
    def test_owner_can_mark_approved_item_handed_over(self, _item, find_request, update_request, update_item, current_user):
        current_user.return_value = {"_id": self.owner_id}
        find_request.return_value = {**self.request_doc, "status": "approved"}
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "hand_over"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(update_request.call_args.args[0]["status"], "approved")
        self.assertEqual(update_request.call_args.args[1]["$set"]["status"], "borrowed")
        self.assertEqual(update_item.call_args.args[0]["status"], "reserved")
        self.assertEqual(update_item.call_args.args[1]["$set"]["status"], "borrowed")

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.find")
    def test_history_query_is_limited_to_logged_in_borrower_or_owner(self, find, current_user):
        class Cursor(list):
            def sort(self, *args, **kwargs): return self
            def limit(self, count): return self
        current_user.return_value = {"_id": self.borrower_id}
        find.return_value = Cursor()
        response = self.client.get("/borrowing/history/")
        self.assertEqual(response.status_code, 200)
        query = find.call_args.args[0]
        self.assertEqual(query["$or"], [{"borrower_id": self.borrower_id}, {"owner_id": self.borrower_id}])

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.borrow_requests_collection.find")
    def test_owner_request_page_renders_empty_state(self, find, current_user):
        class Cursor(list):
            def sort(self, *args, **kwargs): return self
            def limit(self, count): return self
        current_user.return_value = {"_id": self.owner_id}
        find.return_value = Cursor()
        response = self.client.get("/borrow-requests/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/borrowbuddy.css?v=bb-theme-4")
        self.assertContains(response, "No pending requests")

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.views.items_collection.update_one", return_value=SimpleNamespace(modified_count=0))
    @patch("borrowing.views.borrow_requests_collection.update_one")
    @patch("borrowing.views.borrow_requests_collection.find_one")
    @patch("borrowing.views.items_collection.find_one", return_value={"status": "available"})
    def test_second_approval_cannot_reserve_same_item(self, _item, find_request, update_request, reserve, current_user):
        current_user.return_value = {"_id": self.owner_id}
        find_request.return_value = self.request_doc
        response = self.client.post("/borrow-requests/action/", {"request_id": str(self.request_id), "action": "approve"})
        self.assertEqual(response.status_code, 302)
        reserve.assert_called_once()
        update_request.assert_not_called()
