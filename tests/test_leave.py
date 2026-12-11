"""휴가(설계 2026-12-11-leave): 모델 제약, 순수 판정(leave_off·Day·gaps), 서비스(create·delete·month·by_name),
근무표 읽기(published_days) 반영. 이름은 모두 가상."""
from datetime import date, datetime, time, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from duty.errors import DutyError
from duty.models import Board, Commute, Department, DutyAssignment, Leave, Period
from duty.services import boards, leaves
from duty.services.roster import published_days
from duty.shifts import Cell, Day, gaps, leave_off, weekdays

S = Period.Status
D = date(2026, 11, 10)  # 화
TODAY = date(2026, 11, 9)  # 월
NOW = timezone.make_aware(datetime(2026, 11, 9, 9, 0))
T = time


def _bad(fn):
    with pytest.raises(IntegrityError), transaction.atomic():
        fn()


def _leave(user, start, end=None, st=None, et=None, kind="휴가", note=""):
    return Leave.objects.create(user=user, kind=kind, start=start, end=end or start, start_time=st, end_time=et,
                                note=note, created_by=user, created_at=NOW)


# ── 모델 제약 ──

def test_model_constraints(make_member):
    a = make_member("가상가")
    _bad(lambda: _leave(a, D, D - timedelta(days=1)))  # 끝 < 시작
    _bad(lambda: _leave(a, D, st=T(9)))  # 시각 하나만
    _bad(lambda: _leave(a, D, st=T(13), et=T(9)))  # 시작 >= 끝
    _bad(lambda: _leave(a, D, st=T(9), et=T(9)))
    _bad(lambda: _leave(a, D, D + timedelta(days=1), st=T(9), et=T(13)))  # 시간 휴가 여러 날
    _bad(lambda: _leave(a, D, kind="병가"))
    _leave(a, D, st=T(9), et=T(13))
    _leave(a, D + timedelta(days=1), D + timedelta(days=3))


# ── 순수 판정 ──

def test_leave_off_boundaries():
    slot = (T(8, 30), T(9, 30))
    assert not leave_off((T(7), T(8, 30)), slot, False)  # 휴가 끝 = 칸 시작: 안 겹침
    assert not leave_off((T(9, 30), T(13)), slot, False)  # 휴가 시작 = 칸 끝
    assert leave_off((T(9), T(13)), slot, False)  # 일부 겹침
    shift = (T(8), T(17))
    assert not leave_off((T(9), T(13)), shift, True)  # 근무조는 일부 겹침이면 근무
    assert leave_off((T(8), T(17)), shift, True)  # 전체 덮음
    assert leave_off((T(7), T(18)), shift, True)


def _day(members, reasons=None, off=(), notes=None):
    cells = {c: Cell(list(ns), [], False) for c, ns in members.items()}
    return Day(D, 1, cells, members, {}, reasons or {}, set(off), notes or {})


def test_day_positional_construction_unchanged():
    day = Day(D, 1, {}, {}, {})
    assert day.off == set() and day.notes == {} and day.reasons == {}
    day = Day(D, 1, {}, {}, {}, {("normal", "가"): "출장"})
    assert day.away("normal", "가") and day.label("slot0", "가") == "출장"


def test_day_away_and_label():
    day = _day({"normal": ["가", "나"], "slot0": ["나"]}, reasons={("normal", "가"): "출장"},
               off={("slot0", "나")}, notes={"가": "휴가", "나": "휴가 09:00~13:00"})
    assert day.away("slot0", "가")  # 출근표 사유는 그날 모든 칸
    assert day.label("normal", "가") == "출장"  # 출근표 사유가 이긴다
    assert day.away("slot0", "나") and not day.away("normal", "나")
    assert day.label("normal", "나") == "휴가 09:00~13:00"
    assert day.reason("normal", "나") == "" and not day.excused("나")  # reason·excused 는 출근표 사유만


def test_gaps():
    assert gaps(_day({"slot0": ["가"], "lunch": ["나", "다"]}, off={("lunch", "나")})) == []  # 점심 하나만 빠짐
    assert gaps(_day({"slot0": ["가"], "lunch": ["나", "다"]}, off={("lunch", "나"), ("lunch", "다")})) == ["lunch"]
    assert gaps(_day({"slot0": ["가"], "slot1": ["나"]}, off={("slot1", "나")})) == ["slot1"]
    assert gaps(_day({"normal": ["가"], "slot0": ["가"]}, reasons={("normal", "가"): "휴가"})) == ["slot0"]  # 출근표 사유도
    assert gaps(_day({"normal": ["가"], "slot0": [], "lunch": []}, off={("normal", "가")})) == []  # 근무조·빈 칸은 공백 아님


# ── create·delete ──

@pytest.fixture
def ppl(make_member, fixed_today, it_board):
    fixed_today(TODAY)
    return make_member("가상가"), make_member("가상나")


def _create(by, user, start=D, end=None, st=None, et=None, kind="휴가", note=""):
    return leaves.create(by, user, kind, start, end or start, st, et, note, NOW)


def test_create_self(ppl):
    a, _ = ppl
    x = _create(a, a, note="  가족 행사 ")
    assert (x.user, x.created_by, x.created_at, x.notice_pending, x.note) == (a, a, NOW, True, "가족 행사")
    _create(a, a, TODAY)  # 오늘 시작은 본인도


def test_create_order_member_checks_first(ppl, make_member, admin_user):
    a, _ = ppl
    gone = make_member("가상퇴", active=False)
    with pytest.raises(DutyError, match="근무표에 속한 재직자만"):
        _create(a, gone, kind="병가")  # 권한·값보다 먼저
    a.department = None
    a.type = ""
    a.save()
    with pytest.raises(DutyError, match="근무표에 속한 재직자만"):
        _create(admin_user, a)


def test_create_permissions(ppl, admin_user, ops_board):
    a, b = ppl
    with pytest.raises(PermissionDenied):
        _create(a, a, TODAY - timedelta(days=1))  # 본인은 지난 날 불가
    with pytest.raises(PermissionDenied):
        _create(a, b)  # 남의 것 불가
    with pytest.raises(PermissionDenied):
        _create(a, b, kind="병가")  # 권한이 값 검사보다 먼저
    _create(admin_user, b, TODAY - timedelta(days=30))  # 관리자는 지난 날·남의 것
    other = admin_user.__class__.objects.create_user("opsadm", name="가상운관")
    other.groups.add(ops_board.admin_group)
    with pytest.raises(PermissionDenied):
        _create(other, b, D + timedelta(days=7))  # 다른 근무표 관리자 불가


@pytest.mark.parametrize("kw, msg", [
    (dict(kind="병가"), "종류를 고르세요."),
    (dict(end=D - timedelta(days=1)), "끝 날짜가 시작보다 빠릅니다."),
    (dict(end=D + timedelta(days=92)), "한 번에 92일까지 등록할 수 있습니다."),
    (dict(st=T(9)), "시각을 바르게 넣으세요."),
    (dict(st=T(13), et=T(9)), "시각을 바르게 넣으세요."),
    (dict(end=D + timedelta(days=1), st=T(9), et=T(13)), "시간 휴가는 하루만 등록할 수 있습니다."),
    (dict(note="가" * 101), "메모는 100자까지입니다."),
])
def test_create_values(ppl, kw, msg):
    a, _ = ppl
    with pytest.raises(DutyError) as e:
        _create(a, a, **kw)
    assert str(e.value) == msg


def test_create_92_days_ok_and_overlap(ppl):
    a, _ = ppl
    _create(a, a, D, D + timedelta(days=91))  # 주말 포함 92일
    with pytest.raises(DutyError) as e:
        _create(a, a, D + timedelta(days=91), st=T(9), et=T(13))  # 시간 휴가도 같은 날이면 겹침
    assert str(e.value) == "이미 등록한 휴가와 겹칩니다(2/9)."
    b = date(2027, 3, 1)
    _create(a, a, b, st=T(9), et=T(13))
    with pytest.raises(DutyError, match=r"겹칩니다\(3/1\)"):
        _create(a, a, b, st=T(14), et=T(16))
    with pytest.raises(DutyError, match=r"겹칩니다\(3/1\)"):
        _create(a, a, b - timedelta(days=2), b + timedelta(days=2))


def test_delete_permissions(ppl, admin_user, ops_board, fixed_today):
    a, b = ppl
    mine = _create(a, a)
    with pytest.raises(PermissionDenied):
        leaves.delete(b, mine.pk)  # 남의 것
    fixed_today(D + timedelta(days=1))
    with pytest.raises(PermissionDenied):
        leaves.delete(a, mine.pk)  # 이미 시작한 휴가는 본인 불가
    other = admin_user.__class__.objects.create_user("opsadm", name="가상운관")
    other.groups.add(ops_board.admin_group)
    with pytest.raises(PermissionDenied):
        leaves.delete(other, mine.pk)  # 다른 근무표 관리자
    leaves.delete(admin_user, mine.pk)  # 관리자는 지난 날도
    assert not Leave.objects.exists()
    fixed_today(TODAY)
    again = _create(a, a)
    leaves.delete(a, again.pk)
    with pytest.raises(PermissionDenied):
        leaves.delete(a, again.pk)  # 없는 휴가


def test_delete_member_without_board_refused(ppl, admin_user):
    a, _ = ppl
    x = _create(a, a)
    a.department, a.type = None, ""
    a.save()
    with pytest.raises(PermissionDenied):
        leaves.delete(admin_user, x.pk)
    a.department, a.type, a.is_active = Department.objects.get(code="MEMS"), "개발자", False
    a.save()
    with pytest.raises(PermissionDenied):
        leaves.delete(admin_user, x.pk)  # 퇴사자


# ── can_view·month·by_name ──

def test_can_view_and_month(ppl, admin_user, ops_board, make_member):
    a, b = ppl
    gone = make_member("가상퇴", active=False)
    nobody = admin_user.__class__.objects.create_user("nob", name="가상무")
    assert leaves.can_view(a, boards.it_board()) and leaves.can_view(admin_user, boards.it_board())
    assert not leaves.can_view(gone, boards.it_board()) and not leaves.can_view(nobody, boards.it_board())
    assert not leaves.can_view(a, ops_board)
    with pytest.raises(PermissionDenied):
        leaves.month(a, ops_board, date(2026, 11, 1))
    ops_man = make_member("가상운", dept="MEMS")
    ops_man.department = Department.objects.get(code="OPS")
    ops_man.save()
    _leave(ops_man, D)  # 다른 근무표 사람
    _leave(gone, D)  # 퇴사자는 목록에서 뺀다
    _leave(b, D, st=T(14), et=T(16))
    _leave(a, D, st=T(9), et=T(13))
    _leave(b, date(2026, 10, 30), date(2026, 11, 2))  # 달 앞에서 걸침
    _leave(a, date(2026, 12, 1))  # 다음 달
    got = leaves.month(a, boards.it_board(), date(2026, 11, 1))
    assert [(d, [x.user.name for x in xs]) for d, xs in got] == [
        (date(2026, 11, 1), ["가상나"]), (date(2026, 11, 2), ["가상나"]), (D, ["가상가", "가상나"])]


def test_by_name(ppl, make_member):
    a, b = ppl
    gone = make_member("가상퇴", active=False)
    _leave(a, D, D + timedelta(days=1), kind="출장")
    _leave(b, D, st=T(9), et=T(13))
    _leave(gone, D)
    _leave(b, D + timedelta(days=5))  # 범위 밖
    got = leaves.by_name(["가상가", "가상나", "가상퇴"], D, D + timedelta(days=1))
    assert got == {D: {"가상가": ("출장", None, None), "가상나": ("휴가", T(9), T(13)), "가상퇴": ("휴가", None, None)},
                   D + timedelta(days=1): {"가상가": ("출장", None, None)}}


# ── published_days 반영 ──

def _published(start=D, end=None, board=None):
    return Period.objects.create(board=board or Board.objects.get(code="it"), name="p", start_date=start,
                                 end_date=end or start, status=S.PUBLISHED)


def _day_of(board=None, d=D):
    [day] = [x for x in published_days(board or boards.it_board(), d, d)]
    return day


def test_published_full_day(make_member):
    a, b = make_member("가상가"), make_member("가상나")
    p = _published()
    Commute.objects.create(period=p, date=D, member=a, shift="normal")
    Commute.objects.create(period=p, date=D, member=b, shift="normal", reason="출장")
    DutyAssignment.objects.create(period=p, date=D, cell="slot0", member=a)
    _leave(a, D)
    _leave(b, D, kind="교육")
    day = _day_of()
    assert day.off == {("normal", "가상가"), ("slot0", "가상가"), ("normal", "가상나")}
    assert day.label("slot0", "가상가") == "휴가" and day.reason("slot0", "가상가") == ""
    assert day.label("normal", "가상나") == "출장"  # 출근표 사유가 이긴다
    assert gaps(day) == ["slot0"]


def test_published_timed(make_member, lunch):
    a, b, c = make_member("가상가"), make_member("가상나"), make_member("가상다", dept="UI")
    Department.objects.filter(code="MEMS").update(lunch_start=T(11, 30), lunch_end=T(12, 30))
    p = _published()
    for m in (a, b, c):
        Commute.objects.create(period=p, date=D, member=m, shift="normal")
    DutyAssignment.objects.create(period=p, date=D, cell="slot0", member=a)  # 08:30~09:30 겹침
    DutyAssignment.objects.create(period=p, date=D, cell="slot5", member=a)  # 13:30~ 안 겹침
    for m in (a, b, c):
        DutyAssignment.objects.create(period=p, date=D, cell="lunch", member=m)
    _leave(a, D, st=T(9), et=T(13))  # 점심 11:30~12:30 겹침
    _leave(b, D, st=T(13), et=T(17))  # 점심 안 겹침
    _leave(c, D, st=T(11), et=T(12))  # UI 는 점심 시각 없음: 겹침 없음
    day = _day_of()
    assert day.off == {("slot0", "가상가"), ("lunch", "가상가")}  # 근무조는 일부만 겹쳐 근무
    assert day.label("normal", "가상가") == "휴가 09:00~13:00" and day.notes["가상다"] == "휴가 11:00~12:00"
    assert gaps(day) == ["slot0"]


def test_published_timed_covers_shift(make_member):
    a = make_member("가상가")
    p = _published()
    Commute.objects.create(period=p, date=D, member=a, shift="normal")
    _leave(a, D, st=T(7), et=T(18))
    assert _day_of().off == {("normal", "가상가")}


def test_published_retired(make_member):
    a = make_member("가상가")
    p = _published()
    Commute.objects.create(period=p, date=D, member=a, shift="normal")
    _leave(a, D)
    a.is_active = False
    a.save()
    assert ("normal", "가상가") in _day_of().off  # 퇴사자 휴가도 읽는다


def test_published_weekend_leave_has_no_effect(make_member):
    a = make_member("가상가")
    fri, sat, sun, mon = (date(2026, 11, 13) + timedelta(days=i) for i in range(4))
    p = _published(D, mon)
    for d in weekdays(D, mon):
        Commute.objects.create(period=p, date=d, member=a, shift="normal")
    _leave(a, sat, sun)
    days = published_days(boards.it_board(), D, mon)
    assert [x.date for x in days] == weekdays(D, mon)  # 주말 날짜는 없다
    assert all(x.off == set() and x.notes == {} for x in days)  # 금·월에도 번지지 않는다


def test_published_leave_follows_department_move(make_member, ops_board):
    b = make_member("가상나")
    _leave(b, D)  # IT 부서일 때 등록
    b.department, b.type = Department.objects.get(code="OPS"), "직원"
    b.save()
    q = _published(board=ops_board)
    Commute.objects.create(period=q, date=D, member=b, shift="dawn")
    day = _day_of(ops_board)
    assert day.off == {("dawn", "가상나")} and day.label("dawn", "가상나") == "휴가"


def test_effects_queries_do_not_grow_with_days(make_member, lunch):
    a = make_member("가상가")
    Department.objects.filter(code="MEMS").update(lunch_start=T(11, 30), lunch_end=T(12, 30))
    end = D + timedelta(days=13)
    p = _published(D, end)
    for d in weekdays(D, end):
        Commute.objects.create(period=p, date=d, member=a, shift="normal")
        DutyAssignment.objects.create(period=p, date=d, cell="lunch", member=a)
    _leave(a, D, st=T(11), et=T(12))
    _leave(a, end, st=T(11), et=T(12))
    board = boards.it_board()
    with CaptureQueriesContext(connection) as one:
        published_days(board, D, D)
    with CaptureQueriesContext(connection) as many:
        days = published_days(board, D, end)
    assert len(many) == len(one)
    assert ("lunch", "가상가") in days[0].off and ("lunch", "가상가") in days[-1].off
