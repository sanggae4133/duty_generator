"""휴가(설계 2026-12-11-leave): 본인이 등록하고(승인 없음) 같은 근무표 사람이 달 목록으로 본다. 근무표를 읽을 때
(roster.published_days → effects) 그 시간의 근무로 치지 않는다."""
import calendar
from collections import defaultdict
from datetime import date, time, timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction

from .. import perms
from ..errors import DutyError
from ..models import Leave, User
from ..shifts import LUNCH, REASONS, SHIFT, Day, Def, kind as cell_kind, leave_off

MAX_DAYS = 92  # 한 번에 등록할 수 있는 달력 날 수(주말 포함)


def _can_write(by, user, start: date, is_admin: bool | None = None) -> bool:
    """본인(시작 날짜가 오늘 이후), 또는 그 사람 지금 근무표의 관리자. user 는 근무표 부서가 있는 사람.
    is_admin: 그 근무표 관리자 여부를 이미 알면 넘긴다(목록에서 줄마다 묻지 않게)."""
    if by == user and start >= perms.today():
        return True
    return perms.is_board_admin(by, user.department.board) if is_admin is None else is_admin


def create(by, user, kind, start: date, end: date, start_time: time | None, end_time: time | None, note, now) -> Leave:
    if not (user.is_active and user.department_id):
        raise DutyError("근무표에 속한 재직자만 휴가를 등록할 수 있습니다.")
    if not _can_write(by, user, start):
        raise PermissionDenied("이 휴가를 등록할 권한이 없습니다.")
    note = (note or "").strip()
    if kind not in REASONS:
        raise DutyError("종류를 고르세요.")
    if end < start:
        raise DutyError("끝 날짜가 시작보다 빠릅니다.")
    if (end - start).days + 1 > MAX_DAYS:
        raise DutyError(f"한 번에 {MAX_DAYS}일까지 등록할 수 있습니다.")
    if (start_time is None) != (end_time is None) or (start_time and start_time >= end_time):
        raise DutyError("시각을 바르게 넣으세요.")
    if start_time and start != end:
        raise DutyError("시간 휴가는 하루만 등록할 수 있습니다.")
    if len(note) > 100:
        raise DutyError("메모는 100자까지입니다.")
    with transaction.atomic():
        other = Leave.objects.filter(user=user, start__lte=end, end__gte=start).order_by("start").first()
        if other:
            d = max(start, other.start)  # 겹치는 첫 날
            raise DutyError(f"이미 등록한 휴가와 겹칩니다({d.month}/{d.day}).")
        return Leave.objects.create(user=user, kind=kind, start=start, end=end, start_time=start_time, end_time=end_time,
                                    note=note, created_by=by, created_at=now, notice_pending=True)


def can_delete(by, leave: Leave, is_admin: bool | None = None) -> bool:
    """본인(시작일이 오늘 이후) 또는 그 사람 지금 근무표 관리자. 지금 근무표가 없는 사람(퇴사·부서 해제)의 휴가는 아무도
    못 지운다. is_admin = 그 사람 지금 근무표의 관리자 여부를 이미 알 때(_can_write)."""
    return bool(leave.user.is_active and leave.user.department_id) and _can_write(by, leave.user, leave.start, is_admin)


def delete(by, leave_id) -> None:
    leave = Leave.objects.select_related("user__department").filter(pk=leave_id).first()
    if leave is None or not can_delete(by, leave):
        raise PermissionDenied("이 휴가를 지울 권한이 없습니다.")
    leave.delete()


def open_slots(lv, slots: list[Def]) -> list[int]:
    """그날 휴가 lv(by_name 값, 없으면 None)인 사람이 후보가 될 수 있는 관제 칸 순번(생성기·회차 통계 공통).
    종일 휴가는 없음, 시간 휴가는 겹치는 칸을 뺀다."""
    if lv and not lv[1]:
        return []
    return [i for i, x in enumerate(slots) if not (lv and leave_off(lv[1:], (x.start, x.end), False))]


def can_view(user, board) -> bool:
    """휴가 목록(날짜·시각·메모)을 보는 사람: 그 근무표 부서 재직자와 그 근무표 관리자."""
    if not user.is_authenticated:
        return False
    mine = user.is_active and user.department_id and user.department.board_id == board.pk
    return bool(mine) or perms.is_board_admin(user, board)


def month(user, board, first_day: date) -> list[tuple[date, list[Leave]]]:
    """그 달에 걸친 그 근무표 부서 재직자의 휴가를 날짜마다(휴가 있는 날만, 날짜 순), 날 안에서는 시작 시각·이름 순."""
    if not can_view(user, board):
        raise PermissionDenied
    last = first_day.replace(day=calendar.monthrange(first_day.year, first_day.month)[1])
    rows = (Leave.objects.filter(user__department__board=board, user__is_active=True, start__lte=last, end__gte=first_day)
            .select_related("user__department"))
    out: dict[date, list[Leave]] = defaultdict(list)
    for x in rows:
        d = max(x.start, first_day)
        while d <= min(x.end, last):
            out[d].append(x)
            d += timedelta(days=1)
    return [(d, sorted(xs, key=lambda x: (x.start_time or time.min, x.user.name))) for d, xs in sorted(out.items())]


def by_name(names, start: date, end: date) -> dict[date, dict[str, tuple[str, time | None, time | None]]]:
    """그 이름들(User.name)의 start~end 휴가를 {날짜: {이름: (종류, 시작 시각, 끝 시각)}}로(퇴사자 포함, 주말도 든다)."""
    out: dict[date, dict] = defaultdict(dict)
    rows = Leave.objects.filter(user__name__in=names, start__lte=end, end__gte=start).values_list(
        "user__name", "kind", "start", "end", "start_time", "end_time")
    for name, k, a, b, st, et in rows:
        d = max(a, start)
        while d <= min(b, end):
            out[d][name] = (k, st, et)
            d += timedelta(days=1)
    return dict(out)


def effects(days: list[Day], defs: list[Def]) -> None:
    """published_days 전용: 날마다 칸에 있는 사람의 휴가를 day.off·day.notes 에 채운다. 날 수와 상관없이 쿼리 두 번
    (범위 전체 휴가, 휴가 있는 사람의 지금 부서 점심 시각). 점심당번 칸 시각 = 그 사람 지금 부서 점심 시각(없으면 겹침 없음)."""
    if not days:
        return
    names = {n for day in days for ns in day.members.values() for n in ns}
    found = by_name(names, days[0].date, days[-1].date)
    if not found:
        return
    timed = {n for per in found.values() for n, (_, st, _) in per.items() if st}
    lunch = {n: (a, b) for n, a, b in User.objects.filter(name__in=timed).values_list(
        "name", "department__lunch_start", "department__lunch_end") if a} if timed else {}
    spans = {x.key: (x.start, x.end) for x in defs}
    for day in days:
        for name, (k, st, et) in found.get(day.date, {}).items():
            cells = [c for c, ns in day.members.items() if name in ns]
            if not cells:
                continue
            day.notes[name] = f"{k} {st:%H:%M}~{et:%H:%M}" if st else k
            for c in cells:
                span = lunch.get(name) if c == LUNCH else spans[c]
                if not st or (span and leave_off((st, et), span, cell_kind(c) == SHIFT)):
                    day.off.add((c, name))
