"""
Persistence and scheduling of lab refresh timers across event loop restarts.

Refresh times are stored as ISO 8601 timestamps with timezone information
in a per-lab file `last-refresh` inside the lab's local directory
(so that `course.dir` = `lp2` and lab directory `lab-3` give `lp2/lab-3/last-refresh`).
"""

import contextlib
import dataclasses
import datetime
import logging
import pathlib
import threading

import atomicwrites


logger = logging.getLogger(__name__)

LAST_REFRESH_FILENAME = "last-refresh"
UTC = datetime.timezone.utc


@dataclasses.dataclass(frozen=True)
class RefreshPlan:
    """
    How to schedule a lab's refresh when the event loop starts.

    Arguments:
    * refresh_now: Whether to enqueue a refresh immediately at startup.
    * full_refresh: Whether an immediate refresh runs `initial_run` rather than `refresh_lab`.
    * timer_first_delay:
        Delay from startup until the first timer-triggered refresh.
        None means no periodic timer should be started.
    """

    refresh_now: bool
    full_refresh: bool
    timer_first_delay: datetime.timedelta | None


class RepeatingTimer(threading.Thread):
    """
    Timer thread with a first delay that can differ from the repetition period.

    Compatible with `util.threading.timer_manager`:
    exposes `start`, `cancel`, `join`, and `name`.
    `cancel` stops the timer after the current callback invocation returns.
    """

    def __init__(
        self,
        first_delay: datetime.timedelta,
        period: datetime.timedelta,
        function,
        args=(),
        kwargs=None,
        name=None,
    ):
        """
        Arguments:
        * first_delay: Delay before the first call to `function`.
        * period: Interval between subsequent calls to `function`.
        * function: Callback to call on each tick.
        * args, kwargs: Positional and keyword arguments passed to `function`.
        * name: Thread name.
        """
        super().__init__(name=name)
        self.first_delay = first_delay
        self.period = period
        self.function = function
        self.args = args
        self.kwargs = {} if kwargs is None else kwargs
        self._finished = threading.Event()

    def cancel(self):
        """Request the timer thread to stop without running further callbacks."""
        self._finished.set()

    def run(self):
        """Run callbacks after `first_delay` and then every `period` until cancelled."""
        delay = self.first_delay
        while not self._finished.wait(max(0.0, delay.total_seconds())):
            self.function(*self.args, **self.kwargs)
            delay = self.period


@contextlib.contextmanager
def timer_manager(timer: RepeatingTimer):
    """Start `timer` on entry, cancel and join it on exit."""
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        timer.join()


def last_refresh_path(lab) -> pathlib.Path:
    """Return the `last-refresh` file path inside the given lab's local directory."""
    return pathlib.Path(lab.dir) / LAST_REFRESH_FILENAME


def read_last_refresh(path: pathlib.Path) -> datetime.datetime | None:
    """
    Read a persisted UTC timestamp of the last refresh start.

    Returns None if the file does not exist, cannot be read,
    is not valid ISO 8601, or lacks timezone information.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        logger.warning(f"Could not read lab refresh timestamp from {path}: {e}")
        return None

    try:
        timestamp = datetime.datetime.fromisoformat(text.strip())
    except ValueError:
        logger.warning(f"Ignoring invalid ISO 8601 timestamp in {path}: {text!r}")
        return None

    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        logger.warning(
            f"Ignoring timezone-less lab refresh timestamp in {path}: {text!r}"
        )
        return None

    return timestamp.astimezone(UTC)


def write_last_refresh(path: pathlib.Path, started_at: datetime.datetime):
    """
    Atomically persist the start time of a completed refresh as ISO 8601 UTC.

    Uses a temporary file and atomic rename so an interrupted program
    never leaves a half-written timestamp file behind.
    """
    if started_at.tzinfo is None or started_at.utcoffset() is None:
        raise ValueError("Refresh timestamp must be timezone-aware")
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = started_at.astimezone(UTC).isoformat() + "\n"
    with atomicwrites.atomic_write(str(path), overwrite=True, encoding="utf-8") as file:
        file.write(content)


def run_refresh_and_record(path: pathlib.Path, method, now=datetime.datetime.now):
    """
    Run `method` and persist its start time once it has completed.

    Arguments:
    * path: Destination of the `last-refresh` file.
    * method: Zero-argument refresh callable to execute.
    * now:
        Clock used to sample the start time.
        Accepts a timezone argument, defaults to `datetime.datetime.now`.
    """
    started_at = now(UTC)
    method()
    write_last_refresh(path, started_at)


def plan_refresh(
    refresh_period: datetime.timedelta | None,
    last_refresh: datetime.datetime | None,
    now: datetime.datetime,
    stagger: datetime.timedelta = datetime.timedelta(),
) -> RefreshPlan:
    """
    Decide the startup refresh and timer schedule for one lab.

    Arguments:
    * refresh_period: Configured periodic refresh interval, or None to disable periodic refreshes.
    * last_refresh: Last persisted refresh start time (UTC or with timezone), or None if unknown.
    * now: Current time with timezone information.
    * stagger: Extra per-lab delay added to timer-triggered refreshes to spread them out.
    """
    if refresh_period is None:
        return RefreshPlan(
            refresh_now=True,
            full_refresh=True,
            timer_first_delay=None,
        )

    if last_refresh is None:
        return RefreshPlan(
            refresh_now=True,
            full_refresh=True,
            timer_first_delay=refresh_period + stagger,
        )

    remaining = last_refresh.astimezone(UTC) + refresh_period - now.astimezone(UTC)
    if remaining <= datetime.timedelta():
        return RefreshPlan(
            refresh_now=True,
            full_refresh=False,
            timer_first_delay=refresh_period,
        )

    return RefreshPlan(
        refresh_now=False,
        full_refresh=False,
        timer_first_delay=remaining + stagger,
    )
