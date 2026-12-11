"""휴가 알림(설계 2026-12-11-leave "leave_notice"): 휴가를 등록하면(leaves.create 가 notice_pending 을 켠다) 작업자가
그 휴가 때문에 새로 빈 칸(shifts.gaps)이 있는지 보고, 있을 때만 그 근무표 관리자(등록한 사람 빼고)에게 한 통씩 보낸다.
먼저 조건부로 가져가(UPDATE) 최대 한 번만 보낸다. 로그에 이름·본문을 남기지 않는다."""
import logging
from dataclasses import replace
from datetime import timedelta

from django.utils import timezone

from ..alarms import messages as m
from ..models import Leave, User
from ..shifts import SLOT_GROUP_NAME, cell_label, gaps, is_slot_cell
from . import alarm_settings, boards, roster
from .change_notice import send_to_user

log = logging.getLogger(__name__)
FRESH = timedelta(days=1)  # 작업자가 오래 꺼져 있었으면 밀린 휴가는 보내지 않는다


def _without(day, name):
    """그 사람의 휴가 효과(off 중 그 이름, notes)만 뺀 복사본."""
    return replace(day, off={x for x in day.off if x[1] != name}, notes={k: v for k, v in day.notes.items() if k != name})


def _items(leave: Leave, board, today):
    """그 휴가 때문에 생긴 공백: gaps(day)에 있고, 그 사람의 휴가 효과를 빼면 없는 칸. -> [(날짜, 칸)]"""
    name, out = leave.user.name, []
    for day in roster.published_days(board, max(leave.start, today), leave.end):
        base = set(gaps(_without(day, name)))
        out += [(day.date, c) for c in gaps(day) if c not in base]
    return out


def tick(now) -> int:
    rows = list(Leave.objects.filter(notice_pending=True).select_related("user__department__board").order_by("id"))
    if not rows:
        return 0
    conf, sent, today = alarm_settings.current(), 0, timezone.localdate(now)
    for r in rows:
        if not Leave.objects.filter(pk=r.pk, notice_pending=True).update(notice_pending=False):
            continue
        board = r.user.department.board if r.user.department_id else None
        if board is None or not r.user.is_active or r.created_at < now - FRESH or r.end < today:
            continue
        found = _items(r, board, today)
        if not found:
            continue
        defs = boards.defs(board)
        items = [f"{d.month}/{d.day} " + (f"{SLOT_GROUP_NAME} {cell_label(defs, c)}" if is_slot_cell(c) else cell_label(defs, c))
                 for d, c in found]
        title, text = m.leave_notice(r.user.name, r.kind, items)
        admins = User.objects.filter(is_active=True, groups=board.admin_group_id).exclude(pk=r.created_by_id)
        for u in admins:
            q = boards.board_query(u, board)
            sent += send_to_user(conf, u, title, text, f"/day/{found[0][0].isoformat()}/" + q)
    if sent:
        log.info("leave notices: sent=%d", sent)
    return sent
