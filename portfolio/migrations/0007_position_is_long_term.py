from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio", "0006_equitysnapshot_tradefill"),
    ]

    operations = [
        migrations.AddField(
            model_name="position",
            name="is_long_term",
            field=models.BooleanField(default=False),
        ),
    ]
