"""Do not re-enable live trading from a historical manual-liquidation log.

An earlier revision of this migration inferred that any ``[MANUAL OVERRIDE]``
liquidation log meant the old permanent-pause path had disabled auto-trading,
and silently flipped ``auto_trading_enabled`` back on.  That evidence cannot
distinguish an automatic pause from an operator who had deliberately switched
trading off (and then liquidated positions, or switched it off again after the
liquidation).  Turning live order submission back on is never a safe guess, so
this data migration is intentionally a no-op: the operator re-enables trading
explicitly in Settings.
"""

from django.db import migrations


def restore_automation(apps, schema_editor):
    """Intentionally do nothing; keep auto-trading exactly as the operator left it."""


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0019_manual_liquidation_cooldown"),
    ]

    operations = [
        migrations.RunPython(restore_automation, migrations.RunPython.noop),
    ]
