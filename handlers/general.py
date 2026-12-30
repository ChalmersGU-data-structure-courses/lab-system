import functools
import datetime
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import ClassVar, TYPE_CHECKING

import dominate

import gitlab_.tools
import lab_interfaces
import live_submissions_table
import util.general
import util.markdown
import util.path
import util.print_parse
from util.print_parse import PrinterParser

if TYPE_CHECKING:
    from lab import Lab
    from testers.general import LabTester

logger = logging.getLogger(__name__)

# ## Common default configurations for lab handlers.
#
# Can be overwritten for individual handlers.

submission_request = lab_interfaces.RegexRequestMatcher(
    ["submission*", "Submission*"],
    "(?:s|S)ubmission[^/: ]*",
)
"""The standard request matcher for submissions."""

review_response_key = "grading"
"""The standard response key for a submission review."""

variant_failure_key = "grading"
"""The standard response key for a variant detection failure."""


def grading_response_for_outcome[Outcome](outcome_name: PrinterParser[Outcome, str]):
    """The standard grading response printer-parser for a given outcome name printer-parser."""
    return util.print_parse.Composition(
        util.print_parse.on(util.general.component("outcome"), outcome_name),
        util.print_parse.NamedArgsPrinterParser(),
        util.print_parse.RegexNoncanonical(
            "Grading for {tag}: {outcome}",
            "grading\\s+(?:for|of)\\s+(?P<tag>[^: ]*)\\s*:\\s*(?P<outcome>[^:\\.!]*)[\\.!]*",
            "grading\\s+(?:for|of)\\s+(?:[^: ]*)\\s*:\\s*(?:[^:\\.!]*)[\\.!]*",
            flags=re.IGNORECASE,
        ),
    )


submission_failure_response_key = "submission_failure"

submission_failure_title = util.print_parse.RegexSmart(
    "Your submission {tag} was not accepted",
    regexes_keyed={"tag": "[^: ]*"},
    flags=re.IGNORECASE,
)

variant_failure_title = util.print_parse.RegexSmart(
    "Your submission {tag} was not accepted: variant detection failure",
    regexes_keyed={"tag": "[^: ]*"},
    flags=re.IGNORECASE,
)

testing_request = lab_interfaces.RegexRequestMatcher(
    ["test*", "Test*"],
    "(?:t|T)est[^/: ]*",
)
"""The standard request matcher for a testing (or robograding) request."""

generic_response_key = "response"
"""The standard response key for a handler with only one kind of response."""

robograder_response_title = util.print_parse.RegexSmart(
    "Robograder: reporting for {tag}",
    regexes_keyed={"tag": "[^: ]*"},
    flags=re.IGNORECASE,
)
"""The standard robograding response printer-parser."""

tester_response_title = util.print_parse.RegexSmart(
    "Tester: reporting for {tag}",
    regexes_keyed={"tag": "[^: ]*"},
    flags=re.IGNORECASE,
)
"""The standard testing response printer-parser."""


class SubmissionHandler(lab_interfaces.SubmissionHandler):
    # pylint: disable=abstract-method
    """
    A base class for submission handlers.

    You can configure certain aspects by overriding attributes.
    In addition to those of the base class:
    * grading_response_for_outcome (replacing response_titles):
        Function taking an outcome printer-parser and returning the grading response printer-parser.
    * variant_failure_title:
        Response title printer-parser for variant detection failure.
        Used if variant_failure_key is set.
    * submission_failure:
        Optional Key-value pair for response_titles for submissions that fail to be accepted.

    By default, this attribute and the remaining ones of
    the base class take their values from this module.
    """

    request_matcher: ClassVar = submission_request
    review_response_key = review_response_key
    grading_response_for_outcome = grading_response_for_outcome
    variant_failure_key = variant_failure_key
    variant_failure_title = variant_failure_title
    submission_failure = (submission_failure_response_key, submission_failure_title)
    report_response_title = robograder_response_title

    @functools.cached_property
    def response_titles(self):
        def f():
            yield (
                self.review_response_key,
                (
                    grading_response_for_outcome(self.lab.config.outcomes.name)
                    if hasattr(self, "lab")
                    else None
                ),
            )
            if self.submission_failure is not None:
                yield self.submission_failure
            if self.variant_failure_key is not None:
                yield (self.variant_failure_key, self.variant_failure_title)
            if self.lab.config.report_key is not None:
                yield (self.lab.config.report_key, self.report_response_title)

        return dict(f())

    def handle_request_callback_with_src(
        self,
        request_and_responses,
        handle_request_with_src,
    ):
        """
        Handles a submission by checking it out and calling handle_request_with_src.
        This is a function taking arguments request_and_responses and src.

        Requires submission_failure to be set.
        For example, checkout problems can arise from symlinks with targets that are too long.
        This commonly happens when Windows students change the target of a symlink to the content of its target.
        """
        with util.path.temp_dir() as src:
            try:
                request_and_responses.checkout(src)
            except request_and_responses.CheckoutError as e:
                request_and_responses.post_response_issue(
                    self.submission_failure[0],
                    description=e.report_markdown(),
                )
                return {
                    "accepted": False,
                    "review_needed": False,
                }

            return handle_request_with_src(request_and_responses, src)


