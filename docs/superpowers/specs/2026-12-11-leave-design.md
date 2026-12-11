# 휴가 등록 설계

## 목표

공유 캘린더로 하던 휴가 관리를 앱으로 옮긴다. 본인이 등록하고(승인 없음), 같은 근무표 사람의 휴가를 달(月) 목록으로 보고 선착순으로 넣는다. 등록한 휴가는 근무표에 바로 반영돼 그 시간의 근무로 치지 않고, 실제로 비게 된 관제·점심당번은 빨간 굵은 글씨로 보이고 관리자에게 알린다.

## 결정

1. 휴가는 별도 표(`Leave`)에 두고, 근무표를 읽을 때(`roster.published_days`)·생성할 때·회차 통계를 낼 때 함께 읽는다. 출근표의 `Commute.reason`(근무 변경 창 [사유 저장]으로 그 근무표 관리자나 그 근무표 부서 사람이 붙이는 사유)은 건드리지 않고, 근무 변경 창의 사유 칸도 출근표 사유만 보인다. 휴가를 지우면 이미 저장된 배정을 가리던 효과는 원래대로 돌아온다. 휴가가 있는 상태에서 생성해 빠진 관제·점심당번은 휴가를 지워도 다시 생기지 않는다(재생성하거나 근무 변경으로 넣는다). 도움말에 "앞으로의 휴가는 [휴가] 메뉴로"를 적는다.
2. 종류는 기존 사유 목록 `shifts.REASONS`(휴가·출장·교육), 기본 휴가.
3. 휴가는 **사람**에 붙는다(근무표 칸 없음). 그 사람이 그날 어느 근무표 칸에 있든 적용되고, 부서를 옮기면 지난·앞으로의 휴가가 모두 따라간다. 퇴사(비활성)자의 휴가도 근무표 효과에는 그대로 읽는다(지난 근무표 기록).
4. 근무표 효과는 그날 근무표 칸에 그 사람이 있을 때만 생긴다(주말은 근무표가 없고, 휴장일·근무 없음 날은 보통 칸이 비어 있어 효과·알림이 없다. 관리자가 그날 직접 넣은 사람이 휴가면 그 칸은 휴가로 친다).
5. **종일**(시각 비움): 그날 그 사람이 있는 모든 칸을 근무로 치지 않는다(지금의 출근표 사유와 같은 효과).
6. **시간 휴가**(반차·반반차, 하루짜리만, 한 사람 하루 하나): 칸마다 시간 겹침을 본다. 시간은 반열린 구간 `[시작, 끝)`: 겹침 = `휴가 시작 < 칸 끝 and 칸 시작 < 휴가 끝`, 전체 덮음 = `휴가 시작 <= 칸 시작 and 휴가 끝 >= 칸 끝`.
   - 관제 칸(정의 시각)·점심당번 칸(그 사람의 지금 부서 점심 시각, 지금의 점심 알림·캘린더와 같은 기준): 겹치면 근무로 치지 않는다. 부서 점심 시각이 없으면 점심당번은 겹침 없음.
   - 근무조 칸(정의 시각): 전체 덮을 때만 근무로 치지 않는다. 일부만 겹치면 근무로 치고 "(휴가 09:00~13:00)"(종류 글자는 그 휴가 종류) 글만 붙는다.
7. **공백**(빨간 굵은 글씨·알림·배포 경고의 기준, 순수 함수 `shifts.gaps(day)` 하나): 관제 칸 = 그 칸 사람이 근무로 치지 않음. 점심당번 칸(여러 명) = 원래 사람이 있었는데 근무로 치는 사람이 0명이 됨. 출근표 사유로 생긴 것도 공백이다(화면·배포 경고. 사유가 붙은 사람이 관제 칸에 남아 있으면 실제로 비어 있으므로 매 배포 경고는 의도다). 관리자 알림(`leave_notice.tick`)은 그 휴가 때문에 생긴 공백만 알린다.
8. 겹침 규칙(주요 인물 동시 휴가)은 코드로 막지 않는다. 목록을 보고 선착순.
9. **보는 범위**: 휴가 목록(날짜·시각·메모)은 그 근무표 부서 재직자와 그 근무표 관리자. 근무표 화면·엑셀·보고서·내 근무에는 휴가 효과("이름(휴가)", 시간 휴가는 "이름(휴가 09:00~13:00)")가 지금의 출근표 사유와 같은 범위(근무표를 볼 수 있는 사람)로 보인다(시간 휴가의 시각도 이 범위에 보인다). 메모는 목록에만.
10. **쓰기·지우기**: 본인(시작 날짜가 오늘 이후인 휴가만), 그 사람 지금 근무표의 관리자(누구 것이든, 지난 날짜 포함). 이미 시작한 여러 날 휴가를 줄이거나 지우려면 관리자에게 부탁한다(수정 기능은 없다. 지우고 다시 등록).
11. 휴가를 등록·삭제하면 이미 나간 보고서 알림이 바뀐 내용으로 한 번 더 나갈 수 있다(지금 출근표 사유를 붙일 때와 같은 동작, 보고서 hash 는 이름 글 전체).

