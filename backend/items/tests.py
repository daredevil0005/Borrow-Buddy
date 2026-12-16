from io import BytesIO
from unittest.mock import patch

from bson import ObjectId
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase
from PIL import Image


class EmptyCursor(list):
    def sort(self, *args, **kwargs):
        return self

    def limit(self, count):
        return self


class ItemTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        activity_patcher = patch("accounts.activity.activity_logs_collection.insert_one")
        activity_patcher.start()
        self.addCleanup(activity_patcher.stop)
        self.user_id = ObjectId("507f1f77bcf86cd799439011")
        self.user = {"_id": self.user_id, "college_id": ObjectId("507f1f77bcf86cd799439012"), "full_name": "Owner"}

    def test_item_form_rejects_fake_image_content(self):
        from items.forms import ItemForm
        form = ItemForm(data={"name": "Calculator", "category": "Study", "condition": "good", "description": "Scientific calculator"}, files={
            "image": SimpleUploadedFile("photo.jpg", b"not really a jpeg", content_type="image/jpeg"),
        })
        self.assertFalse(form.is_valid())
        self.assertIn("valid image", str(form.errors))

    @patch("items.services.default_storage.save", side_effect=lambda name, content: name)
    def test_valid_image_is_reencoded_to_generated_filename(self, save_file):
        from items.services import store_item_image
        stream = BytesIO()
        Image.new("RGB", (2, 2), "green").save(stream, format="PNG")
        upload = SimpleUploadedFile("my calculator.png", stream.getvalue(), content_type="image/png")
        stored_path = store_item_image(upload)
        self.assertRegex(stored_path, r"^item_images/[a-f0-9]{32}\.png$")
        self.assertNotIn("my calculator", stored_path)
        save_file.assert_called_once()

    @patch("accounts.auth.get_current_user")
    @patch("items.views.items_collection.insert_one")
    def test_add_item_uses_session_user_and_ignores_submitted_owner(self, insert, current_user):
        current_user.return_value = self.user
        inserted_id = ObjectId("507f1f77bcf86cd799439013")
        insert.return_value.inserted_id = inserted_id
        response = self.client.post("/items/add/", {
            "name": "Calculator", "category": "Study", "condition": "good", "description": "A scientific calculator",
            "lending_price": "0", "available": "on", "owner_id": str(ObjectId("507f1f77bcf86cd799439099")),
        })
        self.assertEqual(response.status_code, 302)
        saved = insert.call_args.args[0]
        self.assertEqual(saved["owner_id"], self.user_id)
        self.assertEqual(saved["college_id"], self.user["college_id"])
        self.assertNotEqual(saved["owner_id"], ObjectId("507f1f77bcf86cd799439099"))
        self.assertEqual(saved["status"], "available")

    @patch("accounts.auth.get_current_user")
    @patch("items.views.items_collection.find_one", return_value=None)
    def test_other_student_cannot_edit_item(self, _find_item, current_user):
        current_user.return_value = {"_id": self.user_id}
        response = self.client.get("/items/507f1f77bcf86cd799439099/edit/")
        self.assertEqual(response.status_code, 404)

    @patch("accounts.auth.get_current_user")
    @patch("items.views.items_collection.update_one", return_value=type("Result", (), {"matched_count": 1})())
    @patch("items.views.colleges_collection.find_one", return_value={"name": "Demo College"})
    @patch("items.views.users_collection.find_one", return_value={"full_name": "Owner"})
    @patch("items.views.items_collection.find_one")
    def test_owner_can_edit_own_listing(self, find_item, _user_lookup, _college_lookup, update, current_user):
        current_user.return_value = self.user
        find_item.return_value = {
            "_id": ObjectId("507f1f77bcf86cd799439099"), "owner_id": self.user_id,
            "college_id": self.user["college_id"], "name": "Old calculator", "category": "Study",
            "condition": "good", "description": "Old text", "status": "available", "image": None,
        }
        item_id = "507f1f77bcf86cd799439099"
        response = self.client.post(f"/items/{item_id}/edit/", {
            "name": "New calculator", "category": "Study", "condition": "like_new",
            "description": "Updated text", "lending_price": "5.00", "available": "on",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, f"/items/{item_id}/")
        query = update.call_args.args[0]
        self.assertEqual(query["owner_id"], self.user_id)

    @patch("accounts.auth.get_current_user")
    @patch("items.views.items_collection.update_one")
    @patch("items.views.borrow_requests_collection.find_one", return_value={"_id": ObjectId()})
    def test_item_with_active_request_cannot_be_archived(self, _active, update, current_user):
        current_user.return_value = self.user
        response = self.client.post("/items/507f1f77bcf86cd799439099/delete/")
        self.assertEqual(response.status_code, 302)
        update.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("items.views.items_collection.update_one", return_value=type("Result", (), {"modified_count": 1})())
    @patch("items.views.borrow_requests_collection.find_one", return_value=None)
    def test_owner_archives_item_when_no_request_is_active(self, _active, update, current_user):
        current_user.return_value = self.user
        response = self.client.post("/items/507f1f77bcf86cd799439099/delete/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/items/mine/")
        self.assertEqual(update.call_args.args[1]["$set"]["status"], "archived")

    @patch("items.views.get_current_user", return_value=None)
    @patch("items.views.items_collection.find")
    def test_browse_search_is_applied_in_mongodb_query(self, find_items, _current_user):
        find_items.return_value = EmptyCursor()
        response = self.client.get("/items/?name=calc&category=Study&availability=available")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/borrowbuddy.css?v=bb-theme-4")
        query = find_items.call_args.args[0]
        self.assertEqual(query["status"], "available")
        self.assertEqual(query["name"]["$regex"], "calc")
        self.assertEqual(query["category"]["$regex"], "^Study$")

    def test_unauthenticated_item_creation_redirects_to_login(self):
        response = self.client.get("/items/add/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    @patch("accounts.auth.get_current_user")
    def test_add_item_form_renders_for_signed_in_student(self, current_user):
        current_user.return_value = self.user
        response = self.client.get("/items/add/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add listing")
        self.assertContains(response, "csrfmiddlewaretoken")

    @patch("items.views.colleges_collection.find_one", return_value={"name": "Demo College"})
    @patch("items.views.users_collection.find_one", return_value={"full_name": "Owner"})
    @patch("items.views.items_collection.find_one")
    @patch("items.views.get_current_user", return_value=None)
    def test_item_detail_renders_database_item(self, _current_user, find_item, _owner, _college):
        find_item.return_value = {
            "_id": ObjectId("507f1f77bcf86cd799439099"), "owner_id": self.user_id,
            "college_id": self.user["college_id"], "name": "Calculator", "category": "Study",
            "condition": "good", "description": "Scientific", "status": "available", "image": None,
        }
        response = self.client.get("/items/507f1f77bcf86cd799439099/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "css/borrowbuddy.css?v=bb-theme-4")
        self.assertContains(response, "Calculator")
        self.assertContains(response, "Demo College")
