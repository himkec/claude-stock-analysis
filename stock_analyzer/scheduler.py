# =============================================================================
# scheduler.py — APScheduler-based daily automation
# =============================================================================

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
import config

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger


def run_scheduled_analysis():
    """Runs the full watchlist analysis — called by the scheduler."""
    from reporting.report_generator import ReportGenerator
    print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Scheduled analysis starting...")
    generator = ReportGenerator()
    results = generator.run_watchlist(config.WATCHLIST, save_pdf=True)
    print(f"[Scheduler] Done. {len(results)} reports generated.")


def start():
    """Start the blocking scheduler. Call from main.py --schedule."""
    scheduler = BlockingScheduler(timezone="America/New_York")

    # Daily pre-market run — Mon to Fri at 06:30 ET
    scheduler.add_job(
        run_scheduled_analysis,
        trigger=CronTrigger(
            day_of_week=config.SCHEDULE_DAY_OF_WEEK,
            hour=config.SCHEDULE_HOUR,
            minute=config.SCHEDULE_MINUTE,
        ),
        id="daily_analysis",
        name="Daily Stock Analysis",
        replace_existing=True,
    )

    print(f"[Scheduler] Next run: {scheduler.get_jobs()[0].next_run_time}")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("\n[Scheduler] Stopped.")
        scheduler.shutdown()


if __name__ == "__main__":
    # Run immediately once, then start scheduler
    print("[Scheduler] Running immediate analysis before starting schedule...")
    run_scheduled_analysis()
    start()
