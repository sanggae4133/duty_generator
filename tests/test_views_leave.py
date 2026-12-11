"""휴가 화면(설계 2026-12-11-leave "화면"): /leave/ 등록·달 목록·지우기, 메뉴, 근무표 이름표의 휴가 표시와 빈 칸(.gap),
근무 변경 창. 이름은 모두 가상."""
import re
from datetime import date, datetime, time
from pathlib import Path

import pytest
from django.utils import timezone

from duty.models import Commute, Department, DutyAssignment, Leave, Period, RosterPref, User

D = date(2026, 11, 10)  # 화요일 = 오늘
NOW = timezone.make_aware(datetime(2026, 11, 9, 9, 0))


def _leave(user, start, end=None, st=None, et=None, kind="휴가", note=""):
    return Leave.objects.create(user=user, kind=kind, start=start, end=end or start, start_time=st, end_time=et,
                                note=note, created_by=user, created_at=NOW)


@pytest.fixture
def w(make_member, fixed_today, it_board, ops_board, admin_user):
    fixed_today(D)
    a, b = make_member("가", user=True), make_member("나", "TMCH", user=True)
    gone = make_member("떠난", active=False)
    ops = User.objects.create_user("OPS001", password="unused-Pw-123", name="운영가", type="직원",
                                   department=Department.objects.get(code="OPS"))
    return {"a": a, "b": b, "gone": gone, "ops": ops, "admin": admin_user}


def _opts(body: str, name: str) -> list[str]:
    sel = re.search(rf'<select name="{name}".*?</select>', body, re.S)
    return re.findall(r"<option[^>]*>([^<]*)</option>", sel[0]) if sel else []


# ── 메뉴·권한 ──

def test_menu_has_leave_after_mine(client, w):
    client.force_login(w["a"])
    body = client.get("/me/").content.decode()
    assert body.index('href="/me/"') < body.index('href="/leave/">휴가</a>') < body.index('href="/alarms/"')


def test_login_required(client, w):
    r = client.get("/leave/")
    assert r.status_code == 302 and r.url.startswith("/login/")


def test_other_board_is_404(client, w):
    client.force_login(w["ops"])
    assert client.get("/leave/").status_code == 200  # 내 근무표(운영팀)
    assert client.get("/leave/?board=it").status_code == 404  # 그 근무표 사람도 관리자도 아니다
    assert client.get("/leave/?board=nope").status_code == 404
    client.force_login(w["admin"])
    assert client.get("/leave/?board=it").status_code == 200


# ── 등록 ──

def test_register_self_and_message(client, w):
    client.force_login(w["a"])
    r = client.post("/leave/", {"kind": "출장", "start": "2026-11-20", "end": "2026-11-21", "note": "부산"}, follow=True)
    body = r.content.decode()
    assert "휴가를 등록했습니다." in body
    x = Leave.objects.get()
    assert (x.user, x.kind, x.start, x.end, x.start_time, x.note, x.created_by) == (
        w["a"], "출장", date(2026, 11, 20), date(2026, 11, 21), None, "부산", w["a"])


def test_register_timed_uses_start_date(client, w):
    client.force_login(w["a"])
    client.post("/leave/", {"kind": "휴가", "start": "2026-11-20", "end": "2026-11-25", "timed": "1",
                            "start_time": "09:00", "end_time": "13:00"})
    x = Leave.objects.get()
    assert (x.start, x.end, x.start_time, x.end_time) == (date(2026, 11, 20), date(2026, 11, 20), time(9), time(13))
    body = client.get("/leave/").content.decode()
    assert "가 휴가 09:00~13:00" in body


def test_error_keeps_input(client, w):
    client.force_login(w["a"])
    r = client.post("/leave/", {"kind": "교육", "start": "2026-11-20", "end": "2026-11-19", "note": "남길 메모"})
    body = r.content.decode()
    assert r.status_code == 200 and "끝 날짜가 시작보다 빠릅니다." in body
    assert 'value="남길 메모"' in body and 'value="2026-11-20"' in body and "<option selected>교육</option>" in body
    assert not Leave.objects.exists()
    r = client.post("/leave/", {"kind": "휴가", "start": "", "end": ""})
    assert r.status_code == 200 and "날짜를 바르게 넣으세요." in r.content.decode()
    r = client.post("/leave/", {"kind": "휴가", "start": "2026-11-20", "end": "2026-11-20", "timed": "1",
                                "start_time": "9시", "end_time": ""})
    assert "시각을 바르게 넣으세요." in r.content.decode() and 'name="timed" value="1" checked' in r.content.decode()


def test_member_cannot_register_past_or_for_others(client, w):
    client.force_login(w["a"])
    r = client.post("/leave/", {"kind": "휴가", "start": "2026-11-09", "end": "2026-11-09"})
    assert r.status_code == 200 and "이 휴가를 등록할 권한이 없습니다." in r.content.decode()
    assert 'name="user"' not in client.get("/leave/").content.decode()  # 사람 고르기는 관리자만
    client.post("/leave/", {"kind": "휴가", "start": "2026-11-20", "end": "2026-11-20", "user": w["b"].pk})
    assert Leave.objects.get().user == w["a"]  # 보낸 사람 번호는 무시하고 나


