"""Create the operator superuser from DJANGO_SUPERUSER_* on deploy.

Render has no interactive shell on the free plan, so this command lets the
operator provision the first login through environment variables:

    DJANGO_SUPERUSER_USERNAME=operator
    DJANGO_SUPERUSER_PASSWORD=<strong password>
    DJANGO_SUPERUSER_EMAIL=operator@example.com

It creates the account only when it is missing; an existing account is never
modified or have its password reset.  Set ``DJANGO_SUPERUSER_FORCE_PASSWORD=1``
for one deploy to reset an existing account's password and flags.  Run on every
deploy; with the variables unset it does nothing.
"""

from decouple import config
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create the operator superuser from DJANGO_SUPERUSER_* if it does not exist."

    def handle(self, *args, **options):
        username = config("DJANGO_SUPERUSER_USERNAME", default="").strip()
        password = config("DJANGO_SUPERUSER_PASSWORD", default="")
        email = config("DJANGO_SUPERUSER_EMAIL", default="").strip()

        if not username or not password:
            self.stdout.write(
                "DJANGO_SUPERUSER_USERNAME/PASSWORD are not set; skipping operator bootstrap."
            )
            return

        User = get_user_model()
        force = (
            config("DJANGO_SUPERUSER_FORCE_PASSWORD", default="").strip() == "1"
        )
        existing = User.objects.filter(username=username).first()
        if existing is not None:
            if not force:
                self.stdout.write(
                    f"Operator {username!r} already exists; leaving the account unchanged. "
                    "Set DJANGO_SUPERUSER_FORCE_PASSWORD=1 for one deploy to reset it."
                )
                return
            existing.set_password(password)
            existing.is_staff = True
            existing.is_superuser = True
            if email:
                existing.email = email
            existing.save()
            self.stdout.write(f"Reset operator {username!r} from the deploy environment.")
            return

        user = User.objects.create(
            username=username,
            email=email,
            is_staff=True,
            is_superuser=True,
        )
        user.set_password(password)
        user.save(update_fields=["password"])
        self.stdout.write(f"Created operator {username!r} from the deploy environment.")
