"""도움말: 권한별 사용법 영상, 영상 전달(Range), 첫 로그인 팝업·다시 보지 않기."""
import pytest
from django.urls import reverse

from duty.models import User
from tests.it_defs import OPS_STEPS

BODY = bytes(range(256)) * 4  # 가짜 영상 1024바이트


@pytest.fixture
def videos(settings, tmp_path):
    for name in ("member", "manager", "admin"):
        (tmp_path / f"{name}.mp4").write_bytes(BODY)
    settings.HELP_VIDEO_DIR = tmp_path
    return tmp_path


@pytest.fixture
def people(make_member, admin_user, depts):
    member = make_member("가", user=True)
    manager = make_member("나", user=True)
    depts["MEMS"].input_group.user_set.add(manager)
    return {"member": member, "manager": manager, "admin": admin_user}


@pytest.mark.parametrize("who,seen", [
    ("member", ["member"]), ("manager", ["member", "manager"]), ("admin", ["member", "manager", "admin"]),
])
def test_help_page_lists_videos_by_role(client, people, videos, who, seen):
    client.force_login(people[who])
    body = client.get("/help/").content.decode()
    for name in ("member", "manager", "admin"):
        assert (f"/help/video/{name}.mp4" in body) == (name in seen), name
    assert 'href="/help/telegram/"' in body and 'href="/help/calendar/"' in body


@pytest.mark.parametrize("who,name,code", [
    ("member", "member", 200), ("member", "manager", 403), ("member", "admin", 403),
    ("manager", "manager", 200), ("manager", "admin", 403), ("admin", "admin", 200), ("admin", "manager", 200),
])
def test_video_permission(client, people, videos, who, name, code):
    client.force_login(people[who])
    r = client.get(f"/help/video/{name}.mp4")
    assert r.status_code == code
    if code == 200:
        assert r["Content-Type"] == "video/mp4" and r["Accept-Ranges"] == "bytes"
        assert b"".join(r.streaming_content if r.streaming else [r.content]) == BODY


def test_video_needs_login_and_known_name(client, people, videos):
    r = client.get("/help/video/member.mp4")  # 일반 사용자 영상은 로그인 전에도(가짜 데이터)
    assert r.status_code == 200
    r.close()
    for name in ("manager", "admin"):
        r = client.get(f"/help/video/{name}.mp4")
        assert r.status_code == 302 and r.url.startswith("/login/")
    client.force_login(people["admin"])
    assert client.get("/help/video/nope.mp4").status_code == 404
    (videos / "member.mp4").unlink()
    assert client.get("/help/video/member.mp4").status_code == 404  # 아직 녹화 전


@pytest.mark.parametrize("rng,status,part,crange", [
    ("bytes=0-9", 206, BODY[:10], "bytes 0-9/1024"),
    ("bytes=1000-", 206, BODY[1000:], "bytes 1000-1023/1024"),
    ("bytes=-4", 206, BODY[-4:], "bytes 1020-1023/1024"),
    ("bytes=10-99999", 206, BODY[10:], "bytes 10-1023/1024"),
])
def test_video_range(client, people, videos, rng, status, part, crange):
    """아이폰 Safari 는 Range 로 조각을 받아야 재생한다."""
    client.force_login(people["member"])
    r = client.get("/help/video/member.mp4", HTTP_RANGE=rng)
    assert r.status_code == status and b"".join(r.streaming_content) == part
    assert r["Content-Range"] == crange and r["Content-Length"] == str(len(part))


def test_video_range_unsatisfiable(client, people, videos):
    client.force_login(people["member"])
    r = client.get("/help/video/member.mp4", HTTP_RANGE="bytes=2000-")
    assert r.status_code == 416 and r["Content-Range"] == "bytes */1024"


def test_welcome_popup_on_login_until_dismissed(client, people, videos):
    u = people["member"]
    client.post(reverse("login"), {"username": u.username, "password": "unused-Pw-123"})
    assert 'id="help-welcome"' in client.get("/").content.decode()  # 로그인 직후 한 번
    assert 'id="help-welcome"' not in client.get("/").content.decode()  # 같은 로그인 안에서는 다시 안 뜬다
    client.logout()
    client.post(reverse("login"), {"username": u.username, "password": "unused-Pw-123"})
    assert 'id="help-welcome"' in client.get("/").content.decode()  # 그냥 닫았으면 다음 로그인에 또
    r = client.post("/help/dismiss/")
    assert r.status_code in (200, 204) and User.objects.get(pk=u.pk).help_dismissed
    client.logout()
    client.post(reverse("login"), {"username": u.username, "password": "unused-Pw-123"})
    assert 'id="help-welcome"' not in client.get("/").content.decode()
    assert "/help/" in client.get("/").content.decode()  # 메뉴의 도움말에서는 언제든


def test_welcome_popup_waits_for_password_change(client, make_member, videos):
    from duty.services.accounts import issue_account
    u = make_member("다")
    pw = issue_account(u)
    client.post(reverse("login"), {"username": u.username, "password": pw})
    assert 'id="help-welcome"' not in client.get(reverse("password_change")).content.decode()


