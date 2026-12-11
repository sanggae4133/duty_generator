# 휴가 등록 설계

## 목표

공유 캘린더로 하던 휴가 관리를 앱으로 옮긴다. 본인이 등록하고(승인 없음), 같은 근무표 사람의 휴가를 달력으로 보고 선착순으로 넣는다. 등록한 휴가는 근무표에 바로 반영돼 그 시간의 근무로 치지 않고, 비게 된 관제·점심당번은 눈에 띄게 표시하고 관리자에게 알린다.

## 결정

1. 휴가는 별도 표(`Leave`)에 두고, 근무표를 읽을 때(`roster.published_days`)와 생성할 때 함께 읽는다. 출근표의 `Commute.reason` 은 건드리지 않는다(관리자가 붙이는 사유는 지금 그대로, 근무 변경 창의 사유 칸도 출근표 사유만 보인다). 휴가를 지우면 **이미 저장된 배정을 가리던 효과**는 원래대로 돌아온다. 휴가가 있는 상태에서 생성한 관제·점심당번은 휴가를 지워도 다시 생기지 않는다(재생성하거나 근무 변경으로 넣는다).
2. 종류는 기존 사유 목록 `shifts.REASONS`(휴가·출장·교육), 기본 휴가. 출근표 사유와 휴가가 같은 사람-날에 함께 있으면 표시는 출근표 사유가 이긴다.
3. **종일**(시각 비움): 그 기간의 날마다 지금의 사유와 똑같다(그 사람-날 전체를 근무로 치지 않음).
4. 점심 시각은 지금의 점심당번 알림·캘린더처럼 그 사람의 **지금** 부서 점심 시각으로 본다(부서를 옮기면 지난 날 판정도 바뀔 수 있다. 근무표 이동은 드물어 받아들인다).
5. **시간 휴가**(반차·반반차, 하루짜리만, 한 사람 하루 하나): 칸마다 시간이 겹치는지 본다. 모든 시간은 반열린 구간 `[시작, 끝)`: 겹침 = `휴가 시작 < 칸 끝 and 칸 시작 < 휴가 끝`, 전체 덮음 = `휴가 시작 <= 칸 시작 and 휴가 끝 >= 칸 끝`.
   - 관제 칸(정의 시각)·점심당번 칸(그 사람 부서 점심 시각): 휴가 시간과 조금이라도 겹치면 근무로 치지 않는다. 부서 점심 시각이 없으면 점심당번은 겹침 없음.
   - 근무조 칸: 휴가가 근무조 시각 전체를 덮을 때만 근무로 치지 않는다(그 칸만. 그날 다른 칸은 각자 판정). 일부만 겹치면 근무로 치고 이름 옆에 "(휴가 09:00~13:00)"(종류 글자는 그 휴가 종류)만 붙인다.
6. 겹침 규칙(주요 인물 동시 휴가)은 코드로 막지 않는다. 달력을 보고 선착순.
7. **휴가 달력**(날짜 범위·메모 포함)을 볼 수 있는 사람: 그 근무표 부서 사람과 그 근무표 관리자. 근무표 화면·엑셀·보고서에 보이는 휴가 효과("이름(휴가)")는 지금의 출근표 사유와 같은 범위(근무표를 볼 수 있는 사람)로 보인다. 메모는 달력에만 보인다. 쓰기·지우기: 본인(오늘 이후 날짜만), 그 근무표 관리자(누구 것이든, 지난 날짜 포함). `perms.assert_can_edit` 의 "지난 날짜는 관리자만"과 같다.
8. 근무로 치지 않게 된 사람이 관제·점심당번 칸에 남아 있으면 그 칸은 실제로 비어 있다: 근무표 화면에 **빨간 굵은 글씨**, 그리고 휴가를 등록한 뒤 작업자가 그 근무표 관리자에게 알린다.

## 데이터 (`Leave`)

