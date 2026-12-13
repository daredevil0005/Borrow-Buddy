from tempfile import TemporaryDirectory

from bson import ObjectId
from django.test import SimpleTestCase

from accounts.management.commands.migrate_atlas_data import (
    COLLECTION_NAMES,
    Command,
    MigrationPreflightError,
    image_plan,
    perform_copy,
    safe_media_path,
    validate_remote_source_uri,
)


class AtlasMigrationSafetyTests(SimpleTestCase):
    def setUp(self):
        self.college_id = ObjectId()
        self.admin_id = ObjectId()
        self.student_id = ObjectId()
        self.item_id = ObjectId()
        self.request_id = ObjectId()
        self.source = {name: [] for name in COLLECTION_NAMES}
        self.source["colleges"] = [{"_id": self.college_id, "name": "Example College"}]
        self.source["users"] = [
            {"_id": self.admin_id, "role": "admin", "password_hash": "hash-preserved", "is_active": True},
            {"_id": self.student_id, "role": "student", "college_id": self.college_id, "password_hash": "student-hash"},
        ]
        self.source["items"] = [{
            "_id": self.item_id, "owner_id": self.student_id,
            "college_id": self.college_id, "image": "",
        }]
        self.source["borrow_requests"] = [{
            "_id": self.request_id, "item_id": self.item_id,
            "borrower_id": self.admin_id, "owner_id": self.student_id,
        }]
        self.source["activity_logs"] = [{
            "_id": ObjectId(), "actor_id": self.admin_id,
            "reference_type": "request", "reference_id": self.request_id,
        }]
        self.destination = {name: [] for name in COLLECTION_NAMES}

    def test_preflight_plans_missing_documents_and_preserves_admin_hash(self):
        command = Command()
        with TemporaryDirectory() as media:
            report = command._preflight(self.source, self.destination, media, media)
        self.assertEqual(report["blocking"], [])
        self.assertEqual(report["admins"], 1)
        self.assertEqual(report["collections"]["users"]["insert"], 2)
        self.assertEqual(self.source["users"][0]["password_hash"], "hash-preserved")

    def test_different_document_with_same_id_blocks_before_writes(self):
        self.destination["users"] = [{**self.source["users"][0], "role": "student"}]
        with TemporaryDirectory() as media:
            report = Command()._preflight(self.source, self.destination, media, media)
        self.assertTrue(any("users" in reason and "share source _id" in reason for reason in report["blocking"]))
        self.assertEqual(report["collections"]["users"]["conflicts"], 1)
        self.assertEqual(len(self.destination["users"]), 1)

    def test_broken_required_reference_blocks_preflight(self):
        self.source["borrow_requests"][0]["item_id"] = ObjectId()
        with TemporaryDirectory() as media:
            report = Command()._preflight(self.source, self.destination, media, media)
        self.assertTrue(any("borrow_requests" in reason for reason in report["blocking"]))

    def test_remote_source_rejects_local_destination_uri_without_echoing(self):
        secret_uri = "mongodb://private-user:private-password@127.0.0.1:27017/borrowbuddy_db"
        with self.assertRaises(MigrationPreflightError) as raised:
            validate_remote_source_uri(secret_uri)
        self.assertNotIn("private-password", str(raised.exception))
        self.assertNotIn("127.0.0.1", str(raised.exception))

    def test_media_path_rejects_traversal(self):
        with TemporaryDirectory() as media:
            with self.assertRaises(MigrationPreflightError):
                safe_media_path(media, "../outside.jpg")

    def test_media_copy_is_path_preserving_and_idempotent(self):
        with TemporaryDirectory() as source_root, TemporaryDirectory() as destination_root:
            relative = "item_images/example.jpg"
            source = safe_media_path(source_root, relative)
            source.parent.mkdir(parents=True)
            source.write_bytes(b"safe image bytes")
            plan, missing, conflicts = image_plan([{"image": relative}], source_root, destination_root)
            self.assertEqual((missing, conflicts), ([], []))
            self.assertTrue(perform_copy(plan[0]))
            destination = safe_media_path(destination_root, relative)
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertFalse(perform_copy((relative, source, destination, plan[0][3], True)))

    def test_existing_different_image_is_reported_as_conflict(self):
        with TemporaryDirectory() as source_root, TemporaryDirectory() as destination_root:
            relative = "item_images/example.jpg"
            source = safe_media_path(source_root, relative)
            destination = safe_media_path(destination_root, relative)
            source.parent.mkdir(parents=True)
            destination.parent.mkdir(parents=True)
            source.write_bytes(b"source")
            destination.write_bytes(b"different")
            _plan, missing, conflicts = image_plan([{"image": relative}], source_root, destination_root)
            self.assertEqual(missing, [])
            self.assertEqual(conflicts, [relative])
