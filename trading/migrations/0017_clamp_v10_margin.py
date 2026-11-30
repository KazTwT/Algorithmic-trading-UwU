"""Clamp the portfolio margin ceiling to V10.1's 1.0x cash policy."""

from decimal import Decimal

from django.db import migrations, models


def clamp_margin(apps, schema_editor):
    SystemSettings = apps.get_model("trading", "SystemSettings")
    SystemSettings.objects.filter(
        max_portfolio_margin_ratio__gt=Decimal("1.00")
    ).update(max_portfolio_margin_ratio=Decimal("1.00"))


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0016_purge_legacy_signals"),
    ]

    operations = [
        migrations.RunPython(clamp_margin, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="systemsettings",
            name="max_portfolio_margin_ratio",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("1.00"),
                help_text="Maximum allowable portfolio leverage / margin ceiling (e.g. 1.50 = 150% of equity). V10.1 is enforced at 1.00.",
                max_digits=4,
            ),
        ),
    ]
