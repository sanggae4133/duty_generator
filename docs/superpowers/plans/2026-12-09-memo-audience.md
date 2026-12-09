# 메모 읽기 범위 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 메모마다 읽기 범위(전체 공개 / 관리자만 / 부서·구분 골라서)를 정하고, 같은 날·주·달에 메모를 여러 개 둘 수 있게 한다(이슈 #85).

**Architecture:**
- 저장: `Memo` 에 `audience`·`depts`(M2M)·`types`·`created_by` 를 더하고, (근무표, 범위, 날짜) 유일 제약을 근무 없음 하루 하나로 바꾼다.
- 읽기 규칙: `services/memos.py` 의 `can_read` 하나에 모은다. 화면은 `for_range(…, user)`(걸러진 일반 메모)와 `no_work_memos`(근무 없음, 공개)만 쓴다.
- 알림: 받는 사람을 메모 범위로 거른다.

**Tech Stack:** Django 5.2, SQLite, htmx, Pico.css, pytest-django.

**Spec:** `docs/superpowers/specs/2026-12-09-memo-audience-design.md` (먼저 읽는다)

## Global Constraints

- 화면 문구·오류 메시지는 한국어.
- 커밋은 `feat:`/`fix:`/`docs:`/`style:` + 한국어 요약.
- 커밋 메시지 끝에 두 줄:
  - `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
  - `Claude-Session: https://claude.ai/code/session_0176vw5QvA1tvXbXPDiNL1Va`
- DB 를 바꾸는 규칙은 `duty/services/` 에만. 뷰는 모델을 직접 고치지 않는다.
- 정해진 값 칸은 `choices` + DB `CheckConstraint`. 기록용 FK 는 `PROTECT`.
- 마이그레이션 파일은 지우지 않는다.
- 테스트를 먼저 쓰고 실패를 본 뒤 구현한다.
- 테스트 이름은 가상 이름만. 텔레그램·푸시는 `duty.alarms.senders` monkeypatch.
- 테스트 명령은 작업 트리 루트(`/home/dustbox/develop/nxt/wt-redesign`)에서 `../duty_generator/.venv/bin/pytest -W error …`. 경고 0개.
- DB 파일·`data/`·`.superpowers/`·`.env`·엑셀 파일을 열지 않는다(실명).
- `../duty_generator` 작업 트리는 고치지 않는다(venv 만 빌려 쓴다).
- 구분 값은 `duty.shifts` 의 `STAFF`("직원")·`DEVELOPER`("개발자")를 쓴다(문자열을 새로 쓰지 않는다).

## 파일 지도

| 파일 | 맡는 것 |
|---|---|
| `duty/models.py` | `MemoAudience`, `Memo` 새 칸·제약, `Memo.audience_label()` |
| `duty/migrations/0032_memo_audience.py` | 스키마 + `created_by` 채우기 + 역방향 거부 |
| `duty/services/memos.py` | `can_read`·`can_edit`·`for_range`·`no_work_memos`·`editable`·`create`·`update`·`delete` |
| `duty/services/memo_notice.py` | `recipients(memo, writer)`, 받는 사람별 링크 |
| `duty/services/boards.py` | `no_work_reasons` → `no_work_memos` |
| `duty/views/roster.py` | 근무표·하루·[내 근무]·[메모] 팝업 |
| `duty/templates/duty/_memo.html`, `_memo_form.html`, `_memo_edit.html`(새), `_memo_tag.html`(새), `_section.html`, `day.html`, `roster.html` | 화면 |
| `duty/static/duty/app.css` | `.memo-tag`, 팝업 범위 칸 |
| `tools/help_videos/seed.py` | `memos.save` → `memos.create` |
| 문서 | ARCHITECTURE·OVERVIEW·PRINCIPLES·OPERATIONS·`duty/help.py` |

**작업 순서와 초록 기준:**
- Task 2 는 서비스 시그니처를 바꾸므로, 그 직후에는 뷰 테스트가 깨진다.
- Task 2·3 은 자기 테스트 파일만 초록이면 된다. Task 4 끝에서 전체가 초록이어야 한다.

---

### Task 1: 모델·마이그레이션

**Files:**
- Modify: `duty/models.py` (class `MemoScope` 아래, class `Memo`)
- Create: `duty/migrations/0032_memo_audience.py`
- Test: `tests/test_memo_model.py`, `tests/test_migration_memo.py`

**Interfaces:**
- Produces:
  - `Memo.Audience`(= `MemoAudience`, 값 `"all"`/`"admins"`/`"pick"`)
  - `Memo.audience: str`, `Memo.depts: M2M[Department]`, `Memo.types: list[str]`, `Memo.created_by: User | None`
  - `Memo.audience_label() -> str`: all 이면 `""`, admins 면 `"관리자만"`, pick 이면 `"매칭엔진실, 정보분배 · 개발자"`(부서 이름 `, ` 로, 구분 `, ` 로, 사이 ` · `).

- [ ] **Step 1: 실패하는 테스트**

`tests/test_memo_model.py` 끝에 더한다.

```python
from django.db import IntegrityError, transaction


def test_two_plain_memos_same_day_ok(it_board):
    Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="하나")
    Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="둘")
    assert Memo.objects.filter(date=date(2026, 12, 9)).count() == 2


def test_one_no_work_per_day(it_board):
    Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), no_work=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), no_work=True)


def test_no_work_must_be_public(it_board):
    with pytest.raises(IntegrityError), transaction.atomic():
        Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), no_work=True, audience="admins")


def test_types_only_for_pick(it_board):
    with pytest.raises(IntegrityError), transaction.atomic():
        Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="x", types=["개발자"])


def test_bad_audience_rejected(it_board):
    with pytest.raises(IntegrityError), transaction.atomic():
        Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="x", audience="nobody")


def test_audience_label(it_board, depts):
    m = Memo.objects.create(board=it_board, scope="day", date=date(2026, 12, 9), text="x")
    assert m.audience_label() == ""
    m.audience = "admins"
    assert m.audience_label() == "관리자만"
    m.audience, m.types = "pick", ["직원", "개발자"]
    m.save()
    m.depts.set([depts["MEMS"]])
    assert m.audience_label() == f"{depts['MEMS'].name} · 직원, 개발자"
```

기존 `test_memo_model.py` 에 "같은 날 두 번째 메모는 IntegrityError" 같은 유일 제약 테스트가 있으면, 위 `test_two_plain_memos_same_day_ok` 로 바뀐 규칙에 맞게 지운다. 파일 맨 위 import 에 `date`·`pytest`·`Memo` 가 없으면 더한다.

`tests/test_migration_memo.py` 끝에 더한다.

```python
BEFORE_32 = [("duty", "0031_password_reset_code")]
AFTER_32 = [("duty", "0032_memo_audience")]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_0032_backfills_and_refuses_reverse():
    apps = _migrate(BEFORE_32)
    Board, Memo, User = (apps.get_model("duty", n) for n in ("Board", "Memo", "User"))
    it = Board.objects.get(code="it")
    u = User.objects.create(username="zz001", name="가상작성")
    Memo.objects.create(board=it, scope="day", date=date(2026, 12, 9), text="옛 메모", edited_by=u)
    apps = _migrate(AFTER_32)
    m = apps.get_model("duty", "Memo").objects.get()
    assert m.audience == "all" and m.created_by_id == u.pk and m.types == []
    apps.get_model("duty", "Memo").objects.create(board_id=it.pk, scope="day", date=date(2026, 12, 9), text="같은 날 둘째")
    # 같은 날 메모가 둘이어도 IntegrityError 가 아니라 '백업' 안내로 막혀야 한다(거부 작업이 먼저 돈다)
    with pytest.raises(RuntimeError, match="백업"):
        _migrate(BEFORE_32)
    apps.get_model("duty", "Memo").objects.all().delete()
    apps.get_model("duty", "User").objects.filter(username="zz001").delete()
    _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
```

