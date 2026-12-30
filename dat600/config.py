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
from typing import Callable

import grading_sheet.config
import handlers.general
import testers.general
import testers.java
import testers.podman
import util.enum
import util.print_parse
import util.this_dir
import util.url
from lab_interfaces import (
    CanvasAssignmentConfig,
    CanvasSync,
    CourseConfig,
    DefaultLabId,
    GroupSetConfig,
    LabConfig,
    LabIdConfig,
    MainPlaceholderConfig,
    OutcomesConfig,
    OutcomeSpec,
    RegexRequestMatcher,
    RepositoryConfig,
    StandardVariant,
    VariantsConfig,
    VariantSpec,
)

# Lab ids
# -------

LabId = DefaultLabId

lab_id = LabIdConfig(
    full_id=util.print_parse.regex_int("a{}"),
    name=util.print_parse.regex_int("A{}", flags=re.IGNORECASE),
    prefix=util.print_parse.regex_int("a{}-"),
)


# Groups
# ------

GroupId = int

group_sets: dict[LabId, None | GroupSetConfig[GroupId]] = {
    0: None,
    1: GroupSetConfig[GroupId](
        name=util.print_parse.regex_int("Lab group {}", flags=re.IGNORECASE),
        canvas_group_set_name="Lab A1: groups",
    ),
    2: GroupSetConfig[GroupId](
        name=util.print_parse.regex_int("Lab group {}", flags=re.IGNORECASE),
        canvas_group_set_name="Lab A2: groups",

    ),
    3:None
}


# Outcomes
# --------


class Outcome(util.enum.EnumSpec[OutcomeSpec]):
    INCOMPLETE = OutcomeSpec.smart(
        name="incomplete",
        color="red",
        as_cell=0,
        canvas_grade="incomplete",
    )
    PASS = OutcomeSpec.smart(
        name="pass",
        color="green",
        as_cell=1,
        canvas_grade="complete",
    )
    CODE_RESUBMIT_PRESENTATION_RETRY = OutcomeSpec.smart(
        name="code:resubmit presentation:retry",
        color="red",
        as_cell="C0P0",
        canvas_grade=None,
    )
    CODE_RESUBMIT_PRESENTATION_RETRY_FOR_SOME = OutcomeSpec.smart(
        name="code:resubmit presentation:retry-some-members",
        color="red",
        as_cell="C0PS",
        canvas_grade=None,
    )
    CODE_RESUBMIT_PRESENTATION_PASS = OutcomeSpec.smart(
        name="code:resubmit presentation:pass",
        color="orange",
        as_cell="C0P1",
        canvas_grade=None,
    )
    CODE_PASS_PRESENTATION_RETRY = OutcomeSpec.smart(
        name="code:pass presentation:retry",
        color="blue",
        as_cell="C1P0",
        canvas_grade=None,
    )
    CODE_PASS_PRESENTATION_RETRY_FOR_SOME = OutcomeSpec.smart(
        name="code:pass presentation:retry-some-members",
        color="purple",
        as_cell="C1PS",
        canvas_grade=None,
    )


outcomes: OutcomesConfig[Outcome] = OutcomesConfig.from_enum_spec(Outcome)


# Variants
# --------

VariantA0 = StandardVariant
VariantA1 = StandardVariant


class VariantA2(util.enum.EnumSpec[VariantSpec]):
    EDSL = VariantSpec(name="EDSL", branch="edsl")
    GPS = VariantSpec(name="GPS", branch="gps")
    CRDT = VariantSpec(name="CRDT", branch="crdt")


# ACTION (TODO): Fill in from lab description.
a2_variant_instructions = """\
## A2: choose a variant

A2 comes in three variants (options):
* (a) an EDSL with a deep and a shallow embedding, and laws,
* (b) GPS track smoothing,
* (c) a toy CRDT.

Choose which variant to work with!
Each variant has a protected starter branch (`starter-edsl`, `starter-gps`, `starter-crdt`).
Have a look at them in your GitLab project.

### How to switch to a variant

These git instructions make branch `main` point to a starter branch `starter-<variant>`.
Run them in the command line after you cloned the repository and decided which variant to work with.

**Note**: Remember to replace `<variant>` by variant you want to start from.

**Warning**: This will erase all previous work on branch `main`.

```shell
git switch --force-create main origin/starter-<variant>
git push --set-upstream --force origin main
```

### Working with several variants

It is possible to work with variants without changing the `main` branch.
For this, just create your own branch from the desired variant:

```shell
git switch --create <my-work-branch> origin/starter-<variant>
git push --set-upstream origin <my-work-branch> 
```
"""


variants: dict[LabId, VariantsConfig[StandardVariant | VariantA2]] = {
    0: VariantsConfig.standard_variant(),
    1: VariantsConfig.standard_variant(),
    2: VariantsConfig.from_enum_spec(
        VariantA2,
        main_placeholder=MainPlaceholderConfig(instructions=a2_variant_instructions),
    ),
    3: VariantsConfig.standard_variant()
}


