"""비밀번호 찾기(텔레그램 인증번호, docs/superpowers/specs/2026-12-07-password-forgot-design.md). 이름은 모두 가상.
텔레그램은 senders.telegram_send 를 바꿔 실제로 보내지 않는다."""
import re
from datetime import datetime, timedelta

import pytest
from django.contrib.auth import authenticate
from django.utils import timezone

from duty.errors import DutyError
from duty.models import PasswordResetCode, TelegramAlarmProfile, User
from duty.services import alarm_settings, password_reset

T0 = timezone.make_aware(datetime(2026, 12, 7, 9, 0))
NEW = "Fresh-pass-2468"


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr("duty.alarms.senders.telegram_send", lambda cfg, chat, text: out.append((chat, text)) or {})
    return out


@pytest.fixture
def bot(db):
    conf = alarm_settings.current()
    conf.telegram_bot_token = "1234567890:" + "FAKE" + "x" * 31  # 진짜처럼 보이지 않게 조립
    alarm_settings.save(conf)


@pytest.fixture
def ga(make_member, bot):
    u = make_member("가", user=True)
    TelegramAlarmProfile.objects.create(user=u, chat_id="77", verified_at=T0)
    return u


def code_of(sent):
    return re.search(r"인증번호: (\d{6})", sent[-1][1]).group(1)


# ── 발급 ──

def test_request_sends_code_and_stores_only_hash(ga, sent):
    password_reset.request_code(ga.username, T0)
    assert len(sent) == 1 and sent[0][0] == "77"
    code = code_of(sent)
    assert "10분" in sent[0][1] and "http" not in sent[0][1]  # 링크 없음
    row = PasswordResetCode.objects.get(user=ga)
    assert code not in row.code_hash and len(row.code_hash) == 64


@pytest.mark.parametrize("case", ["unknown", "inactive", "no_telegram", "unverified", "bot_off"])
def test_request_silently_does_nothing(case, ga, sent, make_member):
    name = ga.username
    if case == "unknown":
        name = "NOBODY"
    elif case == "inactive":
        User.objects.filter(pk=ga.pk).update(is_active=False)
    elif case == "no_telegram":
        TelegramAlarmProfile.objects.filter(user=ga).delete()
    elif case == "unverified":
        TelegramAlarmProfile.objects.filter(user=ga).update(verified_at=None)
    elif case == "bot_off":
        conf = alarm_settings.current()
        conf.telegram_bot_token = ""
        alarm_settings.save(conf)
    password_reset.request_code(name, T0)  # 예외 없이
    assert sent == [] and not PasswordResetCode.objects.exists()


def test_request_cooldown_and_hourly_cap(ga, sent):
    password_reset.request_code(ga.username, T0)
    password_reset.request_code(ga.username, T0 + timedelta(seconds=30))  # 60초 안: 안 보냄
    assert len(sent) == 1
    password_reset.request_code(ga.username, T0 + timedelta(minutes=2))
    password_reset.request_code(ga.username, T0 + timedelta(minutes=4))
    password_reset.request_code(ga.username, T0 + timedelta(minutes=6))  # 1시간 3번 넘음
    assert len(sent) == 3
    password_reset.request_code(ga.username, T0 + timedelta(minutes=61))  # 1시간 지나면 다시
    assert len(sent) == 4


def test_send_failure_keeps_previous_code_and_count(ga, sent, monkeypatch):
    """못 보낸 번호는 발급으로 치지 않는다: 이전 번호가 살아 있고 1시간 횟수도 그대로."""
    from duty.alarms import senders
    password_reset.request_code(ga.username, T0)
    code = code_of(sent)

    def boom(cfg, chat, text):
        raise senders.SendError("x")
    monkeypatch.setattr("duty.alarms.senders.telegram_send", boom)
    password_reset.request_code(ga.username, T0 + timedelta(minutes=2))  # 예외 없이
    row = PasswordResetCode.objects.get(user=ga)
    assert row.sends == 1 and row.created_at == T0
    password_reset.reset_password(ga.username, code, NEW, NEW, T0 + timedelta(minutes=3))


