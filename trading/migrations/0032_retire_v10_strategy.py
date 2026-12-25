"""Retire Strategy V10.1: V8 is the only selectable engine.

The data step rewrites any surviving ``strategy='v10'`` row to ``v8`` so a
stale settings row can never re-arm the retired engine.  It is reversible: the
reverse step is a no-op because the original value is not recoverable and the
retired engine no longer exists to run it.
"""

from django.db import migrations, models


def retire_v10(apps, schema_editor):
    SystemSettings = apps.get_model("trading", "SystemSettings")
    SystemSettings.objects.exclude(strategy="v8").update(strategy="v8")


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0031_systemsettings_v8_last_rebalance_session"),
    ]

    operations = [
        migrations.AlterField(
            model_name="systemsettings",
            name="strategy",
            field=models.CharField(
                choices=[("v8", "Strategy V8 (Cross-Sectional Momentum)")],
                default="v8",
                help_text="Active engine. V8 (cross-sectional momentum) is the only selectable strategy.",
                max_length=50,
            ),
        ),
        migrations.RunPython(retire_v10, noop),
    ]