(`it` 근무표가 0031 시점에 없으면 같은 파일의 `test_reverse_refuses_when_memos_exist` 처럼 만든다.)

- [ ] **Step 2: 실패 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_memo_model.py tests/test_migration_memo.py -q`

Expected: 새 테스트 FAIL (`audience` 칸 없음, 0032 없음).

- [ ] **Step 3: 모델**

`duty/models.py` 의 `class MemoScope` 바로 아래에 더한다.

```python
class MemoAudience(models.TextChoices):
    ALL = "all", "전체 공개"
    ADMINS = "admins", "관리자만"
    PICK = "pick", "골라서"
```

`class Memo` 를 고친다.
- 맨 위에 `Audience = MemoAudience` 를 더한다(`Scope = MemoScope` 옆).
- `edited_at` 아래에 칸을 더한다.

```python
    # 읽기 범위(설계 2026-12-09-memo-audience): 쓰기는 그 근무표 관리자, 읽기는 이 칸이 정한다
    audience = models.CharField("읽을 사람", max_length=8, choices=MemoAudience.choices, default=MemoAudience.ALL)
    depts = models.ManyToManyField(Department, blank=True, related_name="+", verbose_name="읽을 부서")  # 부서를 지우면 연결도 사라진다(못 읽게)
    types = models.JSONField("읽을 구분", default=list, blank=True)
    created_by = models.ForeignKey("User", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                   verbose_name="처음 쓴 사람")  # 쓴 사람은 범위와 상관없이 늘 읽는다
```

`Meta.constraints` 를 고친다.
- `models.UniqueConstraint(fields=["board", "scope", "date"], name="memo_one_per_date")` 를 지운다.
- 아래를 더한다.

```python
            _one_of("audience", MemoAudience.values, "memo_audience_valid"),
            models.CheckConstraint(name="memo_no_work_public", condition=Q(no_work=False) | Q(audience="all")),
            models.UniqueConstraint(fields=["board", "date"], condition=Q(no_work=True), name="memo_one_no_work_per_day"),
            models.CheckConstraint(name="memo_types_only_pick", condition=Q(audience="pick") | Q(types=[])),
```

클래스 끝에 메서드를 더한다.

```python
    def audience_label(self) -> str:
        """화면 꼬리표: 전체 공개면 빈 글."""
        if self.audience == MemoAudience.ADMINS:
            return "관리자만"
        if self.audience == MemoAudience.PICK:
            return f"{', '.join(d.name for d in self.depts.all())} · {', '.join(self.types)}"
        return ""
```

docstring 의 "하나" 표현을 고친다: "(근무표, 범위, 날짜)에 여러 개. 근무 없음은 날 메모, 하루 하나, 늘 전체 공개".

- [ ] **Step 4: 마이그레이션**

Run: `DUTY_DEBUG=1 ../duty_generator/.venv/bin/python manage.py makemigrations duty -n memo_audience`

생긴 `duty/migrations/0032_memo_audience.py` 에 RunPython 두 개를 더한다.

```python
from django.db.models import F


def backfill(apps, schema_editor):
    apps.get_model("duty", "Memo").objects.update(created_by=F("edited_by"))  # audience 는 기본값 all


def refuse_reverse(apps, schema_editor):
    """같은 날 메모가 여럿일 수 있어 옛 유일 제약을 되살릴 수 없다. 표가 비면 지나간다."""
    if apps.get_model("duty", "Memo").objects.exists():
        raise RuntimeError('메모가 있어 되돌리지 않습니다. 되돌리기는 업그레이드 전 백업 복원으로만 합니다'
                           '(docs/OPERATIONS.md "업그레이드·롤백").')
```

`operations` 순서:
- 생성된 스키마 작업들.
- 그 뒤에 `migrations.RunPython(backfill, migrations.RunPython.noop)`.
- **맨 끝**에 `migrations.RunPython(migrations.RunPython.noop, refuse_reverse)`. 되돌릴 때는 작업이 역순으로 돌아 이것이 **가장 먼저** 돈다(0019 와 같은 자리). 옛 유일 제약을 되살리다 IntegrityError 가 나기 전에 막는다.

- [ ] **Step 5: 통과 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_memo_model.py tests/test_migration_memo.py -q`

Expected: PASS.

- [ ] **Step 6: 커밋**

```bash
git add duty/models.py duty/migrations/0032_memo_audience.py tests/test_memo_model.py tests/test_migration_memo.py
git commit -m "feat: 메모 읽기 범위 칸(audience·depts·types·created_by), 같은 날 여러 메모, 근무 없음 하루 하나·전체 공개(0032)"
```

---

### Task 2: 메모 서비스

**Files:**
- Modify: `duty/services/memos.py` (전체 재작성 범위: `normalize`·`affected`·`_clear_day` 는 그대로)
- Modify: `duty/services/boards.py` (`no_work_reasons`)
- Modify: `tools/help_videos/seed.py` (`memos.save` 4곳 → `memos.create`)
- Test: `tests/test_memos.py`, `tests/test_memo_guards.py`, `tests/test_admin_guardrails.py`, `tests/test_reasons.py`, `tests/test_skip_days.py`(`memos.` 쓰는 곳), 새 `tests/test_memo_audience.py`

**Interfaces:**
- Consumes: Task 1 의 `Memo.Audience`, `Memo.depts`, `Memo.types`, `Memo.created_by`.
- Produces:
  - `memos.can_read(user, memo) -> bool`
  - `memos.can_edit(user, memo) -> bool`
  - `memos.for_range(board, start, end, user) -> dict[str, dict[date, list[Memo]]]`: 키 `"day"`/`"week"`/`"month"`, 근무 없음 제외, id 순. `user is None` 이면 `ValueError`.
  - `memos.no_work_memos(board, start, end) -> dict[date, Memo]`
  - `memos.no_work_days(board, start, end) -> set[date]` (그대로)
  - `memos.editable(user, board, scope, d, memo_id) -> Memo`: 아니면 `PermissionDenied`.
  - `memos.create(user, board, scope, d, text, *, no_work=False, audience="all", depts=(), types=(), confirm=None, notify=True) -> tuple[Memo, int]`
  - `memos.update(user, board, scope, d, memo_id, text, *, 같은 키워드) -> tuple[Memo | None, int]`
  - `memos.delete(user, board, scope, d, memo_id) -> None`
  - `memos.save` 는 **없앤다**.

- [ ] **Step 1: 실패하는 테스트 (`tests/test_memo_audience.py` 새 파일)**

