"""비밀번호 찾기: 연결된 텔레그램으로 인증번호를 보내고, 맞으면 비밀번호를 바꾼다
(docs/superpowers/specs/2026-12-07-password-forgot-design.md). 시각은 인자로 받는다.
번호·메시지 본문은 로그에 남기지 않는다."""
import hashlib
import hmac
import logging
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from axes.utils import reset as axes_reset
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import connection, transaction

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


def _send(user: User, chat: str, text: str) -> bool:
    try:
        senders.telegram_send(alarm_settings.current().sender_config(), chat, text)
        return True
    except senders.SendError as e:
        log.warning("password reset telegram failed: user=%s %s", user.pk, type(e).__name__)
        return False


_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pwreset")  # 스레드·DB 연결 수를 묶는다(요청 수는 nginx 레이트 리밋)


def _spawn(func, *args):
    """화면 응답과 따로 돌린다(텔레그램 응답 시간으로 계정·연결 여부가 드러나지 않게). 다른 테스트는 바로 부르게 바꾼다.
    ponytail: 재시작 순간 돌던 발송은 사라질 수 있다 — 다시 받으면 된다."""
    return _pool.submit(_in_thread, func, *args)


def _in_thread(func, *args) -> None:
    try:
        func(*args)
    except Exception:
        log.exception("password reset background failed")
    finally:
        connection.close()


def request_code_later(username: str, now):
    return _spawn(request_code, username, now)


def request_code(username: str, now) -> None:
    """대상이면 인증번호를 보낸다. 아니어도(없는 아이디·퇴사·텔레그램 없음·봇 꺼짐·너무 잦음) 조용히 끝낸다:
    화면은 늘 같은 문구라 계정·연결 여부가 드러나지 않는다. 텔레그램 호출은 DB 트랜잭션 밖에서(SQLite 쓰기 잠금을 잡지 않게),
    못 보내면 발급을 되돌린다(이전 번호·횟수 그대로)."""
    got = _reserve(username, now)
    if not got:
        return
    user, chat, code, prev = got
    if _send(user, chat, f"[NXT 당번표] 비밀번호 재설정 인증번호: {code} (10분 안에 입력)\n"
                             "요청하지 않았다면 무시하세요. 비밀번호는 바뀌지 않았습니다."):
        log.info("password reset code sent: user=%s", user.pk)
    else:
        _undo(user, _hash(user, code), prev)


@transaction.atomic
def _reserve(username: str, now):
    user = User.objects.filter(username=(username or "").strip(), is_active=True).first()
    chat = _chat(user) if user and available() else None
    if not chat:
        return None
    row = PasswordResetCode.objects.select_for_update().filter(user=user).first()
    if row and now - row.created_at < COOLDOWN:
        return None
    if row and now - row.window_start < WINDOW and row.sends >= PER_WINDOW:
        return None
    prev = {f: getattr(row, f) for f in ("code_hash", "created_at", "attempts", "window_start", "sends")} if row else None
    code = f"{secrets.randbelow(10 ** 6):06d}"
    fresh_window = not row or now - row.window_start >= WINDOW
    PasswordResetCode.objects.update_or_create(user=user, defaults={
        "code_hash": _hash(user, code), "created_at": now, "attempts": 0,
        "window_start": now if fresh_window else row.window_start, "sends": 1 if fresh_window else row.sends + 1})
    return user, chat, code, prev


@transaction.atomic
def _undo(user: User, code_hash: str, prev) -> None:
    row = PasswordResetCode.objects.select_for_update().filter(user=user, code_hash=code_hash).first()
    if not row:  # 그새 다른 요청이 바꿨으면 그대로 둔다
        return
    if prev is None:
        row.delete()
    else:
        PasswordResetCode.objects.filter(pk=row.pk).update(**prev)


def reset_password(username: str, code: str, new1: str, new2: str, now) -> User:
    """번호가 맞으면 비밀번호를 바꾼다. 틀리면 DutyError(BAD) 하나(무엇이 틀렸는지 알리지 않는다).
    번호가 맞았는데 새 비밀번호가 규칙에 걸리면 ValidationError(번호는 그대로 살린다)."""
    checked = _check(username, code, now)  # 틀린 횟수는 따로 저장(예외로 되돌려지지 않게)
    if checked is None:
        raise DutyError(BAD)
    user = _apply(*checked, new1, new2)
    chat = _chat(user)  # 트랜잭션 밖에서 알린다
    if chat:
        _send(user, chat, "[NXT 당번표] 비밀번호가 바뀌었습니다. 본인이 아니면 관리자에게 바로 알리세요.")
    if user.is_superuser:  # 관리자 텔레그램 하나가 털려도 혼자 몰래 장악하지 못하게, 다른 슈퍼유저 모두에게
        text = (f"[NXT 당번표] 관리자 계정 {user.username}의 비밀번호가 텔레그램 인증으로 바뀌었습니다. "
                "본인이 한 게 아니면 바로 확인하세요.")
        for p in TelegramAlarmProfile.objects.filter(user__is_superuser=True, user__is_active=True,
                                                     verified_at__isnull=False).exclude(chat_id="").exclude(user=user):
            _spawn(_send_retry, p.user, p.chat_id, text)
    return user


def _send_retry(user: User, chat: str, text: str, tries: int = 3, wait: float = 5) -> None:
    """놓치면 안 되는 알림: 몇 번 다시 보내고, 끝내 못 보내면 오류 로그(장애 확인용).
    ponytail: 영구 큐는 없다 — 텔레그램이 오래 막히면 로그로만 남는다."""
    for i in range(tries):
        if _send(user, chat, text):
            return
        if i < tries - 1:
            time.sleep(wait)
    log.error("password reset admin alert lost: to user=%s", user.pk)


@transaction.atomic
def _check(username: str, code: str, now) -> tuple[User, str, object] | None:
    user = User.objects.filter(username=(username or "").strip(), is_active=True).first()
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
    return user, row.code_hash, row.created_at  # 발급 시각까지: 새 번호가 우연히 같은 숫자여도 구분


@transaction.atomic
def _apply(user: User, code_hash: str, created_at, new1: str, new2: str) -> User:
    # 확인한 그 번호가 아직 그대로일 때만(그새 새 번호가 나왔거나 이미 쓰였으면 안 된다)
    row = PasswordResetCode.objects.select_for_update().filter(user=user, code_hash=code_hash,
                                                                  created_at=created_at).first()
    if not row:
        raise DutyError(BAD)
    if new1 != new2:
        raise ValidationError("새 비밀번호 두 칸이 서로 다릅니다.")
    validate_password(new1, user)
    user.set_password(new1)  # 세션 해시가 바뀌어 다른 기기 로그인은 끊긴다
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
    row.delete()
    axes_reset(username=user.username)  # 본인 확인을 거쳤으니 로그인 잠금도 푼다
    log.info("password reset done: user=%s", user.pk)
    return user
