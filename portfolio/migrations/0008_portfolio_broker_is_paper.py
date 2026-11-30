from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio", "0007_position_is_long_term"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfolio",
            name="broker_is_paper",
            field=models.BooleanField(blank=True, null=True),
        ),
    ]
