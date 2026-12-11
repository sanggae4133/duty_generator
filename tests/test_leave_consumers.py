"""휴가 소비처(설계 2026-12-11-leave "소비처" 표): 알림·보고서·캘린더·통계·회차 통계·2주 전 채우기·내 근무·엑셀·
생성·배포 경고. 휴가가 없으면 지금과 같다. 이름은 모두 가상."""
from datetime import date, datetime, time, timedelta

import pytest
from django.utils import timezone

from duty.alarms.plan import RuleSpec, plan
from duty.alarms import senders
from duty.models import (AlarmDelivery, AlarmRule, AlarmSettings, Commute, Department, DutyAssignment, Leave, Period,
                         TelegramAlarmProfile, User)
from duty.services import alarm_runner, calendar, collect, leaves, publish, stats
from duty.services.generate import run_generation
from duty.services.roster import export_rows, member_schedule
from duty.shifts import KEYS, Day
from tests.it_defs import IT_DEFS

S = Period.Status
T = time
MON, TUE = date(2026, 11, 16), date(2026, 11, 17)
NOW = timezone.make_aware(datetime(2026, 11, 9, 9, 0))


def _leave(user, start, end=None, st=None, et=None, kind="휴가"):
    return Leave.objects.create(user=user, kind=kind, start=start, end=end or start, start_time=st, end_time=et,
                                created_by=user, created_at=NOW)


# ── 알림(순수): 개인 알림은 away 칸만 빼고, 보고서 이름은 label ──

SUN18 = datetime(2026, 11, 15, 18)


def _day(off=(), notes=None, **cells):
    members = {c: [] for c in KEYS}
    members.update(cells)
    return Day(MON, 1, {}, members, {}, {}, set(off), notes or {})


def _rule(**kw):
    base = dict(id=1, member_name="가", kind="personal", timing="days", offset=1, at_minute=18 * 60,
                channels=("telegram",), shifts=(), depts=(), types=())
    return RuleSpec(**{**base, **kw})


def _plan(rules, days, deliveries=None):
    dests = {(r.id, ch): ["d"] for r in rules for ch in r.channels}
    return plan(IT_DEFS, rules, days, {"가": ("MEMS", "개발자"), "나": ("MEMS", "개발자")}, deliveries or {}, SUN18,
                destinations=dests)


def test_personal_alarm_skips_only_off_cells():
    r = _rule()
    assert {d.cell for d in _plan([r], [_day(normal=["가"], slot0=["가"])])} == {"normal", "slot0"}
    timed = _day({("slot0", "가")}, {"가": "휴가 08:00~10:00"}, normal=["가"], slot0=["가"])
    assert {d.cell for d in _plan([r], [timed])} == {"normal"}  # 근무조는 일부 겹침이라 근무
    full = _day({("slot0", "가"), ("normal", "가")}, {"가": "휴가"}, normal=["가"], slot0=["가"])
    assert _plan([r], [full]) == []


def test_report_names_use_label_and_resend_on_leave():
    r = _rule(kind="report", member_name=None, shifts=("normal",))
    plain = _plan([r], [_day(normal=["가", "나"])])[0]
    assert plain.text.split("\n")[1] == "정상(08:00~) 가, 나"
    day = _day({("normal", "가")}, {"가": "휴가"}, normal=["가", "나"])
    due = _plan([r], [day])[0]
    assert due.text.split("\n")[1] == "정상(08:00~) 가(휴가), 나"
    timed = _plan([r], [_day(notes={"가": "휴가 09:00~13:00"}, normal=["가", "나"])])[0]
    assert timed.text.split("\n")[1] == "정상(08:00~) 가(휴가 09:00~13:00), 나"  # 근무로 쳐도 글은 붙는다
    # 결정 11: 이미 보낸 보고서는 휴가가 생기면 바뀐 내용으로 한 번 더 나간다
    [again] = _plan([r], [day], {(1, MON, "report", "telegram", "d"): plain.content_hash})
    assert again.text.startswith("[출근표 변경]") and again.content_hash == due.content_hash


