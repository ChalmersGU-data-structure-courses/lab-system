import contextlib
import datetime
import pathlib
import tempfile
import time
import types
import unittest
from unittest import mock

import lab_refresh_timer


class RefreshTimestampIOTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lab_dir = pathlib.Path(self._tmp.name) / "lp2" / "lab-3"
        self.lab_dir.mkdir(parents=True)
        self.lab = types.SimpleNamespace(dir=self.lab_dir)
        self.path = lab_refresh_timer.last_refresh_path(self.lab)

    def test_path_matches_course_and_lab_subdirectory_layout(self):
        self.assertEqual(self.path, self.lab_dir / "last-refresh")
        self.assertEqual(
            self.path.relative_to(pathlib.Path(self._tmp.name)),
            pathlib.Path("lp2/lab-3/last-refresh"),
        )

    def test_write_and_read_roundtrip_is_iso8601_with_timezone(self):
        local_tz = datetime.timezone(datetime.timedelta(hours=2))
        started_at = datetime.datetime(2026, 12, 31, 14, 30, 5, tzinfo=local_tz)
        lab_refresh_timer.write_last_refresh(self.path, started_at)

        raw = self.path.read_text(encoding="utf-8")
        parsed = datetime.datetime.fromisoformat(raw.strip())
        self.assertIsNotNone(parsed.tzinfo)
        self.assertIsNotNone(parsed.utcoffset())

        read_back = lab_refresh_timer.read_last_refresh(self.path)
        self.assertEqual(read_back, started_at)
        self.assertIsNotNone(read_back.tzinfo)

    def test_write_rejects_naive_timestamp_without_creating_file(self):
        naive = datetime.datetime(2026, 12, 31, 12, 0, 0)
        with self.assertRaises(ValueError):
            lab_refresh_timer.write_last_refresh(self.path, naive)
        self.assertFalse(self.path.exists())

    def test_atomic_write_leaves_no_partial_files_and_preserves_old_on_error(self):
        first = datetime.datetime(2026, 12, 31, 12, 0, 0, tzinfo=datetime.timezone.utc)
        lab_refresh_timer.write_last_refresh(self.path, first)
        self.assertEqual(list(self.lab_dir.iterdir()), [self.path])
        real_atomic_write = lab_refresh_timer.atomicwrites.atomic_write

        @contextlib.contextmanager
        def broken_atomic_write(target, **kwargs):
            # Use the real atomic writer, then fail before exiting its context.
            with real_atomic_write(target, **kwargs) as tmp:
                tmp.write("corrupted partial content")
                raise OSError("simulated interruption during write")

        with mock.patch.object(
            lab_refresh_timer.atomicwrites, "atomic_write", broken_atomic_write
        ):
            with self.assertRaises(OSError):
                lab_refresh_timer.write_last_refresh(
                    self.path, first + datetime.timedelta(hours=1)
                )

        # Original file is intact and the failed write did not overwrite it.
        self.assertEqual(lab_refresh_timer.read_last_refresh(self.path), first)
        self.assertFalse(pathlib.Path(str(self.path) + ".tmp").exists())

    def test_read_missing_malformed_and_naive_timestamps_return_none(self):
        self.assertIsNone(lab_refresh_timer.read_last_refresh(self.path))

        self.path.write_text("not a timestamp", encoding="utf-8")
        with self.assertLogs(lab_refresh_timer.logger, level="WARNING"):
            self.assertIsNone(lab_refresh_timer.read_last_refresh(self.path))

        self.path.write_text("2026-12-31T12:00:00", encoding="utf-8")
        with self.assertLogs(lab_refresh_timer.logger, level="WARNING"):
            self.assertIsNone(lab_refresh_timer.read_last_refresh(self.path))


class RunRefreshAndRecordTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = pathlib.Path(self._tmp.name) / "lp2" / "lab-3" / "last-refresh"

    def test_timestamp_written_after_completion_with_start_time(self):
        t_start = datetime.datetime(
            2026, 12, 31, 12, 0, 0, tzinfo=datetime.timezone.utc
        )
        t_end = t_start + datetime.timedelta(minutes=3)
        clock = iter([t_start, t_end])

        def fake_now(tz):
            now = next(clock)
            self.assertIsNone(
                lab_refresh_timer.read_last_refresh(self.path),
                "must not write before refresh completes",
            )
            return now

        lab_refresh_timer.run_refresh_and_record(self.path, lambda: None, now=fake_now)
        # lambda completes instantly; first clock sample is start time.
        self.assertEqual(lab_refresh_timer.read_last_refresh(self.path), t_start)

    def test_real_sleep_start_time_not_end_time(self):
        before = datetime.datetime.now(datetime.timezone.utc)

        def slow_refresh():
            time.sleep(0.05)
            self.assertFalse(self.path.exists())

        lab_refresh_timer.run_refresh_and_record(self.path, slow_refresh)
        after = datetime.datetime.now(datetime.timezone.utc)
        recorded = lab_refresh_timer.read_last_refresh(self.path)
        self.assertLessEqual(before, recorded)
        self.assertLessEqual(recorded, after)
        # Closer to start than to end of the 50 ms refresh.
        self.assertLess(recorded - before, after - recorded)

    def test_failed_refresh_does_not_write_timestamp(self):
        def failing_refresh():
            raise RuntimeError("refresh failed")

        with self.assertRaises(RuntimeError):
            lab_refresh_timer.run_refresh_and_record(self.path, failing_refresh)
        self.assertFalse(self.path.exists())


class PlanRefreshTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime.datetime(
            2026, 12, 31, 12, 0, 0, tzinfo=datetime.timezone.utc
        )
        self.period = datetime.timedelta(minutes=60)
        self.stagger = datetime.timedelta(minutes=3)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = pathlib.Path(self._tmp.name) / "lp2" / "lab-3" / "last-refresh"

    def test_no_period_keeps_startup_initial_run_and_no_timer(self):
        plan = lab_refresh_timer.plan_refresh(
            None, self.now - datetime.timedelta(minutes=1), self.now
        )
        self.assertTrue(plan.refresh_now)
        self.assertTrue(plan.full_refresh)
        self.assertIsNone(plan.timer_first_delay)

    def test_no_persisted_timestamp_runs_initial_refresh(self):
        plan = lab_refresh_timer.plan_refresh(self.period, None, self.now, self.stagger)
        self.assertTrue(plan.refresh_now)
        self.assertTrue(plan.full_refresh)
        self.assertEqual(plan.timer_first_delay, self.period + self.stagger)

    def test_recent_refresh_is_not_repeated_on_restart(self):
        last = self.now - datetime.timedelta(minutes=20)
        plan = lab_refresh_timer.plan_refresh(self.period, last, self.now, self.stagger)
        self.assertFalse(plan.refresh_now)
        self.assertFalse(plan.full_refresh)
        self.assertEqual(
            plan.timer_first_delay, datetime.timedelta(minutes=40) + self.stagger
        )

    def test_overdue_refresh_runs_immediately_as_normal_refresh(self):
        last = self.now - datetime.timedelta(minutes=70)
        plan = lab_refresh_timer.plan_refresh(self.period, last, self.now, self.stagger)
        self.assertTrue(plan.refresh_now)
        self.assertFalse(plan.full_refresh)
        self.assertEqual(plan.timer_first_delay, self.period)

    def test_exact_period_boundary_is_due(self):
        last = self.now - self.period
        plan = lab_refresh_timer.plan_refresh(self.period, last, self.now, self.stagger)
        self.assertTrue(plan.refresh_now)
        self.assertEqual(plan.timer_first_delay, self.period)

    def test_non_utc_timezone_timestamp_is_compared_correctly(self):
        plus_two = datetime.timezone(datetime.timedelta(hours=2))
        # 11:30 UTC == 13:30 UTC+2 -> 30 min ago -> 30 min remaining.
        last = datetime.datetime(2026, 12, 31, 13, 30, 0, tzinfo=plus_two)
        plan = lab_refresh_timer.plan_refresh(self.period, last, self.now)
        self.assertFalse(plan.refresh_now)
        self.assertEqual(plan.timer_first_delay, datetime.timedelta(minutes=30))

    def test_simulated_restart_uses_persisted_file(self):
        t0 = self.now
        lab_refresh_timer.run_refresh_and_record(
            self.path, lambda: None, now=lambda tz: t0
        )
        persisted = lab_refresh_timer.read_last_refresh(self.path)

        restart_early = lab_refresh_timer.plan_refresh(
            self.period, persisted, t0 + datetime.timedelta(minutes=25)
        )
        self.assertFalse(restart_early.refresh_now)
        self.assertEqual(
            restart_early.timer_first_delay, datetime.timedelta(minutes=35)
        )

        restart_late = lab_refresh_timer.plan_refresh(
            self.period, persisted, t0 + datetime.timedelta(minutes=65)
        )
        self.assertTrue(restart_late.refresh_now)


class RepeatingTimerTest(unittest.TestCase):
    def test_first_delay_and_period_differ_and_clean_shutdown(self):
        calls = []

        def record():
            calls.append(time.monotonic())

        timer = lab_refresh_timer.RepeatingTimer(
            first_delay=datetime.timedelta(milliseconds=40),
            period=datetime.timedelta(milliseconds=200),
            function=record,
            name="test-refresh-timer",
        )
        t_start = time.monotonic()
        with lab_refresh_timer.timer_manager(timer):
            deadline = time.monotonic() + 2.0
            while len(calls) < 2 and time.monotonic() < deadline:
                time.sleep(0.005)

        self.assertFalse(timer.is_alive())
        self.assertGreaterEqual(len(calls), 2)
        # First tick after first_delay (~40 ms), second after period (~200 ms after the first).
        self.assertLess(calls[0] - t_start, 0.13)
        self.assertGreater(calls[1] - calls[0], 0.12)

    def test_cancel_before_start_prevents_callbacks(self):
        calls = []
        timer = lab_refresh_timer.RepeatingTimer(
            first_delay=datetime.timedelta(seconds=0.01),
            period=datetime.timedelta(seconds=0.01),
            function=lambda: calls.append(1),
        )
        timer.cancel()
        timer.start()
        timer.join(timeout=2.0)
        self.assertFalse(timer.is_alive())
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
