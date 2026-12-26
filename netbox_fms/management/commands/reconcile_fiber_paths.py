"""Rebuild the stored fiber paths from the plant, synchronously."""

from django.core.management.base import BaseCommand, CommandError

from netbox_fms.branching_compat import atomic
from netbox_fms.jobs import analysis_request
from netbox_fms.path_analysis import run_reconcile, try_analysis_lock


class Command(BaseCommand):
    help = (
        "Analyze the whole fiber plant and rebuild the stored fiber paths and their via-cable index. "
        "Run it after an upgrade that adds either, once the services are restarted: a worker left running "
        "during migrate reconciles with the old code and fills neither."
    )

    def handle(self, *args, **options):
        with analysis_request(), atomic():
            if not try_analysis_lock():
                raise CommandError("Another fiber path analysis is running; try again later.")
            stats = run_reconcile()
        self.stdout.write(f"Reconciled fiber paths: {stats.summary()}")
