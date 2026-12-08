"""Database package (M4).  Everything the other modules need is re-exported here:

    from database import validate_token, store_message, get_messages_after, ...
"""
from database.database import (  # noqa: F401
    DuplicateUserError,
    ExistingRecord,
    GroupRecord,
    MessageRecord,
    UnknownGroupError,
    UnknownUserError,
    UserRecord,
    configure,
    get_user_by_id,
    get_user_by_username,
    init_db,
    list_users,
    register_user,
    utc_now_iso,
    validate_token,
)
from database.groups import (  # noqa: F401
    create_group,
    get_group,
    get_group_member_names,
    get_group_members,
    is_member,
    join_group,
    list_groups,
)
from database.message_history import (  # noqa: F401
    get_group_history,
    get_history,
    get_message_by_msg_id,
    get_messages_after,
    store_message,
)