```python
"""메모 읽기 범위(설계 2026-12-09-memo-audience). 이름은 모두 가상."""
from datetime import date

import pytest
from django.core.exceptions import PermissionDenied

from duty.errors import DutyError
from duty.models import Department, Memo, User
from duty.services import memos

D = date(2026, 12, 9)  # 수요일


@pytest.fixture
def people(make_member, admin_user, it_board, ops_board):
    """MEMS(IT) 개발자·직원, 다른 IT 부서 개발자, 운영팀 사람, 부서가 다른(MEMS 아님) IT 관리자, 슈퍼유저."""
    other_it = make_member("다른부서", dept="TMCH")  # IT 의 다른 부서(conftest DEPTS: MEMS·TMCH·MD·UI)
    p = {
        "dev": make_member("개발가", user=True),                       # MEMS, 개발자
        "staff": make_member("직원나", type="직원", user=True),          # MEMS, 직원
        "other": other_it,                                            # IT 다른 부서, 개발자
        "ops": User.objects.create_user("OPS001", password="unused-Pw-123", name="운영다",
                                        department=Department.objects.get(code="OPS"), type="직원"),  # 운영팀(남의 근무표)
        "admin": admin_user,                                          # IT 관리자, 부서 없음
        "boss": User.objects.create_superuser("boss", password="unused-Pw-123", name="가상슈퍼"),
    }
    return p


def _mk(admin, board, audience="all", depts=(), types=(), scope="day", text="글"):
    m, _ = memos.create(admin, board, scope, D, text, audience=audience, depts=depts, types=types)
    return m


@pytest.mark.parametrize("who,expect", [
    ("dev", True), ("staff", True), ("other", True), ("ops", True), ("admin", True), ("boss", True)])
def test_all_is_public(people, it_board, who, expect):
    m = _mk(people["admin"], it_board)
    assert memos.can_read(people[who], m) is expect


@pytest.mark.parametrize("who,expect", [
    ("dev", False), ("staff", False), ("ops", False), ("admin", True), ("boss", True)])
def test_admins_only(people, it_board, who, expect):
    m = _mk(people["admin"], it_board, "admins")
    assert memos.can_read(people[who], m) is expect


@pytest.mark.parametrize("who,expect", [
    ("dev", True), ("staff", False), ("other", False), ("ops", False), ("boss", True)])
def test_pick_dept_and_type(people, it_board, who, expect):
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    assert memos.can_read(people[who], m) is expect


def test_pick_hides_from_admin_not_matching_but_author_reads(people, it_board):
    other_admin = people["dev"]
    other_admin.groups.add(it_board.admin_group)  # MEMS 개발자 관리자
    m = _mk(other_admin, it_board, "pick", depts=["MEMS"], types=["직원"])  # 자기는 개발자라 범위 밖
    assert memos.can_read(other_admin, m)  # 쓴 사람은 늘 읽는다
    assert not memos.can_read(people["admin"], m)  # 부서 없는 관리자는 범위 밖
    assert not memos.can_edit(people["admin"], m)
    assert memos.can_read(people["boss"], m) and not memos.can_edit(people["boss"], m)  # 슈퍼유저는 읽기만(관리 그룹 밖)


def test_inactive_reads_nothing(people, it_board):
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    User.objects.filter(pk=people["dev"].pk).update(is_active=False)
    people["dev"].refresh_from_db()
    assert not memos.can_read(people["dev"], m)


def test_pick_requires_same_board(people, it_board, ops_board):
    """부서가 다른 근무표로 옮겨졌으면 못 읽는다(부서 id 만 보지 않는다)."""
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    dept = people["dev"].department
    type(dept).objects.filter(pk=dept.pk).update(board=ops_board)
    people["dev"].refresh_from_db()
    assert not memos.can_read(people["dev"], m)


def test_for_range_filters_and_lists(people, it_board):
    a = _mk(people["admin"], it_board, text="공개")
    b = _mk(people["admin"], it_board, "admins", text="관리자")
    nw, _ = memos.create(people["admin"], it_board, "day", D, "행사", no_work=True)
    got = memos.for_range(it_board, D, D, people["staff"])["day"][D]
    assert got == [a]  # 근무 없음은 for_range 에 없다
    assert memos.for_range(it_board, D, D, people["admin"])["day"][D] == [a, b]
    assert memos.no_work_memos(it_board, D, D) == {D: nw}
    with pytest.raises(ValueError):
        memos.for_range(it_board, D, D, None)


def test_no_work_rules(people, it_board):
    with pytest.raises(DutyError, match="근무 없음은 전체 공개"):
        memos.create(people["admin"], it_board, "day", D, "x", no_work=True, audience="admins")
    memos.create(people["admin"], it_board, "day", D, "행사", no_work=True)
    with pytest.raises(DutyError, match="이미 근무 없음 메모"):
        memos.create(people["admin"], it_board, "day", D, "또", no_work=True)
    m = _mk(people["admin"], it_board, "admins", text="비공개")
    with pytest.raises(DutyError, match="근무 없음은 전체 공개"):  # 범위 있는 메모에 켜면 조용히 공개하지 않고 막는다
        memos.update(people["admin"], it_board, "day", D, m.pk, "비공개", no_work=True, audience="admins")
    Memo.objects.filter(no_work=True).delete()
    with pytest.raises(DutyError, match="범위를 정한 메모에는 근무 없음"):  # 범위를 all 로 바꿔 보내도
        memos.update(people["admin"], it_board, "day", D, m.pk, "비공개", no_work=True, audience="all")
    assert Memo.objects.get(pk=m.pk).audience == "admins"


@pytest.mark.parametrize("depts,types", [([], ["개발자"]), (["MEMS"], []), (["OPS"], ["개발자"]), (["MEMS"], ["사장"])])
def test_pick_validation(people, it_board, depts, types):
    with pytest.raises(DutyError, match="읽을 부서와 구분"):
        memos.create(people["admin"], it_board, "day", D, "x", audience="pick", depts=depts, types=types)


def test_editable_scopes_memo_id(people, it_board, ops_board):
    m = _mk(people["admin"], it_board)
    with pytest.raises(PermissionDenied):
        memos.editable(people["admin"], it_board, "day", date(2026, 12, 10), m.pk)  # 다른 날짜
    with pytest.raises(PermissionDenied):
        memos.editable(people["admin"], it_board, "week", D, m.pk)  # 다른 범위
    for bad in ("abc", "²", "9" * 40, "", None):
        with pytest.raises(PermissionDenied):
            memos.editable(people["admin"], it_board, "day", D, bad)
    hidden = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    Memo.objects.filter(pk=hidden.pk).update(created_by=None)  # 쓴 사람 예외를 없애 관리자(부서 없음)가 못 읽게
    with pytest.raises(PermissionDenied):
        memos.delete(people["admin"], it_board, "day", D, hidden.pk)  # 못 읽는 메모는 못 지운다


def test_update_and_delete_touch_only_that_memo(people, it_board):
    a, b = _mk(people["admin"], it_board, text="하나"), _mk(people["admin"], it_board, text="둘")
    memos.update(people["admin"], it_board, "day", D, a.pk, "하나 고침")
    assert Memo.objects.get(pk=b.pk).text == "둘"
    m, n = memos.update(people["admin"], it_board, "day", D, a.pk, "  ")  # 빈 글 = 그 메모만 지움
    assert m is None and n == 0 and list(Memo.objects.values_list("pk", flat=True)) == [b.pk]
    memos.delete(people["admin"], it_board, "day", D, b.pk)
    assert not Memo.objects.exists()
    with pytest.raises(DutyError, match="메모 내용을 쓰세요"):
        memos.create(people["admin"], it_board, "day", D, "")


def test_created_by_kept_on_update(people, it_board):
    other_admin = people["dev"]
    other_admin.groups.add(it_board.admin_group)
    m = _mk(people["admin"], it_board)
    memos.update(other_admin, it_board, "day", D, m.pk, "고침")
    m.refresh_from_db()
    assert m.created_by == people["admin"] and m.edited_by == other_admin


def test_deleting_department_closes_pick(people, it_board, depts):
    m = _mk(people["admin"], it_board, "pick", depts=["MEMS"], types=["개발자"])
    m.depts.clear()  # 부서 삭제와 같은 효과(연결이 사라진다)
    assert not memos.can_read(people["dev"], Memo.objects.get(pk=m.pk))
```

> 픽스처 메모: `make_member(name, dept=..., type=...)` 의 `dept` 는 `tests/conftest.py` 의 `depts` 픽스처 code(MEMS·TMCH·MD·UI, IT 근무표)다. 운영팀 부서 "OPS" 는 `ops_board` 픽스처가 만든다. `make_member` 는 `depts[dept]` 로 찾으므로 운영팀 사람은 위처럼 `create_user` 로 만든다.

