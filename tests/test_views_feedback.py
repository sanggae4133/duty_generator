from datetime import timedelta

import pytest
from django.utils import timezone

from duty.models import Feedback, User


@pytest.fixture
def me(make_member):
    return make_member("가나", user=True)


@pytest.fixture
def su(db):
    return User.objects.create_user("root1", password="unused-Pw-123", name="슈퍼", is_staff=True, is_superuser=True)


def mk(user, **kw):
    d = dict(created_by=user, kind="bug", text="내용", page="/x", created_at=timezone.now())
    d.update(kw)
    return Feedback.objects.create(**d)


def test_login_required(client):
    r = client.get("/feedback/")
    assert r.status_code == 302 and "/login" in r.url


def test_submit_saves_and_redirects(client, me):
    client.force_login(me)
    r = client.post("/feedback/", {"kind": "idea", "text": " 좋아요 ", "page": "/day/?name=가상"})
    assert r.status_code == 302 and r.url == "/feedback/"
    fb = Feedback.objects.get()
    assert (fb.kind, fb.text, fb.page, fb.created_by) == ("idea", "좋아요", "/day/", me)
    assert "보냈습니다. 관리자가 확인합니다." in client.get("/feedback/").content.decode()


def test_submit_error_keeps_input(client, me):
    client.force_login(me)
    r = client.post("/feedback/", {"kind": "bug", "text": "   ", "page": "/x"})
    body = r.content.decode()
    assert r.status_code == 200 and "내용을 쓰세요." in body and not Feedback.objects.exists()
    r = client.post("/feedback/", {"kind": "zzz", "text": "abc", "page": "/x"})
    assert "종류를 고르세요." in r.content.decode() and ">abc</textarea>" in r.content.decode()


def test_only_mine_and_new_always_shown(client, me, make_member):
    other = make_member("다라", user=True)
    mk(other, text="남의제보")
    for i in range(25):
        mk(me, text=f"신규{i}")
    for i in range(25):
        mk(me, text=f"처리{i}", status="rejected", reply="안됩니다")
    client.force_login(me)
    body = client.get("/feedback/?from=/day/").content.decode()
    assert "남의제보" not in body
    assert all(f"신규{i}<" in body for i in range(25))
    assert sum(f"처리{i}<" in body for i in range(25)) == 20
    assert "안됩니다" in body and 'name="page" value="/day/"' in body


def test_status_issue_link_and_escape(client, me, settings):
    settings.REPO_URL = "https://github.com/example/duty"
    mk(me, text="<script>alert(1)</script>", status="issued", issue_number=7, reply="<b>답</b>")
    client.force_login(me)
    body = client.get("/feedback/").content.decode()
    assert "<script>alert(1)" not in body and "&lt;script&gt;" in body and "&lt;b&gt;답" in body
    assert 'href="https://github.com/example/duty/issues/7"' in body and "#7" in body


def test_footer_link(client, me, settings):
    settings.REPO_URL = ""
    assert "문제·개선 알리기" not in client.get("/login/").content.decode()
    client.force_login(me)
    body = client.get("/me/").content.decode()
    assert 'href="/feedback/?from=%2Fme%2F"' in body
    assert "문제·개선 알리기" in client.get("/help/").content.decode()


def test_admin_detail(client, su, me, settings):
    settings.REPO_URL = "https://github.com/example/duty"
    fb = mk(me, text='<script>"x"</script>', page="/day/")
    client.force_login(su)
    body = client.get(f"/admin/duty/feedback/{fb.pk}/change/").content.decode()
    assert "<script>\"x\"" not in body and "&lt;script&gt;" in body
    assert "[제보]" in body and f"앱 제보 ID: {fb.pk}" in body
    assert 'href="https://github.com/example/duty/issues/new?labels=%EC%A0%9C%EB%B3%B4%2Cbug"' in body
    assert 'target="_blank" rel="noopener"' in body and "저장소는 공개입니다" in body
    assert client.get("/admin/duty/feedback/").status_code == 200
    assert client.get("/admin/duty/feedback/add/").status_code == 403


def test_admin_issue_number_error_not_500(client, su, me):
    fb = mk(me)
    client.force_login(su)
    url = f"/admin/duty/feedback/{fb.pk}/change/"
    r = client.post(url, {"status": "issued", "issue_number": "", "reply": ""})
    assert r.status_code == 200 and Feedback.objects.get().status == "new"
    r = client.post(url, {"status": "issued", "issue_number": "5", "reply": "ok"})
    assert r.status_code == 302 and Feedback.objects.get().issue_number == 5


def test_post_without_csrf_token_is_refused(me):
    from django.test import Client
    c = Client(enforce_csrf_checks=True)
    c.force_login(me)
    assert c.post("/feedback/", {"kind": "bug", "text": "가상"}).status_code == 403
