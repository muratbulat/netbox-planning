"""Setting a user preference in tests without leaking it into other users."""

import copy


def set_preference(user, path, value):
    """``user.config.set(path, value, commit=True)`` on a private copy of the user's preferences.

    NetBox 4.7.0 to 4.7.2 give a user created in this process the shared ``DEFAULT_USER_PREFERENCES``
    dict itself (fixed in 4.7.3, netbox-community/netbox 3a129b9b3), so a plain ``config.set`` would
    change the defaults of every user created after it, for the rest of the test run.
    """
    config = user.config
    config.data = copy.deepcopy(config.data)
    config.set(path, value, commit=True)