- `user` FK User PROTECT(related_name `leaves`), `board` FK Board PROTECT(만들 때 그 사람 부서의 근무표를 저장한다. 부서를 옮겨도 지난 휴가는 원래 근무표에 남는다), `kind` CharField(choices `[(r, r) for r in REASONS]`, CHECK `_one_of("kind", REASONS, "leave_kind_valid")`).
- `start` DateField, `end` DateField, CHECK `leave_dates_order`(`end >= start`).
- `start_time`·`end_time` TimeField(null). CHECK `leave_times`: 둘 다 null, 또는 둘 다 있고 `start_time < end_time` 이고 `start == end`.
- `note` CharField(100, blank): 달력에 보이는 짧은 메모.
- `created_by` FK User PROTECT(related_name "+"), `created_at`.
- `notice_pending` Bool(기본 False).
- 인덱스: `(board, start)`, `(user, start)`.
- 마이그레이션 0034: 표 만들기 + 역방향은 휴가가 있으면 거부(0032·0033 과 같은 방식, operations 맨 끝, 업그레이드 전 백업 복원).

## 서비스 (`services/leaves.py`)

- `create(by, user, kind, start, end, start_time, end_time, note, now) -> Leave`
  - 권한: `by == user` 이고 `start >= perms.today()`, 또는 `perms.is_board_admin(by, user 의 근무표)`. 아니면 `PermissionDenied`. user 가 근무표 부서가 없으면 `DutyError("근무표에 속한 사람만 휴가를 등록할 수 있습니다.")`.
  - 검사(`DutyError`): 종류 밖 "종류를 고르세요.", 끝 < 시작 "끝 날짜가 시작보다 빠릅니다.", 기간 92일 초과 "한 번에 92일까지 등록할 수 있습니다.", 시각 하나만·시작 ≥ 끝 "시각을 바르게 넣으세요.", 시각이 있는데 여러 날 "시간 휴가는 하루만 등록할 수 있습니다.", 같은 사람의 휴가와 날짜가 겹치면 "이미 등록한 휴가와 겹칩니다(11/20)."(시각이 있어도 같은 날이면 겹침으로 본다), 메모 100자 초과.
  - `transaction.atomic()` 안에서 겹침 검사 후 만든다(`board` = 그 사람 지금 근무표, `created_by=by, created_at=now, notice_pending=True`). 동시 요청은 SQLite `IMMEDIATE` 트랜잭션이 직렬화한다(ARCHITECTURE 의 기존 전제와 같다).
- `delete(by, leave_id)`: 같은 권한(본인이면 `start >= today`, 관리자는 `leave.board` 의 관리자). 아니면 `PermissionDenied`(뷰 404).
- `can_view(user, board) -> bool`: 결정 7. `month(user, board, first_day) -> {날짜: [Leave…]}`: `can_view` 가 아니면 `PermissionDenied`. 그 달 날짜마다 `board` 의 휴가, 시작 시각·이름 순. 주말 포함(달력은 모든 날).
- `by_name(board, start, end) -> {날짜: {이름: (kind, start_time|None, end_time|None)}}`: `board` 의 휴가. `published_days`·생성·회차 통계가 쓴다(`Day` 가 이름으로 묶기 때문).
- 칸 하나의 판정은 `shifts` 의 순수 함수 `leave_off(kind_span, cell_span, is_shift) -> bool` 하나로 둔다(겹침·전체 덮음 규칙, 결정 5).
- 알림은 `services/leave_notice.py` 로 나눈다(`roster` ↔ `leaves` 순환 import 를 피한다: `roster` 가 `leaves.by_name` 을 읽고, `leave_notice` 가 `roster` 를 읽는다). `leave_notice.tick(now) -> int`(작업자, `run_worker` jobs 에서 메모 알림 다음, 맨 위 설명 한 줄): 대기 휴가의 `notice_pending` 을 끄고, 그 휴가 기간 중 오늘 이후 **배포된** 날(`published_days`)에서 그 사람이 근무로 치지 않게 된 관제·점심당번 칸을 모은다(배포 전 회차의 공백은 배포 때 경고로 잡는다, 아래 "배포"). 있으면 그 근무표 관리 그룹의 재직자(휴가를 등록한 사람 빼고)에게 `change_notice.send_to_user` 로 한 통: `alarms/messages.leave_notice(name, items)` → "[NXT 당번표] {이름} {종류}: 11/20 장중관제 08:30~09:30, 11/21 점심당번. 근무표에서 바꿔 주세요." 링크는 첫 날의 하루 화면(+`boards.board_query`). 보내기 실패는 기존 알림처럼 로그만.

