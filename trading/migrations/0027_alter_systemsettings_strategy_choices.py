from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0026_alter_systemsettings_strategy_choices"),
    ]

    operations = [
        migrations.AlterField(
            model_name="systemsettings",
            name="strategy",
            field=models.CharField(
                choices=[
                    ("v10", "Strategy V10.1 (Leveraged ETF Rotation)"),
                    ("v8", "Strategy V8 (Cross-Sectional Momentum)"),
                ],
                default="v10",
                help_text="Active engine: 'v10' (leveraged ETF rotation) or 'v8' (cross-sectional momentum).",
                max_length=50,
            ),
        ),
    ]