def test_first_send_failure_leaves_nothing(ga, monkeypatch):
    from duty.alarms import senders

    def boom(cfg, chat, text):
        raise senders.SendError("x")
    monkeypatch.setattr("duty.alarms.senders.telegram_send", boom)
    password_reset.request_code(ga.username, T0)
    assert not PasswordResetCode.objects.exists()


def test_checked_code_replaced_before_apply_is_rejected(ga, sent):
    """번호 확인과 바꾸기 사이에 새 번호가 발급되면 옛 번호로는 못 바꾼다(경쟁 상황)."""
    password_reset.request_code(ga.username, T0)
    checked = password_reset._check(ga.username, code_of(sent), T0)
    password_reset.request_code(ga.username, T0 + timedelta(minutes=2))
    with pytest.raises(DutyError):
        password_reset._apply(*checked, NEW, NEW)
    assert PasswordResetCode.objects.exists()


def test_same_code_twice_second_is_generic_error(ga, sent):
    password_reset.request_code(ga.username, T0)
    checked = password_reset._check(ga.username, code_of(sent), T0)
    password_reset._apply(*checked, NEW, NEW)
    with pytest.raises(DutyError):  # 500 이 아니라 같은 안내
        password_reset._apply(*checked, NEW, NEW)


# ── 바꾸기 ──

def test_reset_changes_password_and_notifies(ga, sent, rf):
    password_reset.request_code(ga.username, T0)
    password_reset.reset_password(ga.username, code_of(sent), NEW, NEW, T0 + timedelta(minutes=5))
    assert authenticate(rf.post("/login/"), username=ga.username, password=NEW) is not None
    assert not PasswordResetCode.objects.exists()
    assert "비밀번호가 바뀌었습니다" in sent[-1][1]


def test_code_is_single_use_and_expires(ga, sent):
    password_reset.request_code(ga.username, T0)
    code = code_of(sent)
    with pytest.raises(DutyError, match="인증번호가 맞지 않거나 만료됐습니다"):
        password_reset.reset_password(ga.username, code, NEW, NEW, T0 + timedelta(minutes=11))
    password_reset.request_code(ga.username, T0 + timedelta(minutes=12))
    code = code_of(sent)
    password_reset.reset_password(ga.username, code, NEW, NEW, T0 + timedelta(minutes=13))
    with pytest.raises(DutyError):
        password_reset.reset_password(ga.username, code, "Other-pass-1357", "Other-pass-1357", T0 + timedelta(minutes=14))


def test_new_code_replaces_old(ga, sent):
    password_reset.request_code(ga.username, T0)
    old = code_of(sent)
    password_reset.request_code(ga.username, T0 + timedelta(minutes=2))
    if old == code_of(sent):  # 우연히 같으면(백만 분의 1) 이 확인은 건너뛴다
        return
    with pytest.raises(DutyError):
        password_reset.reset_password(ga.username, old, NEW, NEW, T0 + timedelta(minutes=3))


def test_five_wrong_codes_kill_the_code(ga, sent):
    password_reset.request_code(ga.username, T0)
    code = code_of(sent)
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    for _ in range(5):
        with pytest.raises(DutyError):
            password_reset.reset_password(ga.username, wrong, NEW, NEW, T0)
    with pytest.raises(DutyError):  # 맞는 번호도 이제 안 된다
        password_reset.reset_password(ga.username, code, NEW, NEW, T0)


def test_unknown_user_same_error(db):
    with pytest.raises(DutyError, match="인증번호가 맞지 않거나 만료됐습니다"):
        password_reset.reset_password("NOBODY", "123456", NEW, NEW, T0)