@pytest.fixture
def alarm_env(settings, tmp_path, fixed_today, make_member, it_board, monkeypatch):
    """보고서 규칙 하나(가상보고, 텔레그램 확인됨)와 11/16 배포 근무표. 발송은 가짜 sender."""
    AlarmSettings.objects.update_or_create(pk=1, defaults=dict(telegram_bot_token="t"))
    settings.SITE_URL = ""
    settings.ALARMS_LOCK_PATH = tmp_path / "alarms.lock"
    fixed_today(date(2026, 11, 15))
    who, a = make_member("가상보고", user=True), make_member("가상가", user=True)
    AlarmRule.objects.create(user=who, kind="report", board=it_board, timing="days", offset=1, at_minute=18 * 60,
                             telegram=True, push=False, shifts=["dawn"], depts=[], types=[])
    TelegramAlarmProfile.objects.create(user=who, chat_id="111", verified_at=timezone.now())
    p = Period.objects.create(board=it_board, name="p", start_date=MON, end_date=MON, status=S.PUBLISHED)
    Commute.objects.create(period=p, date=MON, member=a, shift="dawn")
    sent = []
    monkeypatch.setattr(senders, "telegram_send", lambda cfg, chat, text: sent.append(text) or {})
    return a, sent


def test_report_resends_once_on_leave_create_and_delete(alarm_env):
    """결정 11: 휴가를 등록·삭제하면 이미 나간 보고서가 바뀐 내용으로 한 번 더 나간다(그 뒤 그대로면 다시 안 감)."""
    a, sent = alarm_env
    at = timezone.make_aware(SUN18)
    alarm_runner.tick(at)
    assert len(sent) == 1 and "새벽(06:30~) 가상가" in sent[0]
    leave = leaves.create(a, a, "휴가", MON, MON, None, None, "", NOW)
    alarm_runner.tick(at + timedelta(minutes=1))
    assert len(sent) == 2 and sent[1].startswith("[출근표 변경]") and "새벽(06:30~) 가상가(휴가)" in sent[1]
    alarm_runner.tick(at + timedelta(minutes=2))
    assert len(sent) == 2  # 바뀐 것이 없으면 보내지 않는다
    leaves.delete(a, leave.pk)
    alarm_runner.tick(at + timedelta(minutes=3))
    assert len(sent) == 3 and sent[2].startswith("[출근표 변경]") and sent[2].endswith("새벽(06:30~) 가상가")
    alarm_runner.tick(at + timedelta(minutes=4))
    assert len(sent) == 3
    assert AlarmDelivery.objects.get().last_sent_cells == {"dawn": "가상가"}


# ── DB 소비처 ──

D = date(2026, 11, 10)  # 화


@pytest.fixture
def pub(make_member, fixed_today, it_board):
    fixed_today(date(2026, 11, 9))
    p = Period.objects.create(board=it_board, name="p", start_date=D, end_date=D + timedelta(days=1),
                              status=S.PUBLISHED, overwrite_from=D, published_at=NOW)
    a = make_member("가상가")
    for d in (D, D + timedelta(days=1)):
        Commute.objects.create(period=p, date=d, member=a, shift="normal")
        DutyAssignment.objects.create(period=p, date=d, cell="slot0", member=a)  # 08:30~09:30
        DutyAssignment.objects.create(period=p, date=d, cell="slot5", member=a)  # 13:30~14:30
    return p, a


def test_calendar_skips_away_cells(pub):
    _, a = pub
    assert [e.summary for e in calendar._events(a)] == ["정상 출근", "장중관제", "장중관제"] * 2
    _leave(a, D, st=T(8), et=T(10))  # 관제 slot0 만 빠지고 근무조는 일부 겹침이라 그대로
    _leave(a, D + timedelta(days=1))  # 종일
    assert [(e.start.date(), e.summary) for e in calendar._events(a)] == [(D, "정상 출근"), (D, "장중관제")]
    assert calendar._events(a)[1].start.time() == T(13, 30)


