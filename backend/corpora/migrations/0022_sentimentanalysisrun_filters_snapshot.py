from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("corpora", "0021_delete_annotation_models"),
    ]

    operations = [
        migrations.AddField(
            model_name="sentimentanalysisrun",
            name="filters_snapshot",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