def test_weak_or_mismatched_password_keeps_code(ga, sent):
    from django.core.exceptions import ValidationError
    password_reset.request_code(ga.username, T0)
    code = code_of(sent)
    with pytest.raises(ValidationError):
        password_reset.reset_password(ga.username, code, "1234", "1234", T0)
    with pytest.raises(ValidationError):
        password_reset.reset_password(ga.username, code, NEW, NEW + "x", T0)
    assert PasswordResetCode.objects.get(user=ga).attempts == 0
    password_reset.reset_password(ga.username, code, NEW, NEW, T0)  # 번호는 살아 있다


def test_reset_clears_login_lockout(ga, sent, client, settings):
    for _ in range(5):
        client.post("/login/", {"username": ga.username, "password": "wrong-Pw-000"})
    assert client.post("/login/", {"username": ga.username, "password": "unused-Pw-123"}).status_code != 302  # 잠김
    password_reset.request_code(ga.username, timezone.now())
    password_reset.reset_password(ga.username, code_of(sent), NEW, NEW, timezone.now())
    assert client.post("/login/", {"username": ga.username, "password": NEW}).status_code == 302


def test_reset_logs_out_other_sessions(ga, sent, client):
    client.force_login(ga)
    password_reset.request_code(ga.username, timezone.now())
    password_reset.reset_password(ga.username, code_of(sent), NEW, NEW, timezone.now())
    assert client.get("/").status_code == 302  # 옛 세션은 끊긴다


# ── 화면 ──

@pytest.fixture(autouse=True)
def no_pad(monkeypatch):
    monkeypatch.setattr("duty.views.auth.MIN_SECONDS", 0)  # 최소 응답 시간은 테스트에서 끈다
    monkeypatch.setattr("duty.services.password_reset._spawn", lambda f, *a: f(*a))  # 발송을 그 자리에서


GENERIC = "텔레그램을 연결해 둔 계정이면 인증번호를 보냈습니다"


def test_page_flow(ga, sent, client):
    assert 'href="/password/forgot/"' in client.get("/login/").content.decode()
    body = client.get("/password/forgot/").content.decode()
    assert 'name="username"' in body
    body = client.post("/password/forgot/", {"step": "send", "username": ga.username}).content.decode()
    assert GENERIC in body and 'name="code"' in body
    r = client.post("/password/forgot/", {"step": "reset", "username": ga.username, "code": code_of(sent),
                                          "new_password1": NEW, "new_password2": NEW}, follow=True)
    assert r.redirect_chain[-1][0] == "/login/" and "비밀번호를 바꿨습니다" in r.content.decode()


def test_page_same_response_for_unknown_user(ga, sent, client):
    a = client.post("/password/forgot/", {"step": "send", "username": ga.username}).content.decode()
    b = client.post("/password/forgot/", {"step": "send", "username": "NOBODY"}).content.decode()
    norm = lambda s, name: re.sub(r"[A-Za-z0-9]{64}", "", s).replace(name, "X")  # noqa: E731
    assert norm(a, ga.username) == norm(b, "NOBODY")


def test_page_wrong_code_generic_error(ga, sent, client):
    body = client.post("/password/forgot/", {"step": "reset", "username": ga.username, "code": "000000",
                                             "new_password1": NEW, "new_password2": NEW}).content.decode()
    assert "인증번호가 맞지 않거나 만료됐습니다" in body


def test_page_bot_off_says_ask_admin(db, client):
    body = client.get("/password/forgot/").content.decode()
    assert "관리자에게 비밀번호 초기화를 요청하세요" in body and 'name="username"' not in body


def test_page_pads_response_time(ga, sent, client, monkeypatch):
    slept = []
    monkeypatch.setattr("duty.views.auth.MIN_SECONDS", 2)
    monkeypatch.setattr("duty.views.auth.time.sleep", lambda s: slept.append(s))
    client.post("/password/forgot/", {"step": "send", "username": "NOBODY"})
    assert slept and 1 < slept[0] <= 2


def test_page_sends_in_background(ga, client, monkeypatch):
    """텔레그램 응답 시간이 화면 응답 시간에 드러나지 않게, 발송은 따로 돈다."""
    spawned = []
    monkeypatch.setattr("duty.services.password_reset._spawn", lambda f, *a: spawned.append(a))
    client.post("/password/forgot/", {"step": "send", "username": ga.username})
    assert spawned and spawned[0][0] == ga.username