## 데이터 (`Leave`)

- `user` FK User PROTECT(related_name `leaves`), `kind` CharField(choices `[(r, r) for r in REASONS]`, CHECK `_one_of("kind", REASONS, "leave_kind_valid")`).
- `start`·`end` DateField, CHECK `leave_dates_order`(`end >= start`).
- `start_time`·`end_time` TimeField(null). CHECK `leave_times`: 둘 다 null, 또는 둘 다 있고 `start_time < end_time` 이고 `start == end`.
- `note` CharField(100, blank). `created_by` FK User PROTECT(related_name "+"), `created_at`. `notice_pending` Bool(기본 False).
- 인덱스 `(user, start)`, `(start, end)`.
- 마이그레이션 0034: 표 만들기 + 역방향은 휴가가 있으면 거부(0032·0033 과 같은 방식, operations 맨 끝).

## 순수 판정 (`shifts.py`)

- `leave_off(leave_span, cell_span, is_shift) -> bool`: 결정 6(span = (시작, 끝) 시각, 종일 휴가는 호출하지 않는다).
- `Day` 에 더한다(기본값 있는 필드, 기존 위치 인자 생성 그대로):
  - `off: set[(칸, 이름)]` — 휴가로 근무로 치지 않는 칸(종일이면 그 사람의 그날 모든 칸).
  - `notes: dict[이름, str]` — 휴가 표시 글: 종일 "휴가", 시간 "휴가 09:00~13:00".
  - `away(cell, name) -> bool` = `excused(name) or (cell, name) in off`. `excused`·`reason`·`reasons` 는 지금 그대로(출근표 사유만).
  - `label(cell, name) -> str` = `reason(cell, name) or notes.get(name, "")`(출근표 사유가 이긴다).
- `gaps(day) -> list[칸]`: 결정 7(출근표 사유 포함).

## 서비스

### `services/leaves.py`

- `create(by, user, kind, start, end, start_time, end_time, note, now) -> Leave`, 검사 순서:
  1. `user` 가 재직이 아니거나 근무표 부서가 없으면 `DutyError("근무표에 속한 재직자만 휴가를 등록할 수 있습니다.")`.
  2. 권한: `by == user` 이고 `start >= perms.today()`, 또는 `perms.is_board_admin(by, user.department.board)`. 아니면 `PermissionDenied`.
  3. 값(`DutyError`): 종류 밖 "종류를 고르세요.", 끝 < 시작 "끝 날짜가 시작보다 빠릅니다.", 92일 초과(주말 포함 달력 날 수) "한 번에 92일까지 등록할 수 있습니다.", 시각 하나만·시작 ≥ 끝 "시각을 바르게 넣으세요.", 시각이 있는데 여러 날 "시간 휴가는 하루만 등록할 수 있습니다.", 메모 100자 초과 "메모는 100자까지입니다.".
  4. `transaction.atomic()` 안에서 같은 사람의 휴가와 날짜가 겹치면 "이미 등록한 휴가와 겹칩니다(11/20)."(시간 휴가도 같은 날이면 겹침), 아니면 `created_by=by, created_at=now, notice_pending=True` 로 만든다. 동시 요청은 SQLite `IMMEDIATE` 가 직렬화한다.
- `delete(by, leave_id)`: 결정 10. 아니면 `PermissionDenied`(뷰 404). 그 사람에게 지금 근무표가 없으면(퇴사·부서 해제) 관리자 판정 없이 `PermissionDenied`(근무표 칸에 없으니 앞으로의 효과도 없다).
- `can_view(user, board) -> bool`: 결정 9. `month(user, board, first_day) -> list[(날짜, [Leave…])]`: `can_view` 가 아니면 `PermissionDenied`. 그 달에 걸친 `user__department__board=board` 재직자의 휴가를 날짜마다(휴가 있는 날만), 시작 시각·이름 순.
- `by_name(names, start, end) -> {날짜: {이름: (kind, start_time|None, end_time|None)}}`: 그 이름들(`User.name` unique)의 휴가, 활성 여부 무관.
- `effects(days, defs) -> None`: `published_days` 전용. 범위 전체를 `by_name` 한 번, 이름 → 지금 부서 점심 시각 조회 한 번으로 읽어(작업자가 매분 부르고 캘린더는 끝 없는 범위로 부른다) 날마다 칸에 있는 사람의 `day.off`·`day.notes` 를 채운다(종일 = 모든 칸, 시간 = `leave_off`). 생성·회차 통계는 `Day` 가 없으므로 `by_name` + `leave_off` 를 직접 쓴다(소비처 표).

