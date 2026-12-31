"""Account pairing rules for switching to an admin account."""

from .models import Account

ADMIN_ACCESS_GROUPS = ("Has_Admin", "Has_Admins")


def admin_switch_actors():
    """Return active regular accounts with permission to switch to admin."""
    return Account.objects.filter(is_active=True, is_superuser=False, groups__name__in=ADMIN_ACCESS_GROUPS).distinct()


def paired_admin_account(actor, accounts):
    """Resolve the actor's exact admin username among the supplied accounts."""
    username = f"admin_{actor.username}"
    target = accounts.filter(username=username, is_active=True, is_superuser=True).first()
    # Database collations can make an exact lookup case-insensitive.
    if target is not None and target.username == username:
        return target
    return None