def test_dismiss_requires_post(client, people):
    client.force_login(people["member"])
    assert client.get("/help/dismiss/").status_code == 405


def test_popup_flag_survives_partial_responses(client, people, videos):
    """부분 응답(근무 변경 팝업·manifest)이 먼저 와도 팝업 표시 기회를 잃지 않는다."""
    u = people["member"]
    client.post(reverse("login"), {"username": u.username, "password": "unused-Pw-123"})
    client.get("/manifest.webmanifest")
    client.get("/cell/2026-11-10/normal/")
    assert 'id="help-welcome"' in client.get("/").content.decode()


def test_video_range_huge_number(client, people, videos):
    client.force_login(people["member"])
    r = client.get("/help/video/member.mp4", HTTP_RANGE="bytes=" + "9" * 5000 + "-")
    assert r.status_code in (200, 416)  # 500 이 아니면 된다(형식 밖은 전체 응답)
    r.close()


def test_help_page_has_text_steps(client, people, videos):
    client.force_login(people["admin"])
    body = client.get("/help/").content.decode()
    assert body.count("글로 보기") == 3 and "취합 마감" in body



def test_public_help_before_login(client, db, videos):
    """로그인 화면의 버튼으로 들어가는 도움말: 로그인 안내 + 일반 사용자 영상만, 권한 영상·설정 도움말은 숨김."""
    login = client.get("/login/").content.decode()
    assert 'href="/help/"' in login and "사용법" in login
    body = client.get("/help/").content.decode()
    assert "멤버 코드" in body and "15분" in body and "/help/video/member.mp4" in body
    assert "/help/video/manager.mp4" not in body and "/help/video/admin.mp4" not in body
    assert 'href="/help/telegram/"' not in body and "로그인" in body



def test_range_is_capped_and_streamed(client, people, settings, tmp_path):
    """공개 영상: 큰 Range 도 한 번에 최대 1MB 를 조금씩 보내고(메모리 고정), HEAD 는 파일을 읽지 않는다."""
    big = bytes(range(256)) * (5 * 4096)  # 5MB
    (tmp_path / "member.mp4").write_bytes(big)
    settings.HELP_VIDEO_DIR = tmp_path
    r = client.get("/help/video/member.mp4", HTTP_RANGE="bytes=0-")
    assert r.status_code == 206 and r.streaming
    body = b"".join(r.streaming_content)
    assert body == big[:1 << 20] and r["Content-Range"] == f"bytes 0-{(1 << 20) - 1}/{len(big)}"
    from unittest import mock
    with mock.patch("builtins.open", side_effect=AssertionError("HEAD 가 파일을 열었다")):
        h = client.head("/help/video/member.mp4", HTTP_RANGE="bytes=0-")
        assert h.status_code == 206 and h["Content-Length"] == str(1 << 20)
        h = client.head("/help/video/member.mp4")  # Range 없는 HEAD 도
        assert h.status_code == 200 and h["Content-Length"] == str(len(big)) and h["Accept-Ranges"] == "bytes"


def test_steps_mention_month_view():
    """사용법 글에도 월간 보기가 있다(영상에서 보여 주는 것과 같게)."""
    from duty.help import STEPS
    assert any("[월간]" in s for s in STEPS["member"])
    assert any("[월간]" in s for s in STEPS["admin"])


def test_video_roles_follow_groups_not_staff(client, videos, it_board, make_member):
    def status(name):
        r = client.get(f"/help/video/{name}.mp4")
        r.close()  # 실패할 때(200)도 파일을 닫는다
        return r.status_code

    staff = User.objects.create_user("st", password="unused-Pw-123", name="스태프", is_staff=True)
    client.force_login(staff)
    assert [status(n) for n in ("manager", "admin")] == [403, 403]
    m = make_member("가", user=True)
    it_board.admin_group.user_set.add(m)
    client.force_login(m)
    assert [status(n) for n in ("manager", "admin")] == [200, 200]


def test_steps_cover_phase2_member_features():
    """2단계 새 기능(근무표 고르기·글씨 크기·점심당번·사유·보기 전용·메모·휴장일)이 사용법 글에 있다."""
    from duty.help import STEPS
    text = "\n".join(STEPS["member"])
    for word in ("[근무표: ", "[보기]", "[내 근무표만 보기]", "보기만", "보기 전용", "[가]", "점심당번", "(휴가)", "사유",
                 "메모", "근무 없음", "휴장일"):
        assert word in text, word


