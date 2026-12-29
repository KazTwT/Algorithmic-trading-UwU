"""URLs for the Instrument v12 UI, mounted at the site root.

The pages are real Django views over the ORM (see ``trading.ui_views``).  The
pre-v12 pages live under ``/legacy/`` (``trading.urls``) and the original static
mockups stay available under ``/ui/preview/`` so the design showcase
(``/ui/preview/demo.html``) and the screenshot tooling keep working.
"""

from django.urls import path

from . import ui_views

app_name = "ui"

urlpatterns = [
    path("", ui_views.desk, name="desk"),
    path("desk/", ui_views.desk, name="desk_direct"),
    path("accounts/", ui_views.accounts, name="accounts"),
    path(
        "accounts/export/runs.csv",
        ui_views.accounts_export_runs,
        name="accounts_export_runs",
    ),
    path("accounts/create/", ui_views.create_account, name="create_account"),
    path("accounts/<int:portfolio_id>/", ui_views.account, name="account"),
    path(
        "accounts/<int:portfolio_id>/export/holdings.csv",
        ui_views.account_export_holdings,
        name="account_export_holdings",
    ),
    path(
        "accounts/<int:portfolio_id>/export/orders.csv",
        ui_views.account_export_orders,
        name="account_export_orders",
    ),
    path(
        "accounts/<int:portfolio_id>/export/fills.csv",
        ui_views.account_export_fills,
        name="account_export_fills",
    ),
    path(
        "accounts/<int:portfolio_id>/switch/",
        ui_views.switch_account,
        name="switch_account",
    ),
    path(
        "accounts/<int:portfolio_id>/rename/",
        ui_views.rename_account,
        name="rename_account",
    ),
    path(
        "accounts/<int:portfolio_id>/delete/",
        ui_views.delete_account,
        name="delete_account",
    ),
    path("signals/", ui_views.signals, name="signals"),
    path("universe/", ui_views.universe, name="universe"),
    path("how/", ui_views.how, name="how"),
    path("help/", ui_views.help_page, name="help"),
    path("digest/", ui_views.digest_page, name="digest"),
    path("digest/send-test/", ui_views.digest_send_test, name="digest_send_test"),
    path("changelog/", ui_views.changelog_page, name="changelog"),
    path("tour/done/", ui_views.tour_done, name="tour_done"),
    path("compare/", ui_views.compare, name="compare"),
    path("compare/promote/", ui_views.compare_promote, name="compare_promote"),
    path("compare/rollback/", ui_views.compare_rollback, name="compare_rollback"),
    path("simulator/", ui_views.simulator, name="simulator"),
    path(
        "simulator/runs/<int:run_id>/",
        ui_views.simulator_run,
        name="simulator_run",
    ),
    path(
        "simulator/runs/<int:run_id>/delete/",
        ui_views.simulator_run_delete,
        name="simulator_run_delete",
    ),
    path(
        "simulator/runs/<int:run_id>/export.csv",
        ui_views.simulator_run_export,
        name="simulator_run_export",
    ),
    path("simulator/export.csv", ui_views.simulator_export, name="simulator_export"),
    path("activity/", ui_views.activity, name="activity"),
    path("activity/export.csv", ui_views.activity_export, name="activity_export"),
    path("settings/", ui_views.settings, name="settings"),
    path("prefs/", ui_views.prefs, name="prefs"),
    path("clock/", ui_views.clock, name="clock"),
    path("live/", ui_views.live, name="live"),
    path("robots.txt", ui_views.robots_txt, name="robots"),
]