## 근무표 읽기 (`shifts.Day`, `roster.published_days`)

- `Day.reasons` 는 지금처럼 **출근표 사유만**이다(근무 변경 창의 사유 칸·`changes.set_reason` 은 `reason(cell, name)` 그대로). 순수 모듈 그대로 더한다(시각 계산은 서비스가 하고 결과만 넣는다):
  - `leave_day: dict[이름, 종류]` — 종일 휴가.
  - `leave_part: dict[이름, str]` — 시간 휴가 표시 글 "휴가 09:00~13:00"(한 사람 하루 하나).
  - `off: set[(칸, 이름)]` — 시간 휴가로 근무로 치지 않는 칸.
  - `excused(name)` = 출근표 사유 또는 `name in leave_day`(사람-날 단위, 지금 의미 그대로).
  - `away(cell, name)` = `excused(name) or (cell, name) in off`.
  - `label(cell, name) -> str` 표시 전용: 출근표 사유 → 종일 휴가 종류 → 시간 휴가 글 → "". `away` 인지와 함께 쓴다.
- `published_days` 가 `leaves.by_name(board, …)` 을 읽어 그날 칸에 있는 사람에 대해 위 셋을 채운다(점심 시각은 그 사람 부서, 관제·근무조 시각은 정의).
- 소비처(칸을 아는 곳은 모두 `away`, 글은 `label`):
  - 개인 알림(`alarms/plan._personal`), 캘린더(`services/calendar`), 근무표 통계(`stats`, 관제·새벽·야간).
  - 보고서 이름(`plan` 의 `now_cells`): `join_reason(n, day.label(c, n))`. 요약 인원은 `away` 가 아닌 사람.
  - 근무표 화면 이름표(`views/roster`): `label` 과 `away` 로 그린다(아래 "화면").
  - 내 근무(`member_schedule`)·엑셀(`export_rows`): `label`. 내 근무는 `away` 칸도 지금 사유처럼 남긴다("정상(휴가) 08:00~17:00").
  - 회차 통계(`stats.period_duty_counts`): 관제 배정 중 그 날 그 칸이 휴가로 `away` 인 것은 세지 않는다(`by_name` 으로 같은 판정).
  - [2주 전 기준으로 채우기](`collect`): 근무조를 근무로 쳤는지를 `day.reason` 대신 `away(근무조, 이름)` 로 본다.
  - 근무 변경 창의 사유 칸(`views/roster` 의 `_reasons`)은 그대로 `reason`(출근표 사유만).

## 생성 (`services/generate.py`, `generator.py`)

- 관제 후보: 종일 휴가인 사람은 그날 후보가 아니다(사유와 같게). 시간 휴가가 어떤 관제 칸 시각과 겹치면 그날 그 칸의 후보가 아니다: `generate_control_duty(..., blocked: dict[date, set[tuple[int, str]]] | None = None)`(칸 순번·멤버 코드), `_eligible` 에서 뺀다.
- 점심당번 채우기(`_fill_lunch`): 종일 휴가, 또는 그 사람 부서 점심 시각과 겹치는 시간 휴가면 넣지 않는다.

## 근무 변경 (`services/changes.py`)

- 근무 변경으로 관제·점심당번 칸에 넣는 사람(To)이 그날 그 칸에서 휴가로 `away` 이면 막지 않고 저장 뒤 경고 한 줄: "가 님은 그날 휴가(09:00~13:00)입니다." (기존 "다른 관제 칸도 맡고 있습니다" 경고와 같은 자리). 관리자가 직접 넣는 것이라 알림은 보내지 않는다.

## 배포 (`services/publish.py`)

- 배포할 때 그 회차 날짜 중 휴가로 `away` 인 관제·점심당번 배정이 있으면 배포는 막지 않고 메시지에 경고 한 줄: "휴가로 비는 칸: 11/20 장중관제 08:30~09:30(가), 11/21 점심당번(나). 근무표에서 바꾸세요."

## 화면

