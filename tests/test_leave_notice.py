"""휴가 알림(leave_notice.tick): 그 휴가 때문에 생긴 공백이 있을 때만, 관리자마다 한 통(등록한 사람 빼고). 이름은 모두 가상."""
from datetime import date, datetime, time, timedelta

import pytest
from django.utils import timezone

from duty.models import Commute, DutyAssignment, Leave, Period, TelegramAlarmProfile, User
from duty.services import alarm_settings, leave_notice

S = Period.Status
D = date(2026, 11, 10)
NOW = timezone.make_aware(datetime(2026, 11, 9, 9, 0))


@pytest.fixture
def world(make_member, admin_user, monkeypatch, it_board, fixed_today):
    fixed_today(date(2026, 11, 9))
    conf = alarm_settings.current()
    conf.telegram_bot_token = "1234567890:" + "FAKE" + "x" * 31
    alarm_settings.save(conf)
    p = Period.objects.create(board=it_board, name="p", start_date=D, end_date=D + timedelta(days=1),
                              status=S.PUBLISHED, overwrite_from=D, published_at=NOW)
    a, b = make_member("가상가"), make_member("가상나")
    second = User.objects.create_user("admin2", password="unused-Pw-123", name="관리자2")
    second.groups.add(it_board.admin_group)
    for u, chat in ((admin_user, "99"), (second, "98")):
        TelegramAlarmProfile.objects.create(user=u, chat_id=chat, verified_at=NOW)
    sent = []
    monkeypatch.setattr("duty.alarms.senders.telegram_send", lambda cfg, chat, text: sent.append((chat, text)) or {})
    return p, a, b, admin_user, second, sent


def _leave(user, by, start=D, end=None, st=None, et=None, at=NOW, pending=True):
    return Leave.objects.create(user=user, kind="휴가", start=start, end=end or start, start_time=st, end_time=et,
                                created_by=by, created_at=at, notice_pending=pending)


def _duty(p, a, cell="slot0", d=D):
    Commute.objects.get_or_create(period=p, date=d, member=a, defaults=dict(shift="normal"))
    DutyAssignment.objects.create(period=p, date=d, cell=cell, member=a)


def test_gap_notifies_each_admin_except_registrant(world):
    p, a, b, admin, second, sent = world
    _duty(p, a)
    _leave(a, admin)
    assert leave_notice.tick(NOW) == 1
    assert sent == [("98", "[NXT 당번표] 가상가 휴가: 11/10 장중관제 08:30~09:30. 근무표에서 바꿔 주세요.")]
    sent.clear()
    assert leave_notice.tick(NOW) == 0 and sent == []  # 두 번 돌려도 한 번


def test_no_gap_no_notice(world):
    p, a, b, admin, second, sent = world
    _duty(p, a)
    _leave(a, admin, st=time(13), et=time(17))  # 관제 08:30~09:30 과 안 겹침
    assert leave_notice.tick(NOW) == 0 and sent == []
    assert not Leave.objects.filter(notice_pending=True).exists()


def test_gap_already_from_attendance_reason_not_reported(world):
    p, a, b, admin, second, sent = world
    _duty(p, a)
    Commute.objects.filter(member=a).update(reason="출장")  # 이미 빈 칸
    _leave(a, admin)
    assert leave_notice.tick(NOW) == 0 and sent == []


def test_lunch_one_of_many_is_not_a_gap(world, lunch):
    p, a, b, admin, second, sent = world
    _duty(p, a, "lunch")
    _duty(p, b, "lunch")
    _leave(a, admin)
    assert leave_notice.tick(NOW) == 0
    _leave(b, admin)
    assert leave_notice.tick(NOW) == 1 and "11/10 점심당번" in sent[0][1]


def test_stale_pending_is_claimed_not_sent_and_past_days_not_counted(world):
    p, a, b, admin, second, sent = world
    _duty(p, a)
    _leave(a, admin, at=NOW - timedelta(days=2))
    assert leave_notice.tick(NOW) == 0 and sent == [] and not Leave.objects.filter(notice_pending=True).exists()
    _leave(a, admin)
    assert leave_notice.tick(NOW + timedelta(days=2)) == 0  # 휴가 날(11/10)이 지났다
