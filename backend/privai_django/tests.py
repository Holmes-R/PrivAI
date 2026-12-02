from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from privai_django.config import (
    LEGACY_INSECURE_SECRET_KEY,
    env_bool,
    env_int,
    get_database_config,
    get_secret_key,
    is_running_tests,
    parse_csv,
)


class EnvironmentHelperTests(SimpleTestCase):
    def test_env_bool_handles_empty_as_default(self):
        self.assertTrue(env_bool("FLAG", default=True, env={}))
        self.assertTrue(env_bool("FLAG", default=True, env={"FLAG": ""}))
        self.assertFalse(env_bool("FLAG", default=True, env={"FLAG": "false"}))
        self.assertTrue(env_bool("FLAG", env={"FLAG": "on"}))
        self.assertTrue(env_bool("FLAG", env={"FLAG": " YES "}))

    def test_env_int_rejects_non_integer(self):
        self.assertEqual(env_int("PORT", 8000, env={}), 8000)
        self.assertEqual(env_int("PORT", 8000, env={"PORT": "9000"}), 9000)
        with self.assertRaises(ImproperlyConfigured):
            env_int("PORT", 8000, env={"PORT": "not-a-number"})

    def test_parse_csv_trims_and_drops_empty_items(self):
        self.assertEqual(
            parse_csv(" localhost, 127.0.0.1 , , example.com "),
            ["localhost", "127.0.0.1", "example.com"],
        )
        self.assertEqual(parse_csv(None, default=("localhost",)), ["localhost"])
        self.assertEqual(parse_csv("   ", default=("localhost",)), ["localhost"])

    def test_is_running_tests_detects_django_and_pytest(self):
        self.assertTrue(is_running_tests(argv=["manage.py", "test"], env={}))
        self.assertTrue(is_running_tests(argv=["pytest"], env={}))
        self.assertFalse(is_running_tests(argv=["manage.py", "check"], env={}))
        self.assertTrue(
            is_running_tests(
                argv=["manage.py", "check"], env={"PYTEST_CURRENT_TEST": "1"}
            )
        )


class SecretKeyTests(SimpleTestCase):
    def test_production_requires_secret(self):
        with self.assertRaises(ImproperlyConfigured):
            get_secret_key(debug=False, env={})

    def test_production_rejects_legacy_committed_secret(self):
        with self.assertRaises(ImproperlyConfigured):
            get_secret_key(
                debug=False,
                env={"DJANGO_SECRET_KEY": LEGACY_INSECURE_SECRET_KEY},
            )

    def test_production_rejects_short_secret(self):
        with self.assertRaises(ImproperlyConfigured):
            get_secret_key(
                debug=False,
                env={"DJANGO_SECRET_KEY": "too-short"},
            )

    def test_production_accepts_strong_secret(self):
        secret = "a" * 40
        self.assertEqual(
            get_secret_key(
                debug=False,
                env={"DJANGO_SECRET_KEY": secret},
            ),
            secret,
        )

    def test_debug_generates_ephemeral_secret(self):
        secret = get_secret_key(debug=True, env={})
        self.assertGreaterEqual(len(secret), 32)
        self.assertNotEqual(secret, LEGACY_INSECURE_SECRET_KEY)

    def test_test_runner_generates_ephemeral_secret(self):
        secret = get_secret_key(debug=False, running_tests=True, env={})
        self.assertGreaterEqual(len(secret), 32)


class DatabaseConfigTests(SimpleTestCase):
    def test_sqlite_is_default(self):
        config = get_database_config(Path("/tmp/privai"), env={})
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], "/tmp/privai/db.sqlite3")
        self.assertEqual(config["OPTIONS"]["timeout"], 20)

    def test_sqlite_path_is_configurable(self):
        config = get_database_config(
            Path("/tmp/privai"), env={"SQLITE_PATH": "/data/privai.sqlite3"}
        )
        self.assertEqual(config["NAME"], "/data/privai.sqlite3")

    def test_postgres_url_is_parsed_and_decoded(self):
        config = get_database_config(
            Path("/tmp/privai"),
            env={
                "DATABASE_URL": (
                    "postgresql://user:p%40ss@db.example.com:5432/privai"
                    "?sslmode=require"
                )
            },
        )
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "privai")
        self.assertEqual(config["USER"], "user")
        self.assertEqual(config["PASSWORD"], "p@ss")
        self.assertEqual(config["HOST"], "db.example.com")
        self.assertEqual(config["PORT"], "5432")
        self.assertEqual(config["OPTIONS"], {"sslmode": "require"})
        self.assertTrue(config["CONN_HEALTH_CHECKS"])

    def test_database_url_rejects_unsupported_scheme(self):
        with self.assertRaises(ImproperlyConfigured):
            get_database_config(
                Path("/tmp/privai"),
                env={"DATABASE_URL": "mysql://user:pass@db/privai"},
            )

    def test_database_url_requires_name(self):
        with self.assertRaises(ImproperlyConfigured):
            get_database_config(
                Path("/tmp/privai"),
                env={"DATABASE_URL": "postgresql://user:pass@db:5432/"},
            )


class ProductionSettingsTests(SimpleTestCase):
    def test_startup_defaults_without_development_environment(self):
        import os
        import runpy
        import secrets
        from unittest.mock import patch

        settings_file = Path(__file__).with_name("settings.py")
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("dotenv.load_dotenv"),
            patch("privai_django.config.is_running_tests", return_value=False),
        ):
            with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_SECRET_KEY"):
                runpy.run_path(str(settings_file))
            os.environ["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(50)
            production = runpy.run_path(str(settings_file))
            self.assertFalse(production["DEBUG"])
            for setting in ("SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
                self.assertTrue(production[setting], setting)
