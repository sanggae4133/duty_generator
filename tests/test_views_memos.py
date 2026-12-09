"""메모 화면: 날 메모·근무 없음(칸 덮기), 주 메모(주간 표 위·월간 그 주 행 아래), 달 메모(표 아래), 관리 그룹만 [메모] 팝업.
이름은 모두 가상."""
from datetime import date

import pytest

from duty.models import ChangeLog, Commute, Memo, Period

D = date(2026, 11, 18)  # 수요일
MON = date(2026, 11, 16)


@pytest.fixture
def world(make_member, fixed_today, it_board):
    fixed_today(MON)
    p = Period.objects.create(board=it_board, name="p", start_date=MON, end_date=date(2026, 11, 20),
                              status=Period.Status.PUBLISHED, overwrite_from=MON)
    m = make_member("가", user=True)
    for x in (D, date(2026, 11, 19)):
        Commute.objects.create(period=p, date=x, member=m, shift="normal")
    return p, m


def memo(it_board, scope, d, text, no_work=False):
    return Memo.objects.create(board=it_board, scope=scope, date=d, text=text, no_work=no_work)


# ── 보이기 ──

@pytest.mark.parametrize("url", [f"/?view=week&date={D}", f"/?view=month&date={D}", f"/day/{D}/"])
def test_day_memo_line_above_assignments(client, world, it_board, url):
    memo(it_board, "day", D, "전산 점검")
    client.force_login(world[1])
    body = client.get(url).content.decode()
    assert '<p class="memo">전산 점검</p>' in body and ">가<" in body


@pytest.mark.parametrize("url", [f"/?view=week&date={D}", f"/?view=month&date={D}"])
def test_no_work_covers_cell(client, world, it_board, url):
    memo(it_board, "day", D, "임시 휴무", no_work=True)
    Commute.objects.filter(date=D).delete()
    ChangeLog.objects.create(by=world[1], period=world[0], date=D, cell="normal", before=world[1])  # 지운 기록
    client.force_login(world[1])
    body = client.get(url).content.decode()
    assert '<p class="nowork">임시 휴무</p>' in body
    assert "<s>가</s>" not in body  # 지운 사람 취소선도 덮는다
    assert f'/cell/{D}/' not in body and f'/cell/2026-11-19/' in body  # 근무 없음 날만 칸 링크가 없다


def test_no_work_without_text_and_without_roster(client, world, it_board):
    memo(it_board, "day", date(2026, 11, 23), "", no_work=True)  # 배포 회차 밖(근무표 없음) 날에도 보인다
    client.force_login(world[1])
    body = client.get("/?view=week&date=2026-11-23").content.decode()
    assert '<p class="nowork">근무 없음</p>' in body and "근무표 없음" in body  # 23일은 덮고, 24~27일은 근무표 없음


def test_day_page_no_work_shows_cells_to_add(client, world, it_board):
    """하루 화면은 근무 없음 글 아래 칸을 보여 준다(필요한 사람을 여기서 넣는다)."""
    memo(it_board, "day", D, "임시 휴무", no_work=True)
    Commute.objects.filter(date=D).delete()
    client.force_login(world[1])
    body = client.get(f"/day/{D}/").content.decode()
    assert '<p class="nowork">임시 휴무</p>' in body and 'class="dcell"' in body and "바꾸기" in body


@pytest.mark.parametrize("url", [f"/?view=week&date={D}", f"/?view=month&date={D}"])
def test_no_work_day_shows_people_added(client, world, it_board, url):
    memo(it_board, "day", D, "임시 휴무", no_work=True)  # world 의 D 출근표(가)는 근무 없음 뒤에 넣은 것으로 본다
    client.force_login(world[1])
    body = client.get(url).content.decode()
    assert '<p class="nowork">임시 휴무</p>' in body and f'/cell/{D}/' in body


def test_memo_form_on_no_work_day_does_not_ask_to_clear_again(admin_client_ok, world, it_board):
    memo(it_board, "day", D, "임시 휴무", no_work=True)
    body = admin_client_ok.get(f"/memo/day/{D}/").content.decode()
    assert 'data-affected="0"' in body


