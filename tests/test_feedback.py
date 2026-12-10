"""오류·개선 제보(설계 2026-12-10-feedback): 저장 규칙·공개용 글·새 제보 알림. 이름은 모두 가상."""
from datetime import datetime, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from duty.errors import DutyError
from duty.models import Feedback, TelegramAlarmProfile, User
from duty.services import alarm_settings, feedback

NOW = timezone.make_aware(datetime(2026, 12, 10, 9, 0))


@pytest.fixture
def me(make_member):
    return make_member("가", user=True)


def make(me, **kw):
    d = dict(kind="bug", text="안 열려요", created_by=me, created_at=NOW)
    return Feedback.objects.create(**{**d, **kw})


def test_submit_strips_and_stores(me):
    fb = feedback.submit(me, "idea", "  좋겠어요 \n", "/day/2026-12-10/?name=가상", NOW)
    fb.refresh_from_db()
    assert (fb.text, fb.kind, fb.page, fb.created_at, fb.status, fb.notice_pending, fb.created_by) == \
           ("좋겠어요", "idea", "/day/2026-12-10/", NOW, "new", True, me)


@pytest.mark.parametrize("kind,text,msg", [
    ("bug", "  \n ", "내용을 쓰세요."), ("bug", None, "내용을 쓰세요."),
    ("bug", "가" * 2001, "내용은 2000자까지입니다."), ("x", "내용", "종류를 고르세요.")])
def test_submit_rejects(me, kind, text, msg):
    with pytest.raises(DutyError, match=msg):
        feedback.submit(me, kind, text, "", NOW)
    assert not Feedback.objects.exists()


def test_submit_2000_chars_ok(me):
    assert feedback.submit(me, "bug", "가" * 2000, "", NOW).pk


def test_daily_limit_ten_per_24h(me, make_member):
    other = make_member("나", user=True)
    for i in range(10):
        feedback.submit(me, "bug", f"글{i}", "", NOW - timedelta(hours=23))
    with pytest.raises(DutyError, match="하루 10건까지입니다. 내일 다시 보내 주세요."):
        feedback.submit(me, "bug", "열한째", "", NOW)
    assert feedback.submit(other, "bug", "다른 사람", "", NOW).pk  # 사람마다
    assert feedback.submit(me, "bug", "하루 뒤", "", NOW + timedelta(hours=1)).pk  # 24시간 지난 것은 세지 않는다


@pytest.mark.parametrize("raw,out", [
    ("/x?name=가상", "/x"), ("/x#a", "/x"), ("/day/2026-12-10/", "/day/2026-12-10/"),
    ("//evil", ""), ("x", ""), ("", ""), (None, ""), ("/a\\b", ""), ("/a`b", ""), ("/a\nb", ""), ("/a\x00b", ""),
    ("/calendar/a.ics", ""), ("/" + "a" * 200, ""), ("/" + "a" * 199, "/" + "a" * 199)])
def test_clean_page(raw, out):
    assert feedback.clean_page(raw) == out


def test_public_texts_have_no_name_and_fence_content(me, settings):
    settings.REPO_URL = "https://example.org/r/"
    fb = make(me, text="@누구 ![](http://x) #5\n~~~~~~ 끝", page="/x")
    assert feedback.public_title(fb) == "[제보] @누구 ![](http://x) #5"
    body = feedback.public_body(fb)
    assert me.name not in body and me.username not in body
    assert "## 종류\n오류" in body and "## 화면\n`/x`" in body and body.rstrip().endswith(f"앱 제보 ID: {fb.pk}")
    fence = "~~~~~~~"  # 내용의 가장 긴 물결표(6)보다 하나 더
    inner = body.split(fence + "text\n", 1)[1].split("\n" + fence + "\n", 1)[0]
    assert "@누구 ![](http://x)" in inner and "~~~~~~ 끝" in inner and body.count(fence) == 2
    assert f"~~~~~text\n{make(me).text}\n~~~~~\n" in feedback.public_body(make(me))
    assert feedback.public_title(make(me, text="가" * 100)) == "[제보] " + "가" * 60
    assert "## 화면" not in feedback.public_body(make(me, kind="idea"))


def test_new_issue_url_has_no_text(me, settings):
    fb = make(me, text="비밀내용", kind="idea")
    settings.REPO_URL = "https://example.org/r/"
    url = feedback.new_issue_url(fb)
    assert url.startswith("https://example.org/r/issues/new?") and "labels=" in url and "enhancement" in url
    assert "비밀" not in url and "%EB%B9%84" not in url
    assert "bug" in feedback.new_issue_url(make(me))
    settings.REPO_URL = ""
    assert feedback.new_issue_url(fb) is None and feedback.issue_link(fb) is None


def test_issue_link(me, settings):
    settings.REPO_URL = "https://example.org/r"
    fb = make(me, status="issued", issue_number=7)
    assert feedback.issue_link(fb) == "https://example.org/r/issues/7"
    assert feedback.issue_link(make(me)) is None