class ReportColumn(live_submissions_table.Column):
    title = "Robograding"

    def format_header(self, cell):
        with cell:
            dominate.util.text(self.title)
            dominate.tags.attr(style="text-align: center;")

    def cell(self, group_id):
        group = self.lab.groups[group_id]
        submission_current = group.submission_current(deadline=self.config.deadline)

        def format(cell):
            with cell:
                util.html.format_url(
                    "report",
                    submission_current.report_issue.web_url,
                )

        return live_submissions_table.CallbackColumnValue(callback=format)


class SubmissionHandlerStub(SubmissionHandler):
    """A stub submission handler that accepts submissions, but does not do anything."""

    def setup(self, lab):
        super().setup(lab)
        # pylint: disable-next=attribute-defined-outside-init
        self.grading_columns = live_submissions_table.with_standard_columns(
            with_solution=False,
        )

    def handle_request(self, request_and_responses):
        return {
            "accepted": True,
            "review_needed": True,
        }


class SubmissionHandlerWithCheckout(SubmissionHandler):
    """
    A submission handler that checks out the submission.
    Useful as a base class.
    Requires submission_failure to be set (see SubmissionHandler.handle_request_callback_with_src).
    """

    def handle_request_with_src(self, _request_and_responses, _src):
        return {
            "accepted": True,
            "review_needed": True,
        }

    def handle_request(self, request_and_responses):
        return self.handle_request_callback_with_src(
            request_and_responses, self.handle_request_with_src
        )


class VariantColumn(live_submissions_table.Column):
    title: ClassVar[str] = "Variant"

    def sortable(self):
        return True

    def format_header(self, cell):
        with cell:
            dominate.util.text(self.title)
            dominate.tags.attr(style="text-align: center;")

    def cell(self, group_id):
        group = self.lab.groups[group_id]
        submission = group.submission_current(deadline=self.config.deadline)
        variant_name = self.lab.config.variants.name.print(submission.variant)
        return live_submissions_table.StandardColumnValue(variant_name)


type Varianting[Variant, X] = Mapping[Variant, X] | X


def varianting_get[Variant, X](
    varianting: Varianting[Variant, X],
    get_variant: Callable[[], Variant],
) -> X | None:
    if varianting is None:
        return None
    if not isinstance(varianting, Mapping):
        return varianting
    return varianting[get_variant()]


def varianting_get_any[Variant, X](varianting: Varianting[Variant, X]) -> X | None:
    return varianting_get(varianting, lambda: list(varianting.keys())[0])


def varianting_map[Variant, X, Y](
    varianting: Varianting[Variant, X] | None,
    f: Callable[[X], Y],
) -> Varianting[Variant, Y] | None:
    if varianting is None:
        return None
    if not isinstance(varianting, Mapping):
        return f(varianting)
    return util.general.map_values(f, varianting)


type TesterFactory = Callable[[Lab], LabTester]


def build_tester[Variant](
    tester_factory: Varianting[Variant, TesterFactory] | None,
    lab: "Lab",
):
    def f(factory):
        return factory(lab)

    return varianting_map(tester_factory, f)


