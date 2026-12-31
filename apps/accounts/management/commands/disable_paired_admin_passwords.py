"""Disable local passwords for accounts reachable through an admin switch."""

from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.admin_pairing import admin_switch_actors, paired_admin_account
from accounts.models import Account


class Command(BaseCommand):
    help = "Preview password removal for paired admin accounts. Pass --apply after verifying the Entra switch."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Replace the stored password hashes with unusable passwords. This invalidates existing admin sessions.",
        )

    def handle(self, *args, **options):
        apply = options["apply"]
        changes = []
        skipped = 0

        with transaction.atomic():
            targets = Account.objects.select_for_update() if apply else Account.objects.all()
            for actor in admin_switch_actors().order_by("username"):
                target = paired_admin_account(actor, targets)
                if target is None:
                    continue
                if not target.has_usable_password():
                    skipped += 1
                    continue
                if apply:
                    target.set_unusable_password()
                    target.save(update_fields=["password"])
                changes.append(f"{actor.username} -> {target.username}")

        action = "Disabled password" if apply else "Would disable password"
        for pair in changes:
            self.stdout.write(f"{action}: {pair}")
        self.stdout.write(f"{action} for {len(changes)} paired admin account(s). {skipped} already unusable.")
        if not apply:
            self.stdout.write("Dry run. Pass --apply to disable these passwords.")