def test_admin_picks_board_members_only(client, w):
    client.force_login(w["admin"])
    body = client.get("/leave/").content.decode()
    names = _opts(body, "user")
    assert "가" in names and "나" in names and "떠난" not in names and "운영가" not in names
    for bad in (w["gone"], w["ops"]):  # 서버도 다시 확인
        r = client.post("/leave/", {"user": bad.pk, "kind": "휴가", "start": "2026-11-20", "end": "2026-11-20"})
        assert r.status_code == 200 and "근무표에 속한 재직자만 휴가를 등록할 수 있습니다." in r.content.decode()
    assert not Leave.objects.exists()
    client.post("/leave/", {"user": w["b"].pk, "kind": "휴가", "start": "2026-11-02", "end": "2026-11-02"})
    x = Leave.objects.get()
    assert (x.user, x.created_by) == (w["b"], w["admin"])  # 관리자는 지난 날짜·남의 것도


def test_admin_default_is_me_when_member(client, w):
    w["a"].groups.add(w["a"].department.board.admin_group)
    client.force_login(w["a"])
    body = client.get("/leave/").content.decode()
    assert re.search(rf'<option value="{w["a"].pk}" selected>가</option>', body)


# ── 달 목록 ──

def test_month_list_this_board_only_and_escaped(client, w):
    _leave(w["a"], date(2026, 11, 20), date(2026, 11, 23), note="<script>alert(1)</script>")
    _leave(w["b"], date(2026, 11, 20), st=time(9), et=time(13))
    _leave(w["ops"], date(2026, 11, 20), note="운영 메모")
    _leave(w["a"], date(2026, 12, 3), kind="교육")
    client.force_login(w["b"])
    body = client.get("/leave/").content.decode()
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "운영가" not in body and "운영 메모" not in body
    assert "나 휴가 09:00~13:00" in body and "가 휴가" in body
    assert body.count("가 휴가</b>") == 4  # 걸친 날마다(주말 포함 20~23일)
    assert "2026년 11월" in body and "?month=2026-10" in body and "?month=2026-12" in body
    assert "가 교육" not in body
    dec = client.get("/leave/?month=2026-12").content.decode()
    assert "가 교육" in dec and "2026년 12월" in dec
    assert client.get("/leave/?month=bad").status_code == 200


def test_delete_button_and_post(client, w):
    mine = _leave(w["a"], date(2026, 11, 20))
    started = _leave(w["a"], date(2026, 11, 9))
    other = _leave(w["b"], date(2026, 11, 20))
    client.force_login(w["a"])
    body = client.get("/leave/").content.decode()
    assert f"/leave/{mine.pk}/delete/" in body
    assert f"/leave/{started.pk}/delete/" not in body and f"/leave/{other.pk}/delete/" not in body
    assert "confirm(" in body
    assert client.get(f"/leave/{mine.pk}/delete/").status_code == 405
    assert client.post(f"/leave/{other.pk}/delete/").status_code == 404
    assert client.post(f"/leave/{started.pk}/delete/").status_code == 404
    r = client.post(f"/leave/{mine.pk}/delete/", follow=True)
    assert "휴가를 지웠습니다." in r.content.decode() and not Leave.objects.filter(pk=mine.pk).exists()
    client.force_login(w["admin"])
    body = client.get("/leave/?board=it").content.decode()
    assert f"/leave/{started.pk}/delete/" in body and f"/leave/{other.pk}/delete/" in body
    r = client.post(f"/leave/{started.pk}/delete/?board=it")
    assert r.status_code == 302 and "board=it" in r.url


# ── 근무표 이름표 ──

@pytest.fixture
def pub(w, it_board):
    p = Period.objects.create(board=it_board, name="p", start_date=D, end_date=D, status=Period.Status.PUBLISHED)
    Commute.objects.create(period=p, date=D, member=w["a"], shift="normal")
    Commute.objects.create(period=p, date=D, member=w["b"], shift="dinner")
    DutyAssignment.objects.create(period=p, date=D, cell="slot0", member=w["a"])  # 08:30~09:30
    return p


GAP = re.compile(r'<span class="lb exc gap"[^>]*><s><span class="tk">가</span>\(휴가 08:00~10:00\)</s></span>')
PART = re.compile(r'<span class="lb"[^>]*><span class="tk">가</span>\(휴가 08:00~10:00\)</span>')


def test_roster_timed_leave_gap_and_partial(client, w, pub):
    _leave(w["a"], D, st=time(8), et=time(10))
    client.force_login(w["b"])
    for url in ["/?date=2026-11-10", "/?view=month&date=2026-11-10", "/day/2026-11-10/"]:
        body = client.get(url).content.decode()
        assert len(GAP.findall(body)) == 1 and len(PART.findall(body)) == 1, url  # 관제 칸은 빠지고 빈 칸, 근무조는 근무로 치고 글만


