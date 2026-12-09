"""메모 알림(근무표마다 관리자가 켬): 관리자가 메모를 새로 달거나 고치면, 그 근무표 소속 모두에게 작업자가 한 번 보낸다.
쓴 사람은 받지 않는다. 메모 글은 자르지 않고 전부."""
from datetime import date, datetime, timedelta

import pytest
from django.utils import timezone

from duty.models import Board, Department, Memo, PushAlarmSubscription, TelegramAlarmProfile, User
from duty.services import alarm_settings, board_settings, memo_notice, memos

D = date(2026, 11, 10)
NOW = timezone.make_aware(datetime(2026, 11, 10, 9, 0))


@pytest.fixture
def world(make_member, admin_user, monkeypatch, it_board, ops_board):
    conf = alarm_settings.current()
    conf.telegram_bot_token = "1234567890:" + "FAKE" + "x" * 31
    alarm_settings.save(conf)
    alarm_settings.ensure_push_keys()
    a, b = make_member("가", user=True), make_member("나", user=True)
    for u, chat in ((a, "11"), (b, "22"), (admin_user, "99")):
        TelegramAlarmProfile.objects.create(user=u, chat_id=chat, verified_at=NOW)
    Board.objects.filter(pk=it_board.pk).update(notify_memos=True)
    sent = []
    monkeypatch.setattr("duty.alarms.senders.telegram_send", lambda cfg, chat, text: sent.append((chat, text)) or {})
    monkeypatch.setattr("duty.alarms.senders.push_send", lambda cfg, sub, title, body, url, ttl: sent.append((f"push:{sub.pk}", body)))
    return a, b, admin_user, sent


def tick():
    return memo_notice.tick(NOW)  # 메모 날짜(11/10)가 지나지 않은 시각


def test_board_on_notifies_all_members_once(world, it_board):
    a, b, admin, sent = world
    memos.create(admin, it_board, "day", D, "점검 있음")
    assert tick() == 2
    assert sorted(c for c, _ in sent) == ["11", "22"]  # 그 근무표 사람 모두, 쓴 사람(관리자)은 빼고
    assert "[메모] IT 당번표 · 11/10(화)" in sent[0][1] and "점검 있음" in sent[0][1] and "쓴 사람: 관리자" in sent[0][1]
    sent.clear()
    assert tick() == 0 and sent == []  # 한 번만


def test_board_off_sends_nothing(world, it_board):
    _, _, admin, sent = world
    Board.objects.filter(pk=it_board.pk).update(notify_memos=False)
    memos.create(admin, it_board, "day", D, "점검 있음")
    assert tick() == 0 and sent == [] and not Memo.objects.filter(notice_pending=True).exists()


def test_full_memo_text_in_telegram_and_push(world, it_board):
    a, _, admin, sent = world
    sub = PushAlarmSubscription.objects.create(user=a, endpoint="https://fcm.googleapis.com/x", p256dh="p", auth="a")
    text = "\n".join(f"{i}번째 줄 공지 내용입니다" for i in range(1, 40))[:500]  # 메모 최대 500자
    memos.create(admin, it_board, "week", D, text)
    tick()
    got = dict(sent)
    assert text in got["11"] and text in got[f"push:{sub.pk}"]  # 자르지 않는다
    assert got[f"push:{sub.pk}"].startswith("[메모] IT 당번표 · 11/9(월) 주")


def test_edit_notifies_but_same_text_does_not(world, it_board):
    _, _, admin, sent = world
    m, _ = memos.create(admin, it_board, "week", D, "주 메모")
    tick()
    sent.clear()
    memos.update(admin, it_board, "week", D, m.pk, "주 메모")  # 그대로 저장: 알림 없음
    assert tick() == 0
    memos.update(admin, it_board, "week", D, m.pk, "주 메모 고침")
    tick()
    assert len(sent) == 2 and "주 메모 고침" in sent[0][1]


def test_other_board_members_and_stale_rows_skipped(world, ops_board, it_board):
    _, _, admin, sent = world
    Board.objects.filter(pk=ops_board.pk).update(notify_memos=True)
    ops_board.admin_group.user_set.add(admin)
    memos.create(admin, ops_board, "month", D, "운영 달 메모")  # 가·나는 IT 소속
    assert tick() == 0
    memos.create(admin, it_board, "day", D, "오래된 메모")
    Memo.objects.filter(text="오래된 메모").update(edited_at=NOW - timedelta(days=2))  # 작업자가 오래 꺼져 있었다
    assert tick() == 0 and not Memo.objects.filter(notice_pending=True).exists()


def test_weekend_memo_cannot_be_no_work(world, it_board):
    from duty.errors import DutyError
    _, _, admin, _ = world
    with pytest.raises(DutyError):
        memos.create(admin, it_board, "day", date(2026, 11, 14), "", no_work=True)
    memos.create(admin, it_board, "day", date(2026, 11, 14), "주말 출근")  # 글만은 된다


