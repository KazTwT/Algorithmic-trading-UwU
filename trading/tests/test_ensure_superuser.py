"""Tests for the deploy-time operator bootstrap (no interactive shell needed)."""

import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase


class EnsureSuperuserTests(TestCase):
    def test_unset_environment_does_nothing(self):
        with patch.dict(os.environ, {}, clear=False):
            for name in ("DJANGO_SUPERUSER_USERNAME", "DJANGO_SUPERUSER_PASSWORD"):
                os.environ.pop(name, None)
            call_command("ensure_superuser", verbosity=0)
        self.assertFalse(get_user_model().objects.exists())

    def test_creates_the_operator_once(self):
        env = {
            "DJANGO_SUPERUSER_USERNAME": "deploy-operator",
            "DJANGO_SUPERUSER_PASSWORD": "S3cure-Deploy-Pass!",
            "DJANGO_SUPERUSER_EMAIL": "ops@example.com",
        }
        with patch.dict(os.environ, env, clear=False):
            call_command("ensure_superuser", verbosity=0)
            call_command("ensure_superuser", verbosity=0)

        User = get_user_model()
        users = User.objects.filter(username="deploy-operator")
        self.assertEqual(users.count(), 1)
        user = users.get()
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertEqual(user.email, "ops@example.com")
        self.assertTrue(user.check_password("S3cure-Deploy-Pass!"))

    def test_existing_account_is_not_modified(self):
        User = get_user_model()
        existing = User.objects.create(username="deploy-operator", email="old@example.com")
        existing.set_password("original-pass")
        existing.save()

        env = {
            "DJANGO_SUPERUSER_USERNAME": "deploy-operator",
            "DJANGO_SUPERUSER_PASSWORD": "S3cure-Deploy-Pass!",
            "DJANGO_SUPERUSER_EMAIL": "new@example.com",
        }
        with patch.dict(os.environ, env, clear=False):
            call_command("ensure_superuser", verbosity=0)

        existing.refresh_from_db()
        self.assertEqual(existing.email, "old@example.com")
        self.assertFalse(existing.is_superuser)
        self.assertTrue(existing.check_password("original-pass"))

    def test_force_flag_resets_the_existing_password(self):
        User = get_user_model()
        existing = User.objects.create(username="deploy-operator")
        existing.set_password("original-pass")
        existing.save()

        env = {
            "DJANGO_SUPERUSER_USERNAME": "deploy-operator",
            "DJANGO_SUPERUSER_PASSWORD": "S3cure-Deploy-Pass!",
            "DJANGO_SUPERUSER_FORCE_PASSWORD": "1",
        }
        with patch.dict(os.environ, env, clear=False):
            call_command("ensure_superuser", verbosity=0)

        existing.refresh_from_db()
        self.assertTrue(existing.check_password("S3cure-Deploy-Pass!"))
        self.assertTrue(existing.is_staff)
        self.assertTrue(existing.is_superuser)
