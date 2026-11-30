"""Restore automation after the old permanent manual-liquidation pause.

The previous implementation disabled ``auto_trading_enabled`` forever after a
manual liquidation.  The new implementation uses a short cooldown timestamp, so
re-enable it once for settings rows that were left off by that old path.
"""

from django.db import migrations


def restore_automation(apps, schema_editor):
    SystemSettings = apps.get_model("trading", "SystemSettings")
    AutomationLog = apps.get_model("trading", "AutomationLog")
    latest = (
        AutomationLog.objects.filter(details__contains="[MANUAL OVERRIDE]")
        .order_by("-timestamp")
        .first()
    )
    if latest is None:
        return
    settings = SystemSettings.objects.first()
    if settings is None or settings.auto_trading_enabled:
        return
    settings.auto_trading_enabled = True
    settings.manual_liquidation_at = latest.timestamp
    settings.save(update_fields=["auto_trading_enabled", "manual_liquidation_at"])


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0019_manual_liquidation_cooldown"),
    ]

    operations = [
        migrations.RunPython(restore_automation, migrations.RunPython.noop),
    ]
