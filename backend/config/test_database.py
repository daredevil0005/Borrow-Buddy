from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from pymongo.errors import ServerSelectionTimeoutError

from config.database import (
    LocalMongoConnectionError,
    check_connection,
    validate_local_mongodb_uri,
)


class LocalMongoConfigurationTests(SimpleTestCase):
    def test_accepts_loopback_connection(self):
        uri = "mongodb://127.0.0.1:27017/"
        self.assertEqual(validate_local_mongodb_uri(uri), uri)

    def test_rejects_remote_endpoint_without_echoing_uri(self):
        uri = "mongodb+srv://private-user:private-password@example.invalid/borrowbuddy"
        with self.assertRaises(ValueError) as raised:
            validate_local_mongodb_uri(uri)
        self.assertNotIn("private-password", str(raised.exception))
        self.assertNotIn("example.invalid", str(raised.exception))

    @patch(
        "config.database.client",
        SimpleNamespace(admin=SimpleNamespace(command=Mock(side_effect=ServerSelectionTimeoutError("timeout")))),
    )
    def test_unavailable_service_has_actionable_local_error(self):
        with self.assertRaises(LocalMongoConnectionError) as raised:
            check_connection()
        self.assertIn("local MongoDB Community Server", str(raised.exception))
        self.assertIn("MongoDB Windows service", str(raised.exception))
