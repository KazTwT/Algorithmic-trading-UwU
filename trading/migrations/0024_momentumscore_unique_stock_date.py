from django.db import migrations, models
from django.db.models import Count


def dedupe_momentum_scores(apps, schema_editor):
    MomentumScore = apps.get_model("trading", "MomentumScore")
    duplicates = (
        MomentumScore.objects.values("stock_id", "calculation_date")
        .annotate(row_count=Count("id"))
        .filter(row_count__gt=1)
    )
    for duplicate in list(duplicates):
        rows = MomentumScore.objects.filter(
            stock_id=duplicate["stock_id"],
            calculation_date=duplicate["calculation_date"],
        ).order_by("-created_at", "-id")
        keep_id = rows.values_list("id", flat=True).first()
        if keep_id is not None:
            rows.exclude(id=keep_id).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("trading", "0023_overnight_guarded_entries"),
    ]

    operations = [
        migrations.RunPython(dedupe_momentum_scores, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="momentumscore",
            constraint=models.UniqueConstraint(
                fields=("stock", "calculation_date"),
                name="uniq_momentum_stock_date",
            ),
        ),
    ]
