"""오류·개선 제보(설계 2026-12-10-feedback): 로그인한 누구나 쓰고, 슈퍼유저가 관리 화면에서 걸러 공개 GitHub 이슈로 옮긴다.
서버는 GitHub 로 아무것도 보내지 않는다. 새 제보는 작업자가 모아 관리 화면을 열 수 있는 사람에게 한 통씩 알린다(글·화면·제보자 없이)."""
import logging
import re
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.urls import reverse

from ..alarms import messages as m
from ..errors import DutyError
from ..models import Feedback, User
from . import alarm_settings
from .change_notice import send_to_user

log = logging.getLogger(__name__)
FRESH = timedelta(days=1)  # 작업자가 오래 꺼져 있었으면 밀린 제보는 세지 않는다
DAILY_LIMIT = 10


def clean_page(s) -> str:
    """제보에 붙는 화면 경로: ?·# 뒤를 버리고, 우리 앱 안의 안전한 경로만(쿼리에 이름 검색어가 들어간다). 아니면 빈 글."""
    s = (s or "").split("?")[0].split("#")[0]
    ok = s.startswith("/") and not s.startswith(("//", "/calendar/")) and len(s) <= 200
    return s if ok and "\\" not in s and "`" not in s and s.isprintable() else ""


def submit(user, kind, text, page, now) -> Feedback:
    text = (text or "").strip()
    if not text:
        raise DutyError("내용을 쓰세요.")
    if len(text) > 2000:
        raise DutyError("내용은 2000자까지입니다.")
    if kind not in Feedback.Kind.values:
        raise DutyError("종류를 고르세요.")
    with transaction.atomic():
        if Feedback.objects.filter(created_by=user, created_at__gt=now - timedelta(days=1)).count() >= DAILY_LIMIT:
            raise DutyError(f"제보는 하루 {DAILY_LIMIT}건까지입니다. 내일 다시 보내 주세요.")
        return Feedback.objects.create(created_by=user, kind=kind, text=text, page=clean_page(page),
                                       created_at=now, notice_pending=True)


def public_title(fb) -> str:
    return "[제보] " + fb.text.splitlines()[0][:60]


def public_body(fb) -> str:
    """공개 이슈용 마크다운(제보자 이름 없음). 내용은 울타리 안에 가둔다: @멘션·#번호·이미지가 동작하지 않게."""
    fence = "~" * max(5, max((len(r) for r in re.findall("~+", fb.text)), default=0) + 1)
    page = f"## 화면\n`{fb.page}`\n\n" if fb.page else ""
    return (f"## 종류\n{fb.get_kind_display()}\n\n{page}## 내용\n{fence}text\n{fb.text}\n{fence}\n\n"
            f"앱 제보 ID: {fb.pk}")


def new_issue_url(fb) -> str | None:
    """글은 넣지 않는다: 미리 채운 링크는 누르는 순간 원문이 GitHub 로 간다."""
    if not settings.REPO_URL:
        return None
    labels = "제보,bug" if fb.kind == Feedback.Kind.BUG else "제보,enhancement"
    return settings.REPO_URL.rstrip("/") + "/issues/new?" + urlencode({"labels": labels})


def issue_link(fb) -> str | None:
    if fb.status != Feedback.Status.ISSUED or not settings.REPO_URL:
        return None
    return f"{settings.REPO_URL.rstrip('/')}/issues/{fb.issue_number}"


def tick(now) -> int:
    rows = list(Feedback.objects.filter(notice_pending=True).values_list("id", "kind", "created_at"))
    if not rows:
        return 0
    # 작업자는 하나(run_worker 가 잠금을 쥔다)이고 제보는 만든 뒤 사용자가 고치지 않아, 읽은 행만 한 번에 끄면 된다
    Feedback.objects.filter(pk__in=[r[0] for r in rows]).update(notice_pending=False)
    kinds = [k for _, k, at in rows if at >= now - FRESH]
    if not kinds:
        return 0
    title, text = m.feedback_notice(kinds.count(Feedback.Kind.BUG), kinds.count(Feedback.Kind.IDEA))
    url = reverse("admin:duty_feedback_changelist") + "?status__exact=new"
    conf, sent = alarm_settings.current(), 0
    for u in User.objects.filter(is_active=True, is_staff=True, is_superuser=True):
        sent += send_to_user(conf, u, title, text, url)
    log.info("feedback notices: sent=%d", sent)
    return sent