class RobogradingHandler(lab_interfaces.RequestHandler):
    # pylint: disable=abstract-method
    """
    A base class for robograding (or testing) handlers.

    You can configure certain aspects by overriding attributes.
    In addition to those of the base class:
    * response_key: The robograding response key (only used internally).
    * response_title: The robograding response printer-parser.
    * variant_failure_title:
        Response title printer-parser for variant detection failure.
        Used if variant_failure_key is set.
    * format_count:
        An optional function taking a natural number.
        Returns an optional Markdown message on the number of previous attempts.
        We prefix response issues with this.

    The first two attributes override response_titles of the base class.

    By default, these attribute and the remaining ones of
    the base class take their values from this module.
    """

    request_matcher = testing_request
    response_key = generic_response_key
    response_title = robograder_response_title
    variant_failure_key = variant_failure_key
    variant_failure_title = variant_failure_title
    format_count = None

    @functools.cached_property
    def response_titles(self):
        def f():
            yield (self.response_key, self.response_title)
            if self.variant_failure_key is not None:
                yield (self.variant_failure_key, self.variant_failure_title)

        return dict(f())

    def counts_so_far(self, request_and_responses):
        handler_data = request_and_responses.handler_data
        return len(handler_data.requests_and_responses_handled())

    def post_response(self, request_and_responses, report):
        """Post response issue."""
        if self.format_count is not None:
            n = self.counts_so_far(request_and_responses)
            msg = self.format_count(n)
            if msg is not None:
                report = util.markdown.join_blocks([msg, report])

        request_and_responses.post_response_issue(
            response_key=self.response_key,
            description=report,
        )


class TestingHandler(RobogradingHandler):
    # pylint: disable=abstract-method

    response_title = tester_response_title


@dataclass
class GenericTestingHandler[Variant](TestingHandler):
    """
    A generic testing handler using the test framework (see test_lib).
    The tester is required to implement format_tests_output_as_markdown.
    """

    tester_factory: Varianting[Variant, TesterFactory]

    def setup(self, lab):
        super().setup(lab)
        # pylint: disable-next=attribute-defined-outside-init
        self._tester = build_tester(self.tester_factory, lab)

    def tester(self, request_and_responses) -> "LabTester | None":
        return varianting_get(self._tester, lambda: request_and_responses.variant)

    def handle_request(self, request_and_responses):
        # If a response issue already exists, we are happy.
        if self.response_key in request_and_responses.responses:
            return

        with util.path.temp_dir() as src:
            try:
                request_and_responses.checkout(src)
            except request_and_responses.CheckoutError as e:
                report = e.report_markdown()
            else:
                with util.path.temp_dir() as dir_out:
                    tester = self.tester(request_and_responses)
                    tester.run_tests(dir_out, src)
                    report = util.markdown.join_blocks(
                        tester.format_tests_output_as_markdown(dir_out)
                    )

        logger.debug(report)
        self.post_response(request_and_responses, report)


