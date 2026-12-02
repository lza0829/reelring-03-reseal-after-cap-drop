"""环规每段帧数 4→2 与已封口段听法的核对，可直接重跑：

    cd backend && python -m pytest tests/test_rule_change.py -v
"""
from __future__ import annotations

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.db import db
from app.main import app
from app.seed import seed_if_empty
from app.services import ring as svc

client = TestClient(app)


def _seg(conn, camera_id: int, slot_no: int):
    return conn.execute(
        "SELECT * FROM segments WHERE camera_id=? AND slot_no=? AND state IN ('写入中','已封口','空洞')",
        (camera_id, slot_no),
    ).fetchone()


def _index(conn, segment_id: int):
    return conn.execute(
        "SELECT * FROM index_lines WHERE segment_id=? ORDER BY id DESC LIMIT 1",
        (segment_id,),
    ).fetchone()


def _rule(conn):
    return conn.execute("SELECT * FROM ring_rules WHERE id=1").fetchone()


def _save(frames: int, sealed_policy: str, full_policy: str = "覆盖最旧"):
    with db() as conn:
        svc.save_rule(conn, frames, full_policy, sealed_policy)


def _cam_state(camera_id: int):
    with db() as conn:
        cam = conn.execute("SELECT rec_state FROM cameras WHERE id=?", (camera_id,)).fetchone()
        return cam["rec_state"]


# --------------------------------------------------------------------------
# 改小后后挡那段的状态
# --------------------------------------------------------------------------
def test_shrink_only_new_segments_keeps_back_sealed(fresh_db):
    _save(2, "只约束新段")
    with db() as conn:
        assert _rule(conn)["frames_per_seg"] == 2
        back = _seg(conn, 2, 0)
        assert back["state"] == "已封口"
        assert back["index_state"] == "已提交"
        assert back["frames"] == 4
        assert back["split_from_sealed"] == 0
        # 前挡那截只有 1 帧的段没封口，也没被并进别的段。
        front1 = _seg(conn, 1, 2)
        assert front1["state"] == "写入中"
        assert front1["frames"] == 1
        assert front1["index_state"] == "未提交"


def test_shrink_split_reaching_flips_back_segment(fresh_db):
    _save(2, "达标就拆")
    with db() as conn:
        assert _rule(conn)["frames_per_seg"] == 2
        back = _seg(conn, 2, 0)
        assert back["state"] == "写入中"
        assert back["index_state"] == "未提交"
        assert back["frames"] == 4
        idx = _index(conn, back["id"])
        assert idx["state"] == "未提交"
        # 前挡 1 帧的段本来就没封口，不许被拆开的旧段并走。
        front1 = _seg(conn, 1, 2)
        assert front1["state"] == "写入中"
        assert front1["frames"] == 1
        front0 = _seg(conn, 1, 0)
        assert front0["state"] == "写入中"
        assert front0["index_state"] == "未提交"


def test_switching_policy_flips_back_segment_both_ways(fresh_db):
    _save(2, "只约束新段")
    with db() as conn:
        assert _seg(conn, 2, 0)["state"] == "已封口"

    _save(2, "达标就拆")
    with db() as conn:
        assert _seg(conn, 2, 0)["state"] == "写入中"
        assert _seg(conn, 2, 0)["index_state"] == "未提交"

    _save(2, "只约束新段")
    with db() as conn:
        back = _seg(conn, 2, 0)
        assert back["state"] == "已封口"
        assert back["index_state"] == "已提交"
        assert _index(conn, back["id"])["state"] == "已提交"


def test_front_one_frame_does_not_seal_on_next_push_regardless_of_policy(fresh_db):
    for policy in ("只约束新段", "达标就拆"):
        _reload_fresh()
        with db() as conn:
            conn.execute("UPDATE cameras SET rec_state='录制中' WHERE id IN (1,2)")
        _save(2, policy)
        # 前挡槽 2 那截开写时门槛是 4，只写了 1 帧；再送一帧也只到 2。
        with db() as conn:
            seg = svc.push_frame(conn, 1)
        assert seg["id"] == _seg_id(1, 2)
        assert seg["frames"] == 2
        # 开写时门槛是 4，所以 2 帧还不够封口——不因旧段被拆、门槛变小而提前封。
        assert seg["state"] == "写入中"
        assert seg["index_state"] == "未提交"
        # 后挡在「达标就拆」下已被拆开，送帧应落到它自己身上，不与前挡互相并。
        with db() as conn:
            back = _seg(conn, 2, 0)
        assert back["state"] == ("写入中" if policy == "达标就拆" else "已封口")


def _seg_id(camera_id: int, slot_no: int) -> int:
    with db() as conn:
        return _seg(conn, camera_id, slot_no)["id"]


# --------------------------------------------------------------------------
# 改大时旧封口不动 / 没有已封口只在写时只影响以后的封口
# --------------------------------------------------------------------------
def test_grow_from_sealed_start_keeps_all_sealed(fresh_db):
    # 从未拆过的干净状态：改大到 10，两种听法都不得拆。
    for policy in ("只约束新段", "达标就拆"):
        _reload_fresh()
        _save(10, policy)
        with db() as conn:
            assert _rule(conn)["frames_per_seg"] == 10
            for cam, slot in ((1, 0), (1, 1), (2, 0)):
                seg = _seg(conn, cam, slot)
                assert seg["state"] == "已封口"
                assert seg["index_state"] == "已提交"


