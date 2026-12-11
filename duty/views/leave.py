"""휴가 화면(설계 2026-12-11-leave "화면"): 위 등록 폼, 아래 그 근무표의 달 목록(◀ ▶). 규칙은 services/leaves."""
from datetime import date, time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .. import perms
from ..errors import DutyError
from ..models import User
from ..services import leaves
from ..shifts import DAY_LABELS, REASONS
from .common import HIGH, LOW, int_param
from .roster import _board, _month_shift


def _first(raw: str | None) -> date:
    """?month=YYYY-MM → 그 달 1일(틀리면 이번 달)."""
    try:
        d = date.fromisoformat(f"{raw}-01")
    except (TypeError, ValueError):
        d = None
    return d if d and LOW <= d <= HIGH else perms.today().replace(day=1)


def _date(raw: str) -> date:
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        d = None
    if d is None or not LOW <= d <= HIGH:
        raise DutyError("날짜를 바르게 넣으세요.")
    return d


def _time(raw: str) -> time:
    try:
        t = time.fromisoformat(raw)
    except ValueError:
        t = None
    if t is None or t.tzinfo:  # "09:00+09:00" 같은 시간대 붙은 값은 비교·저장에서 터진다
        raise DutyError("시각을 바르게 넣으세요.")
    return t.replace(second=0, microsecond=0)


def _query(request, first: date) -> str:
    q = request.GET.copy()
    q["month"] = f"{first:%Y-%m}"
    return "?" + q.urlencode()


@login_required
def index(request):
    board = _board(request)  # ?board= 하나(없으면 내 근무표)
    if board is None or not leaves.can_view(request.user, board):
        raise Http404
    me = request.user
    admin = perms.is_board_admin(me, board)
    # 관리자 사람 고르기: 그 근무표 부서 재직자만(POST 도 이 목록으로 다시 확인)
    people = list(User.objects.roster().filter(department__board=board).order_by("name")) if admin else []
    f = {"kind": REASONS[0], "start": "", "end": "", "timed": False, "start_time": "", "end_time": "", "note": "",
         "user": str(me.pk)}
    if request.method == "POST":
        f = {k: request.POST.get(k, "").strip() for k in f} | {"timed": request.POST.get("timed") == "1"}
        try:
            who = me
            if admin:
                who = next((m for m in people if m.pk == int_param(f["user"])), None)
                if who is None:
                    raise DutyError("근무표에 속한 재직자만 휴가를 등록할 수 있습니다.")
            start = _date(f["start"])
            end = start if f["timed"] or not f["end"] else _date(f["end"])
            st, et = (_time(f["start_time"]), _time(f["end_time"])) if f["timed"] else (None, None)
            leaves.create(me, who, f["kind"], start, end, st, et, f["note"], timezone.now())
        except (DutyError, PermissionDenied) as e:
            messages.error(request, str(e))
        else:
            messages.success(request, "휴가를 등록했습니다.")
            return redirect(reverse("leave") + _query(request, start.replace(day=1)))
    first = _first(request.GET.get("month"))
    rows = leaves.month(me, board, first)
    found = {x.pk: x for _, xs in rows for x in xs}
    dels = {pk for pk, x in found.items() if leaves.can_delete(me, x, admin)}  # month() 는 이 근무표 사람만
    return render(request, "duty/leave.html", {
        "f": f, "kinds": REASONS, "people": people, "admin": admin, "today": perms.today(),
        "title": f"{first.year}년 {first.month}월", "board": board,
        "prev": _query(request, _month_shift(first, -1)) if first > LOW else "",
        "next": _query(request, _month_shift(first, 1)) if _month_shift(first, 1) <= HIGH else "",
        "qs": request.GET.urlencode(), "dels": dels,
        "rows": [{"date": d, "weekday": DAY_LABELS[d.weekday()], "items": xs} for d, xs in rows],
    })


@login_required
@require_POST
def delete(request, pk):
    try:
        leaves.delete(request.user, pk)
    except PermissionDenied:
        raise Http404
    messages.success(request, "휴가를 지웠습니다.")
    return redirect(reverse("leave") + ("?" + request.GET.urlencode() if request.GET else ""))
