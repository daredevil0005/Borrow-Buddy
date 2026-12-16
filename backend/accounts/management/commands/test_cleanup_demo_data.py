import hashlib
import tempfile
from datetime import datetime
from pathlib import Path

from bson import BSON, ObjectId, json_util
from django.test import SimpleTestCase

from accounts.management.commands.cleanup_demo_data import (
    _deletion_filter,
    build_plan,
    classify_users,
    verify_backup,
)
from accounts.management.commands.seed_demo_data import ITEMS, REQUEST_SPECS, STUDENTS


class DummyCleanupPlanningTests(SimpleTestCase):
    def test_user_classifier_protects_admin_and_reviews_name_only_signals(self):
        student = STUDENTS[0]
        admin = {"_id": ObjectId(), "role": "admin", "is_demo": True, "email": "admin@example.org"}
        confirmed = {
            "_id": ObjectId(), "role": "student", "is_demo": True,
            "email": student["email"], "full_name": student["name"], "mobile": student["mobile"],
        }
        suspicious = {"_id": ObjectId(), "role": "student", "email": "test.person@example.org", "full_name": "Taylor Student"}
        genuine = {"_id": ObjectId(), "role": "student", "email": "taylor@example.org", "full_name": "Taylor Student"}
        classes, _reasons = classify_users([admin, confirmed, suspicious, genuine])
        self.assertEqual(classes["administrator"], [admin])
        self.assertEqual(classes["confirmed_demo"], [confirmed])
        self.assertEqual(classes["manual_review"], [suspicious])
        self.assertEqual(classes["genuine_student"], [genuine])

    def test_explicit_demo_marker_is_confirmed_when_export_omits_role(self):
        student = STUDENTS[0]
        exported_demo = {
            "_id": ObjectId(), "is_demo": True, "demo_key": student["key"],
            "email": student["email"], "full_name": student["name"], "mobile": student["mobile"],
        }
        admin = {"_id": ObjectId(), "role": "admin", "is_demo": True}
        classes, _reasons = classify_users([exported_demo, admin])
        self.assertEqual(classes["confirmed_demo"], [exported_demo])
        self.assertEqual(classes["administrator"], [admin])

    def test_plan_removes_only_marked_demo_records_and_preserves_colleges(self):
        user_id, admin_id, college_id, item_id, request_id, log_id = [ObjectId() for _ in range(6)]
        seed_item = ITEMS[0]
        seed_request = REQUEST_SPECS[0]
        student_seed = STUDENTS[0]
        user = {
            "_id": user_id, "role": "student", "is_demo": True, "demo_key": student_seed["key"],
            "email": student_seed["email"], "full_name": student_seed["name"], "mobile": student_seed["mobile"],
            "college_id": college_id, "is_active": True,
        }
        admin = {"_id": admin_id, "role": "admin", "password_hash": "hash", "is_active": True}
        item = {
            "_id": item_id, "is_demo": True, "demo_key": seed_item["key"], "name": seed_item["name"],
            "category": seed_item["category"], "description": seed_item["description"],
            "condition": seed_item["condition"], "owner_id": user_id, "college_id": college_id,
        }
        request = {
            "_id": request_id, "is_demo": True, "demo_key": seed_request["key"],
            "item_id": item_id, "borrower_id": user_id, "owner_id": user_id, "status": "pending",
        }
        log = {"_id": log_id, "actor_id": user_id, "reference_type": "request", "reference_id": request_id}
        plan = build_plan({
            "users": [user, admin],
            "colleges": [{"_id": college_id, "name": "Existing College", "is_active": True}],
            "items": [item],
            "borrow_requests": [request],
            "activity_logs": [log],
        })
        self.assertEqual(plan["deleting"]["users"], {user_id})
        self.assertEqual(plan["deleting"]["items"], {item_id})
        self.assertEqual(plan["deleting"]["borrow_requests"], {request_id})
        self.assertEqual(plan["deleting"]["activity_logs"], {log_id})
        self.assertEqual(plan["deleting"]["colleges"], set())
        self.assertEqual(len(plan["classes"]["users"]["administrator"]), 1)
        self.assertEqual(plan["blockers"], [])

    def test_unclassified_records_referencing_demo_users_block_cleanup(self):
        user_id, college_id, item_id = ObjectId(), ObjectId(), ObjectId()
        student = STUDENTS[0]
        demo_user = {
            "_id": user_id, "role": "student", "is_demo": True, "demo_key": student["key"],
            "email": student["email"], "full_name": student["name"], "mobile": student["mobile"],
            "college_id": college_id,
        }
        unmarked_item = {"_id": item_id, "owner_id": user_id, "college_id": college_id, "name": "Ambiguous listing"}
        plan = build_plan({
            "users": [demo_user],
            "colleges": [{"_id": college_id, "name": "College", "is_active": True}],
            "items": [unmarked_item],
            "borrow_requests": [],
            "activity_logs": [],
        })
        self.assertTrue(any("unclassified item" in blocker for blocker in plan["blockers"]))

    def test_admin_deletion_filter_always_excludes_admin_role(self):
        query = _deletion_filter("users", {"_id": ObjectId(), "is_demo": True, "role": "admin"})
        self.assertEqual(query["role"], {"$ne": "admin"})

    def test_backup_verifier_checks_bson_count_checksum_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            doc = {"_id": ObjectId(), "when": datetime(2026, 1, 1)}
            encoded = BSON.encode(doc)
            data_path = root / "collection-000.bson"
            data_path.write_bytes(encoded)
            metadata = {"database": "borrowbuddy_db", "collections": [{
                "name": "users", "file": data_path.name, "document_count": 1, "indexes": [{"name": "_id_"}],
            }]}
            metadata_bytes = json_util.dumps(metadata).encode("utf-8")
            (root / "metadata.json").write_bytes(metadata_bytes)
            manifest = {
                "database": "borrowbuddy_db",
                "metadata_sha256": hashlib.sha256(metadata_bytes).hexdigest(),
                "collections": {"users": {
                    "file": data_path.name, "document_count": 1,
                    "sha256": hashlib.sha256(encoded).hexdigest(), "index_count": 1,
                }},
            }
            (root / "manifest.json").write_text(json_util.dumps(manifest), encoding="utf-8")
            self.assertEqual(verify_backup(root), {"users": 1})