def test_writing_only_camera_grows_without_creating_hole(fresh_db):
    # 后挡只有一段在写、没有已封口：改数只影响它以后封口，不凭空造空洞。
    with db() as conn:
        conn.execute("DELETE FROM segments WHERE camera_id=2")
        conn.execute("DELETE FROM index_lines WHERE segment_id NOT IN (SELECT id FROM segments)")
        cur = conn.execute(
            "INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state, opened_at, frames_target) "
            "VALUES (2,0,1,'写入中',1,'未提交','2026-12-01T02:00:00Z',4)"
        )
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (?, '未提交','2026-12-01T02:00:00Z')",
            (cur.lastrowid,),
        )
    _save(2, "达标就拆")
    with db() as conn:
        back = _seg(conn, 2, 0)
        assert back["state"] == "写入中"  # 未封口，不会被拆，也不会封
        assert back["frames"] == 1
        holes = conn.execute(
            "SELECT COUNT(*) AS c FROM segments WHERE camera_id=2 AND state='空洞'"
        ).fetchone()["c"]
        assert holes == 0


def test_slots_0_1_follow_same_policy_as_back(fresh_db):
    for policy in ("只约束新段", "达标就拆"):
        _reload_fresh()
        _save(2, policy)
        with db() as conn:
            expected = "已封口" if policy == "只约束新段" else "写入中"
            assert _seg(conn, 1, 0)["state"] == expected
            assert _seg(conn, 1, 1)["state"] == expected
            assert _seg(conn, 2, 0)["state"] == expected


# --------------------------------------------------------------------------
# 改数失败退回
# --------------------------------------------------------------------------
def test_failed_rule_change_rolls_back_number_and_back_segment(fresh_db, monkeypatch):
    with db() as conn:
        before_back = dict(_seg(conn, 2, 0))
        before_rule = dict(_rule(conn))

    real = svc._split_reaching

    def boom(conn, threshold, now):
        # 数值已经先落盘、片段翻到一半时失败。
        raise RuntimeError("磁盘写满")

    monkeypatch.setattr(svc, "_split_reaching", boom)
    try:
        with db() as conn:
            svc.save_rule(conn, 2, "覆盖最旧", "达标就拆")
    except RuntimeError:
        pass
    else:
        raise AssertionError("应当抛出失败")
    monkeypatch.setattr(svc, "_split_reaching", real)

    with db() as conn:
        after_rule = dict(_rule(conn))
        after_back = dict(_seg(conn, 2, 0))
    assert after_rule["frames_per_seg"] == before_rule["frames_per_seg"] == 4
    assert after_rule["sealed_policy"] == "只约束新段"
    assert after_back["state"] == before_back["state"] == "已封口"
    assert after_back["index_state"] == before_back["index_state"] == "已提交"


def test_invalid_number_leaves_db_untouched(fresh_db):
    resp = client.post("/api/环规", json={"frames_per_seg": 1, "full_policy": "覆盖最旧"})
    assert resp.status_code == 400
    with db() as conn:
        assert _rule(conn)["frames_per_seg"] == 4
        assert _seg(conn, 2, 0)["state"] == "已封口"


# --------------------------------------------------------------------------
# 对得上的核对：环规上的数、后挡片段、它的索引、前挡圆盘
# --------------------------------------------------------------------------
def test_faces_and_rules_agree_after_shrink(fresh_db):
    resp = client.post(
        "/api/环规",
        json={"frames_per_seg": 2, "full_policy": "覆盖最旧", "sealed_policy": "达标就拆"},
    )
    assert resp.status_code == 200
    assert resp.json()["frames_per_seg"] == 2

    segments = {s["id"]: s for s in client.get("/api/片段").json()}
    indexes = {r["segment_id"]: r for r in client.get("/api/索引").json()}
    face = client.get("/api/环面?camera_id=2").json()
    assert face["rules"]["frames_per_seg"] == 2
    back = next(s for s in segments.values() if s["camera_name"] == "后挡")
    assert back["state"] == "写入中"
    assert back["index_state"] == "未提交"
    assert indexes[back["id"]]["state"] == "未提交"
    assert any(s["segment_id"] == back["id"] and s["state"] == "写入中" for s in face["slots"])

    front = client.get("/api/环面?camera_id=1").json()
    assert front["rules"]["frames_per_seg"] == 2
    slot2 = next(s for s in front["slots"] if s["slot_no"] == 2)
    assert slot2["frames"] == 1
    assert slot2["state"] == "写入中"
    assert slot2["index_state"] == "未提交"


# --------------------------------------------------------------------------
def _reload_fresh():
    """在同一测试内把库重置回种子状态，用于对两种听法各跑一遍。"""
    from app.config import DB_PATH
    from pathlib import Path

    for suffix in ("", "-wal", "-shm"):
        try:
            Path(str(DB_PATH) + suffix).unlink()
        except FileNotFoundError:
            pass
    seed_if_empty()
