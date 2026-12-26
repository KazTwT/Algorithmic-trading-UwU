"""Admin guard for ledger and price-history models.

The web UI deliberately soft-deletes portfolios and refuses to delete a strategy
asset's history.  The Django admin must not offer a harder bypass: every
relation in these models is ``CASCADE``, so one confirmed admin delete can
erase the ledger or the strategy's price history.
"""

from django.contrib import admin


class ProtectedLedgerAdmin(admin.ModelAdmin):
    """Disable hard deletes (button, bulk action, and delete view)."""

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions
