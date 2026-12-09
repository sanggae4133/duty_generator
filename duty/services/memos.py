"""메모(날·주·달)와 근무 없음(설계 4.8·6.5, 읽기 범위 2026-12-09-memo-audience).
쓰기는 그 근무표 관리 그룹만, 읽기는 메모마다 audience 가 정한다. 근무 없음은 늘 전체 공개."""
from contextlib import contextmanager
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from .. import perms
from ..errors import DutyError
from ..shifts import DEVELOPER, STAFF
from ..models import ChangeLog, Commute, Department, DutyAssignment, Memo, Period

DAY, WEEK, MONTH = Memo.Scope.DAY, Memo.Scope.WEEK, Memo.Scope.MONTH
ALL, ADMINS, PICK = Memo.Audience.ALL, Memo.Audience.ADMINS, Memo.Audience.PICK
TYPES = (STAFF, DEVELOPER)
MAX_TEXT = Memo._meta.get_field("text").max_length


def normalize(scope: str, d: date) -> date:
    """주 메모는 그 주 월요일, 달 메모는 그 달 1일에 붙는다."""
    if scope == WEEK:
        return d - timedelta(days=d.weekday())
    if scope == MONTH:
        return d.replace(day=1)
    if scope == DAY:
        return d
    raise DutyError("알 수 없는 메모 범위입니다.")


def _require_admin(user, board) -> None:
    if not perms.is_board_admin(user, board):
        raise PermissionDenied("메모는 근무표 관리자만 고칠 수 있습니다.")


def _rows(board, d: date):
    """그날 그 근무표의 모든 배정(모든 회차: 배포 회차 = 그날의 주인, 배포 전 회차의 입력·생성 행)."""
    return (Commute.objects.filter(period__board=board, date=d).select_related("period", "member").order_by("id"),
            DutyAssignment.objects.filter(period__board=board, date=d).select_related("period", "member").order_by("id"))


def affected(board, d: date) -> int:
    """근무 없음으로 저장하면 근무가 지워지는 사람 수(확인창 '○명의 근무가 지워집니다')."""
    commutes, duties = _rows(board, d)
    return len({*commutes.values_list("member_id", flat=True), *duties.values_list("member_id", flat=True)})


def _clear_day(user, board, d: date) -> int:
    """그날 배정을 모두 지운다. 배포 회차(그날의 주인)의 행은 지운 것마다 ChangeLog(빼기)를 남겨
    근무표 이력·변경 알림이 평소처럼 돈다. 배포 전 회차 행은 기록 없이 지운다(근무 없음 날은 늘 비어 있다)."""
    n = affected(board, d)
    commutes, duties = _rows(board, d)
    for rows, field in ((commutes, "shift"), (duties, "cell")):
        for r in rows:
            if r.period.status == Period.Status.PUBLISHED:
                ChangeLog.objects.create(by=user, period=r.period, date=d, cell=getattr(r, field), before=r.member,
                                         reason_before=getattr(r, "reason", ""))
    commutes.delete()
    duties.delete()
    return n


def _reader(user, board):
    """user 가 board 의 메모를 읽을 수 있는지 보는 함수(관리자 여부는 한 번만 묻는다)."""
    if user is None:
        raise ValueError("메모 읽기에는 사용자가 필요합니다.")
    if not user.is_active:  # 퇴사자는 로그인도 못 하지만, 규칙 함수도 닫아 둔다
        return lambda m: False
    admin = perms.is_board_admin(user, board)
    dept = user.department if user.department_id and user.department.board_id == board.pk else None

    def ok(m: Memo) -> bool:
        if user.is_superuser or m.audience == ALL or (m.created_by_id is not None and m.created_by_id == user.pk):
            return True
        if m.audience == ADMINS:
            return admin
        return dept is not None and user.type in m.types and dept.pk in {x.pk for x in m.depts.all()}
    return ok


def can_read(user, memo: Memo) -> bool:
    return _reader(user, memo.board)(memo)


def can_edit(user, memo: Memo) -> bool:
    return perms.is_board_admin(user, memo.board) and can_read(user, memo)


def for_range(board, start: date, end: date, user) -> dict[str, dict[date, list[Memo]]]:
    """start~end 화면에 걸리는, user 가 읽을 수 있는 일반 메모(근무 없음 빼고, id 순):
    {"day": {날짜: [메모…]}, "week": {월요일: [...]}, "month": {1일: [...]}}. 근무 없음은 no_work_memos."""
    ok = _reader(user, board)
    lo = min(normalize(WEEK, start), normalize(MONTH, start))
    out = {DAY: {}, WEEK: {}, MONTH: {}}
    rows = (Memo.objects.filter(board=board, no_work=False, date__gte=lo, date__lte=end)
            .select_related("board").prefetch_related("depts").order_by("id"))
    for m in rows:
        if (m.scope != DAY or m.date >= start) and ok(m):
            out[m.scope].setdefault(m.date, []).append(m)
    return out


def no_work_memos(board, start: date, end: date) -> dict[date, Memo]:
    """근무 없음 메모(늘 전체 공개라 거르지 않는다)."""
    return {m.date: m for m in Memo.objects.filter(board=board, scope=DAY, no_work=True, date__gte=start, date__lte=end).prefetch_related("depts")}


def no_work_days(board, start: date, end: date) -> set[date]:
    return set(no_work_memos(board, start, end))