def test_week_memo_above_table_in_week_view(client, world, it_board):
    memo(it_board, "week", MON, "토요일 근무: 가")
    client.force_login(world[1])
    body = client.get(f"/?view=week&date={D}").content.decode()
    assert "토요일 근무: 가" in body and body.index("토요일 근무: 가") < body.index('id="roster"')


def test_week_memo_row_under_its_week_in_month_view(client, world, it_board):
    memo(it_board, "week", MON, "셋째 주 메모")
    client.force_login(world[1])
    body = client.get(f"/?view=month&date={D}").content.decode()
    i = body.index("셋째 주 메모")
    assert body.rindex(">20<", 0, i) > body.rindex(">16<", 0, i)  # 그 주(16~20일) 행 뒤
    assert body.index(">23<") > i and 'class="wmemo"' in body  # 다음 주 행 앞
    assert body.count('class="wmemo"') == 1  # 메모 없는 주는 줄을 만들지 않는다(관리자가 아니면)
    assert "<small>11/16 주 메모:</small> <span>셋째 주 메모</span>" in body  # 어느 주인지 월요일 날짜로
    assert "<small>주 메모</small>" in client.get(f"/?view=week&date={D}").content.decode()  # 주간은 표 위 한 주라 날짜 없음


def test_month_memo_below_table(client, world, it_board):
    memo(it_board, "month", date(2026, 11, 1), "본부 점심: 가")
    client.force_login(world[1])
    for url in (f"/?view=month&date={D}", f"/?view=week&date={D}"):
        body = client.get(url).content.decode()
        assert body.index("본부 점심: 가") > body.index("</table>")
    assert "본부 점심: 가" not in client.get("/?view=month&date=2026-12-02").content.decode()  # 12월 달력엔 11월 메모 없음


def test_memo_text_is_escaped(client, world, it_board):
    memo(it_board, "day", D, "<b>x</b>")
    client.force_login(world[1])
    assert "&lt;b&gt;x&lt;/b&gt;" in client.get(f"/day/{D}/").content.decode()


# ── 관리 그룹만 [메모] ──

def test_memo_links_only_for_admin(client, world, admin_user):
    client.force_login(world[1])
    for url in (f"/?view=week&date={D}", f"/?view=month&date={D}", f"/day/{D}/"):
        assert "/memo/" not in client.get(url).content.decode()
    client.force_login(admin_user)
    week = client.get(f"/?view=week&date={D}").content.decode()
    assert f'hx-get="/memo/day/{D}/?next=' in week and f'/memo/week/{MON}/' in week and "/memo/month/2026-11-01/" in week
    month = client.get(f"/?view=month&date={D}").content.decode()
    assert month.count('class="wmemo"') == 5  # 11월 달력(일요일 시작) 5주 모두 [메모] 줄
    assert f"/memo/day/{D}/" in client.get(f"/day/{D}/").content.decode()


def test_popup_requires_admin(client, world):
    client.force_login(world[1])
    assert client.get(f"/memo/day/{D}/").status_code == 404
    assert client.post(f"/memo/day/{D}/", {"text": "x"}).status_code == 404
    assert not Memo.objects.exists()


def test_popup_form(admin_client_ok, world, it_board):
    memo(it_board, "week", MON, "기존 메모")
    body = admin_client_ok.get(f"/memo/week/{D}/").content.decode()  # 수요일로 열어도 그 주 월요일 메모
    assert "11/16 주 메모" in body and "기존 메모" in body and 'name="no_work"' not in body and "메모 지우기" in body
    body = admin_client_ok.get(f"/memo/day/{D}/").content.decode()
    assert 'name="no_work"' in body and 'data-affected="1"' in body and "메모 지우기" not in body
    assert "되돌릴 수 없습니다" in body  # 근무 없음 확인창: 지운 근무는 메모를 지워도 돌아오지 않는다
    assert admin_client_ok.get(f"/memo/year/{D}/").status_code == 404


