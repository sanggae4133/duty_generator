"""작업자: 웹과 따로 도는 프로세스 하나(deploy/duty-worker.service). 1분마다 한 바퀴.

- 휴장일 채우기: 매 바퀴 맨 앞(holidays.sync, 없는 날짜만 넣어 가볍다)
- DB 백업: 하루 한 번, BACKUP_HOUR 시 이후(backup.daily)
- 상태 점검: 5분마다(health.check)
- 근무 변경 알림: 매분(change_notice.tick)
- 메모 알림: 매분(memo_notice.tick)
- 휴가 알림: 매분(leave_notice.tick, 휴가로 빈 칸이 생기면 관리자에게)
- 새 제보 알림: 매분(feedback.tick, 쌓인 제보를 모아 슈퍼유저에게 한 통)
- 정기 알림 발송: 매분(alarm_runner.tick)
한 작업이 실패해도 로그만 남기고 다른 작업과 다음 바퀴는 계속 돈다.
"""
import fcntl
import logging
import time
from collections import Counter
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from duty.logging import log_to_file
from duty.services import alarm_runner, backup, change_notice, feedback, health, holidays, leave_notice, memo_notice

log = logging.getLogger("duty.worker")
HEALTH_EVERY = timedelta(minutes=5)


def run_round(now, health_due=True) -> None:
    health.beat()
    # 백업·점검을 먼저: 알림 발송은 건마다 최대 10초라 네트워크가 느리면 오래 걸린다(그동안 백업·점검이 밀리지 않게)
    # 휴장일이 맨 앞: 영업일 기준 알림·근무표가 읽기 전에 올해·내년 휴장일이 표에 있게
    jobs = [("holidays", lambda t: holidays.sync(timezone.localdate(t))), ("backup", backup.daily)]
    if health_due:
        jobs.append(("health", health.check))
    jobs.append(("changes", change_notice.tick))  # 내 근무가 바뀌면 알림: 정기 알림보다 먼저('바로' 가게)
    jobs.append(("memos", memo_notice.tick))  # 메모 알림(관리자가 켠 근무표만)
    jobs.append(("leaves", leave_notice.tick))  # 휴가로 빈 관제·점심당번 알림(관리자에게)
    jobs.append(("feedback", feedback.tick))  # 새 제보 알림(슈퍼유저에게)
    jobs.append(("alarms", alarm_runner.tick))
    for name, job in jobs:
        try:
            job(now)
        except Exception:
            log.exception("worker job failed: %s", name)


class Command(BaseCommand):
    help = "작업자(알림 발송·매일 백업·상태 점검). 1분마다 돈다."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="모든 작업을 한 번만 실행")
        parser.add_argument("--dry-run", action="store_true",
                            help="지금 보낼 알림 건수만 출력(발송·기록 없음, 작업자가 도는 중에도 된다)")

    def handle(self, *args, once=False, dry_run=False, **opts):
        if dry_run:
            n = Counter(due.channel for due, *_ in alarm_runner.collect(timezone.now()))
            self.stdout.write(f"telegram={n['telegram']} push={n['push']}")
            return
        with open(settings.ALARMS_LOCK_PATH, "a") as lock:  # 작업자는 하나만(같은 알림 두 번 발송 방지)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if once else 0))
            except BlockingIOError:
                raise CommandError("다른 run_worker가 실행 중입니다.", returncode=1) from None
            log_to_file("worker")
            if once:
                run_round(timezone.now())
                return
            log.info("worker started")
            # 첫 점검은 켜지고 5분 뒤: 재부팅·업그레이드 직후 아직 뜨는 중인 웹을 "응답 없음"으로 알리지 않게.
            # 분 단위가 아니라 마지막 점검 시각으로 센다(한 바퀴가 1분을 넘겨도 점검을 건너뛰지 않게)
            last_health = timezone.now()
            while True:
                now = timezone.now()
                due = now - last_health >= HEALTH_EVERY - timedelta(seconds=30)  # 바퀴 시작 몇 초 차이는 봐준다
                if due:
                    last_health = now
                run_round(now, health_due=due)
                now = timezone.now()
                time.sleep(60 - now.second - now.microsecond / 1e6)
