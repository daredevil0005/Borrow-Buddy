from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from bson import ObjectId
from django.test import Client, SimpleTestCase

from borrowing.chat_views import ensure_conversation

class Cursor(list):
    def sort(self, *args, **kwargs):
        return self

    def limit(self, count):
        return Cursor(self[:count])


class ChatEndpointTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        self.borrower_id = ObjectId("507f1f77bcf86cd799439011")
        self.owner_id = ObjectId("507f1f77bcf86cd799439012")
        self.item_id = ObjectId("507f1f77bcf86cd799439013")
        self.request_id = ObjectId("507f1f77bcf86cd799439014")
        self.conversation_id = ObjectId("507f1f77bcf86cd799439015")
        self.user = {"_id": self.borrower_id, "role": "student", "full_name": "Borrower"}
        self.conversation = {
            "_id": self.conversation_id, "borrow_request_id": self.request_id,
            "borrower_id": self.borrower_id, "owner_id": self.owner_id, "item_id": self.item_id,
        }
        self.borrow_request = {
            "_id": self.request_id, "borrower_id": self.borrower_id, "owner_id": self.owner_id,
            "item_id": self.item_id, "status": "pending",
        }

    @patch("borrowing.chat_views.conversations_collection.find_one")
    @patch("borrowing.chat_views.conversations_collection.update_one")
    def test_request_conversation_is_created_or_reused_with_one_request_key(self, update, find):
        find.return_value = self.conversation
        self.assertEqual(ensure_conversation(self.borrow_request), self.conversation)
        self.assertEqual(update.call_args.args[0], {"borrow_request_id": self.request_id})
        self.assertEqual(update.call_args.kwargs["upsert"], True)
        self.assertEqual(update.call_args.args[1]["$setOnInsert"]["borrower_id"], self.borrower_id)

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.messages_collection.count_documents", return_value=0)
    @patch("borrowing.chat_views.messages_collection.find", return_value=Cursor())
    @patch("borrowing.chat_views.items_collection.find_one", return_value={"name": "Camera"})
    @patch("borrowing.chat_views.users_collection.find_one", side_effect=[{"full_name": "Borrower"}, {"full_name": "Lender"}])
    @patch("borrowing.chat_views.borrow_requests_collection.find_one")
    @patch("borrowing.chat_views.conversations_collection.find_one")
    def test_lender_can_open_the_same_conversation(self, find_conversation, find_request, _user, _item, _messages, _unread, current):
        current.return_value = {"_id": self.owner_id, "role": "student", "full_name": "Lender"}
        find_conversation.return_value = self.conversation
        find_request.return_value = self.borrow_request
        response = self.client.get(f"/messages/{self.conversation_id}/")
        self.assertEqual(response.status_code, 200)

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.conversations_collection.find_one", return_value=None)
    def test_unrelated_student_cannot_open_conversation(self, _conversation, current):
        current.return_value = {"_id": ObjectId(), "role": "student"}
        response = self.client.get(f"/messages/{self.conversation_id}/")
        self.assertEqual(response.status_code, 404)

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.messages_collection.count_documents", return_value=0)
    @patch("borrowing.chat_views.messages_collection.find", return_value=Cursor())
    @patch("borrowing.chat_views.items_collection.find_one", return_value={"name": "Camera"})
    @patch("borrowing.chat_views.users_collection.find_one", side_effect=[{"full_name": "Borrower"}, {"full_name": "Lender"}, {"full_name": "Lender"}])
    @patch("borrowing.chat_views.borrow_requests_collection.find_one")
    @patch("borrowing.chat_views.conversations_collection.find_one")
    def test_participant_sees_escaped_chronological_message_history(
        self, find_conversation, find_request, _user, _item, find_messages, _unread, current,
    ):
        current.return_value = self.user
        find_conversation.return_value = self.conversation
        find_request.return_value = self.borrow_request
        body = "<script>alert('x')</script>"
        find_messages.return_value = Cursor([{
            "_id": ObjectId(), "conversation_id": self.conversation_id, "sender_id": self.owner_id,
            "message": body, "created_at": datetime.now(timezone.utc), "read_by": [],
        }])
        response = self.client.get(f"/messages/{self.conversation_id}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert")
        find_messages.assert_called_once()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.conversations_collection.update_one")
    @patch("borrowing.chat_views.messages_collection.find_one")
    @patch("borrowing.chat_views.messages_collection.update_one", return_value=SimpleNamespace(upserted_id=ObjectId()))
    @patch("borrowing.chat_views.users_collection.find_one", return_value={"full_name": "Borrower"})
    @patch("borrowing.chat_views.borrow_requests_collection.find_one")
    @patch("borrowing.chat_views.conversations_collection.find_one")
    def test_sender_identity_comes_from_session_and_submission_is_idempotent(
        self, find_conversation, find_request, _user, _save, find_saved, _update_conversation, current,
    ):
        current.return_value = self.user
        find_conversation.return_value = self.conversation
        find_request.return_value = self.borrow_request
        token = "a" * 32
        find_saved.return_value = {
            "_id": ObjectId(), "conversation_id": self.conversation_id, "sender_id": self.borrower_id,
            "message": "Hello", "created_at": datetime.now(timezone.utc), "read_by": [self.borrower_id],
        }
        response = self.client.post(f"/messages/{self.conversation_id}/send/", {
            "message": "  Hello  ", "message_token": token, "sender_id": str(self.owner_id),
        })
        self.assertEqual(response.status_code, 201)
        saved_document = _save.call_args.args[1]["$setOnInsert"]
        self.assertEqual(saved_document["sender_id"], self.borrower_id)
        self.assertEqual(saved_document["message"], "Hello")
        self.assertEqual(saved_document["client_message_id"], token)

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.messages_collection.update_one")
    @patch("borrowing.chat_views.borrow_requests_collection.find_one")
    @patch("borrowing.chat_views.conversations_collection.find_one")
    def test_empty_and_oversized_messages_are_rejected(self, find_conversation, find_request, _update, current):
        current.return_value = self.user
        find_conversation.return_value = self.conversation
        find_request.return_value = self.borrow_request
        for text, expected_status in [("   ", 400), ("x" * 2001, 400)]:
            response = self.client.post(f"/messages/{self.conversation_id}/send/", {
                "message": text, "message_token": "b" * 32,
            })
            self.assertEqual(response.status_code, expected_status)
        _update.assert_not_called()

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.messages_collection.update_many")
    @patch("borrowing.chat_views.borrow_requests_collection.find_one")
    @patch("borrowing.chat_views.conversations_collection.find_one")
    def test_mark_read_only_updates_messages_in_this_conversation(self, find_conversation, find_request, update_many, current):
        current.return_value = self.user
        find_conversation.return_value = self.conversation
        find_request.return_value = self.borrow_request
        response = self.client.post(f"/messages/{self.conversation_id}/read/")
        self.assertEqual(response.status_code, 200)
        query = update_many.call_args.args[0]
        self.assertEqual(query["conversation_id"], self.conversation_id)
        self.assertEqual(update_many.call_args.args[1]["$addToSet"]["read_by"], self.borrower_id)

    @patch("accounts.auth.get_current_user")
    @patch("borrowing.chat_views.conversations_collection.find_one", return_value=None)
    def test_unauthenticated_user_is_redirected_before_chat_lookup(self, find_conversation, current):
        current.return_value = None
        response = self.client.get(f"/messages/{self.conversation_id}/")
        self.assertEqual(response.status_code, 302)
        find_conversation.assert_not_called()
