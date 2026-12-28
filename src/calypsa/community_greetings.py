"""Safe placeholder rendering for configurable community greetings."""
from __future__ import annotations

import re
from typing import Any


def render_greeting_template(template: str, member: Any, *, allow_member_mention: bool = True) -> str:
    """Expand supported member/server placeholders without evaluating expressions."""
    guild = member.guild
    created_at = getattr(member, "created_at", None)
    values = {
        "user": str(getattr(member, "display_name", member)),
        "mention": str(getattr(member, "mention", "")) if allow_member_mention else "",
        "username": str(getattr(member, "name", member)),
        "display_name": str(getattr(member, "display_name", member)),
        "server": str(getattr(guild, "name", "this server")),
        "member_count": str(getattr(guild, "member_count", None) or 0),
        "user_id": str(getattr(member, "id", "")),
        "server_id": str(getattr(guild, "id", "")),
        "account_created": created_at.strftime("%Y-%m-%d") if created_at is not None else "",
    }
    # One substitution pass prevents user-controlled names from being
    # interpreted a second time as template placeholders.
    return re.sub(
        r"\{([a-z_]+)\}",
        lambda match: values.get(match.group(1), match.group(0)),
        template,
    )