def test_member_stats_count_only_real_work(pub, it_board):
    _, a = pub
    rows, _, _ = stats.member_stats(it_board, None, None)
    assert [(r.name, r.duty) for r in rows] == [("가상가", 4)]
    _leave(a, D, st=T(8), et=T(10))
    _leave(a, D + timedelta(days=1))
    rows, _, _ = stats.member_stats(it_board, None, None)
    assert [(r.name, r.duty) for r in rows] == [("가상가", 1)]


def test_member_stats_dawn_night(make_member, it_board, fixed_today):
    fixed_today(date(2026, 11, 9))
    p = Period.objects.create(board=it_board, name="p", start_date=D, end_date=D, status=S.PUBLISHED, overwrite_from=D)
    a, b = make_member("가상가"), make_member("가상나")
    Commute.objects.create(period=p, date=D, member=a, shift="dawn")
    Commute.objects.create(period=p, date=D, member=b, shift="night")
    _leave(a, D)
    _leave(b, D, st=T(13), et=T(17))  # 야간 13:30~21:30 일부: 근무
    rows, _, _ = stats.member_stats(it_board, None, None)
    assert {(r.name, r.dawn, r.night) for r in rows} == {("가상가", 0, 0), ("가상나", 0, 1)}


def test_period_duty_counts_skip_leave(pub):
    p, a = pub
    assert stats.period_duty_counts(p)[0] == [("가상가", 4)]
    _leave(a, D, st=T(9), et=T(10))  # slot0(08:30~09:30) 겹침, slot5 안 겹침
    _leave(a, D + timedelta(days=1))
    assert stats.period_duty_counts(p)[0] == [("가상가", 1)]


def test_member_schedule_and_export_show_label(pub, it_board):
    _, a = pub
    assert member_schedule(it_board, a, D, end=D)[0][1] == [
        ("normal", "정상 08:00~17:00"), ("slots", "장중관제 08:30~09:30"), ("slots", "장중관제 13:30~14:30")]
    assert export_rows(it_board, D, D)[0][-1] == ""
    _leave(a, D, st=T(9), et=T(13))
    _leave(a, D + timedelta(days=1), kind="교육")
    sched = dict(member_schedule(it_board, a, D))
    assert sched[D] == [("normal", "정상(휴가 09:00~13:00) 08:00~17:00"),
                        ("slots", "장중관제(휴가 09:00~13:00) 08:30~09:30"),  # 빠진 관제 칸도 표기
                        ("slots", "장중관제(휴가 09:00~13:00) 13:30~14:30")]
    assert sched[D + timedelta(days=1)] == [("normal", "정상(교육) 08:00~17:00"),  # off 칸도 남긴다
                                            ("slots", "장중관제(교육) 08:30~09:30"), ("slots", "장중관제(교육) 13:30~14:30")]
    rows = export_rows(it_board, D, None)
    assert {(r[0], r[3], r[-1]) for r in rows} == {
        (D, "정상", "휴가 09:00~13:00"), (D, "장중관제", "휴가 09:00~13:00"),
        (D + timedelta(days=1), "정상", "교육"), (D + timedelta(days=1), "장중관제", "교육")}


# ── [2주 전 기준으로 채우기]: 근무로 친 배정만 기준 ──

@pytest.fixture
def ops_fill(ops_board, fixed_today):
    fixed_today(date(2026, 11, 1))
    dept = Department.objects.get(code="OPS")
    ppl = {n: User.objects.create_user(f"OPS{i}", password=None, name=n, department=dept, part="", type="직원")
           for i, n in enumerate(["가상가", "가상나"])}
    old = Period.objects.create(board=ops_board, name="지난", start_date=date(2026, 11, 2), end_date=date(2026, 11, 6),
                                status=S.PUBLISHED, overwrite_from=date(2026, 11, 2))
    for day in range(2, 7):
        Commute.objects.create(period=old, date=date(2026, 11, day), member=ppl["가상가"], shift="dawn")
        Commute.objects.create(period=old, date=date(2026, 11, day), member=ppl["가상나"], shift="dinner")
    now = Period.objects.create(board=ops_board, name="이번", start_date=MON, end_date=MON, status=S.COLLECTING)
    return now, dept, ppl


