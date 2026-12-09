import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dcim', '0226_modulebay_rebuild_tree'),
        ('netbox_fms', '0042_fiberfault_located_at_device'),
    ]

    operations = [
        migrations.CreateModel(
            name='FiberStrandPathViaCable',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ('cable', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='fiber_path_vias', to='dcim.cable')),
                ('front_port_a', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='dcim.frontport')),
                ('front_port_b', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='dcim.frontport')),
                ('path', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='via_cables', to='netbox_fms.fiberstrandpath')),
            ],
            options={
                'ordering': ('path', 'pk'),
                'constraints': [models.UniqueConstraint(fields=('path', 'cable', 'front_port_a', 'front_port_b'), name='fiberstrandpathviacable_unique_leg')],
            },
        ),
    ]