def test_roster_full_day_leave_strikes_without_gap(client, w, pub):
    _leave(w["b"], D)  # 저녁 근무조만: 당번 칸이 아니라 빈 칸 아님
    client.force_login(w["a"])
    body = client.get("/?date=2026-11-10").content.decode()
    assert re.search(r'<span class="lb exc"[^>]*><s><span class="tk">나</span>\(휴가\)</s></span>', body)
    assert "lb exc gap" not in body


def test_gap_kept_when_history_off(client, w, pub):
    _leave(w["a"], D)
    _leave(w["b"], D)
    RosterPref.objects.update_or_create(user=w["b"], defaults={"history": False})
    client.force_login(w["b"])
    body = client.get("/day/2026-11-10/").content.decode()  # 하루 화면은 서버가 뺀다: 빈 칸 사람만 남긴다
    assert body.count('class="lb exc gap"') == 1 and '<span class="tk me">나</span>' not in body
    css = (Path(__file__).resolve().parent.parent / "duty/static/duty/app.css").read_text()
    assert ".nohist .lb.exc:not(.gap)" in css and ".histdim .lb.exc:not(.gap)" in css
    assert css.count("--gap:") == 3  # 밝게·어둡게(시스템)·어둡게(고름)


def test_away_cell_is_not_mine(client, w, pub):
    _leave(w["a"], D)
    client.force_login(w["a"])
    assert "mychip" not in client.get("/?date=2026-11-10").content.decode()
    Leave.objects.all().delete()
    _leave(w["a"], D, st=time(8), et=time(10))  # 근무조는 근무로 친다, 관제는 빠진다
    body = client.get("/?date=2026-11-10").content.decode()
    assert 'title="내 근무: 정상"' in body and "08:30 나</span>" not in body


def test_cell_form_reason_reads_commute_only_and_from_shows_label(client, w, pub):
    _leave(w["a"], D)
    client.force_login(w["b"])
    body = client.get("/cell/2026-11-10/normal/").content.decode()
    assert "가 (휴가)" in _opts(body, "before")
    assert "가" in _opts(body, "member") and "가 (휴가)" not in _opts(body, "member")


def test_own_gap_is_red_not_me_pill(client, w, pub):
    _leave(w["a"], D)
    client.force_login(w["a"])
    for url in ["/?date=2026-11-10", "/?view=month&date=2026-11-10", "/day/2026-11-10/"]:
        body = client.get(url).content.decode()
        assert 'class="tk me">가<' not in body, url
        assert re.search(r'<span class="lb exc gap"[^>]*><s><span class="tk">가</span>\(휴가\)</s>', body), url


def test_collapsed_slot_summary_and_legend_show_gap(client, w, pub):
    client.force_login(w["b"])
    body = client.get("/?date=2026-11-10").content.decode()
    assert '<span class="cnt">1명 ▾</span>' in body and "gapn" not in body and "비는 당번 칸" not in body
    _leave(w["a"], D, st=time(8), et=time(10))
    for url in ["/?date=2026-11-10", "/?view=month&date=2026-11-10"]:
        body = client.get(url).content.decode()
        assert '<span class="cnt">1명</span> <b class="gapn">빈 칸 1</b> <span class="cnt">▾</span>' in body, url
        assert '<span class="lb exc gap"><s>빨간 굵은 이름</s></span> = 휴가·사유로 비는 당번 칸, 바꿔야 함' in body, url
    css = (Path(__file__).resolve().parent.parent / "duty/static/duty/app.css").read_text()
    assert ".lb.gap, .gapn {" in css


def test_tz_aware_time_is_rejected(client, w):
    client.force_login(w["a"])
    r = client.post("/leave/", {"kind": "휴가", "start": "2026-11-20", "end": "2026-11-20", "timed": "1",
                                "start_time": "09:00+09:00", "end_time": "13:00"})
    assert r.status_code == 200 and "시각을 바르게 넣으세요." in r.content.decode()
    assert not Leave.objects.exists()


def test_seconds_are_dropped(client, w):
    client.force_login(w["a"])
    client.post("/leave/", {"kind": "휴가", "start": "2026-11-20", "end": "2026-11-20", "timed": "1",
                            "start_time": "09:00:30", "end_time": "13:00:00.5"})
    x = Leave.objects.get()
    assert (x.start_time, x.end_time) == (time(9), time(13))


def test_month_list_query_count_does_not_grow(client, w):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    client.force_login(w["admin"])

    def count():
        with CaptureQueriesContext(connection) as q:
            assert client.get("/leave/?board=it").status_code == 200
        return len(q)

    _leave(w["b"], date(2026, 11, 20))
    count()  # 첫 요청의 세션·캐시 쿼리는 빼고 잰다
    one = count()
    for day in range(21, 25):
        _leave(w["b"], date(2026, 11, day))
    assert count() == one


def test_no_leave_menu_without_department_or_admin(client, w, db):
    u = User.objects.create_user("NODEPT1", password="unused-Pw-123", name="부서없음")
    client.force_login(u)
    body = client.get("/me/").content.decode()
    assert 'href="/leave/"' not in body
    from duty import help as guide
    assert not guide.allowed(u, "leave") and guide.allowed(w["a"], "leave") and guide.allowed(w["admin"], "leave")
