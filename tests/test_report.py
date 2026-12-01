import datetime as _dt
from html.parser import HTMLParser

from agentmeter import report
from agentmeter.model import LimitEvent, ScanResult, ToolStatus, UsageRecord

VOID = {"meta", "br", "img", "hr", "input", "link"}


class _WellFormed(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack:
            self.errors.append("extra </{}>".format(tag))
        elif self.stack[-1] == tag:
            self.stack.pop()
        else:
            self.errors.append("<{}> closed by </{}>".format(self.stack[-1], tag))


def _scan(records=None, events=None, statuses=None):
    result = ScanResult()
    result.records = records or []
    result.events = events or []
    result.statuses = statuses or [
        ToolStatus("claude-code", installed=True, parses_usage=True, note="ok")
    ]
    return result


def _record(**kw):
    base = dict(
        tool="claude-code",
        ts=_dt.datetime.now(_dt.timezone.utc),
        session_id="s1",
        model="claude-sonnet-5",
        project="/tmp/demo",
        input_tokens=1000,
        output_tokens=500,
        cache_read_tokens=10_000,
    )
    base.update(kw)
    return UsageRecord(**base)


def test_report_is_well_formed_html():
    html = report.build(_scan([_record()]))
    parser = _WellFormed()
    parser.feed(html)
    assert parser.errors == []
    assert parser.stack == []


def test_report_renders_with_no_data_at_all():
    """An empty machine must still produce a readable page, not a traceback."""
    html = report.build(_scan())
    assert "<title>" in html
    assert "agentmeter" in html


def test_report_has_no_external_resources():
    """Self-contained: no CDN, no fonts, nothing that can phone home.

    Inline script is allowed -- it drives the count-up and decode effects and
    ships in the same file. What must never appear is a URL or a src/href that
    reaches off the machine.
    """
    html = report.build(_scan([_record()]))
    assert "http://" not in html
    assert "https://" not in html
    assert "src=" not in html
    assert "@import" not in html


def test_inline_script_has_no_external_source():
    html = report.build(_scan([_record()]))
    for chunk in html.split("<script")[1:]:
        head = chunk.split(">", 1)[0]
        assert "src" not in head


def test_motion_is_disabled_for_reduced_motion():
    """Animation must be an enhancement, never a requirement to read the page."""
    html = report.build(_scan([_record()]))
    assert "prefers-reduced-motion: reduce" in html
    assert "prefers-reduced-motion" in report._JS or "reduce" in report._JS


def test_report_supports_both_themes():
    """Dark-first design, with every token redefined for light."""
    html = report.build(_scan([_record()]))
    assert "prefers-color-scheme: light" in html
    assert "color-scheme: dark light" in html


def test_project_names_are_escaped(tmp_path):
    """A directory name is untrusted input; it must not be able to inject HTML."""
    nasty = "/tmp/<script>alert('x')</script>"
    html = report.build(_scan([_record(project=nasty)]))
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html or "script&gt;" in html


def test_model_names_are_escaped():
    html = report.build(_scan([_record(model="<img onerror=1>")]))
    assert "<img onerror" not in html


def test_rate_limits_section_appears_when_events_exist():
    now = _dt.datetime.now(_dt.timezone.utc)
    records = [_record(ts=now - _dt.timedelta(hours=1))]
    events = [
        LimitEvent(tool="claude-code", ts=now, kind="rate_limit", status=429, session_id="s1")
    ]
    html = report.build(_scan(records, events))
    assert "Refusals" in html
    assert "act-no" in html


def test_no_refusals_section_without_events():
    html = report.build(_scan([_record()]))
    assert "Refusals</h2>" not in html


def test_burn_ribbon_marks_blocks_containing_a_refusal():
    rec_ts = (_dt.datetime.now().astimezone() - _dt.timedelta(days=1)).replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    limit_ts = rec_ts + _dt.timedelta(minutes=30)
    records = [_record(ts=rec_ts)]
    events = [
        LimitEvent(tool="claude-code", ts=limit_ts, kind="rate_limit", status=429, session_id="s1")
    ]
    html = report.build(_scan(records, events))
    assert 'class="hit"' in html


def test_segment_meter_renders_28_cells():
    assert report._segments(0.5).count("<i") == 28


def test_segment_meter_handles_no_data():
    assert report._segments(None).count("<i") == 28
    assert "on" not in report._segments(None)


def test_unpriced_records_are_labelled_not_counted_as_free():
    html = report.build(_scan([_record(model="brand-new-model")]))
    assert "unpriced" in html


def test_report_states_the_figure_is_not_a_bill():
    html = report.build(_scan([_record()]))
    assert "not a bill" in html.lower()
