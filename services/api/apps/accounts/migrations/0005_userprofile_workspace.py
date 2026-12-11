from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0004_platform_settings'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='workspace',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
