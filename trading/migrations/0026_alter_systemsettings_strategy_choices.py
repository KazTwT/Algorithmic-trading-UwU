from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0025_alter_automationlog_action"),
    ]

    operations = [
        migrations.AlterField(
            model_name="systemsettings",
            name="strategy",
            field=models.CharField(
                choices=[
                    ("v10", "Strategy V10.1 (Leveraged ETF Rotation)"),
                    ("v11", "Strategy V11 (Breadth + Downside Envelope)"),
                ],
                default="v10",
                help_text="Active engine: 'v10' (in-app daemon) or 'v11' (09:25 ET cloud paper cycle).",
                max_length=50,
            ),
        ),
    ]
