from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from yuxi.modules.agents.services import managed_usage

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]


def receipt(ident, subject, *, subject_kind="managed", end_user_id=None, app_id=None):
    usage = {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3}
    return SimpleNamespace(
        id=ident,
        revision=1,
        subject_kind=subject_kind,
        end_user_id=end_user_id,
        app_id=app_id,
        subject=subject,
        thread_id="t",
        run_id="r",
        operation_id="o",
        purpose=None,
        usage=usage,
        agent="a",
    )


async def test_invalid_subject_is_marked_instead_of_failing_the_page():
    db = AsyncMock()
    db.execute.return_value = [receipt(1, "27:studio"), receipt(2, "broken"), receipt(3, "28:creation")]

    page = await managed_usage.tenant_usage_page(db, "21")

    entries = page["data"]
    assert [entry["id"] for entry in entries] == [1, 2, 3]
    assert entries[0]["employee"] == 27 and "invalid" not in entries[0]
    assert entries[1]["invalid"] and entries[1]["employee"] is None and entries[1]["space"] is None
    assert entries[2]["space"] == "creation" and entries[2]["usage"]["total_tokens"] == 3


async def test_app_end_user_subject_maps_app_and_employee():
    db = AsyncMock()
    db.execute.return_value = [
        receipt(4, None, subject_kind="app_end_user", end_user_id="tenant-21-employee-41", app_id="team-a"),
        receipt(5, None, subject_kind="app_end_user", end_user_id="__default__", app_id="team-a"),
        receipt(6, None, subject_kind="app_end_user", end_user_id="tenant-22-employee-41", app_id="team-a"),
        receipt(7, None, subject_kind="app_end_user", end_user_id="tenant-21-employee-0", app_id="team-a"),
    ]

    page = await managed_usage.tenant_usage_page(db, "21")

    entries = page["data"]
    assert entries[0]["employee"] == 41 and entries[0]["space"] == "team-a" and "invalid" not in entries[0]
    for entry in entries[1:]:
        assert entry["invalid"] and entry["employee"] is None and entry["space"] is None