@pytest.mark.parametrize("kw", [
    dict(status="issued"), dict(status="issued", issue_number=None), dict(status="issued", issue_number=0), dict(status="new", issue_number=3),
    dict(status="rejected", issue_number=3), dict(status="x"), dict(kind="x"), dict(text="")])
def test_constraints(me, kw):
    with pytest.raises(IntegrityError), transaction.atomic():
        make(me, **kw)


def test_constraints_allow_valid(me):
    make(me, status="issued", issue_number=1)
    make(me, status="rejected")


# ---- 새 제보 알림 ----

@pytest.fixture
def world(make_member, monkeypatch):
    conf = alarm_settings.current()
    conf.telegram_bot_token = "1234567890:" + "FAKE" + "x" * 31
    alarm_settings.save(conf)
    sent = []
    monkeypatch.setattr("duty.alarms.senders.telegram_send", lambda cfg, chat, text: sent.append((chat, text)) or {})
    monkeypatch.setattr("duty.alarms.senders.push_send", lambda *a, **k: sent.append(("push", a)))
    users = {}
    for key, kw in dict(boss=dict(is_staff=True, is_superuser=True), su=dict(is_superuser=True), adm=dict(is_staff=True),
                        gone=dict(is_staff=True, is_superuser=True, is_active=False)).items():
        u = make_member(key, user=True)
        User.objects.filter(pk=u.pk).update(**kw)
        TelegramAlarmProfile.objects.create(user=u, chat_id=str(len(users) + 11), verified_at=NOW)
        users[key] = u
    return users, sent


def test_tick_one_message_per_admin(world, me, settings):
    settings.SITE_URL = "https://duty.example"
    users, sent = world
    feedback.submit(me, "bug", "첫째 비밀글", "/x/가상경로", NOW)
    feedback.submit(me, "bug", "둘째", "", NOW)
    feedback.submit(me, "idea", "셋째", "", NOW)
    assert feedback.tick(NOW + timedelta(minutes=1)) == 1
    assert len(sent) == 1 and sent[0][0] == "11"  # 재직·스태프·슈퍼유저만(boss)
    text = sent[0][1]
    assert "새 제보 3건(오류 2, 개선 1)" in text and "/admin/duty/feedback/" in text and "status__exact=new" in text
    for leak in ("비밀글", "가상경로", me.name, me.username):
        assert leak not in text
    assert feedback.tick(NOW + timedelta(minutes=2)) == 0 and len(sent) == 1  # 두 번 돌려도 한 번
    assert not Feedback.objects.filter(notice_pending=True).exists()


def test_tick_ignores_stale_and_empty(world, me):
    _, sent = world
    assert feedback.tick(NOW) == 0
    feedback.submit(me, "bug", "오래됨", "", NOW)
    assert feedback.tick(NOW + timedelta(days=1, minutes=1)) == 0 and not sent
    assert not Feedback.objects.filter(notice_pending=True).exists()  # 끄긴 한다(다시 세지 않게)


# ---- 마이그레이션 ----

@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reverse_refuses_when_feedback_exists():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    def migrate(target):
        ex = MigrationExecutor(connection)
        ex.loader.build_graph()
        ex.migrate(target)
        return ex.loader.project_state(target).apps

    apps = migrate([("duty", "0033_feedback")])
    try:
        user = apps.get_model("duty", "User").objects.create(username="fb-mig", name="가")
        apps.get_model("duty", "Feedback").objects.create(kind="bug", text="가상", created_by=user, created_at=NOW)
        with pytest.raises(RuntimeError, match="백업"):
            migrate([("duty", "0032_memo_audience")])
        apps.get_model("duty", "Feedback").objects.all().delete()  # 정리해야 픽스처가 최신 스키마로 올릴 수 있다
    finally:
        migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


def test_tick_each_admin_and_push_carry_no_text(world, me, make_member, monkeypatch):
    from duty.models import PushAlarmSubscription
    users, sent = world
    conf = alarm_settings.current()
    conf.vapid_public_key, conf.vapid_private_key = "pub" + "x" * 8, "FAKE" + "y" * 8  # 푸시 켬(보내기는 가짜)
    alarm_settings.save(conf)
    boss2 = make_member("boss2", user=True)
    User.objects.filter(pk=boss2.pk).update(is_staff=True, is_superuser=True)
    TelegramAlarmProfile.objects.create(user=boss2, chat_id="99", verified_at=NOW)
    sub = PushAlarmSubscription.objects.create(user=users["boss"], endpoint="https://fcm.googleapis.com/x", p256dh="p", auth="a")
    monkeypatch.setattr("duty.alarms.senders.push_send",
                        lambda cfg, s, title, body, url, ttl: sent.append((f"push:{s.pk}", f"{title}|{body}|{url}")))
    feedback.submit(me, "idea", "가상비밀 내용", "/x/가상경로", NOW)
    feedback.tick(NOW + timedelta(minutes=1))
    assert sorted(x for x, _ in sent) == ["11", "99", f"push:{sub.pk}"]  # 사람마다 한 통(텔레그램) + 푸시
    for _, text in sent:
        for leak in ("가상비밀", "가상경로", me.name, me.username):
            assert leak not in text
