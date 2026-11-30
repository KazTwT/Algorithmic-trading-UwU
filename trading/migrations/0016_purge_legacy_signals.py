"""Purge legacy individual-equity signals left by retired scanners.

Strategy V10.1 is the only strategy and rotates BIL/QQQ/QLD/TQQQ.  Rows for
other tickers can survive a cutover and would otherwise still appear on the
dashboard and remain executable through the manual batch endpoints.
"""

from django.db import migrations

V10_ASSETS = ("TQQQ", "QLD", "QQQ", "BIL")


def forwards(apps, schema_editor):
    TradingSignal = apps.get_model("trading", "TradingSignal")
    TradingSignal.objects.exclude(stock__ticker__in=V10_ASSETS).delete()


def backwards(apps, schema_editor):
    # Deleted legacy rows cannot be reconstructed; nothing to reverse.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0015_v10_sole_strategy"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
