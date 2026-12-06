import copy

import pytest

from app.domain.notifications import select_notification_recipient_ids


def test_selects_buyers_assigned_to_the_milestone_and_deduplicates_user_ids():
    members = [
        {
            "userId": "buyer-user-001",
            "side": "BUYER",
            "duty": "EXECUTOR",
            "milestones": [1],
        },
        {
            "userId": "buyer-user-001",
            "side": "BUYER",
            "duty": "APPROVER",
            "milestones": [1, 2],
        },
        {
            "userId": "buyer-user-002",
            "side": "BUYER",
            "milestones": [2],
        },
        {
            "userId": "supplier-user-001",
            "side": "SUPPLIER",
            "milestones": [1],
        },
        {
            "userId": "buyer-user-003",
            "side": "BUYER",
            "milestones": None,
        },
        {
            "userId": "buyer-user-004",
            "side": "BUYER",
            "milestones": [],
        },
    ]
    original_members = copy.deepcopy(members)

    recipients = select_notification_recipient_ids(members, 1)

    assert recipients == ["buyer-user-001"]
    assert members == original_members


def test_missing_snapshot_or_empty_members_produces_no_recipients():
    assert select_notification_recipient_ids(None, 1) == []
    assert select_notification_recipient_ids([], 1) == []


@pytest.mark.parametrize(
    ("members", "sequence"),
    [
        ("not-a-list", 1),
        ([None], 1),
        ([{"userId": "u1", "side": "BUYER"}], 1),
        ([{"userId": " ", "side": "BUYER", "milestones": [1]}], 1),
        ([{"userId": "u1", "side": "OTHER", "milestones": [1]}], 1),
        ([{"userId": "u1", "side": [], "milestones": [1]}], 1),
        ([{"userId": "u1", "side": "BUYER", "milestones": [True]}], 1),
        ([{"userId": "u1", "side": "BUYER", "milestones": "1"}], 1),
        ([], True),
    ],
)
def test_rejects_malformed_member_metadata(members, sequence):
    with pytest.raises(ValueError):
        select_notification_recipient_ids(members, sequence)