def test_period_text_help_for_every_board_admin(client, people, videos):
    """근무표 관리자 모두에게 글 도움말 하나(근무표 통합 2단계). 단계 줄은 내가 관리하는 근무표마다 그 근무표의 단계 이름으로."""
    from duty.models import Board
    client.force_login(people["member"])
    member_body = client.get("/help/").content.decode()  # 모두에게 보이는 글은 '휴가 등록'뿐
    assert "휴가 등록" in member_body and "회차 운영(단계" not in member_body
    client.force_login(people["admin"])
    body = client.get("/help/").content.decode()
    assert body.index("<h4>사용법 영상</h4>") < body.index("<h4>글 도움말</h4>") < body.index("회차 운영(단계·출근표·생성·배포)")
    assert "<li>IT 당번표: 작성 중 → 취합 중 → 마감 → 생성됨 → 배포됨</li>" in body and "운영팀" not in body
    Board.objects.create(code="ops", name="운영팀", **OPS_STEPS).admin_group.user_set.add(people["admin"])
    body = client.get("/help/").content.decode()
    assert body.index("<li>IT 당번표: 작성 중") < body.index("<li>운영팀: 입력 중 → 확정 → 배포됨</li>")
    for word in ("[2주 전 기준으로 채우기]", "[지난주와 같게]", "[표 저장]", "[확정 취소]", "[배포…]", "[생성 방식]"):
        assert word in body, word
    assert "직접 입력" not in body
    assert body.count("글로 보기") == 3  # 영상 글은 그대로, 글 도움말은 영상이 없다
    assert client.get("/help/video/period.mp4").status_code == 404


def test_manager_text_explains_fill(client, people, videos):
    """채우기 버튼은 입력 담당자에게도 보이므로(2단계) 출근표 입력 글에 설명이 있다."""
    client.force_login(people["manager"])
    body = client.get("/help/").content.decode()
    assert "[지난주와 같게]" in body and "[2주 전 기준으로 채우기]" in body and "회차 운영(단계" not in body


def test_settings_text_help_for_board_admins(client, people, videos):
    """[근무표 설정] 글 도움말(근무표 통합 3단계): 관리자에게만, 단계 줄 없이."""
    client.force_login(people["manager"])
    assert "근무표 설정(사람·관리자·입력 담당자·근무 정의·단계)" not in client.get("/help/").content.decode()
    client.force_login(people["admin"])
    body = client.get("/help/").content.decode()
    i = body.index("근무표 설정(사람·관리자·입력 담당자·근무 정의·단계)")
    assert body.index("회차 운영(단계·출근표·생성·배포)") < i
    part = body[i:]
    for word in ("[근무표 설정]", "나 자신과 퇴사한 관리자", "[부서 저장]", "[그래도 저장]", "회차 단계", "슈퍼유저",
                 "[계정 발급]", "1:1로만", "띄어쓰기 없이", "[비밀번호 초기화]", "[다시 재직]", "관리자 계정"):
        assert word in part, word
    assert "IT 당번표: 작성 중" not in part  # 단계 줄은 '회차 운영' 글에만


def test_steps_cover_roster_redesign_features():
    """근무표 화면 개선(2026-11-23) 기능이 사용법 글에 있다(영상과 같은 순서)."""
    from duty.help import STEPS
    text = "\n".join(STEPS["member"])
    for word in ("빨간 이름표", "'오늘'", "다른 사람 흐리게", "관제 10명", "토·일", "흐리게(가로줄)", "좌우로 밀어도", "일요일부터",
                 "N월 내 근무", "[엑셀 ▾]", "메모 알림은 근무표 관리자가", "텔레그램과 같습니다"):
        assert word in text, word
    assert "토·일 칸에도 메모" in "\n".join(STEPS["admin"])


def test_admin_video_only_for_boards_with_slots(client, make_member, videos):
    """관제 없는 근무표만 관리하는 사람에게는 IT 화면으로 찍은 관리자 영상 대신 글 도움말만(PLAN-HELP-2)."""
    from duty.models import Board
    u = make_member("다", user=True)
    Board.objects.create(code="ops", name="운영팀", **OPS_STEPS).admin_group.user_set.add(u)
    client.force_login(u)
    body = client.get("/help/").content.decode()
    assert "/help/video/admin.mp4" not in body and "회차 운영(단계·출근표·생성·배포)" in body
    assert client.get("/help/video/admin.mp4").status_code == 403


def test_admin_text_points_to_settings_not_admin_menu():
    """계정 일은 [근무표 설정]에서(PLAN-HELP-1), 배포는 알림을 따로 보내지 않는다(PLAN-HELP-3)."""
    from duty.help import STEPS
    text = "\n".join(STEPS["admin"])
    assert "[근무표 설정]" in text and "계정·부서·알림 설정은 [관리]에서" not in text
    assert "알림이 나갑니다" not in text


def test_install_guide_open_before_login_and_linked(client, people):
    """앱(PWA) 설치 안내: 로그인 전에도 열리고, 도움말 첫 화면에서 로그인 전·후 모두 링크가 보인다."""
    body = client.get("/help/install/").content.decode()
    assert "홈 화면에 추가" in body and "안드로이드" in body and "아이폰" in body and "PC" in body
    assert 'href="/help/install/"' in client.get("/help/").content.decode()
    client.force_login(people["member"])
    assert 'href="/help/install/"' in client.get("/help/").content.decode()
