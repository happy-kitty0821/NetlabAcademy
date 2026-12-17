"""
manage.py encrypt_saved_keys [--dry-run]

Encrypts the keys and password hashes in labs and assignments saved before
they were encrypted (apps.labs.services.saved_keys).  A lab is also sealed
the next time it is stopped or saved; this covers the ones nobody opens.
Safe to run again: what is already encrypted stays as it is.  The labs'
"last changed" times don't move.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.labs.services import saved_keys


class Command(BaseCommand):
    help = "Encrypt the device keys and password hashes in labs and assignments saved earlier."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only count them; change nothing.")

    def handle(self, *args, **options):
        from apps.courses.models import Assignment
        from apps.labs.models import Lab

        verb = "would be encrypted" if options["dry_run"] else "encrypted"
        for model, field, what in ((Lab, "topology", "labs"), (Assignment, "starter_topology", "assignments")):
            changed = 0
            for pk in list(model.objects.values_list("pk", flat=True)):
                with transaction.atomic():
                    canvas = (model.objects.select_for_update().filter(pk=pk)
                              .values_list(field, flat=True).first())
                    sealed = saved_keys.seal_canvas(canvas)
                    if sealed == canvas:
                        continue
                    changed += 1
                    if not options["dry_run"]:
                        model.objects.filter(pk=pk).update(**{field: sealed})
            self.stdout.write(f"{changed} {what} {verb}.")
