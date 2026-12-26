import django.db.models.deletion
from django.db import migrations, models

# netbox-branching: the analysis tables exist in main only. Run against a branch, these
# operations would reach main's tables through the search path.
fake_on_branch = True

# What the database does to a row of each analysis table when the plant it references goes.
ON_DELETE = {
    "fiberstrandpath": {"end_a_port": "SET NULL", "end_b_port": "SET NULL"},
    "fiberstrandpathhop": {"strand": "CASCADE", "cable": "CASCADE", "provider_circuit": "CASCADE"},
    "fiberstrandpathviacable": {"cable": "CASCADE", "front_port_a": "CASCADE", "front_port_b": "CASCADE"},
    "pathanomaly": {"strand": "CASCADE", "front_port": "CASCADE"},
    "pathanalysisqueue": {"device": "CASCADE"},
}


def _recreate_foreign_keys(apps, schema_editor, on_delete_clause):
    """Give each foreign key constraint of ON_DELETE the clause, keeping its name."""
    connection, quote = schema_editor.connection, schema_editor.quote_name
    for model_name, actions in ON_DELETE.items():
        model = apps.get_model("netbox_fms", model_name)
        table = model._meta.db_table
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, table)
        for field_name, action in actions.items():
            field = model._meta.get_field(field_name)
            target = (field.related_model._meta.db_table, field.target_field.column)
            for name, constraint in constraints.items():
                if constraint["foreign_key"] != target or constraint["columns"] != [field.column]:
                    continue
                schema_editor.execute(
                    f"ALTER TABLE {quote(table)} DROP CONSTRAINT {quote(name)}, "
                    f"ADD CONSTRAINT {quote(name)} FOREIGN KEY ({quote(field.column)}) "
                    f"REFERENCES {quote(target[0])} ({quote(target[1])}) "
                    f"{on_delete_clause(action)}DEFERRABLE INITIALLY DEFERRED"
                )


def cascade_in_database(apps, schema_editor):
    _recreate_foreign_keys(apps, schema_editor, lambda action: f"ON DELETE {action} ")


def cascade_in_django(apps, schema_editor):
    _recreate_foreign_keys(apps, schema_editor, lambda action: "")


class Migration(migrations.Migration):
    dependencies = [
        ("netbox_fms", "0044_route_change_authorization_change_logged"),
    ]

    operations = [
        migrations.AlterField(
            model_name="fiberstrandpath",
            name="end_a_port",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="fiber_path_ends_a",
                to="dcim.frontport",
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpath",
            name="end_b_port",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="fiber_path_ends_b",
                to="dcim.frontport",
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpathhop",
            name="cable",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="fiber_path_hops",
                to="dcim.cable",
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpathhop",
            name="provider_circuit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="fiber_path_hops",
                to="circuits.circuit",
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpathhop",
            name="strand",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="path_hops",
                to="netbox_fms.fiberstrand",
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpathviacable",
            name="cable",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.DO_NOTHING, related_name="fiber_path_vias", to="dcim.cable"
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpathviacable",
            name="front_port_a",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.DO_NOTHING, related_name="+", to="dcim.frontport"
            ),
        ),
        migrations.AlterField(
            model_name="fiberstrandpathviacable",
            name="front_port_b",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.DO_NOTHING, related_name="+", to="dcim.frontport"
            ),
        ),
        migrations.AlterField(
            model_name="pathanalysisqueue",
            name="device",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="fiber_path_analysis_queue",
                to="dcim.device",
            ),
        ),
        migrations.AlterField(
            model_name="pathanomaly",
            name="front_port",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="fiber_path_anomalies",
                to="dcim.frontport",
            ),
        ),
        migrations.AlterField(
            model_name="pathanomaly",
            name="strand",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="path_anomalies",
                to="netbox_fms.fiberstrand",
            ),
        ),
        migrations.RunPython(cascade_in_database, cascade_in_django),
    ]