# Repository
# ----------

repository = RepositoryConfig(problem="starter")


# Labs
# ----


names_semantic = {
    0: "your first submission",
    1: "an expression language with let",
    2: "a project with a parser front end",
    3: "a test project for the lab system"
}

deadlines = {
    0 : datetime.datetime(27,1,19,17) , 
    1 : datetime.datetime(27,2,2 ,17) ,
    2 : datetime.datetime(27,3,2 ,17) ,
    3 : datetime.datetime(26,12,30,18)  ,
    }

def is_late(r):
   deadline = r.deadline
   date = r.date
   return deadline > date

def late_response (r):
    r.post_response_issue(r.submission_failure_response_key, description="This submission is past the deadline, and marked not accepted and no review needed. If you think there has been a mistake, please contact the teaching team.")
    return {"accepted":False , "review_needed":False}


def check_deadline (r):
    if is_late(r):
        return late_response(r)
    else: 
        return (super().handle_request(r))

class SubmissionHandler(handlers.general.SubmissionHandlerTesting):
    request_matcher = RegexRequestMatcher(
        ["sub*", "Sub*", "resub*", "Resub*"],
        "(?:(?:r|R)e)?(?:s|S)ub[^/: ]*",
    )
    handle_request = check_deadline
    deadline : datetime.datetime = None



def build_tester_factory(subdir: Path) -> Callable:
    def tester_factory(lab) -> testers.podman.LabTester | None:
        return testers.podman.LabTester.factory(
            lab.config.path_source,
            dir_tester=subdir,
            machine_speed=1,
        )

    return tester_factory


def lab_item(
    id: LabId,
    has_robograder: bool,
    canvas_sync: bool,
    refresh_minutes: int,
) -> tuple[LabId, LabConfig]:

    if has_robograder:
        tester_factory = build_tester_factory(Path() / "tester")
        # # Use the below if different testers should run for different variants.
        # if len(variants[id].variants) == 1:
        #     tester_factory = build_tester_factory(Path() / "tester")
        # else:
        #     tester_factory = {
        #         variant: build_tester_factory(Path() / variant.value.branch / "tester")
        #         for variant in variants[id].variants
        #     }
    else:
        tester_factory = None

    request_handlers = {
        "submission": SubmissionHandler(
            tester_factory=tester_factory,
            show_solution=True,
        )
    }

    path = (
        util.this_dir.this_dir.parent / "dat600-dit148" / "labs" / lab_id.name.print(id)
    )
    name_semantic = names_semantic[id]
    deadline = deadlines[id]

    if lab_id == 0:
        canvas_assignment = None
    else:
        canvas_assignment = CanvasAssignmentConfig(
            name_or_id=f"{lab_id.name.print(id)}: {name_semantic}",
            validate_grade=outcomes.canvas_grade_validator(),
        )

    lab_config = LabConfig(
        path_source=path,
        name_semantic=name_semantic,
        group_set=group_sets[id],
        canvas_sync=canvas_sync,
        repository=repository,
        enable_jobs=True,
        outcomes=outcomes,
        variants=variants[id],
        has_solution=True,
        request_handlers=request_handlers,
        report_key="report",
        refresh_period=datetime.timedelta(minutes=refresh_minutes),
        canvas_assignment=canvas_assignment,
    )
    return (id, lab_config)


# ACTION for each lab, once ready to be published:
# * Make sure the lab sources are ready in the specified folder.
# * Uncomment the lab below.
# * Run `course.lab[k].deploy_via_lab_sources_and_canvas()` (e.g., using `python -i prelude.py`).
# * Check if the primary project on GitLab looks good.
# * Set the canvas_sync argument for this lab and clear it for any previous group labs.
# * Restart the lab system service.
labs: list[tuple[LabId, LabConfig]] = [
    # fmt: off
    #        id  robograder  canvas sync  refresh_minutes
    lab_item(0,  True      , False,       15),
    lab_item(1,  True      , False,       15),
    lab_item(2,  True      , False,       15),
    #Following only for testing purposes:
    lab_item(3,  True      , False,       15),
    # fmt: on
]


# Course
# ------

gitlab_path = PurePosixPath() / "courses" / "dat600" / "2027"

course: CourseConfig
course = CourseConfig(
    canvas_domain="chalmers.instructure.com",
    canvas_course_id=42407,
    canvas_sync=CanvasSync(),
    canvas_grading_path=PurePosixPath() / "lab-grading",
    gitlab_path=gitlab_path,
    gitlab_path_graders=gitlab_path / "graders",
    grading_spreadsheet=grading_sheet.config.ConfigExternal(
        spreadsheet="1rRf6mlrVyo9LpITJMMkPum8XyAs5DyCrVLTZMp50oP0"
    ),
    lab_id=lab_id,
    labs=dict(labs),
    webhook_netloc_listen=util.url.NetLoc(port=4260),
)
