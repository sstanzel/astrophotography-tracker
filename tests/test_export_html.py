"""Dashboard page tests: tabs by pipeline stage, Chart.js built in, data kept inside its script."""

import hashlib
import re

import export_html
from export_html import CHARTJS_PATH, render_html

# Pipeline order decided 2027-01-01, calibration moved up after capture the same day
# (docs/BACKLOG.md "Dashboard: tabs instead of one long page").
TABS = ["overview", "capture", "calibration", "cull", "integrate", "edit", "sessions", "health"]
QUEUES = ["capture", "coverage", "masters", "cull", "integrate", "restack", "edit"]
CHARTJS_SHA256 = "74401d738dd3e03ee5dfb3b6841210fe2c4ead8a960c4011ca4ba0b78a9fd8f3"


def page(data=None):
    return render_html(data or {"generated": "2027-01-01 12:00"})


def test_tabs_are_in_pipeline_order():
    assert re.findall(r'<section class="tab" id="tab-(\w+)"', page()) == TABS


def test_every_work_queue_has_a_panel_on_a_tab():
    html = page()
    for q in QUEUES:
        assert html.count(f'id="wq-{q}"') == 1, q


def test_chartjs_is_built_in_and_nothing_loads_from_the_internet():
    html = page()
    assert "Chart.js v4.4.1" in html
    assert "cdn.jsdelivr" not in html
    assert not re.search(r"<script[^>]+src=", html)
    assert "/*CHARTJS*/" not in html and "/*DATA*/" not in html


def test_vendored_chartjs_is_the_checked_file():
    # internal/vendor/README.md records where it came from and how it was checked.
    with open(CHARTJS_PATH, "rb") as f:
        assert hashlib.sha256(f.read()).hexdigest() == CHARTJS_SHA256


def test_script_end_in_data_cannot_end_the_script_early():
    html = page({"generated": "x", "todos": [{"todo": "</script><b>oops</b>"}]})
    assert "</script><b>oops" not in html
    assert "<\\/script><b>oops" in html


def test_marker_text_in_data_is_left_alone():
    html = page({"generated": "/*CHARTJS*/ and /*DATA*/"})
    assert html.count("Chart.js v4.4.1") == 1
    assert '"generated": "/*CHARTJS*/ and /*DATA*/"' in html


def test_template_has_each_marker_once():
    assert export_html.HTML_TEMPLATE.count("/*CHARTJS*/") == 1
    assert export_html.HTML_TEMPLATE.count("/*DATA*/") == 1
