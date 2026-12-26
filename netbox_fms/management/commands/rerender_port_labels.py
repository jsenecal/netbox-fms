"""Re-render FMS-provisioned FrontPort and RearPort labels from the current templates.

Brownfield companion to the always-on cable post_save re-render: ports
provisioned before the label engine existed (or before a template change)
only pick up fresh labels when their cable happens to be saved. This command
walks every FiberCable and applies the same rendering path in one pass.

Labels carry no uniqueness constraint, so unlike port names there is no
collision to guard against before writing.
"""

from netbox_fms import naming
from netbox_fms.branching_compat import atomic
from netbox_fms.bulk import write_port_field
from netbox_fms.signals import _label_changes, _render_cable_port_labels

from ._fibercable_walk import FiberCableWalkCommand


class Command(FiberCableWalkCommand):
    help = "Re-render FMS-provisioned FrontPort and RearPort labels from the current label templates."

    def _process_cable(self, fc, dry_run):
        try:
            changes = _label_changes(_render_cable_port_labels(fc))
        except naming.NamingError as exc:
            self.stderr.write(f"{fc}: label template failed: {exc}")
            return
        for port, label in changes:
            self.stdout.write(f"{type(port).__name__} {port.pk}: label {port.label!r} -> {label!r}")
        if changes and not dry_run:
            with atomic():
                write_port_field(changes, "label")
