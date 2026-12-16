from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bson import ObjectId
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from werkzeug.security import generate_password_hash


class Cursor(list):
    def sort(self, *args, **kwargs):
        return self

    def limit(self, count):
        return self

    def skip(self, count):
        return Cursor(self[count:])

    def batch_size(self, count):
        return self


@override_settings(BORROWBUDDY_ADMIN_ID="507f1f77bcf86cd799439011")
class AdminDashboardTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        activity_patcher = patch("accounts.activity.activity_logs_collection.insert_one")
        activity_patcher.start()
        self.addCleanup(activity_patcher.stop)
        self.admin = {"_id": ObjectId("507f1f77bcf86cd799439011"), "full_name": "Admin", "role": "admin"}
        self.student = {"_id": ObjectId("507f1f77bcf86cd799439012"), "full_name": "Student", "role": "student"}

    @patch("accounts.views.users_collection.find_one")
    def test_admin_can_log_in_with_existing_custom_authentication(self, find_user):
        admin_id = ObjectId("507f1f77bcf86cd799439011")
        find_user.return_value = {
            "_id": admin_id, "email": "admin@example.com", "is_active": True,
            "role": "admin", "password_hash": generate_password_hash("correct-horse"),
        }
        response = self.client.post("/login/", {
            "email": "admin@example.com", "password": "correct-horse", "next": "/admin/",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/admin/")
        self.assertEqual(self.client.session["user_id"], str(admin_id))

    @patch("accounts.views.users_collection.find_one")
    def test_designated_admin_login_ignores_student_next_destination(self, find_user):
        admin_id = ObjectId("507f1f77bcf86cd799439011")
        find_user.return_value = {
            "_id": admin_id, "email": "admin@example.com", "is_active": True,
            "role": "admin", "password_hash": generate_password_hash("correct-horse"),
        }
        response = self.client.post("/login/", {
            "email": "admin@example.com", "password": "correct-horse", "next": "/dashboard/",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/admin/")

    @patch("accounts.auth.get_current_user")
    def test_admin_is_blocked_from_student_listing_and_borrow_actions(self, current):
        current.return_value = self.admin
        for path, method in [
            ("/items/add/", self.client.get),
            ("/items/mine/", self.client.get),
            ("/items/507f1f77bcf86cd799439013/borrow/", self.client.get),
            ("/borrow-requests/", self.client.get),
        ]:
            with self.subTest(path=path):
                self.assertEqual(method(path).status_code, 403)

    def test_unauthenticated_user_is_redirected(self):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    @patch("accounts.auth.get_current_user", return_value={"_id": ObjectId(), "role": "student"})
    def test_student_gets_forbidden(self, _current):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 403)

    @patch("accounts.auth.get_current_user", return_value={"_id": ObjectId("507f1f77bcf86cd799439099"), "role": "admin"})
    def test_another_role_admin_is_not_the_designated_administrator(self, _current):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 403)

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.activity_logs_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.borrow_requests_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.items_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.borrow_requests_collection.aggregate", return_value=[])
    @patch("accounts.admin_views.items_collection.aggregate", return_value=[])
    @patch("accounts.admin_views.users_collection.aggregate", return_value=[])
    @patch("accounts.admin_views.borrow_requests_collection.count_documents", return_value=2)
    @patch("accounts.admin_views.items_collection.count_documents", return_value=4)
    @patch("accounts.admin_views.users_collection.count_documents", return_value=20)
    def test_admin_dashboard_uses_mongo_counts(self, user_count, item_count, request_count, _user_aggregate, _item_aggregate, _request_aggregate, _colleges, _users, _items, _requests, _logs, current):
        current.return_value = self.admin
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/admin.css?v=bb-admin-theme-3")
        self.assertContains(response, "Registered students")
        self.assertContains(response, ">20<")
        self.assertContains(response, ">4<")
        user_count.assert_any_call({"role": {"$ne": "admin"}})

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.find", return_value=Cursor([{
        "_id": ObjectId(), "full_name": "Jordan Student", "email": "jordan@example.com", "role": "student", "is_active": True,
    }]))
    @patch("accounts.admin_views.users_collection.count_documents", return_value=1)
    def test_admin_can_view_students_without_exposing_hashes(self, _count, find_users, _find_colleges, current):
        current.return_value = self.admin
        response = self.client.get("/admin/students/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/admin.css?v=bb-admin-theme-3")
        self.assertContains(response, "jordan@example.com")
        self.assertNotContains(response, "password_hash")
        self.assertEqual(find_users.call_args.args[0], {"role": {"$ne": "admin"}})

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.borrow_requests_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.items_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.colleges_collection.find_one", return_value=None)
    @patch("accounts.admin_views.users_collection.find_one", return_value={
        "_id": ObjectId("507f1f77bcf86cd799439022"), "full_name": "Jordan Student", "email": "jordan@example.com", "is_active": True,
    })
    def test_student_detail_template_renders_account_activity(self, find_student, _college, _items, _requests, current):
        current.return_value = self.admin
        response = self.client.get("/admin/students/507f1f77bcf86cd799439022/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Jordan Student")
        self.assertContains(response, "Student listings")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.borrow_requests_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.colleges_collection.find_one", return_value=None)
    @patch("accounts.admin_views.users_collection.find_one", return_value=None)
    @patch("accounts.admin_views.items_collection.find_one", return_value={
        "_id": ObjectId("507f1f77bcf86cd799439033"), "name": "Calculator", "status": "available", "category": "Study",
    })
    def test_item_detail_template_renders_moderation_state(self, _item, _owner, _college, _requests, current):
        current.return_value = self.admin
        response = self.client.get("/admin/items/507f1f77bcf86cd799439033/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Calculator")
        self.assertContains(response, "Archive listing")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.users_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.find_one", return_value={"_id": ObjectId(), "full_name": "Owner", "email": "owner@example.com"})
    @patch("accounts.admin_views.items_collection.find", return_value=Cursor([{
        "_id": ObjectId(), "name": "Calculator", "category": "Study", "owner_id": ObjectId(), "status": "available",
    }]))
    @patch("accounts.admin_views.items_collection.count_documents", return_value=1)
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor())
    def test_admin_can_view_items(self, _colleges, _count, _find_items, _find_owner, _find_users, current):
        current.return_value = self.admin
        response = self.client.get("/admin/items/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Calculator")
        self.assertContains(response, "Owner")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.count_documents", return_value=0)
    def test_student_search_filters_mobile_status_and_college(self, count_students, find_students, _find_colleges, current):
        current.return_value = self.admin
        college_id = "507f1f77bcf86cd799439055"
        response = self.client.get("/admin/students/", {"q": "9876", "status": "suspended", "college": college_id})
        self.assertEqual(response.status_code, 200)
        query = find_students.call_args.args[0]
        self.assertEqual(query["is_active"], False)
        self.assertEqual(query["college_id"], ObjectId(college_id))
        self.assertIn({"mobile": {"$regex": "9876", "$options": "i"}}, query["$or"])
        count_students.assert_called_once()

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.users_collection.find_one", return_value={"_id": ObjectId(), "full_name": "Ari", "college_id": ObjectId()})
    @patch("accounts.admin_views.items_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.items_collection.count_documents", return_value=0)
    def test_item_filters_include_category_status_owner_and_college(self, _count, find_items, _find_owner, find_owners, _find_colleges, current):
        current.return_value = self.admin
        owner_id = ObjectId("507f1f77bcf86cd799439066")
        find_owners.return_value = Cursor([{"_id": owner_id}])
        college_id = "507f1f77bcf86cd799439077"
        response = self.client.get("/admin/items/", {
            "category": "Books", "status": "available", "owner": "Ari", "college": college_id,
        })
        self.assertEqual(response.status_code, 200)
        query = find_items.call_args.args[0]
        self.assertEqual(query["status"], "available")
        self.assertEqual(query["college_id"], ObjectId(college_id))
        self.assertEqual(query["owner_id"], {"$in": [owner_id]})
        self.assertEqual(query["category"], {"$regex": "Books", "$options": "i"})

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.borrow_requests_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.borrow_requests_collection.count_documents", return_value=0)
    def test_borrow_request_filter_is_applied(self, _count, find_requests, current):
        current.return_value = self.admin
        response = self.client.get("/admin/requests/", {"status": "returned"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(find_requests.call_args.args[0], {"status": "returned"})

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.log_activity")
    @patch("accounts.admin_views.colleges_collection.insert_one", return_value=SimpleNamespace(inserted_id=ObjectId()))
    @patch("accounts.admin_views.colleges_collection.find_one", return_value=None)
    def test_admin_can_add_college(self, _duplicate, _insert, _log, current):
        current.return_value = self.admin
        response = self.client.post("/admin/colleges/new/", {"name": "North Campus College", "location": "Talegaon"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/admin/colleges/")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.users_collection.count_documents", return_value=4)
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor([{
        "_id": ObjectId("507f1f77bcf86cd799439088"), "name": "North Campus", "location": "Talegaon", "is_active": True,
    }]))
    @patch("accounts.admin_views.colleges_collection.count_documents", return_value=1)
    def test_college_directory_shows_student_counts(self, _count_colleges, _find, _student_count, current):
        current.return_value = self.admin
        response = self.client.get("/admin/colleges/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "North Campus")
        self.assertContains(response, "4")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.borrow_requests_collection.find_one")
    @patch("accounts.admin_views.items_collection.find_one", return_value={"_id": ObjectId(), "name": "Calculator", "category": "Study"})
    @patch("accounts.admin_views.users_collection.find_one")
    @patch("accounts.admin_views.colleges_collection.find_one", return_value={"name": "North Campus"})
    def test_request_detail_includes_both_participants_and_status_history(self, _college, find_user, _find_item, find_request, current):
        current.return_value = self.admin
        borrower_id, owner_id, request_id, item_id, college_id = [ObjectId() for _ in range(5)]
        find_request.return_value = {
            "_id": request_id, "borrower_id": borrower_id, "owner_id": owner_id, "item_id": item_id,
            "status": "returned", "created_at": "created", "returned_at": "returned",
        }
        find_user.side_effect = [
            {"_id": borrower_id, "full_name": "Borrower", "email": "borrower@example.com", "college_id": college_id},
            {"_id": owner_id, "full_name": "Owner", "email": "owner@example.com", "college_id": college_id},
        ]
        response = self.client.get(f"/admin/requests/{request_id}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Borrower")
        self.assertContains(response, "Owner")
        self.assertContains(response, "Returned")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.colleges_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.colleges_collection.aggregate", return_value=[])
    @patch("accounts.admin_views.items_collection.aggregate", return_value=[])
    @patch("accounts.admin_views.users_collection.aggregate", side_effect=[[], []])
    @patch("accounts.admin_views.users_collection.count_documents", return_value=0)
    @patch("accounts.admin_views.items_collection.count_documents", return_value=0)
    @patch("accounts.admin_views.borrow_requests_collection.count_documents", return_value=0)
    @patch("accounts.admin_views.borrow_requests_collection.aggregate", return_value=[])
    def test_reports_render_real_empty_states_and_csv_export_is_curated(self, _request_aggregate, _request_counts, _item_count, _user_count, _user_aggregate, _item_aggregate, _college_aggregate, _find_colleges, current):
        current.return_value = self.admin
        response = self.client.get("/admin/reports/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No dated registrations to report.")

        class ExportCursor(Cursor):
            pass
        with patch("accounts.admin_views.users_collection.find", return_value=ExportCursor([{
            "full_name": "=1+1", "email": "student@example.com", "mobile": "9876543210", "password_hash": "secret-hash",
        }])), patch("accounts.admin_views.colleges_collection.find_one", return_value=None):
            exported = self.client.get("/admin/reports/export/students.csv")
            body = b"".join(exported.streaming_content).decode()
        self.assertIn("'=1+1", body)
        self.assertNotIn("secret-hash", body)

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.activity_logs_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.activity_logs_collection.count_documents", return_value=0)
    def test_activity_log_page_renders_empty_state(self, _count, _find, current):
        current.return_value = self.admin
        response = self.client.get("/admin/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No recorded activity yet.")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.borrow_requests_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.borrow_requests_collection.count_documents", return_value=0)
    @patch("accounts.admin_views.items_collection.find", return_value=Cursor([{"_id": ObjectId("507f1f77bcf86cd799439099")}]))
    @patch("accounts.admin_views.users_collection.find", return_value=Cursor([{"_id": ObjectId("507f1f77bcf86cd799439088")}]))
    def test_borrow_request_search_expands_item_and_participant_references(self, _users, _items, _count, find_requests, current):
        current.return_value = self.admin
        response = self.client.get("/admin/requests/", {"q": "Calculator", "status": "pending"})
        self.assertEqual(response.status_code, 200)
        query = find_requests.call_args.args[0]
        self.assertEqual(query["status"], "pending")
        self.assertEqual(query["$or"][2], {"item_id": {"$in": [ObjectId("507f1f77bcf86cd799439099")]}})

    def test_pagination_uses_pyMongo_compound_sort_and_preserves_filters(self):
        from accounts.admin_views import _pagination

        class SortCursor(Cursor):
            sort_value = None
            skip_value = None
            limit_value = None

            def sort(self, value):
                self.sort_value = value
                return self

            def skip(self, value):
                self.skip_value = value
                return self

            def limit(self, value):
                self.limit_value = value
                return self

        cursor = SortCursor()
        collection = MagicMock()
        collection.count_documents.return_value = 51
        collection.find.return_value = cursor
        request = RequestFactory().get("/admin/students/?q=Jordan&status=active&page=2")
        _, pagination = _pagination(request, collection, {"is_active": True}, ("created_at", -1))
        self.assertEqual(cursor.sort_value, [("created_at", -1)])
        self.assertEqual(cursor.skip_value, 25)
        self.assertEqual(cursor.limit_value, 25)
        self.assertEqual(pagination["previous"], "?q=Jordan&status=active&page=1")
        self.assertEqual(pagination["next"], "?q=Jordan&status=active&page=3")

    @patch("accounts.admin_views.users_collection.find_one", return_value=None)
    def test_item_with_null_status_and_non_string_image_is_safe(self, _owner):
        from accounts.admin_views import _item
        item = _item({"_id": ObjectId(), "status": None, "image": 42})
        self.assertEqual(item["status"], "unknown")
        self.assertEqual(item["availability"], "Unknown")
        self.assertEqual(item["image_url"], "")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.activity_logs_collection.find", return_value=Cursor([{
        "_id": ObjectId(), "action": None, "reference_type": None, "created_at": None,
    }]))
    @patch("accounts.admin_views.activity_logs_collection.count_documents", return_value=1)
    @patch("accounts.admin_views.users_collection.find_one", return_value=None)
    def test_activity_records_with_missing_optional_fields_render_safely(self, _actor, _count, _find, current):
        current.return_value = self.admin
        response = self.client.get("/admin/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Activity")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.client.start_session")
    @patch("accounts.admin_views.items_collection.update_one", return_value=SimpleNamespace(modified_count=1))
    @patch("accounts.admin_views.items_collection.find_one", return_value={"status": "available"})
    @patch("accounts.admin_views.borrow_requests_collection.find_one", return_value=None)
    def test_admin_can_archive_available_inappropriate_listing(self, find_request, find_item, update, start_session, current):
        current.return_value = self.admin
        session = MagicMock()
        start_session.return_value.__enter__.return_value = session
        response = self.client.post("/admin/items/507f1f77bcf86cd799439013/archive/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(update.call_args.args[0], {"_id": ObjectId("507f1f77bcf86cd799439013"), "status": "available"})
        self.assertEqual(update.call_args.args[1]["$set"]["status"], "archived")
        self.assertEqual(update.call_args.args[1]["$set"]["archived_from_status"], "available")

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.client.start_session")
    @patch("accounts.admin_views.items_collection.update_one")
    @patch("accounts.admin_views.borrow_requests_collection.find_one", return_value={"_id": ObjectId()})
    def test_archive_is_blocked_when_request_is_pending_or_active(self, _active, update, start_session, current):
        current.return_value = self.admin
        start_session.return_value.__enter__.return_value = MagicMock()
        response = self.client.post("/admin/items/507f1f77bcf86cd799439013/archive/")
        self.assertEqual(response.status_code, 302)
        update.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.log_activity")
    @patch("accounts.admin_views.items_collection.delete_one", return_value=SimpleNamespace(deleted_count=1))
    @patch("accounts.admin_views.items_collection.find_one", return_value={"image": ""})
    @patch("accounts.admin_views.borrow_requests_collection.find_one", return_value=None)
    @patch("accounts.admin_views.client.start_session")
    def test_delete_requires_no_related_requests_and_removes_only_listing(self, start_session, _requests, _item, delete, _log, current):
        current.return_value = self.admin
        start_session.return_value.__enter__.return_value = MagicMock()
        response = self.client.post("/admin/items/507f1f77bcf86cd799439013/delete/")
        self.assertEqual(response.status_code, 302)
        delete.assert_called_once()

    @patch("accounts.auth.get_current_user")
    @patch("accounts.admin_views.borrow_requests_collection.find", return_value=Cursor())
    @patch("accounts.admin_views.borrow_requests_collection.count_documents", return_value=0)
    def test_admin_request_listing_is_read_only(self, _count, find_requests, current):
        current.return_value = self.admin
        response = self.client.post("/admin/requests/", {"status": "returned"})
        self.assertEqual(response.status_code, 405)
        find_requests.assert_not_called()
