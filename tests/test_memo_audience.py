"""메모 읽기 범위(설계 2026-12-09-memo-audience). 이름은 모두 가상."""
from datetime import date

import pytest
from django.core.exceptions import PermissionDenied

from duty.errors import DutyError
from duty.models import Department, Memo, User
from duty.services import memos

D = date(2026, 12, 9)  # 수요일


@pytest.fixture
def people(make_member, admin_user, it_board, ops_board):
    """MEMS(IT) 개발자·직원, 다른 IT 부서 개발자, 운영팀 사람, 부서가 다른(MEMS 아님) IT 관리자, 슈퍼유저."""
    other_it = make_member("다른부서", dept="TMCH")  # IT 의 다른 부서(conftest DEPTS: MEMS·TMCH·MD·UI)
    p = {
        "dev": make_member("개발가", user=True),                       # MEMS, 개발자
        "staff": make_member("직원나", type="직원", user=True),          # MEMS, 직원
        "other": other_it,                                            # IT 다른 부서, 개발자
        "ops": User.objects.create_user("OPS001", password="unused-Pw-123", name="운영다",
                                        department=Department.objects.get(code="OPS"), type="직원"),  # 운영팀(남의 근무표)
        "admin": admin_user,                                          # IT 관리자, 부서 없음
        "boss": User.objects.create_superuser("boss", password="unused-Pw-123", name="가상슈퍼"),
    }
    return p


def _mk(admin, board, audience="all", depts=(), types=(), scope="day", text="글"):
    m, _ = memos.create(admin, board, scope, D, text, audience=audience, depts=depts, types=types)
    return m


@pytest.mark.parametrize("who,expect", [
    ("dev", True), ("staff", True), ("other", True), ("ops", True), ("admin", True), ("boss", True)])
def test_all_is_public(people, it_board, who, expect):
    m = _mk(people["admin"], it_board)
    assert memos.can_read(people[who], m) is expect


@pytest.mark.parametrize("who,expect", [
    ("dev", False), ("staff", False), ("ops", False), ("admin", True), ("boss", True)])
def test_admins_only(people, it_board, who, expect):
    m = _mk(people["admin"], it_board, "admins")
    assert memos.can_read(people[who], m) is expect


@pytest.mark.parametrize("who,expect", [
    ("dev", True), ("staff", False), ("other", False), ("ops", False), ("boss", True)])
def test_pick_dept_and_type(people, it_board, who, expect):
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    assert memos.can_read(people[who], m) is expect


def test_pick_hides_from_admin_not_matching_but_author_reads(people, it_board):
    other_admin = people["dev"]
    other_admin.groups.add(it_board.admin_group)  # MEMS 개발자 관리자
    m = _mk(other_admin, it_board, "pick", depts=["MEMS"], types=["직원"])  # 자기는 개발자라 범위 밖
    assert memos.can_read(other_admin, m)  # 쓴 사람은 늘 읽는다
    assert not memos.can_read(people["admin"], m)  # 부서 없는 관리자는 범위 밖
    assert not memos.can_edit(people["admin"], m)
    assert memos.can_read(people["boss"], m) and not memos.can_edit(people["boss"], m)  # 슈퍼유저는 읽기만(관리 그룹 밖)


def test_inactive_reads_nothing(people, it_board):
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    User.objects.filter(pk=people["dev"].pk).update(is_active=False)
    people["dev"].refresh_from_db()
    assert not memos.can_read(people["dev"], m)


def test_pick_requires_same_board(people, it_board, ops_board):
    """부서가 다른 근무표로 옮겨졌으면 못 읽는다(부서 id 만 보지 않는다)."""
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    dept = people["dev"].department
    type(dept).objects.filter(pk=dept.pk).update(board=ops_board)
    people["dev"].refresh_from_db()
    assert not memos.can_read(people["dev"], m)


def test_for_range_filters_and_lists(people, it_board):
    a = _mk(people["admin"], it_board, text="공개")
    b = _mk(people["admin"], it_board, "admins", text="관리자")
    nw, _ = memos.create(people["admin"], it_board, "day", D, "행사", no_work=True)
    got = memos.for_range(it_board, D, D, people["staff"])["day"][D]
    assert got == [a]  # 근무 없음은 for_range 에 없다
    assert memos.for_range(it_board, D, D, people["admin"])["day"][D] == [a, b]
    assert memos.no_work_memos(it_board, D, D) == {D: nw}
    with pytest.raises(ValueError):
        memos.for_range(it_board, D, D, None)


