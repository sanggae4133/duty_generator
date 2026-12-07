"""비밀번호 찾기: 연결된 텔레그램으로 인증번호를 보내고, 맞으면 비밀번호를 바꾼다
(docs/superpowers/specs/2026-12-07-password-forgot-design.md). 시각은 인자로 받는다.
번호·메시지 본문은 로그에 남기지 않는다."""
import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from axes.utils import reset as axes_reset
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from ..alarms import senders
from ..errors import DutyError
from ..models import PasswordResetCode, TelegramAlarmProfile, User
from . import alarm_settings

log = logging.getLogger(__name__)
TTL = timedelta(minutes=10)
COOLDOWN = timedelta(seconds=60)
WINDOW, PER_WINDOW = timedelta(hours=1), 3
MAX_ATTEMPTS = 5
BAD = "인증번호가 맞지 않거나 만료됐습니다. 다시 받아 주세요."


def available() -> bool:
    return alarm_settings.current().telegram_on


def _hash(user: User, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{user.pk}:{code}".encode(), hashlib.sha256).hexdigest()


def _chat(user: User) -> str | None:
    tg = TelegramAlarmProfile.objects.filter(user=user, verified_at__isnull=False).exclude(chat_id="").first()
    return tg.chat_id if tg else None


def _send(user: User, chat: str, text: str) -> None:
    try:
        senders.telegram_send(alarm_settings.current().sender_config(), chat, text)
    except senders.SendError as e:
        log.warning("password reset telegram failed: user=%s %s", user.pk, type(e).__name__)


@transaction.atomic
def request_code(username: str, now) -> None:
    """대상이면 인증번호를 보낸다. 아니어도(없는 아이디·퇴사·슈퍼유저·텔레그램 없음·봇 꺼짐·너무 잦음) 조용히 끝낸다:
    화면은 늘 같은 문구라 계정·연결 여부가 드러나지 않는다."""
    user = User.objects.filter(username=(username or "").strip(), is_active=True, is_superuser=False).first()
    chat = _chat(user) if user and available() else None
    if not chat:
        return
    row = PasswordResetCode.objects.select_for_update().filter(user=user).first()
    if row and now - row.created_at < COOLDOWN:
        return
    if row and now - row.window_start < WINDOW and row.sends >= PER_WINDOW:
        return
    code = f"{secrets.randbelow(10 ** 6):06d}"
    fresh_window = not row or now - row.window_start >= WINDOW
    PasswordResetCode.objects.update_or_create(user=user, defaults={
        "code_hash": _hash(user, code), "created_at": now, "attempts": 0,
        "window_start": now if fresh_window else row.window_start, "sends": 1 if fresh_window else row.sends + 1})
    log.info("password reset code sent: user=%s", user.pk)
    _send(user, chat, f"[NXT 당번표] 비밀번호 재설정 인증번호: {code} (10분 안에 입력)\n"
                      "요청하지 않았다면 무시하세요. 비밀번호는 바뀌지 않았습니다.")


def reset_password(username: str, code: str, new1: str, new2: str, now) -> User:
    """번호가 맞으면 비밀번호를 바꾼다. 틀리면 DutyError(BAD) 하나(무엇이 틀렸는지 알리지 않는다).
    번호가 맞았는데 새 비밀번호가 규칙에 걸리면 ValidationError(번호는 그대로 살린다)."""
    user = _check(username, code, now)  # 틀린 횟수는 따로 저장(예외로 되돌려지지 않게)
    if user is None:
        raise DutyError(BAD)
    return _apply(user, new1, new2)


@transaction.atomic
def _check(username: str, code: str, now) -> User | None:
    user = User.objects.filter(username=(username or "").strip(), is_active=True, is_superuser=False).first()
    row = PasswordResetCode.objects.select_for_update().filter(user=user).first() if user else None
    if not row or not row.code_hash or now - row.created_at > TTL or row.attempts >= MAX_ATTEMPTS:
        return None
    if not hmac.compare_digest(row.code_hash, _hash(user, (code or "").strip())):
        row.attempts += 1
        if row.attempts >= MAX_ATTEMPTS:
            row.code_hash = ""  # 5번 틀리면 폐기
        row.save(update_fields=["attempts", "code_hash"])
        log.info("password reset wrong code: user=%s attempts=%d", user.pk, row.attempts)
        return None
    return user


@transaction.atomic
def _apply(user: User, new1: str, new2: str) -> User:
    row = PasswordResetCode.objects.select_for_update().get(user=user)
    if new1 != new2:
        raise ValidationError("새 비밀번호 두 칸이 서로 다릅니다.")
    validate_password(new1, user)
    user.set_password(new1)  # 세션 해시가 바뀌어 다른 기기 로그인은 끊긴다
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
    row.delete()
    axes_reset(username=user.username)  # 본인 확인을 거쳤으니 로그인 잠금도 푼다
    log.info("password reset done: user=%s", user.pk)
    chat = _chat(user)
    if chat:
        _send(user, chat, "[NXT 당번표] 비밀번호가 바뀌었습니다. 본인이 아니면 관리자에게 바로 알리세요.")
    return user