### `services/leave_notice.py` (작업자, 순환 import 피하려고 분리)

- `tick(now) -> int`, `run_worker` jobs 에서 메모 알림 다음(맨 위 설명 한 줄, `test_ops` 순서).
  - 대기 휴가마다 `Leave.objects.filter(pk=…, notice_pending=True).update(notice_pending=False)` 가 1일 때만 가져간다. `created_at < now - 1일`(작업자가 오래 꺼져 있었음)이면 가져가기만 하고 보내지 않는다.
  - 그 휴가 기간 중 오늘 이후, 그 사람 지금 근무표의 배포된 날(근무 변경은 다른 근무표 사람을 들이지 않는다)(`published_days`)에서 그 휴가 때문에 생긴 공백(그 사람의 `off` 칸 중 `gaps` 에 든 것)을 모은다. 없으면 보내지 않는다.
  - 받는 사람: 그 근무표 관리 그룹 재직자(휴가를 등록한 사람 빼고), 사람마다 한 통 `change_notice.send_to_user`. 문구 `alarms/messages.leave_notice(name, kind, items)` → "[NXT 당번표] {이름} {종류}: 11/20 장중관제 08:30~09:30, 11/21 점심당번. 근무표에서 바꿔 주세요." 링크는 첫 날 하루 화면 + `boards.board_query(받는 사람, 근무표)`.
  - 보내기 실패는 기존 알림처럼 로그만(다시 보내지 않음). 로그에 이름·본문을 남기지 않는다.

## 소비처 (빠짐없이)

| 곳 | 지금 | 바꾼 뒤 |
|---|---|---|
| `roster.published_days` | 출근표 사유만 | 끝에 `leaves.effects` 로 `off`·`notes` 채움 |
| `alarms/plan._personal` (plan.py:115) | `day.excused(name)` | `day.away(c, name)` |
| `alarms/plan` 보고서 이름 (plan.py:148) | `day.reason(c, n)` | `day.label(c, n)` |
| `services/calendar` (calendar.py:102) | `excused` | `away(cell, …)` |
| `services/stats` 근무표 통계 (stats.py:60,64,67) | `excused(n)` | `away("slotN"/"dawn"/"night", n)` |
| `stats.period_duty_counts` (stats.py:73~86) | `Commute.reason` | 관제 배정 중 휴가로 off 인 것 빼기(`by_name` + `active_defs` 의 관제 시각 + `leave_off`). 모집단도 생성과 같은 휴가 규칙(`leaves.open_slots`): 어느 날 한 칸이라도 후보였던 사람만 |
| `collect` [2주 전 기준으로 채우기] (collect.py:187) | `day.reason(k, n)` | 근무로 쳤는지 = `not day.away(k, n)` |
| `roster.member_schedule`·`export_rows` | `reason` | `label`(내 근무는 off 칸도 지금 사유처럼 남긴다) |
| `views/roster` 이름표 | `_why` 가 `reasons` 로 사유 글·취소선·내 칸·변경 내역 숨김을 한 값으로 정함 | 세 값으로 나눔: 글 = `label`, 취소선·회색·nohist 숨김·"내가 이 칸에 있음" 판정 = `away`, 빨강 = 칸이 `gaps` 에 있고 그 사람이 `away` |
| 근무 변경 창 사유 칸·`changes.set_reason` | `reason` | 그대로(출근표 사유만). From 목록 글은 `label` |
| `services/generate` 관제 후보 (generate.py:45) | `reason=""` | 그 회차 범위 `by_name` 으로 종일 휴가자 제외, 시간 휴가는 겹치는 칸만 `blocked`(이름 → 멤버 코드 변환은 generate.py 에서) |
| `generate._fill_lunch` (generate.py:83) | `reason=""` | 종일 휴가자·부서 점심과 겹치는 시간 휴가자 제외 |
| `publish` | — | 배포 뒤 메시지에 그 회차의 `gaps` 경고 한 줄 |

- `generator.generate_control_duty(..., blocked: dict[date, set[tuple[int, str]]] | None = None)`(칸 순번·멤버 코드), `_eligible` 에서 뺀다.
- 배포 경고: "휴가·사유로 비는 칸: 11/20 장중관제 08:30~09:30(가), 11/21 점심당번. 근무표에서 바꾸세요."(배포는 막지 않는다. 10칸까지 쓰고 나머지는 " 외 K칸").

## 화면

