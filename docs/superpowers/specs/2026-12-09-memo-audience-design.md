# 메모 읽기 범위 설계 (이슈 #85)

## 목표

메모를 쓰고 고치는 사람은 그대로 둔다(그 근무표 관리 그룹). 메모마다 **누가 읽을지**를 정할 수 있게 하고, 같은 날·주·달에 메모를 여러 개 둘 수 있게 한다.

## 결정

1. 메모는 (근무표, 범위, 날짜)에 **여러 개**. 화면에는 내가 읽을 수 있는 것만 만든 순서(id)대로 쌓인다.
2. 메모마다 `audience`:
   - `all`(전체 공개, 기본): 로그인한 누구나.
   - `admins`(관리자만): 그 근무표 관리 그룹 멤버.
   - `pick`(골라서): 그 근무표 부서 중 고른 부서(`depts`, 부서 M2M, 하나 이상)이면서 고른 구분(`types`, 직원·개발자 중 하나 이상)인 재직자. **관리자라도 해당하지 않으면 못 읽는다.**
   - 예외(늘 읽음): 슈퍼유저, 그 메모를 처음 쓴 사람(`created_by`).
3. 고치기·지우기: 그 근무표 관리자 **이고** 그 메모를 읽을 수 있는 사람. 슈퍼유저라도 관리 그룹 밖이면 읽기만.
4. 근무 없음(`no_work`): 날 메모에만, **하루에 하나**, **늘 전체 공개**(사유 글 포함). 근무 없음은 읽기 범위가 전체 공개일 때만 켤 수 있다(범위를 정한 메모에 켜면 오류. 조용히 공개로 바꾸지 않는다). 숨길 사정은 같은 날 다른 메모(관리자만 등)로 쓴다.
5. 메모 알림: 그 메모를 읽을 수 있는 사람 중 아래 받는 사람만.
   - `all`: 지금과 같다(그 근무표 재직자).
   - `admins`: 그 근무표 관리 그룹의 재직자(부서 없는 관리 전용 계정, 다른 근무표 소속 관리자 포함).
   - `pick`: 그 근무표 재직자 중 부서·구분이 맞는 사람.
   - 이번에 저장한 사람(`edited_by`)은 빼고, 슈퍼유저라는 이유만으로 받지는 않는다.
   - 링크는 받는 사람마다 `boards.board_query(user, memo.board)` 를 붙인다(다른 근무표 소속 관리자가 자기 근무표로 열리지 않게).
   - 이미 나간 알림은 범위를 좁혀도 회수되지 않는다(도움말에 한 줄).
6. 기존 메모: 마이그레이션에서 모두 `all`, `created_by = edited_by`. 화면은 지금과 같다.

## 데이터 (`Memo`)

- 지운다: `UniqueConstraint(board, scope, date)` `memo_one_per_date`.
- 더한다:
  - `audience` CharField(choices all/admins/pick, 기본 all).
  - `depts` ManyToManyField(Department, blank=True, related_name="+"). 부서를 지우면 연결도 사라져 그 부서 사람은 못 읽게 된다(fail-closed). 같은 code 로 새 부서를 만들어도 옛 메모가 새로 열리지 않는다.
  - `types` JSONField(list, 기본 []).
  - `created_by` FK User(null, PROTECT, related_name="+").
- 제약:
  - `memo_audience_valid`: audience 값.
  - `memo_no_work_public`: no_work 이면 audience=all.
  - `memo_one_no_work_per_day`: UniqueConstraint(board, date, condition=no_work=True).
  - `memo_types_only_pick`: `Q(audience="pick") | Q(types=[])`(AlarmRule 과 같은 패턴). pick 일 때 depts·types 가 비어 있지 않은지는 서비스가 본다(M2M 은 CHECK 불가).
- 마이그레이션: 기존 행 audience=all, `created_by=edited_by`. **역방향은 거부**한다(여러 메모가 생긴 뒤 유일 제약을 되살릴 수 없다. 0019 와 같은 방식).
- 기존 제약(no_work 는 day 만, 빈 글 금지, 날짜 정렬)은 그대로.