- [ ] **Step 2: 실패 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_memo_audience.py -q`

Expected: FAIL (`memos.create` 없음).

- [ ] **Step 3: 구현 (`duty/services/memos.py`)**

docstring·import 를 바꾸고, `_require_admin` 아래를 다음으로 바꾼다. `normalize`·`_rows`·`affected`·`_clear_day` 는 그대로 둔다.

```python
"""메모(날·주·달)와 근무 없음(설계 4.8·6.5, 읽기 범위 2026-12-09-memo-audience).
쓰기는 그 근무표 관리 그룹만, 읽기는 메모마다 audience 가 정한다. 근무 없음은 늘 전체 공개."""
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from .. import perms
from ..errors import DutyError
from ..models import ChangeLog, Commute, Department, DutyAssignment, Memo, Period
from ..shifts import DEVELOPER, STAFF

DAY, WEEK, MONTH = Memo.Scope.DAY, Memo.Scope.WEEK, Memo.Scope.MONTH
ALL, ADMINS, PICK = Memo.Audience.ALL, Memo.Audience.ADMINS, Memo.Audience.PICK
TYPES = (STAFF, DEVELOPER)
MAX_TEXT = Memo._meta.get_field("text").max_length
```

```python
def _reader(user, board):
    """user 가 board 의 메모를 읽을 수 있는지 보는 함수(관리자 여부는 한 번만 묻는다)."""
    if user is None:
        raise ValueError("메모 읽기에는 사용자가 필요합니다.")
    if not user.is_active:  # 퇴사자는 로그인도 못 하지만, 규칙 함수도 닫아 둔다
        return lambda m: False
    admin = perms.is_board_admin(user, board)
    dept = user.department if user.department_id and user.department.board_id == board.pk else None

    def ok(m: Memo) -> bool:
        if user.is_superuser or m.audience == ALL or (m.created_by_id is not None and m.created_by_id == user.pk):
            return True
        if m.audience == ADMINS:
            return admin
        return dept is not None and user.type in m.types and dept.pk in {x.pk for x in m.depts.all()}
    return ok


def can_read(user, memo: Memo) -> bool:
    return _reader(user, memo.board)(memo)


def can_edit(user, memo: Memo) -> bool:
    return perms.is_board_admin(user, memo.board) and can_read(user, memo)


def for_range(board, start: date, end: date, user) -> dict[str, dict[date, list[Memo]]]:
    """start~end 화면에 걸리는, user 가 읽을 수 있는 일반 메모(근무 없음 빼고, id 순):
    {"day": {날짜: [메모…]}, "week": {월요일: [...]}, "month": {1일: [...]}}. 근무 없음은 no_work_memos."""
    ok = _reader(user, board)
    lo = min(normalize(WEEK, start), normalize(MONTH, start))
    out = {DAY: {}, WEEK: {}, MONTH: {}}
    rows = (Memo.objects.filter(board=board, no_work=False, date__gte=lo, date__lte=end)
            .prefetch_related("depts").order_by("id"))
    for m in rows:
        if (m.scope != DAY or m.date >= start) and ok(m):
            out[m.scope].setdefault(m.date, []).append(m)
    return out


def no_work_memos(board, start: date, end: date) -> dict[date, Memo]:
    """근무 없음 메모(늘 전체 공개라 거르지 않는다)."""
    return {m.date: m for m in Memo.objects.filter(board=board, scope=DAY, no_work=True, date__gte=start, date__lte=end)}


def no_work_days(board, start: date, end: date) -> set[date]:
    return set(no_work_memos(board, start, end))


def editable(user, board, scope: str, d: date, memo_id) -> Memo:
    """그 근무표·범위·날짜의 메모이고 내가 고칠 수 있어야 한다(아니면 PermissionDenied, 뷰는 404)."""
    raw = str(memo_id or "")
    if scope not in Memo.Scope.values or not (raw.isascii() and raw.isdigit() and len(raw) <= 18):  # "²"·아주 긴 수는 500 대신 404
        raise PermissionDenied("고칠 수 없는 메모입니다.")
    m = (Memo.objects.filter(pk=int(raw), board=board, scope=scope, date=normalize(scope, d))
         .prefetch_related("depts").first())
    if m is None or not can_edit(user, m):
        raise PermissionDenied("고칠 수 없는 메모입니다.")
    return m


def _clean(board, scope, d, text, no_work, audience, depts, types):
    text = (text or "").strip()
    if audience not in Memo.Audience.values:
        raise DutyError("알 수 없는 읽기 범위입니다.")
    if no_work and scope != DAY:
        raise DutyError("근무 없음은 날 메모에만 달 수 있습니다.")
    if no_work and d.weekday() >= 5:
        raise DutyError("근무 없음은 평일에만 달 수 있습니다.")
    if no_work and audience != ALL:
        raise DutyError("근무 없음은 전체 공개 메모에만 켤 수 있습니다.")
    if len(text) > MAX_TEXT:
        raise DutyError(f"메모는 {MAX_TEXT}자까지 쓸 수 있습니다.")
    if audience != PICK:
        return text, [], []
    want, kinds = set(depts), list(dict.fromkeys(types))
    found = list(Department.objects.filter(board=board, pk__in=want))
    if not want or len(found) != len(want) or not kinds or not set(kinds) <= set(TYPES):
        raise DutyError("읽을 부서와 구분을 하나 이상 고르세요.")
    return text, found, kinds


def _turn_on_no_work(user, board, d, memo, confirm) -> int:
    """근무 없음을 켤 때: 하루 하나, 처음 켤 때만 그날 배정을 비운다(확인 인원수가 맞아야)."""
    if Memo.objects.filter(board=board, scope=DAY, date=d, no_work=True).exclude(pk=memo.pk if memo else None).exists():
        raise DutyError("이 날에는 이미 근무 없음 메모가 있습니다. 그 메모를 고치세요.")
    if memo is not None and memo.no_work:
        return 0
    n = affected(board, d)
    if n and confirm != n:
        raise DutyError(f"{n}명의 근무가 지워집니다. 확인하고 다시 저장해 주세요.")
    return _clear_day(user, board, d)


@transaction.atomic
def create(user, board, scope: str, d: date, text: str, *, no_work=False, audience=ALL, depts=(), types=(),
           confirm=None, notify=True) -> tuple[Memo, int]:
    """새 메모와 지운 근무의 사람 수. notify=False 면 메모 알림을 보내지 않는다."""
    _require_admin(user, board)
    d = normalize(scope, d)
    text, dept_rows, types = _clean(board, scope, d, text, no_work, audience, depts, types)
    if not text and not no_work:
        raise DutyError("메모 내용을 쓰세요.")
    cleared = _turn_on_no_work(user, board, d, None, confirm) if no_work else 0
    m = Memo.objects.create(board=board, scope=scope, date=d, text=text, no_work=no_work, audience=audience,
                            types=types, notice_pending=notify, created_by=user, edited_by=user, edited_at=timezone.now())
    m.depts.set(dept_rows)
    return m, cleared