def test_post_saves_and_redirects(admin_client_ok, world):
    r = admin_client_ok.post(f"/memo/month/{D}/", {"text": "본부 점심", "next": f"/?view=month&date={D}"})
    assert r.status_code == 302 and r.url == f"/?view=month&date={D}"
    assert Memo.objects.get().date == date(2026, 11, 1)


def test_post_no_work_needs_confirm(admin_client_ok, world):
    r = admin_client_ok.post(f"/memo/day/{D}/", {"text": "휴무", "no_work": "1"}, follow=True)
    assert "1명의 근무가 지워집니다" in r.content.decode() and not Memo.objects.exists()
    r = admin_client_ok.post(f"/memo/day/{D}/", {"text": "휴무", "no_work": "1", "confirm": "1"}, follow=True)
    assert "1명의 근무를 지웠습니다" in r.content.decode()
    assert Memo.objects.get().no_work and not Commute.objects.filter(date=D).exists()


def test_post_delete(admin_client_ok, world, it_board):
    m = memo(it_board, "day", D, "행사")
    admin_client_ok.post(f"/memo/day/{D}/", {"memo_id": m.pk, "delete": "1"})
    assert not Memo.objects.exists()


def test_post_no_work_stale_count_asks_again(admin_client_ok, world):
    r = admin_client_ok.post(f"/memo/day/{D}/", {"text": "휴무", "no_work": "1", "confirm": "3"}, follow=True)
    assert "1명의 근무가 지워집니다" in r.content.decode() and not Memo.objects.exists()


def test_delete_is_in_danger_zone(admin_client_ok, world, it_board):
    memo(it_board, "day", D, "행사")
    body = admin_client_ok.get(f"/memo/day/{D}/").content.decode()
    assert body.index("위험 구역") < body.index('class="danger-btn">메모 지우기')
    assert body.index("</form>") < body.index("위험 구역")  # 저장 폼 밖, 맨 아래


def test_no_work_day_hides_cleared_people(client, world, it_board):
    """근무 없음으로 지운 사람의 취소선은 그리지 않는다(글이 대신). 그 뒤 넣은 사람만 보인다."""
    memo(it_board, "day", D, "임시 휴무", no_work=True)
    ChangeLog.objects.create(by=world[1], period=world[0], date=D, cell="dawn", before=world[1])  # 지운 기록
    client.force_login(world[1])
    for url in (f"/?view=week&date={D}", f"/day/{D}/"):
        assert "<s>가</s>" not in client.get(url).content.decode()


# ── 읽기 범위(2026-12-09) ──

from duty.services import memos as memo_svc  # noqa: E402

DD = date(2026, 11, 18)


@pytest.fixture
def seen(make_member, admin_user, it_board, fixed_today):
    fixed_today(date(2026, 11, 16))
    dev = make_member("개발가", user=True)
    staff = make_member("직원나", type="직원", user=True)
    memo_svc.create(admin_user, it_board, "day", DD, "모두 보는 글")
    memo_svc.create(admin_user, it_board, "day", DD, "관리자 비밀", audience="admins")
    m, _ = memo_svc.create(admin_user, it_board, "day", DD, "개발자만 글", audience="pick", depts=["MEMS"], types=["개발자"])
    Memo.objects.filter(pk=m.pk).update(created_by=None)  # 쓴 사람 예외를 없애 '관리자라도 범위 밖이면 못 본다'를 시험
    memo_svc.create(admin_user, it_board, "week", DD, "주 관리자 글", audience="admins")
    return dev, staff, admin_user


@pytest.mark.parametrize("url", ["/?view=week&date=2026-11-18", "/?view=month&date=2026-11-18", "/day/2026-11-18/"])
def test_pages_show_only_readable_memos(seen, client, url):
    dev, staff, admin = seen
    client.force_login(staff)
    body = client.get(url).content.decode()
    assert "모두 보는 글" in body and "관리자 비밀" not in body and "개발자만 글" not in body and "주 관리자 글" not in body
    client.force_login(dev)
    body = client.get(url).content.decode()
    assert "개발자만 글" in body and "관리자 비밀" not in body
    client.force_login(admin)
    body = client.get(url).content.decode()
    assert "관리자 비밀" in body and "개발자만 글" not in body  # 관리자라도 범위 밖이면 못 본다
    assert "관리자만" in body  # 꼬리표


