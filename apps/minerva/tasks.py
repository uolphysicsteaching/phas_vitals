# -*- coding: utf-8 -*-
"""Celery taks for the minerva app."""

# Python imports
import logging
from collections import defaultdict
from datetime import datetime, time
from functools import partial
from traceback import format_exc

# Django imports
from django.db.models import F, Prefetch, Q
from django.utils import timezone as tz

# external imports
import matplotlib.animation as animation
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from accounts.models import Account, Cohort, School
from celery import shared_task
from constance import config
from minerva.models import Module

# app imports
from phas_vitals import celery_app

# app imports
from . import json
from .models import GradebookColumn, SummaryScore, Test, TestCategory

logger = logging.getLogger("celery_tasks")

update_all_users = celery_app.signature("accounts.tasks.update_all_users")


@shared_task
def import_module_list():
    """Periodic task to update the list of modules we're reading."""
    mod_list = [x for x in json.get_blob_list() if x.endswith("Course.json")]
    module_data = [json.get_blob_by_name(mod_json)[0] for mod_json in mod_list]
    years_by_crn = defaultdict(set)
    for data in module_data:
        year_name, crn, _ = data["courseId"].split("_")
        years_by_crn[crn].add(year_name)
    conflicting_crns = {crn: years for crn, years in years_by_crn.items() if len(years) > 1}
    if conflicting_crns:
        conflicts = ", ".join(f"{crn}: {', '.join(sorted(years))}" for crn, years in sorted(conflicting_crns.items()))
        raise ValueError(f"Module list contains CRNs in multiple academic years ({conflicts}); no modules updated.")

    for data in module_data:
        year_name, crn, code = data["courseId"].split("_")
        year = Cohort.objects.get(name=year_name)
        school = School.from_code(code[:4])
        name = " ".join(data["name"].split(" ")[1:-1])
        mod, created = Module.objects.get_or_create(
            code=code,
            exam_code=1,
            defaults={"uuid": data["uuid"], "courseId": crn, "year": year},
        )
        if created or not mod.student_enrollments.filter(locked=False).exists():
            mod.uuid = data["uuid"]
            mod.year = year
        mod.name = name
        mod.courseId = crn
        mod.school = school
        if mod.sub_modules:
            mod.sub_modules.all().update(year=year)
        mod.level = int(mod.code[4])
        mod.semester = int(data["name"].split(" ")[0][-2])
        mod.save()
        if mod.year_id != year_name:
            logger.warning(
                "Not importing new-year data for %s because it still has unlocked enrolments.",
                mod,
            )
            continue
        mod.update_from_json(categories=True, tests=True, enrollments=True, columns=True, grades=True)


@shared_task
def import_gradebook():
    """Update the module marks and VITALs from json for all modules."""
    logger.debug("Running gradebook import")
    # Really do stuff
    imported_modules = []
    bad_modules = []
    for module in Module.objects.select_related("year", "school").all():

        logger.debug(f"Attempting to import {module.key}")
        if not module.data_ready:
            logger.debug(f"Module {module.key} data not ready or not being recorded.")
            continue
        try:
            if (
                module.update_from_json(categories=True, tests=True, enrollments=True, columns=True, grades=True)
                is None
            ):
                logger.info(f"Failed import for {module.name}")
            else:
                imported_modules.append(module.key)
                logger.debug(f"Imported {module.key} {module.json_updated}")
        except Exception:
            bad_modules.append(f"Issues processing json for {module=} - {format_exc()}")
            logger.exception("Failed to import Minerva module %s.", module)

    update_all_users.delay()
    if bad_modules:
        return bad_modules
    logger.debug("Updated constance.config")
    for module in Module.objects.select_related("year", "school").all():
        try:
            config.LAST_MINERVA_UPDATE = module.json_updated
            logger.debug("Updated constance.config")
            break
        except Exception:
            logger.debug("Failed to update constance.config from %s", module.key, exc_info=True)
    else:
        logger.debug("Failed to updated constance.config")
    return imported_modules


