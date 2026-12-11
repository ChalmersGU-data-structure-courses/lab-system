"""
Template for a course configuration.
The script run_event_loop.py loads this and reads the value
  course_config: lab_interfaces.CourseConfig.

See the documentation of the configuration classes.
Search for ACTION to find locations where you need to take action.

The default lab configuration is as needed for the data structures course cluster.
"""

import datetime
import re
from pathlib import Path, PurePosixPath

import inflect

import handlers.genai_feedback
import handlers.general
import testers.general
import testers.podman
import util.enum
import util.print_parse
import util.this_dir
from lab_interfaces import (
    CanvasSync,
    CourseConfig,
    DefaultLabId,
    DefaultOutcome,
    GroupSetConfig,
    LabConfig,
    LabIdConfig,
    OutcomesConfig,
    RegexRequestMatcher,
)

# Groups
# ------

GroupId = int

group_set: GroupSetConfig[GroupId] = GroupSetConfig[GroupId](
    name=util.print_parse.regex_int("Lab group {}", flags=re.IGNORECASE),
    canvas_group_set_name="Lab groups",
)


# Outcomes
# --------

# Outcome.INCOMPLETE and Outcome.PASS
Outcome = DefaultOutcome

outcomes: OutcomesConfig[Outcome] = OutcomesConfig.from_enum_spec(Outcome)


# Lab ids
# -------

LabId = DefaultLabId

# Lab 99 is not a real lab: it holds the individual, ungraded property exercises
# that use the Speculate tutor (sources generated from the speculate repository).
# It is called "Speculate" instead of "Lab 99"; all other ids print as before.
SPECULATE: LabId = 99


def _speculate_special_case(pp, printed):
    return util.print_parse.with_special_case(pp, SPECULATE, printed)


_default_lab_id = LabIdConfig()

lab_id = LabIdConfig(
    full_id=_speculate_special_case(_default_lab_id.full_id, "speculate"),
    name=_speculate_special_case(_default_lab_id.name, "Speculate"),
    prefix=_speculate_special_case(_default_lab_id.prefix, "speculate-"),
)

# Tester class


class Dat710Handler(handlers.general.GenericTestingHandler):
    tries: int = 10

    response_title = util.print_parse.RegexSmart(
        "LambdaTest: reporting for {tag}",
        regexes_keyed={"tag": "[^: ]*"},
        flags=re.IGNORECASE,
    )

    def handle_request(self, request_and_responses):
        if self.counts_so_far(request_and_responses) < self.tries:
            super().handle_request(request_and_responses)
        else:
            request_and_responses.post_response_issue(
                response_key=self.response_key,
                description=(f"You have used all {self.tries} LambdaTest attempts. "),
            )

    def format_count(self, n):
        p = inflect.engine()

        def f():
            ordinal = p.number_to_words(p.ordinal(n + 1))
            remaining = p.number_to_words(self.tries - n - 1)
            yield f"This is your {ordinal} try; there are {remaining} remaining."
            if self.tries - n - 1 < 4:
                yield ""
                yield "> [!WARNING]"
                yield (
                    "> You are running out of tries."
                    " Test your code on your own machine before you submit again."
                )

        return util.general.join_lines(f())


# Labs
# ----


def lab_item(
    id: LabId,
    name: str,
    canvas_sync: bool,
    refresh_minutes: int,
    individual: bool = False,
    robograding: bool = True,
    tries: int = Dat710Handler.tries,
    feedback_suffixes: tuple[str, ...] = (".hs",),
) -> tuple[LabId, LabConfig]:
    """
    individual: one project per student instead of per Canvas lab group.
    robograding: run the tester on tags; without it, tags are ignored.
    tries: number of tests per group; earlier responses count, so a change
    applies at once (after a restart), also to groups that reached the limit.
    feedback_suffixes: the files the generated feedback reviews (when they
    differ from the skeleton), such as (".hs", ".md") for a prompts.md.
    """
    # Robograding handler that matches everything.
    testing_handler = Dat710Handler(
        tester_factory=testers.podman.LabTester.factory,
        # Only active for labs with a guide in labs/<id>/feedback/guide.md.
        feedback=handlers.genai_feedback.GenAIFeedback(
            model="claude-haiku-5-5",
            # The guides treat lines over 80 and over 100 differently.
            line_length_limits=(80, 100),
            suffixes=feedback_suffixes,
        ),
        dir_tester=Path() / "tester",
        machine_speed=1,
    )
    testing_handler.tries = tries
    testing_handler.request_matcher = RegexRequestMatcher(["*"], ".*")

    # Stub submission handler that matches nothing.
    submission_handler = handlers.general.SubmissionHandlerStub()
    submission_handler.request_matcher = RegexRequestMatcher([], ".^")

    request_handlers = {"submission": submission_handler}
    if robograding:
        request_handlers["testing"] = testing_handler

    path = util.this_dir.this_dir.parent / "labs" / str(id)
    lab_config = LabConfig(
        path_source=path,
        name_semantic=name,
        group_set=None if individual else group_set,
        canvas_sync=canvas_sync,
        outcomes=outcomes,
        grading_via_merge_request=None,
        request_handlers=request_handlers,
        refresh_period=datetime.timedelta(minutes=refresh_minutes),
        has_solution=True,
    )
    return (id, lab_config)


# ACTION for each lab, once ready to be published:
# * Make sure the lab sources are ready in the folder specified below.
# * Cncomment the lab below.
# * Run `course.lab[k].deploy_via_lab_sources_and_canvas()` (e.g., using `python -i prelude.py`).
# * Check if the primary project on GitLab looks good.
# * Set the canvas_sync argument for this lab and clear it for any previous group labs.
# * Restart the lab system service.
labs: list[tuple[LabId, LabConfig]] = [
    lab_item(1, "Power to the People", False, 15),
    lab_item(2, "Blackjack", False, 15),
    lab_item(3, "Tetris", False, 15, tries=15),
    lab_item(4, "Simplify", False, 15, feedback_suffixes=(".hs", ".md")),
    # Keep last, so that a problem with it cannot hold up the setup of the real labs.
    # Sources: run course/package.sh in the speculate repository (see labs/99/README.md).
    lab_item(SPECULATE, "Property exercises", False, 15, individual=True, robograding=False),
]


# Course
# ------

gitlab_path = PurePosixPath() / "courses" / "dat710" / "2026"

course: CourseConfig
course = CourseConfig(
    canvas_domain="chalmers.instructure.com",
    canvas_course_id=41641,
    canvas_sync=CanvasSync(),
    gitlab_path=gitlab_path,
    gitlab_path_graders=gitlab_path / "graders",
    lab_id=lab_id,
    labs=dict(labs),
    webhook_netloc_listen=util.url.NetLoc(port=4284),
)
