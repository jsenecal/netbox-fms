from django.db import migrations, models

# netbox-branching: a branch provisioned earlier holds no copy of this table, so running the
# operations there would reach main's through the search path and fail on the existing column.
fake_on_branch = True


class Migration(migrations.Migration):
    dependencies = [
        ("netbox_fms", "0043_fiberstrandpathviacable"),
    ]

    operations = [
        migrations.AddField(
            model_name="routechangeauthorization",
            name="last_updated",
            field=models.DateTimeField(auto_now=True, null=True),
        ),
        migrations.AlterField(
            model_name="routechangeauthorization",
            name="created",
            field=models.DateTimeField(auto_now_add=True, null=True),
        ),
    ]