- 메뉴 "휴가"(`/leave/`, 로그인 필요, "내 근무" 다음). 근무표는 다른 화면처럼 `?board=`(없으면 `boards.home`), 볼 권한(결정 7)이 없으면 404.
  - 위: 등록 폼 — 관리자면 사람 고르기(그 근무표 부서 재직자, 기본 나), 종류, 시작·끝 날짜(`<input type=date>`), [시간 휴가] 체크 시 시작·끝 시각(`<input type=time>`, 그때 끝 날짜는 숨기고 시작과 같게), 메모.
  - 아래: 월 달력(◀ ▶, `?month=YYYY-MM`, 기본 이번 달). 날마다 "이름 종류"(시간 휴가는 "이름 09:00~13:00", 메모는 title). 내가 지울 수 있는 휴가에는 [지우기](POST `/leave/<id>/delete/`, 확인창). 휴장일 이름도 회색으로.
  - 모바일 390px: 달력 대신 날짜 목록(휴가가 있는 날만)으로 쌓는다.
  - 저장 메시지 "휴가를 등록했습니다.", 오류는 메시지 + 입력 유지(200).
- 근무표 화면(주간·월간·하루):
  - 종일 휴가는 지금 사유와 같다(취소선·회색 "이름(휴가)").
  - 근무조 칸에서 시간 휴가가 근무 전체를 덮으면(`away`): 종일과 같은 취소선·회색 "이름(휴가 09:00~13:00)".
  - 시간 휴가로 근무로 치는 근무조 칸(`away` 아님): "이름(휴가 09:00~13:00)" 보통 글씨.
  - `away` 인 사람이 관제·점심당번 칸에 있으면 그 이름표에 `.gap`: **빨간 굵은 글씨**(취소선 유지, 밝게·어둡게 대비 4.5:1 이상). 변경 내역을 꺼도(`nohist`)·흐리게 해도 숨기지 않는다.
- 도움말(help.html·`help.py`)에 휴가 문단, ARCHITECTURE·OPERATIONS·PRINCIPLES.

## 바뀌지 않는 것

- 근무 변경 창의 [사유 저장](출근표 사유만 읽고 쓴다), 출근표 입력·CSV(출근표 사유만). 캘린더 구독에 휴가 일정 자체는 넣지 않는다(근무 일정에서 빠질 뿐).

## 테스트

- 모델 제약: 끝 < 시작, 시각 하나만, 시각 시작 ≥ 끝, 시간 휴가 여러 날 → IntegrityError.
- `create`/`delete`: 권한(본인 오늘 이후만, 남의 것 불가, 관리자는 지난 날·남의 것 가능, 다른 근무표 관리자 불가), 검사 문구, 겹침, 92일.
- `shifts.leave_off`: 경계(휴가 끝 = 칸 시작은 안 겹침), 전체 덮음.
- `published_days`: 종일 → excused·label, `reason` 은 출근표 사유만(근무 변경 창), 출근표 사유가 label 에서 우선. 다른 근무표(`board`)의 휴가는 안 읽힘. 시간 휴가 → 관제 겹침 off, 안 겹침 그대로, 점심 겹침(부서 시각)·부서 시각 없음, 근무조 일부 겹침은 notes 만·전체 덮으면 off.
- 개인 알림·캘린더·통계·회차 통계·2주 전 채우기가 `away` 칸을 빼고 안 겹치는 칸은 둔다. 보고서·내 근무·엑셀 표기.
- 배포 경고 문구.
- 생성: 종일 휴가자 관제·점심 후보 제외, 시간 휴가는 겹치는 칸만 제외(`generator` 단위 테스트 포함).
- `tick`: 비게 된 배포 관제·점심이 있을 때만 관리자에게 한 통(등록한 사람 빼고), 두 번 돌려도 한 번, 지난 날짜는 세지 않음. senders monkeypatch.
- 뷰: 로그인·권한 404, 등록·메시지·오류 유지, 관리자 사람 고르기, 달력에 같은 근무표 휴가만, 지우기 버튼 권한, 근무표 화면 `.gap`·"(휴가 09:00~13:00)".
- 마이그레이션: 휴가가 있으면 역방향 거부. 작업 순서(`test_ops`).
