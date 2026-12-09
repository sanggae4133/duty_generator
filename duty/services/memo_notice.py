"""메모 알림(근무표마다 관리자가 [근무표 설정]에서 켠다, Board.notify_memos): 관리자가 메모를 새로 달거나 고치면
(memos.create·update 가 notice_pending 을 켠다) 작업자가 매분 보고 그 메모를 읽을 수 있는 사람(범위 안)에게 한 번 보낸다. 쓴 사람은 받지 않는다.
지운 메모와 이미 지난 날짜의 메모(주·달은 끝 날 기준)는 알리지 않는다. 글은 자르지 않는다(메모는 500자까지).
보내기 전에 메모마다 (notice_pending, edited_at)가 읽은 때와 같을 때만 조건부로 가져가고(UPDATE), 가져간 뒤 다시 읽어 확인한다.
그사이 관리자가 고쳤으면 건너뛴다: 새 알림 대기가 남아 다음 틱에 새 범위로 나간다. 보내는 몇 초 동안의 수정은 받아들인다(이미 나간 알림)."""
import logging
import calendar
from datetime import date, timedelta

from django.utils import timezone

from ..alarms import messages as m
from ..models import Memo, User
from . import alarm_settings, boards
from .change_notice import send_to_user

log = logging.getLogger(__name__)
FRESH = timedelta(days=1)  # 작업자가 오래 꺼져 있었으면 밀린 메모는 보내지 않는다


def recipients(memo: Memo, writer):
    """메모 알림을 받는 사람(설계 2026-12-09-memo-audience 5번): 범위 안의 재직자, 이번에 저장한 사람은 빼고.
    전체 공개 = 그 근무표 재직자, 관리자만 = 관리 그룹 재직자, 골라서 = 그 근무표 재직자 중 부서·구분이 맞는 사람."""
    qs = User.objects.filter(is_active=True)
    if memo.audience == Memo.Audience.ADMINS:
        qs = qs.filter(groups=memo.board.admin_group_id)
    elif memo.audience == Memo.Audience.PICK:
        qs = qs.filter(department__board=memo.board, department__in=memo.depts.all(), type__in=memo.types)
    else:
        qs = qs.filter(department__board=memo.board)
    return qs.exclude(pk=writer.pk if writer else None).distinct()


def _last_day(r) -> date:
    if r.scope == Memo.Scope.WEEK:
        return r.date + timedelta(days=6)
    if r.scope == Memo.Scope.MONTH:
        return r.date.replace(day=calendar.monthrange(r.date.year, r.date.month)[1])
    return r.date


def tick(now) -> int:
    rows = list(Memo.objects.filter(notice_pending=True).order_by("id"))
    if not rows:
        return 0
    conf, sent, today = alarm_settings.current(), 0, timezone.localdate(now)
    for r0 in rows:
        # 먼저 가져간다(최대 한 번). 그사이 고쳐졌으면 0행 → 건너뛰고 새 버전은 다음 틱에
        if not Memo.objects.filter(pk=r0.pk, notice_pending=True, edited_at=r0.edited_at).update(notice_pending=False):
            continue
        r = Memo.objects.filter(pk=r0.pk).select_related("board", "edited_by").prefetch_related("depts").first()
        if r is None:  # 그사이 지워졌다
            continue
        if r.edited_at != r0.edited_at:  # 가져간 직후 또 고쳐졌다: 다시 읽은 그 버전만 대기를 되살려 다음 틱에
            # 작업자는 하나(run_worker 가 잠금을 쥔다)라 가져가는 쪽은 여기뿐이다
            Memo.objects.filter(pk=r.pk, edited_at=r.edited_at).update(notice_pending=True)
            continue
        if not r.board.notify_memos or r.edited_at is None or r.edited_at < now - FRESH or _last_day(r) < today:
            continue
        by = (r.edited_by.name or r.edited_by.username) if r.edited_by else "-"
        title, text = m.memo_notice(r.board.name, r.scope, r.date, r.text, r.no_work, by)
        url = f"/day/{r.date.isoformat()}/" if r.scope == Memo.Scope.DAY else \
            f"/?view={'month' if r.scope == Memo.Scope.MONTH else 'week'}&date={r.date.isoformat()}"
        for u in recipients(r, r.edited_by):
            q = boards.board_query(u, r.board)  # 다른 근무표 소속 관리자는 ?board= 가 있어야 이 근무표로 열린다
            link = url + (("&" if "?" in url else "?") + q[1:] if q else "")
            sent += send_to_user(conf, u, title, text, link)
    if sent:
        log.info("memo notices: sent=%d", sent)
    return sent
