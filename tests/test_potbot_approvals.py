import json

import pytest

from danceflow_vibeflow.potbot_approvals import NoticeTracker, NOTICE_URL, REVIEW_URL, parse_notice


BASE = {"schema": "potbot.approval-notices/v1", "count": 2, "browserCount": 1,
        "toolCount": 1, "fingerprint": "a" * 64, "complete": True}


def notice(**changes):
    return parse_notice(json.dumps({**BASE, **changes}).encode())


def test_fixed_local_read_and_review_urls():
    assert NOTICE_URL == "http://127.0.0.1:3100/api/ui/approval-notices"
    assert REVIEW_URL == "http://127.0.0.1:3100/approvals"


@pytest.mark.parametrize("changes", [{"url": "https://evil.example/"}, {"token": "secret"}, {"count": 99}, {"browserCount": True}, {"fingerprint": "bad"}, {"complete": "true"}, {"schema": "wrong"}])
def test_malformed_and_action_metadata_rejected(changes):
    with pytest.raises(ValueError):
        notice(**changes)


def test_duplicate_and_large_documents_rejected():
    with pytest.raises(ValueError):
        parse_notice(b'{"count":1,"count":2}')
    with pytest.raises(ValueError):
        parse_notice(b" " * 2049)


def test_one_prompt_per_current_set_and_no_false_clear():
    tracker=NoticeTracker()
    first=notice();assert tracker.observe(first)==first
    assert tracker.observe(first) is None
    assert tracker.observe(notice(count=0,browserCount=0,toolCount=0,complete=False)) is None
    assert tracker.observe(first) is None
    second=notice(fingerprint="b"*64)
    assert tracker.observe(second)==second
    assert tracker.observe(notice(count=0,browserCount=0,toolCount=0)) is None
    assert tracker.observe(second)==second
