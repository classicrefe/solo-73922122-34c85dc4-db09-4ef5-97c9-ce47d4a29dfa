"""十进制额度精度、边界相等和旧 SQLite REAL 库迁移的回归测试。"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

DAY = "2026-11-26"


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "decimal.db"))
    with TestClient(app) as c:
        yield c


def post_raw(client: TestClient, url: str, raw: bytes):
    return client.post(url, content=raw, headers={"content-type": "application/json"})


def test_actual_correction_detects_tiny_exact_over_quota(client):
    """0.2500000005 + 0.75 = 1.0000000005 > 1，必须撤计划。"""
    r = client.post("/exhibits", json={"code": "X", "name": "展品X", "daily_quota": 1})
    assert r.status_code == 201

    sessions = [
        {"code": "S1", "seq": 1, "mandatory": True, "estimates": {"X": 0.25}},
        {"code": "S2", "seq": 2, "mandatory": True, "estimates": {"X": 0.75}},
    ]
    r = client.post(f"/sessions?day={DAY}", json=sessions)
    assert r.status_code == 201

    # 直接发送词面 JSON 数字，避免测试构造请求时先经过 float 运算。
    r = post_raw(
        client,
        f"/lighting-records?day={DAY}",
        b'{"session_code":"S1","amounts":{"X":0.2500000005}}',
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["usage_after"]["X"] == pytest.approx(0.2500000005)
    result = body["plan_result"]
    assert result["plan_status"] == "withdrawn"
    assert result["plan"] is None
    over = result["over_quota_exhibits"]
    assert [o["code"] for o in over] == ["X"]
    assert over[0]["over_quota"] is True
    assert over[0]["remaining"] == pytest.approx(0.7499999995)

    assert client.get(f"/plan/current?day={DAY}").json() is None
    status = client.get(f"/status?day={DAY}").json()
    assert [o["code"] for o in status["over_quota_exhibits"]] == ["X"]

    # 更正回额度内后，同一流程恢复排程。
    r = post_raw(
        client,
        f"/lighting-records?day={DAY}",
        b'{"session_code":"S1","amounts":{"X":0.25}}',
    )
    assert r.status_code == 201
    result = r.json()["plan_result"]
    assert result["plan_status"] == "active"
    assert [i["session_code"] for i in result["plan"]["items"]] == ["S2"]


def test_optional_pair_exactly_uses_large_quota_and_both_listed(client):
    """100000000.001 + 0.003 恰好等于 100000000.004，两场都应列出。"""
    r = post_raw(
        client,
        "/exhibits",
        b'{"code":"Y","name":"ExhibitY","daily_quota":100000000.004}',
    )
    assert r.status_code == 201, r.text

    raw_sessions = (
        b"["
        b'{"code":"O1","seq":1,"mandatory":false,"estimates":{"Y":100000000.001}},'
        b'{"code":"O2","seq":2,"mandatory":false,"estimates":{"Y":0.003}}'
        b"]"
    )
    r = post_raw(client, f"/sessions?day={DAY}", raw_sessions)
    assert r.status_code == 201, r.text
    plan = r.json()["plan_result"]["plan"]
    assert [i["session_code"] for i in plan["items"]] == ["O1", "O2"]

    current = client.get(f"/plan/current?day={DAY}").json()
    assert [i["session_code"] for i in current["items"]] == ["O1", "O2"]

    # 响应线上类型仍是 JSON number，且查询时保留可核对的十进制词面。
    exhibits_response = client.get(f"/exhibits?day={DAY}")
    text = exhibits_response.text
    assert '"daily_quota":100000000.004' in text
    assert '"daily_quota":"' not in text


def test_exact_boundary_is_feasible_but_tiny_overflow_omits_optional(client):
    """相等可行；用量多一个极小十进制单位后，边界可选场不再可行。"""
    post_raw(
        client,
        "/exhibits",
        b'{"code":"A","name":"A","daily_quota":1.00}',
    )
    r = post_raw(
        client,
        f"/sessions?day={DAY}",
        b'['
        b'{"code":"M","seq":1,"mandatory":true,"estimates":{"A":0.50}},'
        b'{"code":"O","seq":2,"mandatory":false,"estimates":{"A":0.50}}'
        b']',
    )
    assert [i["session_code"] for i in r.json()["plan_result"]["plan"]["items"]] == [
        "M",
        "O",
    ]

    r = post_raw(
        client,
        f"/lighting-records?day={DAY}",
        b'{"session_code":"M","amounts":{"A":0.50000001}}',
    )
    # used 0.50000001 + remaining mandatory 0 = under quota, but optional cap
    # leaves 0.49999999 < 0.50, so O is omitted while mandatory plan stays active.
    result = r.json()["plan_result"]
    assert result["plan_status"] == "active"
    assert [i["session_code"] for i in result["plan"]["items"]] == []


def test_new_amounts_are_stored_as_decimal_text(client, tmp_path):
    db_path = tmp_path / "storage.db"
    app = create_app(str(db_path))
    with TestClient(app) as local:
        post_raw(
            local,
            "/exhibits",
            b'{"code":"D","name":"D","daily_quota":100000000.004}',
        )
        post_raw(
            local,
            f"/sessions?day={DAY}",
            b'[{"code":"S","seq":1,"mandatory":false,"estimates":{"D":0.003}}]',
        )

    conn = sqlite3.connect(db_path)
    quota_type, quota = conn.execute(
        "SELECT typeof(daily_quota), daily_quota FROM exhibits WHERE code='D'"
    ).fetchone()
    amount_type, amount = conn.execute(
        "SELECT typeof(amount), amount FROM session_estimates"
    ).fetchone()
    assert quota_type == "text"
    assert quota == "100000000.004"
    assert amount_type == "text"
    assert amount == "0.003"
    conn.close()


def test_legacy_real_sqlite_database_migrates_and_continues(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE exhibits (
            code TEXT PRIMARY KEY, name TEXT NOT NULL, daily_quota REAL NOT NULL
        );
        CREATE TABLE sessions (
            day TEXT NOT NULL, code TEXT NOT NULL, seq INTEGER NOT NULL,
            mandatory INTEGER NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(day, code)
        );
        CREATE TABLE session_estimates (
            day TEXT NOT NULL, session_code TEXT NOT NULL,
            exhibit_code TEXT NOT NULL, amount REAL NOT NULL
        );
        CREATE TABLE lighting_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL,
            session_code TEXT NOT NULL, kind TEXT NOT NULL, note TEXT,
            active INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE record_amounts (
            record_id INTEGER NOT NULL, exhibit_code TEXT NOT NULL, amount REAL NOT NULL
        );
        CREATE TABLE plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL,
            status TEXT NOT NULL, reason TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE plan_items (
            plan_id INTEGER NOT NULL, session_code TEXT NOT NULL, kind TEXT NOT NULL
        );
        INSERT INTO exhibits VALUES ('A', '旧展品', 100.0);
        INSERT INTO sessions VALUES ('2026-01-01', 'S1', 1, 1, 'old');
        INSERT INTO session_estimates VALUES ('2026-01-01', 'S1', 'A', 20.25);
        INSERT INTO lighting_records VALUES
            (1, '2026-01-01', 'S1', 'estimated', NULL, 1, 'old');
        INSERT INTO record_amounts VALUES (1, 'A', 20.25);
        INSERT INTO plans VALUES (1, '2026-01-01', 'active', NULL, 'old');
        INSERT INTO plan_items VALUES (1, 'S1', 'mandatory');
        """
    )
    conn.commit()
    conn.close()

    app = create_app(str(db_path))
    with TestClient(app) as client:
        exhibits = client.get("/exhibits?day=2026-01-01").json()
        assert exhibits[0]["daily_quota"] == 100.0
        assert exhibits[0]["used"] == 20.25

        records = client.get("/lighting-records?day=2026-01-01").json()
        assert records[0]["amounts"] == {"A": 20.25}

        plan = client.get("/plan/current?day=2026-01-01").json()
        assert [i["session_code"] for i in plan["items"]] == ["S1"]

        # 原库可继续记账/重排：新增一场并登记。
        r = client.post(
            "/sessions?day=2026-01-01",
            json=[
                {
                    "code": "S2",
                    "seq": 2,
                    "mandatory": False,
                    "estimates": {"A": 1.5},
                }
            ],
        )
        assert r.status_code == 201, r.text
        r = client.post(
            "/lighting-records?day=2026-01-01",
            json={"session_code": "S2"},
        )
        assert r.status_code == 201
        assert r.json()["usage_after"] == {"A": 21.75}

    conn = sqlite3.connect(db_path)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    quota_type = conn.execute(
        "SELECT typeof(daily_quota) FROM exhibits"
    ).fetchone()[0]
    assert quota_type == "text"
    conn.close()
