import statistics
from dataclasses import dataclass
from datetime import date

from django.db.models import Q

from ..models import Board, Commute, DutyAssignment, Period, User
from ..generator import TARGET_SPREAD
from ..shifts import is_slot_cell, leave_off, slot_defs
from . import boards, leaves
from .roster import published_days


@dataclass
class MemberStat:
    name: str
    duty: int = 0
    dawn: int = 0
    night: int = 0

    @property
    def total(self) -> int:
        return self.duty + self.dawn + self.night


@dataclass(frozen=True)
class Summary:
    mean: float
    stdev: float
    spread: int


def _summary(values: list[int]) -> Summary | None:
    if not values:
        return None
    stdev = statistics.stdev(values) if len(values) > 1 else 0.0
    return Summary(statistics.mean(values), stdev, max(values) - min(values))


def member_stats(board: Board, start: date | None, end: date | None):
    days = published_days(board, start, end)
    slots = slot_defs(boards.defs(board))
    if not slots:  # 관제 정의가 없는 근무표는 통계도 없다
        return [], None, None
    # 관제 칸들의 자격 유형 합집합(IT = 개발자). 한 칸이라도 비면(= 전원, 생성기와 같다) 거르지 않는다
    by_type = Q() if any(not x.eligible_types for x in slots) else Q(type__in={t for x in slots for t in x.eligible_types})
    roster = User.objects.roster().filter(by_type, department__board=board)  # 그 근무표 부서 사람만
    stats = {n: MemberStat(n) for n in roster.values_list("name", flat=True)}
    # 퇴사·부서 해제된 사람도 이 기간에 근무가 있으면 통계에 남긴다(역사는 그대로)
    eligible = set(User.objects.filter(by_type).values_list("name", flat=True))
    for day in days:
        for names in day.members.values():
            for n in names:
                if n in eligible:
                    stats.setdefault(n, MemberStat(n))
    for day in days:
        for cell, names in day.members.items():
            if is_slot_cell(cell):
                for n in names:
                    if not day.away(cell, n):  # 사유·휴가로 근무로 치지 않는 당번은 세지 않는다
                        stats.setdefault(n, MemberStat(n)).duty += 1
    for day in days:  # 근무로 친 배정만(사유·휴가면 세지 않는다)
        for n in day.members.get("dawn", ()):  # 근무표에 그 정의가 없으면 칸도 없다
            if n in stats and not day.away("dawn", n):
                stats[n].dawn += 1
        for n in day.members.get("night", ()):
            if n in stats and not day.away("night", n):
                stats[n].night += 1
    rows = sorted(stats.values(), key=lambda s: (s.duty, s.name))
    return rows, _summary([s.duty for s in rows]), _summary([s.total for s in rows])


def period_duty_counts(period: Period) -> tuple[list[tuple[str, int]], int, bool]:
    # 생성기 풀과 같은 모집단: 회차 안에 자격 근무조 출근이 있고 자격 유형인 사람. 0회 배정자도 포함한다.
    slots = slot_defs(boards.active_defs(period.board))  # 생성과 같은 칸(켜진 관제)
    q = Q(pk__in=[])  # 칸별 자격(generator 와 같다): 그 칸 자격 근무조 출근 ∧ 그 칸 자격 유형(빈 튜플 = 전원)
    for x in slots:
        q |= Q(shift__in=x.eligible_shifts, **({"member__type__in": x.eligible_types} if x.eligible_types else {}))
    # 회차의 출근표가 곧 그 근무표 사람(퇴사자도 출근이 있으면 0회로 남는다). 사유가 있는 출근은 생성 후보가 아니다
    pool = list(Commute.objects.filter(q, period=period, reason="").values_list("date", "shift", "member__type", "member__name"))
    # 장중관제 칸만 센다(점심당번은 횟수에 넣지 않는다, 설계 8.3)
    away = set(Commute.objects.filter(period=period).exclude(reason="").values_list("date", "member_id"))  # 사유가 있는 날은 세지 않는다
    rows = list(DutyAssignment.objects.filter(period=period, cell__startswith="slot")
                .values_list("date", "member_id", "member__name", "cell"))
    found = leaves.by_name({r[3] for r in pool} | {r[2] for r in rows}, period.start_date, period.end_date)
    # 생성과 같은 휴가 규칙(leaves.open_slots): 어느 날 한 칸이라도 후보였던 사람만 모집단
    n: dict[str, int] = {}
    for d, shift, typ, name in pool:
        if any(shift in slots[i].eligible_shifts and (not slots[i].eligible_types or typ in slots[i].eligible_types)
               for i in leaves.open_slots(found.get(d, {}).get(name), slots)):
            n[name] = 0
    # 휴가로 근무로 치지 않는 배정도 세지 않는다: 종일, 또는 시간 휴가가 그 관제 칸과 겹침(꺼진 관제 칸은 생성 범위 밖이라 시간 휴가로는 빼지 않는다)
    spans = {x.key: (x.start, x.end) for x in slots}
    for d, mid, name, cell in rows:
        lv = found.get(d, {}).get(name)
        if (d, mid) in away or (lv and (not lv[1] or (cell in spans and leave_off(lv[1:], spans[cell], False)))):
            continue
        n[name] = n.get(name, 0) + 1
    counts = sorted(n.items(), key=lambda x: (x[1], x[0]))
    spread = counts[-1][1] - counts[0][1] if counts else 0
    return counts, spread, spread <= TARGET_SPREAD