## 서비스 (`services/memos.py`)

- `can_read(user, memo) -> bool`. 위 규칙. pick 은 `user.department_id in memo.depts` **이고** `user.department.board_id == memo.board_id` 이며 `user.type in memo.types`.
- `can_edit(user, memo) -> bool`: 그 근무표 관리자이면서 can_read.
- `for_range(board, start, end, user) -> {"day": {날짜: [메모…]}, "week": {...}, "month": {...}}`
  - 읽을 수 있는 **일반 메모만**(근무 없음 메모는 빼고), id 순.
  - `user` 는 필수(None 이면 TypeError/ValueError. 거르지 않는 모드는 없다).
- `no_work_memos(board, start, end) -> {날짜: 메모}`
  - 근무 없음만, 거르지 않는다(모두에게 공개).
  - 화면의 근무 없음 판정·줄(주간·월간·하루), `no_work_days`·`boards.no_work_reasons`·[내 근무]의 회색 줄이 이것을 쓴다.
- `editable(user, board, scope, d, memo_id) -> Memo`: 그 근무표·범위·날짜의 메모이고 can_edit 이어야. 아니면 `PermissionDenied`(뷰 404). 고치기·지우기 모두 이것을 거친다.
- `create(user, board, scope, d, text, *, no_work=False, audience="all", depts=(), types=(), confirm=None, notify=True) -> (Memo, cleared)`
  - `created_by=edited_by=user`. 글이 비고 근무 없음도 아니면 `DutyError("메모 내용을 쓰세요.")`.
- `update(user, board, scope, d, memo_id, text, *, 같은 키워드) -> (Memo | None, cleared)`
  - `editable` 로 찾는다. 글이 비고 근무 없음도 아니면 **그 메모만** 지우고 `(None, 0)`.
- 둘의 공통 검사:
  - 근무 없음: 날 메모·평일만(지금과 같음). audience 가 all 이 아니면 `DutyError("근무 없음은 전체 공개 메모에만 켤 수 있습니다.")`. 그날 다른 근무 없음 메모가 있으면 `DutyError("이 날에는 이미 근무 없음 메모가 있습니다. 그 메모를 고치세요.")`. 비우기·확인 인원수(`confirm`)·ChangeLog 는 지금과 같고 "켤 때만" = 그 메모가 원래 no_work 가 아니었을 때.
  - pick: depts 는 그 근무표 부서이고 하나 이상, types 는 {직원, 개발자} 의 부분집합이고 하나 이상. 아니면 `DutyError("읽을 부서와 구분을 하나 이상 고르세요.")`. pick 이 아니면 depts·types 를 비운다.
  - 알림(`notice_pending`): 새로 만들었거나 글·근무 없음·읽기 범위가 바뀌었을 때(지금 규칙과 같음).
- `delete(user, board, scope, d, memo_id)`: `editable` 로 찾아 그 메모만.
- `memo_notice.recipients(memo, writer)`: 위 5번 규칙. `tick` 은 이것을 쓴다. 뷰는 저장 뒤 이 수로 "N명에게 알림을 보냅니다"를 보인다.

## 화면

- **근무표(주간·월간)·하루 화면**
  - 날 메모는 읽을 수 있는 메모 글 상자를 차례로 그린다. 달력 점(`has_memo`)·주말 빈 칸 판정(`we_empty`)·주 메모 줄 유무(`wm_row`)도 걸러진 목록 기준이다(숨긴 메모가 점으로 새지 않게).
  - 근무 없음 줄은 지금처럼 하나(사유 글 또는 "근무 없음").
  - 주·달 메모 줄(`_memo.html`)은 메모마다 한 줄.
  - 관리자에게는 [메모] 버튼이 그대로 있다(그 날·주·달의 팝업).
  - 범위가 전체가 아닌 메모에는 작은 꼬리표를 붙인다. 예: `관리자만`, `매칭엔진실·개발자`.