- 메뉴 "휴가"(`/leave/`, 로그인 필요, "내 근무" 다음, 부서가 있거나 어느 근무표의 관리자인 계정에만. 도움말 휴가 글도 같다). 근무표는 다른 화면처럼 `?board=`(없으면 `boards.home`), `can_view` 가 아니면 404.
  - 위: 등록 폼 — 관리자면 사람 고르기(그 근무표 부서 재직자, 기본 나), 종류, 시작·끝 날짜(`<input type=date>`), [시간 휴가] 체크 시 시작·끝 시각(`<input type=time>`, 끝 날짜는 시작과 같게), 메모.
  - 아래: 그 달 목록(◀ ▶, `?month=YYYY-MM`, 기본 이번 달), 휴가 있는 날만 날짜 줄 + "이름 종류"(시간 휴가는 "이름 휴가 09:00~13:00") + 메모 글. 내가 지울 수 있는 휴가에 [지우기](POST `/leave/<id>/delete/`, 확인창). PC·모바일 같은 목록(달력 격자 없음).
  - 메시지 "휴가를 등록했습니다." / "휴가를 지웠습니다.", 오류는 메시지 + 입력 유지(200).
- 근무표 화면(주간·월간·하루):
  - `away` 인 사람: 지금 사유와 같은 취소선·회색 "이름(휴가)" / "이름(휴가 09:00~13:00)".
  - 시간 휴가로 근무로 치는 사람: "이름(휴가 09:00~13:00)" 보통 글씨.
  - 공백 칸의 `away` 인 사람: `.gap` 빨간 굵은 글씨(취소선 유지, 밝게·어둡게 대비 4.5:1 이상). 변경 내역을 꺼도·흐리게 해도 숨기지 않는다.
- 도움말(help.html·`help.py`) 휴가 문단, ARCHITECTURE·OPERATIONS·PRINCIPLES.

## 바뀌지 않는 것

- 근무 변경 창 [사유 저장], 출근표 입력·CSV, [지난주와 같게](사유를 보지 않는다). 캘린더 구독에 휴가 일정 자체는 넣지 않는다(근무 일정에서 빠질 뿐).

## 테스트

- 모델 제약: 끝 < 시작, 시각 하나만, 시각 시작 ≥ 끝, 시간 휴가 여러 날 → IntegrityError.
- `create`/`delete`: 검사 순서(부서 없는 사람·퇴사자 먼저), 권한(본인 오늘 이후만, 남의 것 불가, 관리자는 지난 날·남의 것, 다른 근무표 관리자 불가, 이미 시작한 휴가 본인 삭제 불가), 문구, 겹침, 92일.
- `leave_off`: 경계(휴가 끝 = 칸 시작은 안 겹침), 근무조 전체 덮음/일부.
- `gaps`: 관제 한 명 away, 점심 여러 명 중 하나 away(공백 아님)·전원 away(공백), 출근표 사유 공백.
- `published_days`: 종일 → off·label, `reason` 은 출근표 사유만, 출근표 사유가 label 에서 우선, 시간 휴가 → 관제 겹침/안 겹침, 점심 겹침·부서 시각 없음, 근무조 일부/전체. 퇴사자 휴가도 읽힘. 주말 휴가는 효과 없음. 다른 근무표로 옮긴 사람의 휴가가 새 근무표에 적용.
- 소비처 표의 각 줄(개인 알림·보고서 표기·캘린더·통계·회차 통계·2주 전 채우기·내 근무·엑셀·근무 변경 창 사유 칸 그대로).
- 생성: 종일 휴가자 관제·점심 후보 제외, 시간 휴가는 겹치는 칸만 제외(`generator` 단위 테스트 포함).
- `tick`: 그 휴가로 생긴 공백이 있을 때만, 관리자마다 한 통(등록한 사람 빼고), 점심 여러 명 중 하나면 안 보냄, 두 번 돌려도 한 번, 1일 지난 대기는 보내지 않음, 지난 날짜 안 셈. senders monkeypatch.
- 배포 경고 문구. 보고서 재발송(결정 11) 동작 고정.
- 근무 변경 창: 휴가만 있는 사람의 사유 칸은 비어 있고(출근표 사유만), From 목록 글에는 휴가가 보인다.
- `delete`: 부서 없는 사람의 휴가는 관리자도 404.
- 뷰: 로그인·권한 404, 등록·메시지·오류 유지, 관리자 사람 고르기(퇴사자 POST 거부), 목록에 그 근무표 휴가만·메모 이스케이프, 지우기 버튼 권한, 근무표 화면 `.gap`·"(휴가 09:00~13:00)"·nohist 에서 `.gap` 보임.
- 마이그레이션: 휴가가 있으면 역방향 거부. 작업 순서(`test_ops`).
