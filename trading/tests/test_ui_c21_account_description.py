"""UI-C21: the account description can be edited after creation.

``create_account`` accepted a description but the only edit modal was Rename
(name only), so a book created without one stayed on "No description" forever.
The modal is now an Edit sheet with an optional Description field:

* ``rename_account`` saves the description when the field is posted, leaves it
  alone when the field is absent (older callers post only ``name``), trims it
  and caps it at the 200 characters the create form allows;
* a blank name keeps the current one but still saves the description;
* the header and the modal value render the description escaped, so a
  ``<script>`` or a quote in it is text, not markup.
"""

from __future__ import annotations

from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase as TestCase


def _book(name: str = "Described Book", description: str = "") -> Portfolio:
    return Portfolio.objects.create(
        name=name,
        description=description,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


class DescriptionEditTests(TestCase):
    def setUp(self):
        self.book = _book()
        self.url = reverse("ui:rename_account", args=[self.book.id])

    def _post(self, **data):
        return self.client.post(self.url, data)

    # ---- saving ------------------------------------------------------

    def test_description_is_saved_with_the_name(self):
        response = self._post(name="Renamed", description="Core momentum sleeve")
        self.assertEqual(response.status_code, 302)
        self.book.refresh_from_db()
        self.assertEqual(self.book.name, "Renamed")
        self.assertEqual(self.book.description, "Core momentum sleeve")

    def test_description_only_edit_keeps_the_name(self):
        self._post(name=self.book.name, description="Second sleeve")
        self.book.refresh_from_db()
        self.assertEqual(self.book.name, "Described Book")
        self.assertEqual(self.book.description, "Second sleeve")

    def test_description_is_trimmed_and_capped_at_200(self):
        self._post(name=self.book.name, description="  " + "x" * 260 + "  ")
        self.book.refresh_from_db()
        self.assertEqual(self.book.description, "x" * 200)

    def test_empty_description_clears_it(self):
        self.book.description = "Old copy"
        self.book.save(update_fields=["description"])
        self._post(name=self.book.name, description="   ")
        self.book.refresh_from_db()
        self.assertEqual(self.book.description, "")

    def test_posting_only_a_name_leaves_the_description_alone(self):
        self.book.description = "Keep me"
        self.book.save(update_fields=["description"])
        self._post(name="New Name")
        self.book.refresh_from_db()
        self.assertEqual(self.book.name, "New Name")
        self.assertEqual(self.book.description, "Keep me")

    def test_blank_name_keeps_the_old_name_but_still_saves_the_description(self):
        self._post(name="   ", description="Still saved")
        self.book.refresh_from_db()
        self.assertEqual(self.book.name, "Described Book")
        self.assertEqual(self.book.description, "Still saved")

    def test_edit_does_not_touch_other_fields(self):
        self._post(name="Renamed", description="Copy")
        self.book.refresh_from_db()
        self.assertTrue(self.book.is_active)
        self.assertEqual(self.book.current_cash, Decimal("100000.00"))
        self.assertEqual(self.book.total_value, Decimal("100000.00"))

    def test_another_users_book_cannot_be_edited(self):
        from django.contrib.auth import get_user_model

        other = get_user_model().objects.create_user(
            username="someone-else", password=None
        )
        theirs = _book(name="Theirs")
        theirs.owner = other
        theirs.save(update_fields=["owner"])
        response = self.client.post(
            reverse("ui:rename_account", args=[theirs.id]),
            {"name": "Hijacked", "description": "nope"},
        )
        self.assertEqual(response.status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.name, "Theirs")
        self.assertEqual(theirs.description, "")


class DescriptionRenderingTests(TestCase):
    def setUp(self):
        self.book = _book(description="Core momentum sleeve")
        self.url = reverse("ui:account", args=[self.book.id])

    def test_header_shows_the_description(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Core momentum sleeve")

    def test_header_shows_the_placeholder_when_empty(self):
        self.book.description = ""
        self.book.save(update_fields=["description"])
        response = self.client.get(self.url)
        self.assertContains(response, "No description")

    def test_edit_modal_has_a_prefilled_description_field(self):
        response = self.client.get(self.url)
        html = response.content.decode()
        self.assertIn('id="rename-desc"', html)
        self.assertIn('name="description"', html)
        self.assertIn('value="Core momentum sleeve"', html)
        self.assertIn('maxlength="200"', html)
        self.assertIn("Description", html)
        self.assertIn("optional", html)

    def test_edit_modal_copy_and_button(self):
        response = self.client.get(self.url)
        html = response.content.decode()
        self.assertIn("Edit this account", html)
        self.assertIn("Save changes", html)
        self.assertIn('data-open="rename-modal">Edit</button>', html)
        self.assertNotIn("Rename this account", html)

    def test_description_is_escaped_in_the_header(self):
        self.book.description = '<script>alert("x")</script> & more'
        self.book.save(update_fields=["description"])
        response = self.client.get(self.url)
        html = response.content.decode()
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; more", html)

    def test_description_is_escaped_in_the_modal_value(self):
        self.book.description = 'He said "buy" <b>now</b>'
        self.book.save(update_fields=["description"])
        response = self.client.get(self.url)
        html = response.content.decode()
        self.assertNotIn("<b>now</b>", html)
        self.assertIn("He said &quot;buy&quot; &lt;b&gt;now&lt;/b&gt;", html)

    def test_description_round_trips_through_the_edit_form(self):
        self.client.post(
            reverse("ui:rename_account", args=[self.book.id]),
            {"name": self.book.name, "description": "Edited copy"},
        )
        response = self.client.get(self.url)
        html = response.content.decode()
        self.assertIn("Edited copy", html)
        self.assertIn('value="Edited copy"', html)