def test_fill_2w_counts_only_real_work(ops_fill):
    p, dept, ppl = ops_fill
    assert collect.fill_week(p, dept, {}, MON, collect.FILL_2W)[MON] == {
        "dawn": ["가상나"], "normal": [], "dinner": ["가상가"]}
    _leave(ppl["가상가"], date(2026, 11, 2), st=T(8), et=T(9))  # 이른 07:30~16:30 일부: 근무로 친다
    assert collect.fill_week(p, dept, {}, MON, collect.FILL_2W)[MON]["dinner"] == ["가상가"]
    Leave.objects.all().delete()
    _leave(ppl["가상가"], date(2026, 11, 2), date(2026, 11, 6))  # 그 주 전부 종일 휴가: 근무로 친 날이 없다 → 가운데
    assert collect.fill_week(p, dept, {}, MON, collect.FILL_2W)[MON] == {
        "dawn": ["가상나"], "normal": ["가상가"], "dinner": []}


# ── 생성: 종일 휴가자는 후보가 아니고, 시간 휴가는 겹치는 칸만 ──

@pytest.fixture
def gen(lunch, make_member, it_board):
    Department.objects.filter(code="MEMS").update(lunch_start=T(11, 30), lunch_end=T(12, 30))
    p = Period.objects.create(board=it_board, name="p", start_date=MON, end_date=MON, status=S.CLOSED)
    m = {n: make_member(n) for n in ("가상가", "가상나", "가상다")}
    for n in ("가상가", "가상나", "가상다"):
        Commute.objects.create(period=p, date=MON, member=m[n], shift="normal")
    for i in range(8):
        Commute.objects.create(period=p, date=MON, member=make_member(f"가상D{i}", dept="TMCH"), shift="dinner")
    for n in ("가상라", "가상마", "가상바"):
        m[n] = make_member(n)
        Commute.objects.create(period=p, date=MON, member=m[n], shift="dawn")
    return p, m


def test_generation_skips_leave(gen):
    p, m = gen
    _leave(m["가상가"], MON)  # 종일: 관제 후보 아님
    _leave(m["가상나"], MON, st=T(8), et=T(9))  # slot0(08:30~09:30)만 막힘 → slot0 은 가상다
    _leave(m["가상라"], MON)  # 점심당번 빠짐
    _leave(m["가상마"], MON, st=T(12), et=T(13))  # 점심 11:30~12:30 겹침: 빠짐
    _leave(m["가상바"], MON, st=T(13), et=T(17))  # 안 겹침: 남음
    run_generation(p, seed=5)
    rows = DutyAssignment.objects.filter(period=p)
    assert not rows.filter(member=m["가상가"]).exists()
    assert rows.get(cell="slot0").member == m["가상다"]
    assert rows.filter(member=m["가상나"]).exclude(cell="slot0").count() == 1
    assert list(rows.filter(cell="lunch").values_list("member__name", flat=True)) == ["가상바"]


# ── 배포 경고 ──

def test_publish_returns_gap_warning(make_member, it_board, lunch, admin_client_ok):
    p = Period.objects.create(board=it_board, name="p", start_date=MON, end_date=TUE, status=S.GENERATED)
    a, b, c = make_member("가상가"), make_member("가상나"), make_member("가상다")
    for d in (MON, TUE):
        Commute.objects.create(period=p, date=d, member=a, shift="normal")
        DutyAssignment.objects.create(period=p, date=d, cell="slot0", member=a)
        DutyAssignment.objects.create(period=p, date=d, cell="slot1", member=b)
    Commute.objects.create(period=p, date=TUE, member=c, shift="dawn", reason="출장")
    DutyAssignment.objects.create(period=p, date=TUE, cell="lunch", member=c)
    q = Period.objects.create(board=it_board, name="q", start_date=MON, end_date=MON, status=S.GENERATED)
    assert publish.publish(q, MON) == []  # 휴가·사유가 없으면 경고 없음
    _leave(a, MON)
    r = admin_client_ok.post(f"/periods/{p.pk}/publish/", {"from": "2026-11-16"}, follow=True)
    assert Period.objects.get(pk=p.pk).status == S.PUBLISHED
    body = r.content.decode()
    assert "배포했습니다." in body
    assert "휴가·사유로 비는 칸: 11/16 장중관제 08:30~09:30(가상가), 11/17 점심당번. 근무표에서 바꾸세요." in body