@transaction.atomic
def update(user, board, scope: str, d: date, memo_id, text: str, *, no_work=False, audience=ALL, depts=(), types=(),
           confirm=None, notify=True) -> tuple[Memo | None, int]:
    """그 메모를 고친다. 글이 비고 근무 없음도 아니면 그 메모만 지우고 (None, 0)."""
    _require_admin(user, board)
    m = editable(user, board, scope, d, memo_id)
    if no_work and not m.no_work and m.audience != ALL:  # 보낸 범위가 all 이어도: 숨기던 글을 조용히 공개하지 않는다
        raise DutyError("범위를 정한 메모에는 근무 없음을 켤 수 없습니다. 새 메모로 쓰세요.")
    text, dept_rows, types = _clean(board, m.scope, m.date, text, no_work, audience, depts, types)
    if not text and not no_work:
        m.delete()
        return None, 0
    cleared = _turn_on_no_work(user, board, m.date, m, confirm) if no_work else 0
    before = (m.text, m.no_work, m.audience, sorted(m.types), sorted(x.pk for x in m.depts.all()))
    after = (text, no_work, audience, sorted(types), sorted(x.pk for x in dept_rows))
    if before != after:  # 바뀌었을 때만 알림. 알림 끔이어도 아직 안 나간 알림은 살린다(저장 직후 오타 고침)
        m.text, m.no_work, m.audience, m.types = text, no_work, audience, types
        m.notice_pending = notify or m.notice_pending
        m.edited_by, m.edited_at = user, timezone.now()
        m.save()
        m.depts.set(dept_rows)
    return m, cleared


@transaction.atomic
def delete(user, board, scope: str, d: date, memo_id) -> None:
    """그 메모만 지운다. 근무 없음 날이었으면 빈 날이 되고, 근무 변경 '넣기'로 다시 채운다."""
    _require_admin(user, board)
    editable(user, board, scope, d, memo_id).delete()
```

옛 `save`·옛 `delete(user, board, scope, d)`·옛 `for_range`·옛 `no_work_days` 는 지운다.

- [ ] **Step 4: 다른 서비스와 시드**

`duty/services/boards.py` 의 `no_work_reasons`:

```python
def no_work_reasons(period: Period) -> dict[date, str]:
    return {x: memo.text or "근무 없음" for x, memo in memos.no_work_memos(period.board, period.start_date, period.end_date).items()}
```

`tools/help_videos/seed.py`:
- `memos.save(admin, it, …)` 4곳을 `memos.create(admin, it, …)` 로 바꾼다. 키워드 `no_work=True` 는 그대로.
- 그대로 두면 테스트 `tests/test_help_seed.py` 가 깨진다.

- [ ] **Step 5: 기존 테스트 옮기기**

`grep -rn "memos\.\(save\|delete\|for_range\)\|memo_notice\.recipients" tests` 로 나온 곳을 새 API 로 바꾼다. 적어도 이 파일들이다: `tests/test_memos.py`, `test_memo_guards.py`, `test_admin_guardrails.py`(32~55줄), `test_reasons.py`(223줄 부근), `test_views_roster.py`(404~405줄 부근), `test_skip_days.py`, `test_memo_notice.py`(Task 3), `test_views_memos.py`·`test_roster_multi.py`·`test_board_pick.py`(Task 4).
- `memos.save(u, b, scope, d, text, …)`:
  - 새로 다는 뜻이면 `memos.create(u, b, scope, d, text, …)`.
  - 같은 메모를 덮어쓰던 테스트는 먼저 `m, _ = memos.create(…)` 후 `memos.update(u, b, scope, d, m.pk, text, …)`.
- "빈 글이면 지운다": `memos.update(…, m.pk, "")` 가 `(None, 0)` 을 돌려주는지로.
- `memos.delete(u, b, scope, d)` → `memos.delete(u, b, scope, d, m.pk)`.
- `memos.for_range(b, s, e)[...]` → `memos.for_range(b, s, e, user)[...]` 이고 값은 목록.
  - 근무 없음을 보던 곳은 `memos.no_work_memos(b, s, e)`.
- "같은 주 다른 날 = 같은 메모" 테스트는 "create 두 번 = 메모 둘" 로 뒤집는다(규칙이 바뀌었다).
- 테스트의 뜻(무엇을 지키는지)은 남기고 호출만 바꾼다. 지키던 규칙이 설계로 사라졌을 때만 테스트를 지우고, 커밋 메시지에 어떤 테스트를 왜 지웠는지 적는다.

뷰 테스트(`tests/test_views_memos.py`·`test_views_roster.py`·`test_roster_multi.py`·`test_board_pick.py`)와 `tests/test_memo_notice.py` 는 Task 3·4 에서 고친다.

- [ ] **Step 6: 통과 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_memo_audience.py tests/test_memos.py tests/test_memo_guards.py tests/test_admin_guardrails.py tests/test_reasons.py tests/test_skip_days.py tests/test_help_seed.py tests/test_memo_model.py -q`

Expected: PASS.

- [ ] **Step 7: 커밋**

```bash
git add duty/services/memos.py duty/services/boards.py tools/help_videos/seed.py tests/
git commit -m "feat: 메모 서비스 — 읽기 범위 검사(can_read)·여러 메모 만들기/고치기/지우기·근무 없음 분리 조회"
```

---

### Task 3: 메모 알림 받는 사람

**Files:**
- Modify: `duty/services/memo_notice.py`
- Test: `tests/test_memo_notice.py`

**Interfaces:**
- Consumes: `memos.create`·`memos.update`, `Memo.Audience`, `boards.board_query(user, board) -> str`(`""` 또는 `"?board=<code>"`).
- Produces: `memo_notice.recipients(memo, writer) -> QuerySet[User]`.

- [ ] **Step 1: 실패하는 테스트**

`tests/test_memo_notice.py`:
- import 줄에 `Department`·`User` 를 더한다(`from duty.models import Board, Department, Memo, PushAlarmSubscription, TelegramAlarmProfile, User`).
- 파일 안의 `memos.save` 호출을 `memos.create`/`update` 로 바꾼다(Task 2 Step 5 규칙).
- `memo_notice.recipients(board, writer)` 호출을 `recipients(memo, writer)` 로 바꾼다.
- 끝에 아래를 더한다.

```python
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


def test_admin_on_other_board_gets_board_link(world, it_board, ops_board, make_member):
    a, b, admin, sent = world
    ops_admin = User.objects.create_user("OPS009", password="unused-Pw-123", name="운영관리",
                                         department=Department.objects.get(code="OPS"), type="직원")
    ops_admin.groups.add(it_board.admin_group)
    TelegramAlarmProfile.objects.create(user=ops_admin, chat_id="55", verified_at=NOW)
    memos.create(admin, it_board, "day", D, "관리자끼리", audience="admins")
    memo_notice.tick(NOW)
    [(chat, text)] = [x for x in sent if x[0] == "55"]
    assert "board=it" in text
```

텔레그램 본문에 링크가 들어가는 방식은 `send_to_user` 를 따른다. 본문 대신 다른 곳에 링크가 실리면, 그 경로에서 `?board=it` 를 확인하도록 assert 를 맞춘다.

- [ ] **Step 2: 실패 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_memo_notice.py -q`

Expected: 새 테스트 FAIL.

- [ ] **Step 3: 구현**

`duty/services/memo_notice.py`:

```python
from . import alarm_settings, boards
from ..models import Memo, User


def recipients(memo: Memo, writer):
    """메모 알림을 받는 사람(설계 2026-12-09-memo-audience 5번): 범위 안의 재직자, 이번에 저장한 사람은 빼고.
    전체 공개 = 그 근무표 재직자, 관리자만 = 관리 그룹 재직자, 골라서 = 그 근무표 재직자 중 부서·구분이 맞는 사람."""
    qs = User.objects.filter(is_active=True)
    if memo.audience == Memo.Audience.ADMINS:
        qs = qs.filter(groups=memo.board.admin_group_id)
    elif memo.audience == Memo.Audience.PICK:
        qs = qs.filter(department__board=memo.board, department__in=memo.depts.all(), type__in=memo.types)
    else:
        qs = qs.filter(department__board=memo.board)
    return qs.exclude(pk=writer.pk if writer else None).distinct()
```

`tick` 의 받는 사람 루프:

```python
        for u in recipients(r, r.edited_by):
            q = boards.board_query(u, r.board)  # 다른 근무표 소속 관리자는 ?board= 가 있어야 이 근무표로 열린다
            link = url + (("&" if "?" in url else "?") + q[1:] if q else "")
            sent += send_to_user(conf, u, title, text, link)
