"""Memo 모델 제약(설계 4.8). 서비스를 거치지 않은 쓰기도 DB 가 막는다."""
from datetime import date

import pytest
from django.db import IntegrityError, transaction

from duty.models import Memo

D = date(2026, 11, 18)  # 수요일


# ── 모델 제약 ──

def _bad(**kw):
    with pytest.raises(IntegrityError), transaction.atomic():
        Memo.objects.create(**kw)


def test_constraints(it_board):
    _bad(board=it_board, scope="year", date=D, text="x")
    _bad(board=it_board, scope="week", date=D, text="x")  # 수요일
    _bad(board=it_board, scope="month", date=D, text="x")  # 18일
    _bad(board=it_board, scope="week", date=date(2026, 11, 16), text="x", no_work=True)  # 근무 없음은 날 메모만
    _bad(board=it_board, scope="day", date=D, text="")  # 빈 메모
    Memo.objects.create(board=it_board, scope="week", date=date(2026, 11, 16), text="x")
    Memo.objects.create(board=it_board, scope="month", date=date(2026, 11, 1), text="x")
    Memo.objects.create(board=it_board, scope="day", date=D, text="", no_work=True)


def test_two_plain_memos_same_day_ok(it_board):
    Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="하나")
    Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="둘")
    assert Memo.objects.filter(date=date(2026, 12, 9)).count() == 2


def test_one_no_work_per_day(it_board):
    Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), no_work=True)
    _bad(board=it_board, scope="day", date=date(2026, 12, 9), no_work=True)


def test_no_work_must_be_public(it_board):
    _bad(board=it_board, scope="day", date=date(2026, 12, 9), no_work=True, audience="admins")


def test_types_only_for_pick(it_board):
    _bad(board=it_board, scope="day", date=date(2026, 12, 9), text="x", types=["개발자"])


def test_bad_audience_rejected(it_board):
    _bad(board=it_board, scope="day", date=date(2026, 12, 9), text="x", audience="nobody")


def test_audience_label(it_board, depts):
    m = Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="x")
    assert m.audience_label() == ""
    m.audience = "admins"
    assert m.audience_label() == "관리자만"
    m.audience, m.types = "pick", ["직원", "개발자"]
    m.save()
    m.depts.set([depts["MEMS"]])
    assert m.audience_label() == f"{depts['MEMS'].name} · 직원, 개발자"