- **[메모] 팝업**(`/memo/<scope>/<date>/`, 지금처럼 그 근무표 관리자만)
  - 그날 내가 고칠 수 있는 메모마다 접힌 칸(`<details>`: 글 앞부분 + 범위 꼬리표). 펼치면 그 메모의 폼(숨은 칸 `memo_id`)과 [메모 지우기].
  - 맨 아래에 [새 메모] 폼이 있다(펼친 상태, 메모가 없으면 이것만).
  - POST 는 `memo_id` 가 있으면 `update`/`delete`, 없으면 `create`. `?id=` GET 분기는 없다.
  - 폼:
    - 내용.
    - 읽기 범위 라디오(전체 공개 / 관리자만 / 골라서).
    - 골라서를 고르면 부서 체크박스(그 근무표 부서)와 구분 체크박스(직원·개발자).
    - 근무 없음(날 메모·평일만). 새 메모와 전체 공개 메모에만 칸이 있다("근무 없음은 모두에게 보입니다. 전체 공개일 때만 켤 수 있습니다"). 범위를 자동으로 바꾸지 않는다. 서버는 범위를 정한 메모에 켜는 것을 막는다(보낸 범위가 all 이어도).
    - 알림 보내기.
  - 고치는 폼에는 위험 구역 [메모 지우기]가 있다.
  - 알림 안내의 "N명"은 범위를 바꾸면 달라지므로 숫자를 빼고 "이 메모를 읽을 수 있는 사람에게"로 쓴다. 저장 뒤 메시지에 인원수를 보인다.
- 남의 근무표를 보는 사람·보기만인 사람은 전체 공개 메모만 본다(pick 은 그 근무표 부서 사람만 해당되므로).

## 운영 규칙

- 범위를 정한 메모를 쓴 관리자가 빠지고 남은 관리자 중 읽을 수 있는 사람이 없으면, 그 메모는 아무도 고치지 못한다. 슈퍼유저는 모든 메모를 읽으므로 관리 그룹에 넣으면 고치고 지울 수 있다(도움말·OPERATIONS 에 한 줄).

## 바뀌지 않는 것

- 메모를 쓰는 권한, 근무 없음의 효과(건너뛰는 날·CSV 표시·근무 비우기·변경 알림), 메모 알림 켜고 끄기([근무표 설정]).
- 캘린더(ics)·엑셀 내려받기에는 근무 없음만 나간다(지금과 같음).

## 테스트

- `can_read`: 범위 셋 × (일반 사람 맞음/안 맞음, 관리자 맞음/안 맞음, 슈퍼유저, 쓴 사람, 남의 근무표 사람, 퇴사자).
- 같은 날 여러 메모: 만들기·고치기·지우기가 서로를 건드리지 않음. 다른 근무표·범위·날짜의 메모 id, 읽을 수 없는 메모 id 로 고치기·지우기는 404.
- `for_range` 는 user 없이 부를 수 없다. 근무 없음 메모는 for_range 결과에 없고 no_work_memos 에만 있다. 일반 메모가 먼저 만들어진 날에도 근무 없음 판정·칸 덮기·이력 숨김이 맞다.
- 부서를 지우면 그 부서로 고른 메모를 그 부서였던 사람이 못 읽는다.
- 근무 없음:
  - 범위가 전체 공개가 아니면 오류.
  - 하루에 둘은 막힌다.
  - 비우기·확인 인원수가 지금과 같다.
- pick 검사(빈 목록, 다른 근무표 부서 code, 없는 구분).
- 화면: 읽는 사람별로 메모 글이 보이고 숨는다(주간·월간·하루). 꼬리표. 팝업 목록·고치기·새 메모.
- 알림 받는 사람: 범위별, 이번에 저장한 사람 빼기. 다른 근무표 소속 관리자의 링크에 `?board=`.
- 마이그레이션: 기존 메모가 all 이 되고 `created_by=edited_by`. 역방향 거부.
- 쿼리 수: 근무표 화면 쿼리 수가 날짜 수에 비례하지 않는다(기존 테스트 유지).

## 문서

- ARCHITECTURE "휴장일·메모·사유"·데이터 그림·권한 표.
- OVERVIEW 메모 설명.
- PRINCIPLES 결정 기록.
- 도움말(`help.py`·help.html) 메모 문단.