def editable(user, board, scope: str, d: date, memo_id) -> Memo:
    """그 근무표·범위·날짜의 메모이고 내가 고칠 수 있어야 한다(아니면 PermissionDenied, 뷰는 404)."""
    raw = str(memo_id or "")
    if scope not in Memo.Scope.values or not (raw.isascii() and raw.isdigit() and len(raw) <= 18):  # "²"·아주 긴 수는 500 대신 404
        raise PermissionDenied("고칠 수 없는 메모입니다.")
    m = (Memo.objects.filter(pk=int(raw), board=board, scope=scope, date=normalize(scope, d))
         .select_related("board").prefetch_related("depts").first())
    if m is None or not can_edit(user, m):
        raise PermissionDenied("고칠 수 없는 메모입니다.")
    return m


def _clean(board, scope, d, text, no_work, audience, depts, types):
    text = (text or "").strip()
    if audience not in Memo.Audience.values:
        raise DutyError("알 수 없는 읽기 범위입니다.")
    if no_work and scope != DAY:
        raise DutyError("근무 없음은 날 메모에만 달 수 있습니다.")
    if no_work and d.weekday() >= 5:
        raise DutyError("근무 없음은 평일에만 달 수 있습니다.")
    if no_work and audience != ALL:
        raise DutyError("근무 없음은 전체 공개 메모에만 켤 수 있습니다.")
    if len(text) > MAX_TEXT:
        raise DutyError(f"메모는 {MAX_TEXT}자까지 쓸 수 있습니다.")
    if audience != PICK:
        return text, [], []
    want, kinds = set(depts), list(dict.fromkeys(types))
    found = list(Department.objects.filter(board=board, pk__in=want))
    if not want or len(found) != len(want) or not kinds or not set(kinds) <= set(TYPES):
        raise DutyError("읽을 부서와 구분을 하나 이상 고르세요.")
    return text, found, kinds


def _turn_on_no_work(user, board, d, memo, confirm) -> int:
    """근무 없음을 켤 때: 하루 하나, 처음 켤 때만 그날 배정을 비운다(확인 인원수가 맞아야)."""
    if Memo.objects.filter(board=board, scope=DAY, date=d, no_work=True).exclude(pk=memo.pk if memo else None).exists():
        raise DutyError("이 날에는 이미 근무 없음 메모가 있습니다. 그 메모를 고치세요.")
    if memo is not None and memo.no_work:
        return 0
    n = affected(board, d)
    if n and confirm != n:
        raise DutyError(f"{n}명의 근무가 지워집니다. 확인하고 다시 저장해 주세요.")
    return _clear_day(user, board, d)


@contextmanager
def _one_no_work(board, d, pk=None):
    """저장을 세이브포인트로 감싼다: 같은 날 근무 없음을 동시에 저장해 DB 제약에 걸리면 500 대신 안내 오류로."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as e:
        if not Memo.objects.filter(board=board, scope=DAY, date=d, no_work=True).exclude(pk=pk).exists():
            raise  # 근무 없음 중복이 아닌 다른 무결성 오류는 그대로
        raise DutyError("이 날에는 이미 근무 없음 메모가 있습니다. 그 메모를 고치세요.") from e


@transaction.atomic
def create(user, board, scope: str, d: date, text: str, *, no_work=False, audience=ALL, depts=(), types=(),
           confirm=None, notify=True) -> tuple[Memo, int]:
    """새 메모와 지운 근무의 사람 수. notify=False 면 메모 알림을 보내지 않는다."""
    _require_admin(user, board)
    d = normalize(scope, d)
    text, dept_rows, types = _clean(board, scope, d, text, no_work, audience, depts, types)
    if not text and not no_work:
        raise DutyError("메모 내용을 쓰세요.")
    cleared = _turn_on_no_work(user, board, d, None, confirm) if no_work else 0
    with _one_no_work(board, d):
        m = Memo.objects.create(board=board, scope=scope, date=d, text=text, no_work=no_work, audience=audience,
                                types=types, notice_pending=notify, created_by=user, edited_by=user, edited_at=timezone.now())
    m.depts.set(dept_rows)
    return m, cleared


@transaction.atomic
def update(user, board, scope: str, d: date, memo_id, text: str, *, no_work=False, audience=ALL, depts=(), types=(),
           confirm=None, notify=True) -> tuple[Memo | None, int]:
    """그 메모를 고친다. 글이 비고 근무 없음도 아니면 그 메모만 지우고 (None, 0)."""
    _require_admin(user, board)
    m = editable(user, board, scope, d, memo_id)
    text, dept_rows, types = _clean(board, m.scope, m.date, text, no_work, audience, depts, types)
    if no_work and not m.no_work and m.audience != ALL:  # 보낸 범위가 all 이어도: 숨기던 글을 조용히 공개하지 않는다
        raise DutyError("범위를 정한 메모에는 근무 없음을 켤 수 없습니다. 새 메모로 쓰세요.")
    if not text and not no_work:
        m.delete()
        return None, 0
    cleared = _turn_on_no_work(user, board, m.date, m, confirm) if no_work else 0
    before = (m.text, m.no_work, m.audience, sorted(m.types), sorted(x.pk for x in m.depts.all()))
    after = (text, no_work, audience, sorted(types), sorted(x.pk for x in dept_rows))
    if before != after:  # 바뀌었을 때만 알림. 알림 끔이어도 아직 안 나간 알림은 살린다(저장 직후 오타 고침)
        m.text, m.no_work, m.audience, m.types = text, no_work, audience, types
        m.notice_pending = notify or m.notice_pending
        m.edited_by, m.edited_at = user, timezone.now()
        with _one_no_work(m.board, m.date, m.pk):
            m.save()
        m.depts.set(dept_rows)
    return m, cleared


@transaction.atomic
def delete(user, board, scope: str, d: date, memo_id) -> None:
    """그 메모만 지운다. 근무 없음 날이었으면 빈 날이 되고, 근무 변경 '넣기'로 다시 채운다."""
    _require_admin(user, board)
    editable(user, board, scope, d, memo_id).delete()
