"""Local and deployed backends share one MongoDB Atlas database, and production never
falls back to the local file store."""

import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pymongo.errors import ServerSelectionTimeoutError

from app import database
from app.config import DEFAULT_DB_NAME

BACKEND = Path(__file__).resolve().parents[1]
# Render reads its Blueprint from the repository root.
RENDER_YAML = BACKEND.parents[1] / "render.yaml"


def render_env() -> dict:
    """key -> value ('sync: false' for secrets entered in the Render dashboard,
    'generated' for values Render creates)."""
    text = RENDER_YAML.read_text(encoding="utf-8")
    pairs = re.findall(
        r"-\s*key:\s*(\S+)\s*\n\s*(value:\s*\"?([^\"\n]*)\"?|sync:\s*false|generateValue:\s*true)", text
    )
    return {
        key: value.strip() if value else ("generated" if "generateValue" in raw else "sync: false")
        for key, raw, value in pairs
    }


def env_file_value(path: Path, key: str):
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return None


class SharedDatabaseNameTests(unittest.TestCase):
    def test_deployment_example_and_code_default_use_the_same_database(self):
        env = render_env()
        self.assertEqual(DEFAULT_DB_NAME, "NagrikAI_fsd")
        self.assertEqual(env["MONGODB_DB_NAME"], DEFAULT_DB_NAME)
        self.assertEqual(env_file_value(BACKEND / ".env.example", "MONGODB_DB_NAME"), DEFAULT_DB_NAME)

    def test_local_env_matches_the_deployment(self):
        local = BACKEND / ".env"
        if not local.exists():
            self.skipTest("no local backend/.env on this machine")
        self.assertEqual(env_file_value(local, "MONGODB_DB_NAME"), render_env()["MONGODB_DB_NAME"])

    def test_credentials_are_not_in_the_deployment_file(self):
        env = render_env()
        self.assertEqual(env["APP_ENV"], "production")
        for secret in ("MONGODB_URI", "GEMINI_API_KEY", "SMTP_USER", "SMTP_PASS", "VAPID_PRIVATE_KEY", "CORS_ORIGINS",
                       "GEMINI_TTS_API_KEYS"):
            self.assertEqual(env[secret], "sync: false", secret)
        self.assertEqual(env["JWT_SECRET"], "generated")  # long random value created by Render
        self.assertNotRegex(RENDER_YAML.read_text(encoding="utf-8"), r"mongodb(\+srv)?://|AIza")


class RenderBlueprintTests(unittest.TestCase):
    def test_blueprint_points_at_the_backend_and_keeps_scheduler_and_email_working(self):
        text = RENDER_YAML.read_text(encoding="utf-8")
        self.assertIn("rootDir: nagrikai/backend", text)
        self.assertTrue((BACKEND / "app" / "main.py").exists())
        if re.search(r"plan:\s*free", text):
            # Free is allowed as a deliberate choice, but its limits must stay written
            # next to it: it sleeps and it blocks SMTP (no sign-up or reminder emails).
            comments = "\n".join(line for line in text.splitlines() if line.strip().startswith("#"))
            self.assertRegex(comments, r"(?i)free plan")
            self.assertRegex(comments, r"(?i)blocks outbound SMTP")
            self.assertRegex(comments, r"(?i)sleeps")
        self.assertIn("-c constraints.txt", text)
        self.assertTrue((BACKEND / "constraints.txt").exists())
        self.assertIn("healthCheckPath: /api/health", text)

    def test_models_in_the_blueprint_are_ones_new_keys_can_use(self):
        env = render_env()
        self.assertNotIn(env["GEMINI_MODEL"], ("gemini-2.5-flash", "gemini-2.5-flash-lite"))
        self.assertEqual(env["TTS_PROVIDER"], "gemini_tts")
        self.assertTrue(env["GEMINI_TTS_MODEL"])


class ProductionStartupTests(unittest.TestCase):
    def settings(self, **values):
        base = dict(mongodb_uri="mongodb+srv://user:pw@cluster0.example.net/", mongodb_db_name="NagrikAI_fsd",
                    is_production=True, data_dir=BACKEND / "app" / "data")
        base.update(values)
        return SimpleNamespace(**base)

    def init(self, settings, client=None):
        with patch("app.database.get_settings", return_value=settings), \
             patch("app.database.MongoClient", return_value=client or MagicMock()), \
             patch("app.database._read_local_store") as local_store:
            try:
                database.init_database()
            finally:
                database.close_database()
        return local_store

    def test_production_refuses_to_start_without_mongodb(self):
        for uri in ("", "mongodb+srv://<username>:<password>@<cluster>.mongodb.net/"):
            with self.subTest(uri=uri[:12]):
                with self.assertRaises(RuntimeError):
                    self.init(self.settings(mongodb_uri=uri))

    def test_production_refuses_to_fall_back_when_atlas_is_unreachable(self):
        client = MagicMock()
        client.admin.command.side_effect = ServerSelectionTimeoutError("no route to cluster")
        with patch("app.database._read_local_store") as local_store:
            with self.assertRaises(RuntimeError):
                self.init(self.settings(), client)
        local_store.assert_not_called()

    def test_a_case_only_difference_from_the_existing_database_is_refused(self):
        client = MagicMock()
        client.list_database_names.return_value = ["NagrikAI_fsd"]
        with self.assertRaises(RuntimeError) as raised:
            self.init(self.settings(mongodb_db_name="nagrikai_fsd"), client)
        self.assertIn("NagrikAI_fsd", str(raised.exception))

    def test_startup_never_overwrites_or_deletes_existing_data(self):
        client = MagicMock()
        client.list_database_names.return_value = ["NagrikAI_fsd"]
        collection = client.__getitem__.return_value.__getitem__.return_value
        collection.count_documents.return_value = 30  # reference data already present
        collection.estimated_document_count.return_value = 6
        local_store = self.init(self.settings(), client)
        local_store.assert_not_called()
        collection.insert_many.assert_not_called()
        for destructive in ("drop", "delete_many", "delete_one", "replace_one", "update_many", "drop_index"):
            getattr(collection, destructive).assert_not_called()
        client.__getitem__.assert_called_with("NagrikAI_fsd")


if __name__ == "__main__":
    unittest.main()
