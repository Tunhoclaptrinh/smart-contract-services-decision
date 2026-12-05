"""Select notification recipients from Execution member metadata."""


def select_notification_recipient_ids(
    members: list[dict] | None,
    milestone_sequence: int,
) -> list[str]:
    """Return distinct buyer user IDs assigned to one milestone sequence."""
    if type(milestone_sequence) is not int or milestone_sequence < 1:
        raise ValueError("Milestone sequence must be a positive integer")
    if members is None:
        return []
    if not isinstance(members, list):
        raise ValueError("Notification members must be a list")

    recipient_ids: list[str] = []
    seen: set[str] = set()
    for member in members:
        if not isinstance(member, dict):
            raise ValueError("Notification member must be an object")
        if "userId" not in member or "side" not in member or "milestones" not in member:
            raise ValueError("Notification member is missing a required field")

        user_id = member["userId"]
        side = member["side"]
        assigned_sequences = member["milestones"]
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("Notification member userId must be a non-empty string")
        if not isinstance(side, str) or side not in {"BUYER", "SUPPLIER"}:
            raise ValueError("Notification member side is invalid")
        if assigned_sequences is None:
            continue
        if not isinstance(assigned_sequences, list) or any(
            type(sequence) is not int or sequence < 1 for sequence in assigned_sequences
        ):
            raise ValueError("Notification member milestones must be positive sequences or null")

        if side != "BUYER" or milestone_sequence not in assigned_sequences:
            continue
        if user_id not in seen:
            seen.add(user_id)
            recipient_ids.append(user_id)

    return recipient_ids
