import json

from bot.signals import GeopoliticalAnalyzer
from bot.sources import RollCallSource, _parse_when, _strip_html

FIGURE = "donald-trump"

RECORD = {
    "text": "We will be imposing a 100% Tariff on all goods from China, effective IMMEDIATELY!",
    "created_at": "2026-07-08T14:30:00Z",
    "url": "https://rollcall.com/factbase/trump/post/1",
}


def test_extracts_posts_from_raw_json():
    payload = json.dumps({"results": {"posts": [RECORD]}})
    posts = RollCallSource.extract_posts(payload, FIGURE)
    assert len(posts) == 1
    assert posts[0].source == "rollcall:donald-trump"
    assert posts[0].timestamp.year == 2026
    assert "Tariff" in posts[0].text


def test_extracts_posts_from_json_embedded_in_html():
    html = (
        "<html><head><script type=\"application/json\">"
        + json.dumps({"props": {"feed": [RECORD]}})
        + "</script></head><body>page chrome</body></html>"
    )
    posts = RollCallSource.extract_posts(html, FIGURE)
    assert len(posts) == 1


def test_alternate_field_names_and_html_content():
    record = {
        "content": "<p>Massive new <b>sanctions</b> announced on the regime today&hellip;</p>",
        "date": "Wed, 08 Jul 2026 10:00:00 GMT",
    }
    posts = RollCallSource.extract_posts(json.dumps([record]), FIGURE)
    assert len(posts) == 1
    assert "<p>" not in posts[0].text and "sanctions" in posts[0].text


def test_ignores_records_without_text_or_date():
    payload = json.dumps([
        {"text": "too short", "created_at": "2026-07-08T14:30:00Z"},
        {"text": "long enough text but there is no usable timestamp field here"},
        {"title": "not a text field", "created_at": "2026-07-08T14:30:00Z"},
    ])
    assert RollCallSource.extract_posts(payload, FIGURE) == []


def test_dedupes_and_sorts_newest_first():
    older = dict(RECORD, created_at="2026-07-01T09:00:00Z",
                 text="Historic peace deal is close. Ceasefire negotiations going well!")
    payload = json.dumps([RECORD, RECORD, older])
    posts = RollCallSource.extract_posts(payload, FIGURE)
    assert len(posts) == 2
    assert posts[0].timestamp > posts[1].timestamp


def test_rollcall_trump_gets_head_of_state_credibility():
    posts = RollCallSource.extract_posts(json.dumps([RECORD]), FIGURE)
    assert GeopoliticalAnalyzer().credibility(posts[0].source) == 1.0


def test_parse_when_formats():
    assert _parse_when("2026-07-08T14:30:00Z").hour == 14
    assert _parse_when("Wed, 08 Jul 2026 10:00:00 GMT").day == 8
    assert _parse_when(1780000000).year >= 2026
    assert _parse_when("not a date") is None


def test_strip_html():
    assert _strip_html("<div>Hello &amp; <b>world</b></div>") == "Hello & world"