```

맨 위 docstring 의 "그 근무표 사람 모두" 를 "그 메모를 읽을 수 있는 사람(범위 안)" 으로 고친다. `rows` 쿼리에 `.prefetch_related("depts")` 를 더한다.

- [ ] **Step 4: 통과 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_memo_notice.py tests/test_memo_audience.py -q`

Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add duty/services/memo_notice.py tests/test_memo_notice.py
git commit -m "feat: 메모 알림은 그 메모를 읽을 수 있는 사람에게만, 다른 근무표 소속 관리자 링크에 ?board="
```

---

### Task 4: 화면(근무표·하루·[내 근무]·[메모] 팝업)

**Files:**
- Modify: `duty/views/roster.py` (`part()`, `section()`, `day_info()`, `ctx["month_memos"]`, `_day_part()`, `memo()`, [내 근무] `off` 계산)
- Modify: `duty/templates/duty/_section.html`, `day.html`, `_memo.html`, `roster.html`, `_memo_form.html`
- Create: `duty/templates/duty/_memo_edit.html`, `duty/templates/duty/_memo_tag.html`
- Modify: `duty/static/duty/app.css`
- Test: `tests/test_views_memos.py`, `tests/test_views_roster.py`, `tests/test_roster_multi.py`, `tests/test_board_pick.py`, `tests/test_snapshots.py`(기준이 바뀌면)

**Interfaces:**
- Consumes:
  - `memos.for_range(board, s, e, user)` → `{"day": {d: [m]}, "week": {...}, "month": {...}}`
  - `memos.no_work_memos(board, s, e)` → `{d: m}`
  - `memos.create`/`update`/`delete`/`editable`
  - `Memo.audience_label()`, `memo_notice.recipients(memo, writer)`
- Produces: 화면만.

- [ ] **Step 1: 실패하는 테스트 (`tests/test_views_memos.py` 끝)**

```python
from duty.models import User
from duty.services import memos as memo_svc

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
    assert "mdot" not in body  # 숨긴 메모가 달력 점으로 새지 않는다(점 클래스 이름은 _daycell.html 에서 확인해 맞춘다)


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
    hidden = Memo.objects.get(text="개발자만 글")  # seen 이 이미 created_by=None 으로 둠
    r = client.post("/memo/day/2026-11-18/", {"memo_id": hidden.pk, "delete": "1", "next": "/"})
    assert r.status_code == 404 and Memo.objects.filter(pk=hidden.pk).exists()
    other_day = Memo.objects.get(text="모두 보는 글").pk
    r = client.post("/memo/day/2026-11-19/", {"memo_id": other_day, "text": "x", "audience": "all", "next": "/"})
    assert r.status_code == 404


def test_popup_still_admin_only(seen, client):
    dev, staff, admin = seen
    client.force_login(staff)
    assert client.get("/memo/day/2026-11-18/").status_code == 404
```

`tests/test_views_memos.py` 의 기존 테스트도 고친다.
- `memos.save` 호출과, 메모 하나를 전제한 assert 를 새 API·목록에 맞게 바꾼다(Task 2 Step 5 규칙).
- 폼 POST 에 `audience=all` 을 넣는다. 서버 기본값도 all 이라 빠져도 되지만, 명시해 둔다.
- 기존 "N명에게 갑니다" 문구 테스트는 저장 뒤 메시지 "N명에게 알림을 보냅니다" 로 바꾼다.
- `test_views_roster.py`·`test_roster_multi.py`·`test_board_pick.py` 의 메모 호출도 같은 규칙으로 바꾼다.

- [ ] **Step 2: 실패 확인**

Run: `../duty_generator/.venv/bin/pytest -W error tests/test_views_memos.py -q`

Expected: FAIL.

- [ ] **Step 3: 뷰 (`duty/views/roster.py`)**

`part()` 반환에서 `"notes"` 줄을 바꾼다.

```python
            "notes": memos.for_range(b, first_day, last_day, request.user),  # 내가 읽을 수 있는 일반 메모만(목록)
            "no_work": memos.no_work_memos(b, first_day, last_day),  # 근무 없음은 모두에게 공개
```

`section()`:

```python
        found, defs, flt = p["by_date"].get(d), p["defs"], p["filter"]
        nw = p["no_work"].get(d)
        no_work = nw is not None
```

반환 dict 의 `"memo": note.text if note else ""` 를 지우고 아래를 넣는다. `"week_memo"` 줄도 바꾼다.

```python
            **p["meta"], "memos": p["notes"]["day"].get(d, []), "no_work": no_work, "no_work_text": nw.text if nw else "",
            ...
            "week_memos": p["notes"]["week"].get(d, []),  # 월요일 칸에만 붙는다
```

`day_info()`:

```python
            "has_memo": any(s["memos"] or s["no_work_text"] for s in secs),
            "we_empty": weekend and not closed.get(d) and not any(s["memos"] or s["no_work_text"] or s["memo_admin"] for s in secs),
            ...
            "wm_row": any(s["week_memos"] or s["memo_admin"] for s in secs),
```

`ctx["month_memos"]`:

```python
        "month_memos": [{"date": m, "memos": p["notes"]["month"].get(m, []), "p": p["meta"]} for m in months for p in parts],
```

`_day_part()`:

```python
    notes = memos.for_range(board, d, d, request.user)["day"].get(d, [])
    nw = memos.no_work_memos(board, d, d).get(d)
    history = history and nw is None  # 근무 없음으로 지운 사람(취소선)은 글이 대신한다
```

반환의 `"note": note` 를 `"notes": notes, "no_work_note": nw` 로 바꾼다.

[내 근무] `off` 계산(`memos.for_range(board, start, max(days))["day"]…if m.no_work` 줄):

```python
        off = holidays.closed(start, max(days)) | {
            d: m.text or "근무 없음" for d, m in memos.no_work_memos(board, start, max(days)).items()}
```

`memo()` 뷰 전체:

```python
@login_required
def memo(request, scope, d):
    """[메모] 팝업(근무 변경 창과 같은 방식). 근무표 관리 그룹만. 그날 내가 고칠 수 있는 메모 목록 + 새 메모."""
    board = _board(request)
    if scope not in Memo.Scope.values or not perms.is_board_admin(request.user, board):
        raise Http404
    bq, prefix = boards.board_query(request.user, board), _prefix(request.user, board)
    d = memos.normalize(scope, d)
    fallback = (reverse("day", args=[d]) if scope == Memo.Scope.DAY else reverse("roster")) + bq
    if request.method == "POST":
        mid, text = request.POST.get("memo_id") or None, request.POST.get("text", "")
        kw = {"no_work": bool(request.POST.get("no_work")), "audience": request.POST.get("audience") or Memo.Audience.ALL,
              "depts": request.POST.getlist("depts"), "types": request.POST.getlist("types"),
              "confirm": int_param(request.POST.get("confirm")), "notify": bool(request.POST.get("notify"))}
        try:
            if mid and request.POST.get("delete"):
                memos.delete(request.user, board, scope, d, mid)
                msg = "메모를 지웠습니다."
            else:
                m, cleared = (memos.update(request.user, board, scope, d, mid, text, **kw) if mid
                              else memos.create(request.user, board, scope, d, text, **kw))
                msg = "메모를 지웠습니다." if m is None else "메모를 저장했습니다."
                if cleared:
                    msg += f" {cleared}명의 근무를 지웠습니다."
                if m is not None and m.notice_pending and board.notify_memos:
                    msg += f" {memo_notice.recipients(m, request.user).count()}명에게 알림을 보냅니다."
        except PermissionDenied:
            raise Http404
        except DutyError as e:
            messages.error(request, str(e))
        else:
            messages.success(request, prefix + msg)
        return redirect(safe_next(request, fallback))
    items = memos.for_range(board, d, d, request.user)[scope].get(d, [])  # 관리자에게는 읽을 수 있음 = 고칠 수 있음
    nw = memos.no_work_memos(board, d, d).get(d) if scope == Memo.Scope.DAY else None
    return render(request, "duty/_memo_form.html", {
        "scope": scope, "d": d, "items": ([nw] if nw else []) + items, "has_no_work": nw is not None,
        "next": safe_next(request, fallback), "bq": bq,
        "title": prefix + {"day": f"{d:%Y-%m-%d} 메모", "week": f"{d.month}/{d.day} 주 메모", "month": f"{d.year}년 {d.month}월 메모"}[scope],
        "affected": memos.affected(board, d) if scope == Memo.Scope.DAY and nw is None else 0,
        "notify_on": board.notify_memos,
        "audiences": Memo.Audience.choices, "depts": Department.objects.filter(board=board).order_by("order", "code"),
        "types": memos.TYPES,
    })