@shared_task
def import_one_module(module_pk):
    """Update a single module from JSON."""
    logger.debug("Running gradebook import")
    # Really do stuff
    imported_modules = []
    bad_modules = []
    module = Module.objects.select_related("year", "school").get(pk=module_pk)

    logger.debug(f"Attempting to import {module.key}")
    if not module.data_ready:
        logger.debug(f"Module {module.key} data not ready or not being recorded.")
        return False
    try:
        if module.update_from_json(categories=True, tests=True, enrollments=True, columns=True, grades=True) is None:
            logger.info(f"Failed import for {module.name}")
        else:
            imported_modules.append(module.key)
            logger.debug(f"Imported {module.key} {module.json_updated}")
    except Exception:
        bad_modules.append(f"Issues processing json for {module=} - {format_exc()}")
        logger.exception("Failed to import Minerva module %s.", module)

    if bad_modules:
        return bad_modules
    return imported_modules


@shared_task()
def rebuild_one_test(test_pk):
    """Rebuild the results and VITALs for one test."""
    test = (
        Test.objects.filter(pk=test_pk)
        .prefetch_related(
            Prefetch(
                "columns",
                queryset=GradebookColumn.objects.order_by("priority"),
                to_attr="_ordered_columns",
            )
        )
        .first()
    )
    test.grades_from_columns(columns=test._ordered_columns)
    test.attempts_from_columns(columns=test._ordered_columns)
    test.recalculate_result_pass_statuses()
    return f"Updated test results for {test.name}"


@shared_task()
def take_time_series():
    """Load DataFrames and add new row for the current date."""
    date = datetime.combine(tz.now().date(), time(0, 0, 0))
    for category in TestCategory.objects.filter(dashboard_plot=True):
        data = SummaryScore.objects.filter(category=category)
        if category.xlsx.exists():
            df = pd.read_excel(category.xlsx).set_index("Date")
        else:
            category.datadir.mkdir(parents=True, exist_ok=True)
            df = pd.DataFrame(columns=["Date"]).set_index("Date")
        row = {entry.student.number: entry.score for entry in data}
        if date in df.index:  # Check for double running on the same day!
            for k, v in row.items():
                df.loc[date, k] = v
        else:
            row["Date"] = date
            row_df = pd.DataFrame([row]).set_index("Date")
            df = pd.concat((df, row_df))
        df.to_excel(category.xlsx)
    make_gifs.delay()


def _prepare(data, label):
    """Prepare the plot for animation."""
    row = data.iloc[0]
    axes = row.hist(bins=np.linspace(0, 100, 21), label=row.name.strftime("%Y/%m/%d"))
    fig = plt.gcf()
    axes.set_title(label)
    axes.set_ylim(0, len(row))
    axes.set_ylabel("Number of students")
    axes.set_xlabel("Overall % score")
    legend = axes.legend(loc=1)
    anim = partial(_animate, axes=axes, data=data, legend=legend)
    return anim, fig


def _animate(frame, axes, data, legend):
    """Update the patches height for the next frame."""
    n, _ = np.histogram(data.iloc[frame], bins=np.linspace(0, 100, 21))
    for newh, rect in zip(n, axes.patches):
        rect.set_height(newh)
    legend.get_texts()[0].set_text(data.iloc[frame].name.strftime("%Y/%m/%d"))
    return axes


@shared_task()
def make_gifs():
    """Create an animated gif from the activity data."""
    for category in TestCategory.objects.filter(dashboard_plot=True):
        if not (category.xlsx).exists():
            continue
        data = pd.read_excel(category.xlsx).set_index("Date")
        inactive = set([x[0] for x in Account.objects.filter(is_active=False).values_list("number")])
        ignore = list(set(data.columns) & inactive)
        data = data.drop(labels=ignore, axis="columns")

        plt.close("all")
        anim, fig = _prepare(data, f"{category.module.code}:{category.label}")

        ani = animation.FuncAnimation(fig, anim, len(data.index), interval=500, repeat_delay=1500)

        ani.save(category.gif)