def test_publish_warning_only_for_dates_this_period_owns(make_member, it_board, fixed_today):
    """덮어쓰기 시작일 앞의 날은 앞 회차가 주인이다: 거기의 공백은 이 배포의 경고에 넣지 않는다."""
    fixed_today(date(2026, 11, 1))
    a = make_member("가상가")
    old = Period.objects.create(board=it_board, name="old", start_date=MON, end_date=TUE, status=S.GENERATED)
    new = Period.objects.create(board=it_board, name="new", start_date=MON, end_date=TUE, status=S.GENERATED)
    for p in (old, new):
        for d in (MON, TUE):
            Commute.objects.create(period=p, date=d, member=a, shift="normal")
            DutyAssignment.objects.create(period=p, date=d, cell="slot0", member=a)
    _leave(a, MON, TUE)
    assert publish.publish(old, MON) == [
        "휴가·사유로 비는 칸: 11/16 장중관제 08:30~09:30(가상가), 11/17 장중관제 08:30~09:30(가상가). 근무표에서 바꾸세요."]
    assert publish.publish(new, TUE) == [  # 11/16 은 여전히 old 가 주인
        "휴가·사유로 비는 칸: 11/17 장중관제 08:30~09:30(가상가). 근무표에서 바꾸세요."]


def test_period_duty_counts_population_skips_people_on_leave(pub, make_member):
    """생성 후보와 같은 모집단: 회차 내내 종일 휴가이거나 시간 휴가가 그날 모든 관제 칸을 막는 사람은 빠진다."""
    p, a = pub
    b, c = make_member("가상나"), make_member("가상다")
    for d in (D, D + timedelta(days=1)):
        Commute.objects.create(period=p, date=d, member=b, shift="normal")
        Commute.objects.create(period=p, date=d, member=c, shift="normal")
    assert [n for n, _ in stats.period_duty_counts(p)[0]] == ["가상나", "가상다", "가상가"]
    _leave(b, D, D + timedelta(days=1))
    _leave(c, D, st=T(0), et=T(23, 59))  # 첫날 모든 관제 칸을 막는다
    _leave(c, D + timedelta(days=1))
    assert [n for n, _ in stats.period_duty_counts(p)[0]] == ["가상가"]
    Leave.objects.filter(user=c, start=D + timedelta(days=1)).delete()  # 하루라도 후보면 남는다
    assert [n for n, _ in stats.period_duty_counts(p)[0]] == ["가상다", "가상가"]


def test_publish_gap_warning_caps_at_ten(make_member, it_board, fixed_today):
    fixed_today(date(2026, 11, 1))
    a = make_member("가상가")
    p = Period.objects.create(board=it_board, name="p", start_date=MON, end_date=TUE, status=S.GENERATED)
    for d in (MON, TUE):
        Commute.objects.create(period=p, date=d, member=a, shift="normal")
        for i in range(6):  # 이틀 × 6칸 = 12칸
            DutyAssignment.objects.create(period=p, date=d, cell=f"slot{i}", member=a)
    _leave(a, MON, TUE)
    [msg] = publish.publish(p, MON)
    assert msg.startswith("휴가·사유로 비는 칸: 11/16 장중관제 ") and msg.endswith(" 외 2칸. 근무표에서 바꾸세요.")
    assert msg.count("(가상가)") == 10