```

`PermissionDenied`·`Department` import 가 없으면 더한다. `memo_notice.recipients(board, request.user)` 를 쓰던 옛 `notice_to` 는 지운다.

- [ ] **Step 4: 템플릿**

`duty/templates/duty/_memo_tag.html` (새, **파일 끝 줄바꿈 없이** 저장: `printf '%s' '…' > 파일`. 줄바꿈이 있으면 `<p class="memo">글\n</p>` 가 되어 기존 정확 일치 테스트·스냅샷이 깨진다):

```html
{% with t=m.audience_label %}{% if t %} <small class="memo-tag">{{ t }}</small>{% endif %}{% endwith %}
```

`_section.html` 2~3번째 줄:

```html
{% for m in s.memos %}<p class="memo">{{ m.text|linebreaksbr }}{% include "duty/_memo_tag.html" %}</p>{% endfor %}
{% if s.no_work and not s.weekend %}<p class="{% if multi %}nowork-line{% else %}nowork{% endif %}">{{ s.no_work_text|default:"근무 없음"|linebreaksbr }}</p>{% endif %}
```

`day.html`:
- `{% if p.note and not p.note.no_work %}<p class="memo">{{ p.note.text|linebreaksbr }}</p>{% endif %}` 가 두 군데 있다(11·19번째 줄). 둘 다 그 `{% if %}…{% endif %}` 부분만 아래로 바꾼다. **19번째 줄 끝의 두 번째 `{% endif %}` 는 18번째 줄 `{% if multi %}` 를 닫는 것이니 남긴다.**

```html
{% for m in p.notes %}<p class="memo">{{ m.text|linebreaksbr }}{% include "duty/_memo_tag.html" %}</p>{% endfor %}
```

- 20번째 줄의 `{% if p.note.no_work %}…{{ p.note.text|default:"근무 없음"|linebreaksbr }}…{% endif %}` 를 바꾼다.

```html
{% if p.no_work_note %}<p class="{% if multi %}nowork-line{% else %}nowork{% endif %}">{{ p.no_work_note.text|default:"근무 없음"|linebreaksbr }}</p>{% endif %}
```

`_memo.html` (주·달 메모 줄. 변수 `m` → 목록 `ms`):

```html
{% if ms or p.memo_admin %}<div class="memo-note{% if ms %} filled{% endif %}">{% if p.name %}<b>{{ p.name }} · </b>{% endif %}<small>{% if scope == "week" %}{% if dated %}{{ md|date:"n/j" }} 주 메모:{% else %}주 메모{% endif %}{% else %}{{ md.month }}월 메모{% endif %}</small>{% for m in ms %}{% if not forloop.first %}<br>{% endif %} <span>{{ m.text|linebreaksbr }}{% include "duty/_memo_tag.html" %}</span>{% endfor %}{% if p.memo_admin %} <a class="memo-btn" href="{% url 'memo' scope md %}{{ p.bq }}" hx-get="{% url 'memo' scope md %}?next={{ page_nq }}{{ p.bqa }}" hx-target="#dlg-body">[메모]</a>{% endif %}</div>{% endif %}
```

`roster.html`:
- 63번째 줄 `m=s.week_memo` → `ms=s.week_memos`
- 79번째 줄 `m=s.week_memo` → `ms=s.week_memos`
- 85번째 줄 `m=mm.memo` → `ms=mm.memos`

`_memo_edit.html` (새, 메모 하나의 폼. `m` 이 없으면 새 메모):

```html
<form method="post" action="{% url 'memo' scope d %}{{ bq }}" onsubmit="return memoConfirm(this)" class="memo-edit">{% csrf_token %}
  <input type="hidden" name="next" value="{{ next }}">
  <input type="hidden" name="confirm" value="">
  {% if m %}<input type="hidden" name="memo_id" value="{{ m.pk }}">{% endif %}
  <label>내용
    <textarea name="text" rows="3" maxlength="500">{{ m.text }}</textarea>
  </label>
  <fieldset class="aud"><legend>읽을 사람</legend>
    {% for v, label in audiences %}<label><input type="radio" name="audience" value="{{ v }}"{% if m and m.audience == v or not m and v == "all" %} checked{% endif %}> {{ label }}</label>{% endfor %}
    <div class="pick">
      <p>부서 {% for dp in depts %}<label><input type="checkbox" name="depts" value="{{ dp.pk }}"{% if m and dp in m.depts.all %} checked{% endif %}> {{ dp.name }}</label>{% endfor %}</p>
      <p>구분 {% for t in types %}<label><input type="checkbox" name="types" value="{{ t }}"{% if m and t in m.types %} checked{% endif %}> {{ t }}</label>{% endfor %}</p>
      <small>고른 부서이면서 고른 구분인 사람만 봅니다. 관리자라도 해당하지 않으면 못 봅니다(슈퍼유저와 쓴 사람은 늘 봅니다).</small>
    </div>
  </fieldset>
  {% if scope == "day" and d.weekday < 5 %}{% if m.no_work or not has_no_work %}{% if not m or m.audience == "all" %}<label><input type="checkbox" name="no_work" value="1" data-affected="{% if m.no_work %}0{% else %}{{ affected }}{% endif %}"{% if m.no_work %} checked{% endif %}> <span>근무 없음 <small>(그날 근무를 지우고 칸 맨 위에 이 글을 보입니다. 근무 없음은 모두에게 보입니다. 전체 공개일 때만 켤 수 있습니다)</small></span></label>{% endif %}{% endif %}{% endif %}
  {% if notify_on %}<label><input type="checkbox" name="notify" value="1" checked> <span>알림 보내기 <small>(이 메모를 읽을 수 있는 이 근무표 사람에게 텔레그램·푸시로 보냅니다. 오타만 고칠 때는 끄세요)</small></span></label>{% endif %}
  <button>저장</button>
</form>
```

`_memo_form.html` 전체:

```html
<p><strong>{{ title }}</strong></p>
{% for m in items %}<details class="memo-item"><summary>{{ m.text|default:"근무 없음"|truncatechars:40 }}{% if m.no_work %} <small class="memo-tag">근무 없음</small>{% endif %}{% include "duty/_memo_tag.html" %}</summary>
  {% include "duty/_memo_edit.html" %}
  <section class="danger">
    <h4>위험 구역</h4>
    <form method="post" action="{% url 'memo' scope d %}{{ bq }}" onsubmit="return confirm('이 메모를 지울까요?')">{% csrf_token %}
      <input type="hidden" name="next" value="{{ next }}"><input type="hidden" name="memo_id" value="{{ m.pk }}">
      <button name="delete" value="1" class="danger-btn">메모 지우기</button>
    </form>
  </section>
