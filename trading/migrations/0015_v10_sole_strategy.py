"""Make Strategy V10.1 the only selectable strategy.

The legacy choices (``v7``, ``v5``, ``mega``, ``short_alpha``) are gone, so any
row still holding one is migrated to ``v10`` before the field is altered.
"""

from django.db import migrations, models

LEGACY = ["v7", "v5", "mega", "short_alpha"]


def forwards(apps, schema_editor):
    SystemSettings = apps.get_model("trading", "SystemSettings")
    SystemSettings.objects.exclude(strategy="v10").update(strategy="v10")


def backwards(apps, schema_editor):
    SystemSettings = apps.get_model("trading", "SystemSettings")
    SystemSettings.objects.filter(strategy="v10").update(strategy="v7")


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0014_alter_systemsettings_strategy_strategyheartbeat"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
        migrations.AlterField(
            model_name="systemsettings",
            name="strategy",
            field=models.CharField(
                choices=[
                    ("v10", "Strategy V10.1 (Leveraged ETF Rotation)"),
                ],
                default="v10",
                help_text="The quantitative algorithm used for screening and signal generation. Must be 'v10'.",
                max_length=50,
            ),
        ),
    ]