def test_hidden_memo_does_not_light_month_dot(make_member, admin_user, it_board, client, fixed_today):
    fixed_today(date(2026, 11, 16))
    staff = make_member("직원나", type="직원", user=True)
    memo_svc.create(admin_user, it_board, "day", DD, "관리자 비밀", audience="admins")
    client.force_login(staff)
    body = client.get("/?view=month&date=2026-11-18").content.decode()
    assert "mdot" not in body
    memo_svc.create(admin_user, it_board, "day", DD, "모두 보는 글")  # 양성 대조: 전체 공개면 켜진다
    assert "mdot" in client.get("/?view=month&date=2026-11-18").content.decode()


def test_no_work_after_plain_memo_still_covers(make_member, admin_user, it_board, client, fixed_today):
    """일반 메모가 먼저 생긴 날에도 근무 없음 판정·줄이 맞다."""
    fixed_today(date(2026, 11, 16))
    memo_svc.create(admin_user, it_board, "day", DD, "먼저 쓴 글")
    memo_svc.create(admin_user, it_board, "day", DD, "부서 행사", no_work=True)
    client.force_login(admin_user)
    body = client.get("/day/2026-11-18/").content.decode()
    assert body.count("부서 행사") == 1 and "먼저 쓴 글" in body


def test_popup_lists_edits_and_creates(seen, client, it_board):
    dev, staff, admin = seen
    client.force_login(admin)
    body = client.get("/memo/day/2026-11-18/").content.decode()
    assert "모두 보는 글" in body and "관리자 비밀" in body and "개발자만 글" not in body  # 고칠 수 있는 것만
    assert 'name="audience"' in body and 'name="depts"' in body and 'name="types"' in body and "새 메모" in body
    mid = Memo.objects.get(text="모두 보는 글").pk
    r = client.post("/memo/day/2026-11-18/", {"memo_id": mid, "text": "고친 글", "audience": "all", "next": "/"})
    assert r.status_code == 302 and Memo.objects.get(pk=mid).text == "고친 글"
    client.post("/memo/day/2026-11-18/", {"text": "새 글", "audience": "pick", "depts": ["MEMS"], "types": ["직원"], "next": "/"})
    assert Memo.objects.filter(text="새 글", audience="pick").exists()


def test_popup_rejects_foreign_memo_ids(seen, client, it_board):
    dev, staff, admin = seen
    client.force_login(admin)
    hidden = Memo.objects.get(text="개발자만 글")
    r = client.post("/memo/day/2026-11-18/", {"memo_id": hidden.pk, "delete": "1", "next": "/"})
    assert r.status_code == 404 and Memo.objects.filter(pk=hidden.pk).exists()
    other_day = Memo.objects.get(text="모두 보는 글").pk
    r = client.post("/memo/day/2026-11-19/", {"memo_id": other_day, "text": "x", "audience": "all", "next": "/"})
    assert r.status_code == 404


def test_popup_still_admin_only(seen, client):
    dev, staff, admin = seen
    client.force_login(staff)
    assert client.get("/memo/day/2026-11-18/").status_code == 404


def test_post_save_message_counts_readers(admin_client_ok, make_member, it_board, fixed_today):
    from duty.models import Board
    fixed_today(date(2026, 11, 16))
    make_member("가", user=True)
    make_member("나", user=True)
    Board.objects.filter(pk=it_board.pk).update(notify_memos=True)
    r = admin_client_ok.post("/memo/day/2026-11-18/", {"text": "알림글", "audience": "all", "notify": "1"}, follow=True)
    assert "2명에게 알림을 보냅니다" in r.content.decode()
    r = admin_client_ok.post("/memo/day/2026-11-18/", {"text": "조용한 글", "audience": "all"}, follow=True)
    assert "알림을 보냅니다" not in r.content.decode()


def test_popup_delete_without_memo_id_is_404(admin_client_ok, world):
    assert admin_client_ok.post(f"/memo/day/{D}/", {"delete": "1", "text": "x", "audience": "all"}).status_code == 404
    assert not Memo.objects.exists()