</details>{% endfor %}
<details class="memo-new" open><summary>새 메모</summary>{% include "duty/_memo_edit.html" with m=None %}</details>
<script>
  // 근무 없음은 그날 근무를 지운다: 사람이 있으면 한 번 더 묻고 본 인원수를 confirm 으로 보낸다(서비스는 지금 인원수와 다르면 막는다)
  // 근무 없음은 전체 공개만: 범위를 자동으로 바꾸지 않는다(서버가 막고 오류를 보인다). 범위를 정한 메모에는 칸이 없다
  window.memoConfirm = window.memoConfirm || (f => {
    const nw = f.elements.no_work, n = nw ? Number(nw.dataset.affected) : 0;
    if (!nw || !nw.checked || !n) return true;
    if (!confirm(n + "명의 근무가 지워집니다.\n되돌릴 수 없습니다(메모를 지우거나 근무 없음을 꺼도 지운 근무는 돌아오지 않습니다).\n저장할까요?")) return false;
    f.elements.confirm.value = n;
    return true;
  });
</script>
```

(팝업 컨테이너는 `base.html` 의 `#dlg-body` 다.)

- [ ] **Step 5: CSS (`duty/static/duty/app.css` 끝)**

```css
/* 메모 읽기 범위 꼬리표·팝업(2026-12-09) */
.memo-tag { font-size: .75em; padding: 0 .35em; margin-left: .3em; border-radius: .3em; border: 1px solid var(--memo-bar); opacity: .8; white-space: nowrap; }
form.memo-edit fieldset.aud label { display: inline-flex; gap: .25em; margin-right: .8em; }
form.memo-edit fieldset.aud .pick { display: none; margin-top: .3em; }
form.memo-edit fieldset.aud:has(input[value=pick]:checked) .pick { display: block; }
details.memo-item, details.memo-new { margin-bottom: .6rem; }
```

(`--memo-bar` 는 app.css 가 밝게·어둡게 따로 정의한 메모 띠 색이다.)

- [ ] **Step 6: 전체 테스트**

Run: `../duty_generator/.venv/bin/pytest -W error -q`

Expected: 전부 PASS.

`tests/test_snapshots.py` 가 깨지면, 바뀐 줄이 메모 마크업(목록화·꼬리표)뿐인지 `git diff` 로 확인한 뒤 기준을 다시 쓴다.
- 다시 쓰기: `DUTY_SNAPSHOT_WRITE=1 ../duty_generator/.venv/bin/pytest -q tests/test_snapshots.py`. 다시 쓴 뒤 일부러 실패한다.
- 그다음 변수 없이 다시 돌려 통과시킨다.
- 의도하지 않은 줄이 바뀌었으면 기준을 다시 쓰지 말고 코드를 고친다.

- [ ] **Step 7: 브라우저 확인(가짜 데이터)**

- 준비:
  - 빈 임시 폴더를 `DUTY_DATA_DIR` 로 잡는다(`mktemp -d /tmp/dc-XXXX`).
  - `migrate` → `tools/help_videos/seed.py` 로 가짜 데이터를 넣는다.
  - 8800~8899 중 빈 포트에 runserver 를 띄운다. 8000·8765 는 쓰지 않는다.
- 관리자로 볼 것:
  - 하루 화면 [메모]: 목록·접힌 칸·새 메모 폼·"골라서"를 고르면 부서·구분 칸이 보이는지.
  - 근무 없음을 체크하면 범위가 전체 공개로 잠기는지.
  - 꼬리표.
- 일반 사람으로 볼 것: 범위 밖 메모가 안 보이는지.
- PC 1400px·휴대폰 390px·다크 모드에서 가로 넘침(`document.documentElement.scrollWidth > innerWidth`)이 없어야 한다.
- 정리: 서버·Chrome 을 PID 로 끈다(`pkill -f` 금지). 임시 폴더와 스크린샷을 지운다.

- [ ] **Step 8: 커밋**

```bash
git add duty/views/roster.py duty/templates/duty/ duty/static/duty/app.css tests/
git commit -m "feat: 메모 화면 — 읽을 수 있는 메모만 목록으로, 범위 꼬리표, [메모] 팝업(메모별 고치기·새 메모·읽을 사람 고르기)"
```

---

### Task 5: 문서·도움말

**Files:**
- Modify: `docs/ARCHITECTURE.md` ("휴장일·메모·사유"의 **메모** 줄, 데이터 그림의 Memo 줄, 권한 표의 근무표 관리자 칸)
- Modify: `docs/OVERVIEW.md` (메모 설명)
- Modify: `docs/OPERATIONS.md` (운영 규칙 한 줄)
- Modify: `docs/PRINCIPLES.md` (결정 기록 한 줄)
- Modify: `duty/help.py` (52·53번째 줄 부근 메모 문단)
- Test: `tests/test_help.py`(도움말 문구 테스트가 있으면)

- [ ] **Step 1: 문서 고치기**

ARCHITECTURE "**메모**" 줄 뒤에 붙인다.
> 메모는 (근무표, 범위, 날짜)에 여러 개. 메모마다 읽을 사람(`audience`): 전체 공개(기본)·관리자만(그 근무표 관리 그룹)·골라서(그 근무표 부서 `depts`(M2M) × 구분 `types`, 관리자라도 해당하지 않으면 못 읽음). 슈퍼유저와 처음 쓴 사람(`created_by`)은 늘 읽는다. 읽기 검사는 `memos.can_read` 하나. 화면은 `for_range(…, user)`(걸러진 일반 메모 목록)와 `no_work_memos`(근무 없음, 공개)만 쓴다. 고치기·지우기는 관리자이면서 읽을 수 있는 메모만(`editable`, 다른 근무표·범위·날짜의 id 는 404). 근무 없음은 하루 하나·전체 공개만(범위를 정한 메모에 켜면 오류). 메모 알림은 범위 안 재직자에게만(관리자만 = 관리 그룹, 다른 근무표 소속 관리자 링크에 `?board=`). 0032 는 되돌리지 않는다.

OPERATIONS 에 한 줄.
> 범위를 정한 메모를 쓴 관리자가 빠져 아무도 고치지 못하는 메모는, 슈퍼유저를 그 근무표 관리 그룹에 넣으면 고치고 지울 수 있다.

PRINCIPLES 결정 기록 표 마지막 줄 아래에 한 줄.
> `| 2026-12-09 | 메모마다 읽을 사람(전체/관리자만/부서×구분), 같은 날 여러 메모, 관리자도 범위 밖이면 못 읽음(슈퍼유저·쓴 사람은 늘), 근무 없음은 하루 하나·전체 공개 | 사용자 요청(#85). 관리자 중 일부만 보는 메모가 필요. 근무 없음은 모두의 근무를 비우므로 숨기지 않는다 |`

`duty/help.py` 메모 문단(관리자용)에 덧붙인다.
> 메모 창에서 '읽을 사람'을 고를 수 있습니다: 전체 공개, 관리자만, 골라서(부서와 직원·개발자). 골라서를 고르면 관리자라도 해당하지 않으면 그 메모를 못 봅니다. 같은 날에 메모를 여러 개 쓸 수 있습니다. 근무 없음은 모두에게 보입니다. 이미 보낸 메모 알림은 범위를 좁혀도 거둬지지 않습니다.

OVERVIEW 의 메모 설명에도 같은 뜻을 한 문장으로 넣는다.

- [ ] **Step 2: 테스트**

Run: `../duty_generator/.venv/bin/pytest -W error -q`

Expected: 전부 PASS.

- [ ] **Step 3: 커밋**

```bash
git add docs/ duty/help.py
git commit -m "docs: 메모 읽기 범위(ARCHITECTURE·OVERVIEW·OPERATIONS·PRINCIPLES·도움말)"
```
