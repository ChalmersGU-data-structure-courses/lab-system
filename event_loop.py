import contextlib
import datetime
import faulthandler
import functools
import logging
import threading

import events
import lab_refresh_timer
import util.general
import util.print_parse
import util.ssh
import util.subsuming_queue
import util.threading
import util.url
import webhook_listener


logger = logging.getLogger(__name__)


def run(
    courses,
    enable_webhooks: bool = None,
    run_time: datetime.timedelta | None = None,
):
    """
    Run the event loop.

    This method only returns after an event of
    kind TerminateProgram has been processed.

    At start, a lab is refreshed only if its configured refresh period
    since its last persisted refresh has elapsed (or no such time is stored).

    Arguments:
    * courses:
        Collection of instances of course.Course.
        The courses to run the event loop for.
        This function takes care of calling setup.
    * enable_webhooks:
        Whether to enable webhooks.
        If set, configured webhooks for courses where they are configured.
    * run_time:
        If set, the event loop will exit after this period has elapsed.
        This is the only way for this function to return.
    """
    # Resource management.
    exit_stack = contextlib.ExitStack()
    with exit_stack:

        # The event queue.
        event_queue = util.subsuming_queue.SubsumingQueue()

        def shutdown():
            event_queue.add((events.TerminateProgram(), None))

        # Context managers for threads we create.
        thread_managers = []

        # Set up courses.
        for c in courses:
            c.setup()

        # HACK: enable at most one SSH multiplexer.
        # This does not really belong to course config.
        # But at the moment, we do not have higher-level config.
        def enable_ssh_multiplexer():
            for c in courses:
                if c.config.gitlab.ssh_use_multiplexer:
                    exit_stack.enter_context(c)
                    return

        enable_ssh_multiplexer()

        # Configure webhooks.
        if enable_webhooks:
            courses_by_netloc = util.general.multidict(
                (c.hook_netloc_listen, c) for c in courses if c.hooks_enabled
            )
            for netloc, cs in courses_by_netloc.items():
                netloc_str = util.url.netloc_formatter.print(netloc)
                try:
                    secret = util.general.from_singleton(
                        {c.auth.gitlab_webhook_secret_token for c in cs}
                    )
                except util.general.UniquenessError as e:
                    raise ValueError(
                        f"Courses with webhook_netloc_listen {netloc_str} "
                        "have incompatible gitlab_webhook_secret_token."
                    ) from e

                for c in cs:
                    c.hooks_ensure()

                def add_webhook_event(
                    hook_event,
                    courses_by_groups_path={c.config.gitlab_path: c for c in cs},
                ):
                    for result in webhook_listener.parse_hook_event(
                        courses_by_groups_path=courses_by_groups_path,
                        hook_event=hook_event,
                        strict=False,
                    ):
                        event_queue.add(result)

                webhook_listener_manager = webhook_listener.server_manager(
                    netloc,
                    secret,
                    add_webhook_event,
                )
                webhook_server = exit_stack.enter_context(webhook_listener_manager)

                def webhook_server_run(webhook_server=webhook_server):
                    try:
                        webhook_server.serve_forever()
                    finally:
                        shutdown()

                def webhook_server_shutdown(webhook_server=webhook_server):
                    webhook_server.shutdown()

                webhook_server_thread = threading.Thread(
                    target=webhook_server_run,
                    name=f"webhook-server-listener-{netloc_str}",
                )
                thread_managers.append(
                    util.general.add_cleanup(
                        util.threading.thread_manager(webhook_server_thread),
                        webhook_server_shutdown,
                    )
                )

            # Set up program termination timer.
            if run_time is not None:
                shutdown_timer = util.threading.Timer(
                    run_time,
                    shutdown,
                    name="shutdown-timer",
                )
                thread_managers.append(util.threading.timer_manager(shutdown_timer))

        # Set up Canvas sync event timers and add potential initial sync.
        def sync_from_canvas(course):
            event_queue.add(
                (
                    course.program_event(events.SyncFromCanvas()),
                    course.sync_teachers_and_lab_projects,
                )
            )

        for course in courses:
            config_canvas_sync = course.config.canvas_sync
            if config_canvas_sync is not None:
                if config_canvas_sync.at_start:
                    sync_from_canvas(course)
                if config_canvas_sync.sync_period is not None:
                    course.sync_timer = util.threading.Timer(
                        config_canvas_sync.sync_period,
                        sync_from_canvas,
                        args=[course],
                        name=("course-canvas-sync-timer<{course.config.gitlab_path}>"),
                        repeat=True,
                    )
                    thread_managers.append(
                        util.threading.timer_manager(course.sync_timer)
                    )

        # Set up lab refresh event timers and schedule refreshes by persisted last-refresh times.
        def refresh_lab(lab, full: bool):
            method = lab.initial_run if full else lab.refresh_lab
            last_refresh = lab_refresh_timer.last_refresh_path(lab)
            event = lab.course.program_event(lab.course_event(events.RefreshLab()))
            event_queue.add(
                (
                    event,
                    functools.partial(
                        lab_refresh_timer.run_refresh_and_record,
                        last_refresh,
                        method,
                    ),
                )
            )

        stagger = datetime.timedelta()
        for c in courses:
            for lab in c.labs.values():
                if lab.config.request_handlers:
                    plan = lab_refresh_timer.plan_refresh(
                        lab.config.refresh_period,
                        lab_refresh_timer.read_last_refresh(
                            lab_refresh_timer.last_refresh_path(lab)
                        ),
                        datetime.datetime.now(datetime.timezone.utc),
                        stagger,
                    )
                    if plan.refresh_now:
                        refresh_lab(lab, plan.full_refresh)
                    if plan.timer_first_delay is not None:
                        refresh_timer = lab_refresh_timer.RepeatingTimer(
                            first_delay=plan.timer_first_delay,
                            period=lab.config.refresh_period,
                            function=refresh_lab,
                            args=[lab, False],
                            name=f"lab-refresh-timer<{c.config.gitlab_path}, {lab.name}>",
                        )
                        thread_managers.append(
                            lab_refresh_timer.timer_manager(refresh_timer)
                        )
                        stagger += c.config.first_lab_refresh_delay

        # Start the threads.
        for manager in thread_managers:
            exit_stack.enter_context(manager)

        @contextlib.contextmanager
        def print_stacks():
            try:
                yield
            finally:
                faulthandler.dump_traceback()

        # Print stacks before cleanup to help debug stalling.
        exit_stack.enter_context(print_stacks())

        # The event loop.
        while True:
            logger.info("Waiting for event.")
            event, callback = event_queue.remove()
            if isinstance(event, events.TerminateProgram):
                logger.info("Program termination event received, shutting down.")
                return

            logger.info(f"Handling event {event}")
            callback()