@dataclass
class SubmissionTesting[Variant]:
    segments_test: ClassVar[list[str]] = ["test"]
    segments_test_report: ClassVar[list[str]] = ["test_report"]

    has_markdown_report: ClassVar[bool] = True
    report_path: ClassVar[PurePosixPath] = PurePosixPath("test_report.md")

    tester_factory: Varianting[Variant, TesterFactory]
    tester_is_robograder: bool = False
    solution: str = "solution"

    def setup(self, lab):
        # pylint: disable-next=attribute-defined-outside-init
        self._tester = build_tester(self.tester_factory, lab)
        # if not self.lab.submission_solution.repo_tag_exist(segments_test_tag):
        #    with self.lab.submission_solution.checkout_manager() as src:
        #        self.test_submission(self.lab.submission_solution, src)

    def tester(self, request_and_responses) -> "LabTester | None":
        return varianting_get(self._tester, lambda: request_and_responses.variant)

    def grading_columns(self):
        self_outer = self

        class TestingColumn(live_submissions_table.Column):
            def format_header(self, cell):
                with cell:
                    dominate.util.text(
                        "Robograding" if self_outer.tester_is_robograder else "Testing"
                    )

            def cell(self, group_id):
                group = self.lab.groups[group_id]
                submission_current = group.submission_current(
                    deadline=self.config.deadline
                )

                # Skip test column if no test was produced.
                def check():
                    if not submission_current.repo_tag_exist(self_outer.segments_test):
                        return None

                    with submission_current.checkout_manager(
                        self_outer.segments_test
                    ) as dir:
                        return list(dir.iterdir())

                if not check():
                    return live_submissions_table.CallbackColumnValue(inhabited=False)

                def format(cell):
                    with cell:
                        with dominate.tags.p():
                            if self_outer.report_path is None:
                                util.html.format_url(
                                    "test",
                                    gitlab_.tools.url_tree(
                                        self.lab.collection_project.get,
                                        submission_current.repo_tag(
                                            self_outer.segments_test
                                        ),
                                        True,
                                    ),
                                )
                            else:
                                segments = {
                                    True: self_outer.segments_test_report,
                                    False: self_outer.segments_test,
                                }[self_outer.has_markdown_report]
                                util.html.format_url(
                                    "report",
                                    gitlab_.tools.url_tree(
                                        self.lab.collection_project.get,
                                        submission_current.repo_tag(segments),
                                        True,
                                        self_outer.report_path,
                                    ),
                                )
                        if self.lab.config.has_solution:
                            with dominate.tags.p():
                                group_solution = self.lab.groups[self_outer.solution]
                                if self.lab.config.variants:
                                    # TODO: remove hard-coding.
                                    submission_solution = group_solution.submission_handler_data.requests_and_responses[
                                        f"submission-{self.lab.config.branch_solution(submission_current.variant)}"
                                    ]
                                else:
                                    submission_solution = (
                                        group_solution.submission_current()
                                    )

                                util.html.format_url(
                                    "vs. solution",
                                    gitlab_.tools.url_compare(
                                        self.lab.collection_project.get,
                                        submission_solution.repo_tag(
                                            self_outer.segments_test
                                        ),
                                        submission_current.repo_tag(
                                            self_outer.segments_test
                                        ),
                                    ),
                                )

                return live_submissions_table.CallbackColumnValue(callback=format)

        if varianting_get_any(self._tester) is not None:
            yield (
                "robograding" if self.tester_is_robograder else "testing",
                TestingColumn,
            )

    # The suppress option is useful if the submission did not compile.
    # In that case, we want to skip testing.
    def test_submission(self, request_and_responses, src, bin=None, suppress=False):
        """Returns the markdown test report, if existing."""
        tester = self.tester(request_and_responses)
        if self.tester is None:
            return None

        with util.path.temp_dir() as test:
            if not suppress:
                tester.run_tests(test, src, dir_bin=bin)
            request_and_responses.repo_report_create(
                self.segments_test,
                test,
                commit_message="test results",
                force=True,
            )
            if not self.has_markdown_report:
                return None

            with util.path.temp_dir() as test_report:
                result = util.markdown.join_blocks(
                    tester.format_tests_output_as_markdown(test)
                )
                (test_report / self.report_path).write_text(result)
                request_and_responses.repo_report_create(
                    self.segments_test_report,
                    test_report,
                    commit_message="test report",
                    force=True,
                )
                return result


@dataclass
class SubmissionHandlerTesting[Variant](SubmissionHandler):
    """A submission handler with testers optionally parametrized by variant."""

    report_response_title = tester_response_title

    tester_factory: Varianting[Variant, TesterFactory]
    tester_is_robograder: bool = False
    show_solution: bool = False

    _testing: Varianting[Variant, SubmissionTesting] = field(init=False)

    def setup(self, lab):
        super().setup(lab)

        def f(factory):
            testing = SubmissionTesting(
                factory,
                tester_is_robograder=self.tester_is_robograder,
            )
            testing.setup(lab)
            return testing

        self._testing = varianting_map(self.tester_factory, f)

        def columns():
            testing = varianting_get_any(self._testing)
            if testing is not None:
                if self.lab.config.report_key is not None:
                    yield ("report", ReportColumn)
                else:
                    yield from testing.grading_columns()
            if len(self.lab.config.variants.variants) > 1:
                yield ("variant", VariantColumn)

        # pylint: disable-next=attribute-defined-outside-init
        self.grading_columns = live_submissions_table.with_standard_columns(
            dict(columns()),
            with_solution=self.show_solution,
        )

    def testing(self, request_and_responses) -> SubmissionTesting | None:
        return varianting_get(self._testing, lambda: request_and_responses.variant)

    def _handle_request(self, request_and_responses, src):
        report_content = None
        testing = self.testing(request_and_responses.variant)
        if testing is not None:
            report_content = testing.test_submission(request_and_responses, src)

        # Post response issue if configured.
        if self.lab.config.report_key is not None and report_content is not None:
            request_and_responses.post_response_issue(
                response_key=self.lab.config.report_key,
                description=report_content,
                exist_ok=True,  # TODO: overwrite any existing issue.
            )

        return {
            "accepted": True,
            "review_needed": True,
        }

    def handle_request(self, request_and_responses):
        with request_and_responses.checkout_manager() as src:
            return self._handle_request(request_and_responses, src)