def test_admin_toggles_on_board_settings(client, world, it_board):
    a, _, admin, _ = world
    with pytest.raises(Exception):
        board_settings.set_memo_notice(a, it_board, False)  # 관리자만
    client.force_login(admin)
    body = client.get("/settings/").content.decode()
    assert 'id="notices"' in body and "메모 알림" in body
    client.post("/settings/", {"do": "memo_notice"})  # 체크 해제 = 끔
    assert not Board.objects.get(pk=it_board.pk).notify_memos
    client.post("/settings/", {"do": "memo_notice", "on": "1"})
    assert Board.objects.get(pk=it_board.pk).notify_memos


def test_alarms_page_shows_board_setting_not_switch(client, world, it_board):
    a, _, _, _ = world
    client.force_login(a)
    body = client.get("/alarms/").content.decode()
    assert "/alarms/memos/" not in body and "메모 알림: 켜짐" in body


def test_recipients_follow_audience(world, it_board, make_member):
    a, b, admin, sent = world  # a=가(MEMS 개발자), b=나(MEMS 개발자), admin=IT 관리자(부서 없음)
    staff = make_member("직원다", type="직원", user=True)
    a.groups.add(it_board.admin_group)  # a 도 관리자
    m, _ = memos.create(admin, it_board, "day", D, "관리자끼리", audience="admins")
    assert list(memo_notice.recipients(m, admin)) == [a]  # 이번에 쓴 admin(관리 그룹)은 빠진다
    assert list(memo_notice.recipients(m, a)) == [admin]  # 부서 없는 관리자도 받는다
    m2, _ = memos.create(admin, it_board, "day", D, "직원만", audience="pick", depts=["MEMS"], types=["직원"])
    assert list(memo_notice.recipients(m2, admin)) == [staff]
    m3, _ = memos.create(admin, it_board, "day", D, "모두")
    assert set(memo_notice.recipients(m3, admin)) == {a, b, staff}  # 전체 공개 = 그 근무표 재직자(지금과 같음)
    assert set(memo_notice.recipients(m3, b)) == {a, staff}  # 범위 안의 작성자는 빠진다


def test_admin_on_other_board_gets_board_link(world, it_board, ops_board, make_member, monkeypatch):
    a, b, admin, sent = world
    links = []  # 텔레그램 본문에는 링크가 없다(푸시 url 로만 실린다) — send_to_user 에 넘기는 링크를 본다
    real = memo_notice.send_to_user
    monkeypatch.setattr(memo_notice, "send_to_user",
                        lambda conf, u, title, text, link: links.append((u.username, link)) or real(conf, u, title, text, link))
    ops_admin = User.objects.create_user("OPS009", password="unused-Pw-123", name="운영관리",
                                         department=Department.objects.get(code="OPS"), type="직원")
    ops_admin.groups.add(it_board.admin_group)
    TelegramAlarmProfile.objects.create(user=ops_admin, chat_id="55", verified_at=NOW)
    memos.create(admin, it_board, "day", D, "관리자끼리", audience="admins")
    memo_notice.tick(NOW)
    assert [x for x in sent if x[0] == "55"]  # 받았다
    assert links == [("OPS009", "/day/2026-11-10/?board=it")]


def test_update_between_load_and_claim_is_not_sent_with_old_audience(world, it_board, monkeypatch):
    """작업자가 읽은 뒤 관리자가 범위를 좁히면: 옛 범위로 보내지 않고, 새 알림 대기는 살아 다음 틱에 간다."""
    a, b, admin, sent = world
    m, _ = memos.create(admin, it_board, "day", D, "점검 있음")
    real = alarm_settings.current

    def racing():  # 읽은 직후, 보내기 전에 끼어든 수정
        monkeypatch.setattr(memo_notice.alarm_settings, "current", real)
        memos.update(admin, it_board, "day", D, m.pk, "점검 있음", audience="admins")
        return real()
    monkeypatch.setattr(memo_notice.alarm_settings, "current", racing)
    assert tick() == 0 and sent == []
    m.refresh_from_db()
    assert m.notice_pending and m.audience == "admins"  # 새 알림 대기는 지워지지 않았다
    assert tick() == 0 and sent == []  # 다음 틱: 좁힌 범위(관리자만, 쓴 사람 제외)로 처리
    m.refresh_from_db()
    assert not m.notice_pending


def test_memo_deleted_between_claim_and_reread_does_not_abort_tick(world, it_board):
    from django.db import connection
    a, b, admin, sent = world
    gone, _ = memos.create(admin, it_board, "day", D, "곧 지움")
    memos.create(admin, it_board, "day", D, "남는 메모")
    done = []

    def wrap(execute, sql, params, many, context):  # 첫 가져가기(UPDATE) 직후 그 메모를 지운다
        out = execute(sql, params, many, context)
        if sql.startswith("UPDATE") and "duty_memo" in sql and not done:
            done.append(1)
            Memo.objects.filter(pk=gone.pk)._raw_delete(Memo.objects.db)
        return out
    with connection.execute_wrapper(wrap):
        assert tick() == 2  # 두 사람에게 남는 메모 하나, 예외 없음
    assert all("남는 메모" in t for _, t in sent)