def test_no_work_rules(people, it_board):
    with pytest.raises(DutyError, match="근무 없음은 전체 공개"):
        memos.create(people["admin"], it_board, "day", D, "x", no_work=True, audience="admins")
    memos.create(people["admin"], it_board, "day", D, "행사", no_work=True)
    with pytest.raises(DutyError, match="이미 근무 없음 메모"):
        memos.create(people["admin"], it_board, "day", D, "또", no_work=True)
    m = _mk(people["admin"], it_board, "admins", text="비공개")
    with pytest.raises(DutyError, match="근무 없음은 전체 공개"):  # 범위 있는 메모에 켜면 조용히 공개하지 않고 막는다
        memos.update(people["admin"], it_board, "day", D, m.pk, "비공개", no_work=True, audience="admins")
    Memo.objects.filter(no_work=True).delete()
    with pytest.raises(DutyError, match="범위를 정한 메모에는 근무 없음"):  # 범위를 all 로 바꿔 보내도
        memos.update(people["admin"], it_board, "day", D, m.pk, "비공개", no_work=True, audience="all")
    assert Memo.objects.get(pk=m.pk).audience == "admins"


@pytest.mark.parametrize("want,kinds", [([], ["개발자"]), (["MEMS"], []), (["OPS"], ["개발자"]), (["MEMS"], ["사장"])])
def test_pick_validation(people, it_board, want, kinds):  # 인자 이름이 depts 픽스처와 겹치지 않게
    with pytest.raises(DutyError, match="읽을 부서와 구분"):
        memos.create(people["admin"], it_board, "day", D, "x", audience="pick", depts=want, types=kinds)


def test_editable_scopes_memo_id(people, it_board, ops_board):
    m = _mk(people["admin"], it_board)
    with pytest.raises(PermissionDenied):
        memos.editable(people["admin"], it_board, "day", date(2026, 12, 10), m.pk)  # 다른 날짜
    with pytest.raises(PermissionDenied):
        memos.editable(people["admin"], it_board, "week", D, m.pk)  # 다른 범위
    for bad in ("abc", "²", "9" * 40, "", None):
        with pytest.raises(PermissionDenied):
            memos.editable(people["admin"], it_board, "day", D, bad)
    hidden = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    Memo.objects.filter(pk=hidden.pk).update(created_by=None)  # 쓴 사람 예외를 없애 관리자(부서 없음)가 못 읽게
    with pytest.raises(PermissionDenied):
        memos.delete(people["admin"], it_board, "day", D, hidden.pk)  # 못 읽는 메모는 못 지운다


def test_update_and_delete_touch_only_that_memo(people, it_board):
    a, b = _mk(people["admin"], it_board, text="하나"), _mk(people["admin"], it_board, text="둘")
    memos.update(people["admin"], it_board, "day", D, a.pk, "하나 고침")
    assert Memo.objects.get(pk=b.pk).text == "둘"
    m, n = memos.update(people["admin"], it_board, "day", D, a.pk, "  ")  # 빈 글 = 그 메모만 지움
    assert m is None and n == 0 and list(Memo.objects.values_list("pk", flat=True)) == [b.pk]
    memos.delete(people["admin"], it_board, "day", D, b.pk)
    assert not Memo.objects.exists()
    with pytest.raises(DutyError, match="메모 내용을 쓰세요"):
        memos.create(people["admin"], it_board, "day", D, "")


def test_created_by_kept_on_update(people, it_board):
    other_admin = people["dev"]
    other_admin.groups.add(it_board.admin_group)
    m = _mk(people["admin"], it_board)
    memos.update(other_admin, it_board, "day", D, m.pk, "고침")
    m.refresh_from_db()
    assert m.created_by == people["admin"] and m.edited_by == other_admin


def test_deleting_department_closes_pick(people, it_board, depts):
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    m.depts.clear()  # 부서 삭제와 같은 효과(연결이 사라진다)
    assert not memos.can_read(people["dev"], Memo.objects.get(pk=m.pk))
