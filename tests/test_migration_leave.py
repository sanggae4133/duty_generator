"""0034: 휴가가 있으면 되돌리지 않는다(되돌리기는 백업 복원으로만). 이름은 모두 가상."""
from datetime import date, datetime, timezone

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("duty", "0033_feedback")]
AFTER = [("duty", "0034_leave")]


def _migrate(target):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(target)
    return executor.loader.project_state(target).apps


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reverse_refuses_when_leaves_exist():
    apps = _migrate(AFTER)
    User, Leave = apps.get_model("duty", "User"), apps.get_model("duty", "Leave")
    u = User.objects.create(username="zz001", name="가상휴가")
    Leave.objects.create(user=u, kind="휴가", start=date(2026, 12, 14), end=date(2026, 12, 14), created_by=u,
                         created_at=datetime(2026, 12, 11, tzinfo=timezone.utc))
    with pytest.raises(RuntimeError, match="백업"):
        _migrate(BEFORE)
    assert apps.get_model("duty", "Leave").objects.count() == 1
    Leave.objects.all().delete()
    _migrate(BEFORE)  # 휴가가 없으면 되돌린다
    _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