@pytest.mark.django_db(transaction=True)
def test_background_send_really_runs_in_thread(make_member, bot, sent, monkeypatch):
    """실제 스레드(별도 DB 연결)에서 발급·발송이 된다."""
    from duty.services.password_reset import _in_thread, _pool
    monkeypatch.setattr("duty.services.password_reset._spawn", lambda f, *a: _pool.submit(_in_thread, f, *a))
    u = make_member("나", user=True)
    TelegramAlarmProfile.objects.create(user=u, chat_id="78", verified_at=T0)
    password_reset.request_code_later(u.username, T0).result(timeout=10)
    assert len(sent) == 1 and PasswordResetCode.objects.filter(user=u).exists()


def test_superuser_reset_alerts_other_superusers(ga, sent, make_member):
    """슈퍼유저도 찾을 수 있다. 바뀌면 텔레그램을 연결한 다른 재직 슈퍼유저 모두에게 알린다(아이디만, 실명 없음)."""
    User.objects.filter(pk=ga.pk).update(is_superuser=True, is_staff=True)
    other = make_member("나", user=True)
    gone = make_member("다", user=True)
    plain = make_member("라", user=True)
    User.objects.filter(pk__in=[other.pk, gone.pk]).update(is_superuser=True, is_staff=True)
    User.objects.filter(pk=gone.pk).update(is_active=False)
    for u, chat in ((other, "81"), (gone, "82"), (plain, "83")):
        TelegramAlarmProfile.objects.create(user=u, chat_id=chat, verified_at=T0)
    password_reset.request_code(ga.username, T0)
    assert [c for c, _ in sent] == ["77"]  # 번호 요청 때는 아무에게도 안 알린다
    password_reset.reset_password(ga.username, code_of(sent), NEW, NEW, T0 + timedelta(minutes=1))
    alerts = [(c, t) for c, t in sent[1:] if c != "77"]
    assert [c for c, _ in alerts] == ["81"]
    assert f"관리자 계정 {ga.username}의 비밀번호가 텔레그램 인증으로 바뀌었습니다" in alerts[0][1]
    User.objects.filter(pk=ga.pk).update(name="가상관리자")
    password_reset.request_code(ga.username, T0 + timedelta(minutes=5))
    password_reset.reset_password(ga.username, code_of(sent), NEW + "1", NEW + "1", T0 + timedelta(minutes=6))
    assert "가상관리자" not in sent[-1][1] and sent[-1][0] == "81"  # 실명은 넣지 않는다


def test_plain_reset_does_not_alert_superusers(ga, sent, make_member):
    boss = make_member("나", user=True)
    User.objects.filter(pk=boss.pk).update(is_superuser=True, is_staff=True)
    TelegramAlarmProfile.objects.create(user=boss, chat_id="81", verified_at=T0)
    password_reset.request_code(ga.username, T0)
    password_reset.reset_password(ga.username, code_of(sent), NEW, NEW, T0 + timedelta(minutes=1))
    assert {c for c, _ in sent} == {"77"}


def test_admin_alert_retries_then_logs(ga, monkeypatch, caplog):
    from duty.alarms import senders
    calls = []

    def flaky(cfg, chat, text):
        calls.append(chat)
        if len(calls) < 3:
            raise senders.SendError("x")
        return {}
    monkeypatch.setattr("duty.alarms.senders.telegram_send", flaky)
    monkeypatch.setattr("duty.services.password_reset.time.sleep", lambda s: None)
    password_reset._send_retry(ga, "81", "t")
    assert len(calls) == 3 and "alert lost" not in caplog.text

    def down(cfg, chat, text):
        raise senders.SendError("x")
    monkeypatch.setattr("duty.alarms.senders.telegram_send", down)
    password_reset._send_retry(ga, "81", "t")
    assert "password reset admin alert lost" in caplog.text
