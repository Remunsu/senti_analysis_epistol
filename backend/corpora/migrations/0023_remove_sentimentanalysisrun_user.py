from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("corpora", "0022_sentimentanalysisrun_filters_snapshot"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="sentimentanalysisrun",
            name="user",
        ),
    ]
