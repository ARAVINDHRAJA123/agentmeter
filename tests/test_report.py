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
    """Self-contained: no CDN, no fonts, no scripts, nothing to phone home."""
    html = report.build(_scan([_record()]))
    assert "http://" not in html
    assert "https://" not in html
    assert "<script" not in html.lower()


def test_report_supports_both_themes():
    html = report.build(_scan([_record()]))
    assert "prefers-color-scheme: dark" in html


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
    assert "Rate limits" in html


def test_no_rate_limit_section_without_events():
    html = report.build(_scan([_record()]))
    assert "<h2>Rate limits</h2>" not in html


def test_unpriced_records_are_labelled_not_counted_as_free():
    html = report.build(_scan([_record(model="brand-new-model")]))
    assert "unpriced" in html


def test_report_states_the_figure_is_not_a_bill():
    html = report.build(_scan([_record()]))
    assert "not a bill" in html.lower()
