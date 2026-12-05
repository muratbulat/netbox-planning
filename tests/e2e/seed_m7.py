# M7 e-mail fixtures (tests/e2e/e2e_mail.py). Executed by seed.py in its namespace: re-runnable, synthetic data only,
# isolated e2e database only. Owner: QA agent.
# ruff: noqa: F821 (the names come from seed.py, which runs this file in its own namespace)
#
# Users (all addresses end in .invalid, which can never be delivered; no sessions are needed):
#   e2e-mail-en    mail-en@example.invalid, English, may view "Ops" tasks.
#   e2e-mail-tr    mail-tr@example.invalid, Turkish, may view "Ops" tasks.
#   e2e-mail-off   mail-off@example.invalid, opted out of the assignment e-mail (bell stays).
#   e2e-mail-none  no e-mail address.
#   e2e-mail-blind mail-blind@example.invalid, may view nothing of the plugin.
from extras.models import Notification

from netbox_planning.models import NotificationReceipt

Task.objects.filter(title__startswith="M7 ").delete()
_m7_names = ("e2e-mail-en", "e2e-mail-tr", "e2e-mail-off", "e2e-mail-none", "e2e-mail-blind")
m7_users = {n: make_user(n) for n in _m7_names}
NotificationReceipt.objects.filter(user__in=m7_users.values()).delete()
Notification.objects.filter(user__in=m7_users.values()).delete()
for _name, _address in zip(_m7_names, ("mail-en", "mail-tr", "mail-off", "", "mail-blind"), strict=True):
    _user = m7_users[_name]
    _user.email = f"{_address}@example.invalid" if _address else ""
    _user.save()
    _user.config.data = {}
    _user.config.save()
m7_users["e2e-mail-tr"].config.set("locale.language", "tr", commit=True)
m7_users["e2e-mail-off"].config.set("plugins.netbox_planning.email_assigned", "off", commit=True)
for _name in _m7_names[:4]:
    board_perms(
        m7_users[_name],
        _name.replace("e2e-", ""),
        "ops",
        ["view"],
        {"board__slug": "ops"},
        {"task__board__slug": "ops"},
    )
