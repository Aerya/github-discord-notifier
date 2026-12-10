import pytest

from cryptography.fernet import Fernet

from app import create_app
from app.webhooks import process_github_delivery


def make_app(tmp_path):
    return create_app({
        "TESTING": True,
        "SECRET_KEY": "test",
        "DATABASE": str(tmp_path / "test.db"),
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
    })


def test_dependabot_pr_can_be_ignored(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        from app.db import get_db

        db = get_db()
        db.execute(
            "INSERT INTO repositories(id,full_name,owner_login,selected,ignore_dependabot_prs) VALUES(?,?,?,?,?)",
            (1, "Aerya/example", "Aerya", 1, 1),
        )
        db.commit()
        assert process_github_delivery(app, db, "pull_request", {
            "action": "opened",
            "repository": {"id": 1, "full_name": "Aerya/example"},
            "sender": {"login": "a-reviewer"},
            "pull_request": {
                "number": 1,
                "title": "Bump package",
                "user": {"login": "dependabot[bot]"},
            },
        }, "dependabot-delivery")
        event = db.execute("SELECT result,reason FROM event_logs").fetchone()
        assert (event["result"], event["reason"]) == ("ignored", "PR créée par Dependabot")


@pytest.mark.parametrize("event,object_key", [("issues", "issue"), ("pull_request", "pull_request")])
@pytest.mark.parametrize("author,excluded", [("AERYA", True), ("Kesurof", True), ("someone-else", False)])
def test_author_exclusions_use_content_author(tmp_path, monkeypatch, event, object_key, author, excluded):
    app = make_app(tmp_path)
    sent = []
    monkeypatch.setattr("app.webhooks._send_to_discord", lambda *args: sent.append(args) or True)
    with app.app_context():
        from app.db import get_db, setting_set
        db = get_db()
        db.execute("INSERT INTO repositories(id,full_name,owner_login,selected,ignore_own_prs) VALUES(1,'owner/repo','owner',1,0)")
        db.commit()
        setting_set("excluded_authors", "@aerya, KESUROF")
        payload = {
            "action": "opened", "repository": {"id": 1, "full_name": "owner/repo"},
            "sender": {"login": "aerya" if not excluded else "another-actor"},
            object_key: {"number": 1, "title": "Example", "html_url": "https://github.com/owner/repo/issues/1", "user": {"login": author}},
        }
        assert process_github_delivery(app, db, event, payload, "example-delivery")
        assert bool(sent) is not excluded
        if excluded:
            # A duplicate delivery must neither notify nor create a second log.
            assert process_github_delivery(app, db, event, payload, "example-delivery")
            logs = db.execute("SELECT result,actor FROM event_logs").fetchall()
            assert [(r["result"], r["actor"]) for r in logs] == [("ignored", author)]
