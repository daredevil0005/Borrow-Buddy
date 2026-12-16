from copy import deepcopy
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from bson import ObjectId
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase
from pymongo.errors import AutoReconnect
from werkzeug.security import check_password_hash, generate_password_hash


class Cursor(list):
    def sort(self, *args, **kwargs):
        return self


class AuthenticationTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        activity_patcher = patch("accounts.activity.activity_logs_collection.insert_one")
        activity_patcher.start()
        self.addCleanup(activity_patcher.stop)

    def test_login_template_loads_versioned_theme_script_and_eye_toggle(self):
        response = self.client.get("/login/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/borrowbuddy.css?v=bb-theme-4")
        self.assertContains(response, "js/borrowbuddy.js?v=eye-toggle-3")
        self.assertContains(response, 'class="password-toggle toggle-password" type="button"')
        self.assertContains(response, 'class="eye-open"')
        self.assertContains(response, 'class="eye-closed"')

    @patch("accounts.forms.colleges_collection.find", return_value=Cursor())
    def test_registration_template_has_independent_password_toggles(self, _colleges):
        response = self.client.get("/register/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/borrowbuddy.css?v=bb-theme-4")
        self.assertEqual(response.content.count(b'class="password-toggle toggle-password"'), 2)
        self.assertContains(response, 'data-target="id_password"')
        self.assertContains(response, 'data-target="id_confirm_password"')

    @patch("accounts.forms.colleges_collection.find", return_value=Cursor([
        {"_id": ObjectId("507f1f77bcf86cd799439011"), "name": "Demo College"},
    ]))
    def test_registration_validation_rejects_bad_mobile_and_password_mismatch(self, _find):
        response = self.client.post("/register/", {
            "full_name": "Morgan Student", "email": "MORGAN@example.com", "mobile": "1234567890",
            "college_id": "507f1f77bcf86cd799439011", "password": "first-password", "confirm_password": "different-password",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "valid Indian mobile")
        self.assertContains(response, "Passwords do not match")

    @patch("accounts.views.users_collection.insert_one")
    @patch("accounts.views.users_collection.find_one", return_value=None)
    @patch("accounts.views.colleges_collection.find_one", return_value={"_id": ObjectId("507f1f77bcf86cd799439011")})
    @patch("accounts.forms.colleges_collection.find", return_value=Cursor([
        {"_id": ObjectId("507f1f77bcf86cd799439011"), "name": "Demo College"},
    ]))
    def test_registration_hashes_password_and_sets_only_user_id_in_session(self, _colleges, _active, _existing, insert):
        new_id = ObjectId("507f1f77bcf86cd799439012")
        insert.return_value.inserted_id = new_id
        response = self.client.post("/register/", {
            "full_name": "Morgan Student", "email": "MORGAN@example.com", "mobile": "9876543210",
            "college_id": "507f1f77bcf86cd799439011", "password": "correct-horse", "confirm_password": "correct-horse",
            "role": "admin",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/dashboard/")
        saved = insert.call_args.args[0]
        self.assertEqual(saved["email"], "morgan@example.com")
        self.assertEqual(saved["role"], "student")
        self.assertTrue(check_password_hash(saved["password_hash"], "correct-horse"))
        self.assertNotEqual(saved["password_hash"], "correct-horse")
        self.assertEqual(self.client.session["user_id"], str(new_id))
        self.assertNotIn("password", self.client.session)
        self.assertNotIn("password_hash", self.client.session)

    @patch("accounts.views.users_collection.insert_one")
    @patch("accounts.views.users_collection.find_one", return_value={"_id": ObjectId()})
    @patch("accounts.forms.colleges_collection.find", return_value=Cursor([
        {"_id": ObjectId("507f1f77bcf86cd799439011"), "name": "Demo College"},
    ]))
    @patch("accounts.views.colleges_collection.find_one", return_value={"_id": ObjectId("507f1f77bcf86cd799439011")})
    def test_duplicate_email_does_not_insert_or_sign_in(self, _active_college, _colleges, _existing, insert):
        response = self.client.post("/register/", {
            "full_name": "Morgan Student", "email": "morgan@example.com", "mobile": "9876543210",
            "college_id": "507f1f77bcf86cd799439011", "password": "correct-horse", "confirm_password": "correct-horse",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already registered")
        insert.assert_not_called()
        self.assertNotIn("user_id", self.client.session)

    @patch("accounts.views.users_collection.find_one")
    def test_login_checks_hash_and_uses_generic_failure(self, find_user):
        user_id = ObjectId("507f1f77bcf86cd799439012")
        find_user.return_value = {"_id": user_id, "email": "morgan@example.com", "is_active": True, "password_hash": generate_password_hash("correct-horse")}
        response = self.client.post("/login/", {"email": "MORGAN@example.com", "password": "wrong-pass"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Email or password is incorrect")
        self.assertNotIn("user_id", self.client.session)
        response = self.client.post("/login/", {"email": "MORGAN@example.com", "password": "correct-horse"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/dashboard/")
        self.assertEqual(self.client.session["user_id"], str(user_id))

    @patch("accounts.views.users_collection.find_one", return_value={"_id": ObjectId(), "is_active": False, "password_hash": "not-used"})
    def test_inactive_account_cannot_login(self, _find):
        response = self.client.post("/login/", {"email": "morgan@example.com", "password": "any-password"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Email or password is incorrect")
        self.assertNotIn("user_id", self.client.session)

    def test_protected_dashboard_redirects_to_login(self):
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/?next=%2Fdashboard%2F", response.url)

    @patch("accounts.auth.users_collection.find_one", return_value=None)
    def test_suspended_users_existing_session_is_flushed_before_protected_view(self, _find_user):
        session = self.client.session
        session["user_id"] = "507f1f77bcf86cd799439012"
        session.save()
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("user_id", self.client.session)

    def test_logout_flushes_session(self):
        session = self.client.session
        session["user_id"] = "507f1f77bcf86cd799439012"
        session["display_name"] = "Should be cleared"
        session.save()
        response = self.client.post("/logout/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/")
        self.assertNotIn("user_id", self.client.session)
        self.assertNotIn("display_name", self.client.session)

    @patch("accounts.auth.get_current_user")
    @patch("accounts.views.borrow_requests_collection.find")
    @patch("accounts.views.items_collection.find_one")
    @patch("accounts.views.borrow_requests_collection.count_documents", return_value=0)
    @patch("accounts.views.items_collection.count_documents", return_value=0)
    def test_dashboard_renders_user_scoped_empty_counts(self, _item_counts, _request_counts, _item_lookup, recent, current_user):
        class Cursor(list):
            def sort(self, *args, **kwargs): return self
            def limit(self, count): return self
        current_user.return_value = {"_id": ObjectId("507f1f77bcf86cd799439011"), "full_name": "Morgan"}
        recent.return_value = Cursor()
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/borrowbuddy.css?v=bb-theme-4")
        self.assertContains(response, "Available items")
        self.assertContains(response, "Borrow requests submitted")


class FakeCollection:
    def __init__(self, documents=()):
        self.documents = [deepcopy(doc) for doc in documents]

    def find_one(self, query, projection=None, **kwargs):
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                return deepcopy(document)
        return None

    def insert_one(self, document, **kwargs):
        saved = deepcopy(document)
        saved.setdefault("_id", ObjectId())
        self.documents.append(saved)
        document.setdefault("_id", saved["_id"])
        return SimpleNamespace(inserted_id=saved["_id"])

    def update_one(self, query, update, **kwargs):
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                before = deepcopy(document)
                document.update(deepcopy(update.get("$set", {})))
                for key in update.get("$unset", {}):
                    document.pop(key, None)
                return SimpleNamespace(matched_count=1, modified_count=int(document != before))
        return SimpleNamespace(matched_count=0, modified_count=0)


class DemoSeederTests(SimpleTestCase):
    def setUp(self):
        from accounts.management.commands import seed_demo_data
        self.seed = seed_demo_data
        self.colleges = FakeCollection([
            {"_id": oid, "name": name, "is_active": True}
            for oid, name in zip(
                [ObjectId("507f1f77bcf86cd799439101"), ObjectId("507f1f77bcf86cd799439102"), ObjectId("507f1f77bcf86cd799439103")],
                self.seed.COLLEGES.values(),
            )
        ])
        self.users = FakeCollection()
        self.items = FakeCollection()
        self.requests = FakeCollection()

    def run_seed(self):
        output = StringIO()
        with patch.object(self.seed, "client") as mock_client, \
             patch.object(self.seed, "colleges_collection", self.colleges), \
             patch.object(self.seed, "users_collection", self.users), \
             patch.object(self.seed, "items_collection", self.items), \
             patch.object(self.seed, "borrow_requests_collection", self.requests):
            mock_client.admin.command.return_value = {"ok": 1}
            call_command("seed_demo_data", stdout=output)
        return output.getvalue()

    def test_first_run_creates_correct_hashed_users_items_and_statuses(self):
        output = self.run_seed()
        self.assertEqual(len(self.users.documents), 6)
        self.assertEqual(len(self.items.documents), 12)
        self.assertEqual(len(self.requests.documents), 6)
        self.assertIn("created=6, reused=0", output)
        self.assertIn("created=12, reused=0", output)
        self.assertIn("Database:", output)
        for user in self.users.documents:
            self.assertTrue(user["is_demo"])
            self.assertTrue(check_password_hash(user["password_hash"], self.seed.DEMO_PASSWORD))
            self.assertNotEqual(user["password_hash"], self.seed.DEMO_PASSWORD)
            self.assertNotIn("password", user)
            self.assertIsInstance(user["college_id"], ObjectId)
        self.assertEqual({request["status"] for request in self.requests.documents}, {
            "pending", "approved", "rejected", "borrowed", "return_requested", "returned",
        })
        users_by_id = {user["_id"]: user for user in self.users.documents}
        items_by_id = {item["_id"]: item for item in self.items.documents}
        for request in self.requests.documents:
            self.assertTrue(all(isinstance(request[field], ObjectId) for field in ("borrower_id", "owner_id", "item_id")))
            self.assertGreater(request["expected_return_date"], request["requested_start_date"])
            item = items_by_id[request["item_id"]]
            self.assertEqual(request["owner_id"], item["owner_id"])
            self.assertNotEqual(request["borrower_id"], request["owner_id"])
            self.assertIn(request["borrower_id"], users_by_id)
        self.assertEqual(items_by_id[next(i["_id"] for i in self.items.documents if i["demo_key"] == "item_02")]["status"], "reserved")
        self.assertEqual(items_by_id[next(i["_id"] for i in self.items.documents if i["demo_key"] == "item_04")]["status"], "borrowed")
        self.assertEqual(items_by_id[next(i["_id"] for i in self.items.documents if i["demo_key"] == "item_06")]["status"], "available")
        self.assertTrue(all(item["image"] == "" for item in self.items.documents))

    def test_second_run_reuses_records_without_duplicates(self):
        self.run_seed()
        first_ids = {
            "users": {doc["demo_key"]: doc["_id"] for doc in self.users.documents},
            "items": {doc["demo_key"]: doc["_id"] for doc in self.items.documents},
            "requests": {doc["demo_key"]: doc["_id"] for doc in self.requests.documents},
        }
        output = self.run_seed()
        self.assertEqual((len(self.users.documents), len(self.items.documents), len(self.requests.documents)), (6, 12, 6))
        self.assertIn("created=0, reused=6", output)
        self.assertIn("created=0, reused=12", output)
        self.assertEqual(first_ids["users"], {doc["demo_key"]: doc["_id"] for doc in self.users.documents})
        self.assertEqual(first_ids["items"], {doc["demo_key"]: doc["_id"] for doc in self.items.documents})
        self.assertEqual(first_ids["requests"], {doc["demo_key"]: doc["_id"] for doc in self.requests.documents})

    def test_non_demo_records_are_left_untouched(self):
        real_user = {"_id": ObjectId(), "email": "student@example.com", "full_name": "Real Student", "is_demo": False}
        real_item = {"_id": ObjectId(), "name": "Personal laptop", "owner_id": real_user["_id"], "status": "available", "is_demo": False}
        real_request = {"_id": ObjectId(), "status": "returned", "item_id": real_item["_id"], "is_demo": False}
        self.users = FakeCollection([real_user])
        self.items = FakeCollection([real_item])
        self.requests = FakeCollection([real_request])
        self.run_seed()
        self.assertEqual(self.users.find_one({"email": real_user["email"]}), real_user)
        self.assertEqual(self.items.find_one({"_id": real_item["_id"]}), real_item)
        self.assertEqual(self.requests.find_one({"_id": real_request["_id"]}), real_request)
        self.assertEqual(len(self.users.documents), 7)
        self.assertEqual(len(self.items.documents), 13)
        self.assertEqual(len(self.requests.documents), 7)

    def test_non_demo_account_with_demo_email_stops_before_any_writes(self):
        real_account = {"_id": ObjectId(), "email": self.seed.STUDENTS[0]["email"], "full_name": "Real Student", "is_demo": False}
        self.users = FakeCollection([real_account])
        with patch.object(self.seed, "client") as mock_client, \
             patch.object(self.seed, "colleges_collection", self.colleges), \
             patch.object(self.seed, "users_collection", self.users), \
             patch.object(self.seed, "items_collection", self.items), \
             patch.object(self.seed, "borrow_requests_collection", self.requests):
            mock_client.admin.command.return_value = {"ok": 1}
            with self.assertRaises(CommandError):
                call_command("seed_demo_data", stdout=StringIO())
        self.assertEqual(self.users.documents, [real_account])
        self.assertEqual(self.items.documents, [])
        self.assertEqual(self.requests.documents, [])

    def test_missing_database_connection_fails_before_collection_access(self):
        with patch.object(self.seed, "client") as mock_client, \
             patch.object(self.seed, "colleges_collection", self.colleges), \
             patch.object(self.seed, "users_collection", self.users), \
             patch.object(self.seed, "items_collection", self.items), \
             patch.object(self.seed, "borrow_requests_collection", self.requests):
            mock_client.admin.command.side_effect = AutoReconnect("unavailable")
            with self.assertRaises(CommandError):
                call_command("seed_demo_data", stdout=StringIO())
            mock_client.admin.command.assert_called_once_with("ping")
        self.assertEqual(self.users.documents, [])
        self.assertEqual(self.items.documents, [])
        self.assertEqual(self.requests.documents, [])
