from __future__ import annotations
from fastapi import HTTPException
from app.services.common import now_iso, row_dict

SEALED_POLICIES = ("只约束新段", "达标就拆")
DEFAULT_SEALED_POLICY = "只约束新段"


def rules(conn):
    return conn.execute("SELECT * FROM ring_rules WHERE id=1").fetchone()


def sealed_policy_of(conn) -> str:
    row = rules(conn)
    policy = row["sealed_policy"] if row else None
    return policy if policy in SEALED_POLICIES else DEFAULT_SEALED_POLICY


def _restore_split(conn, now: str) -> None:
    """切回「只约束新段」：把被达标拆开的封口段原样封回去。"""
    rows = conn.execute("SELECT * FROM segments WHERE split_from_sealed=1").fetchall()
    for s in rows:
        sealed_at = s["split_sealed_at"] or now
        conn.execute(
            """UPDATE segments
               SET state='已封口', index_state='已提交', sealed_at=?,
                   split_from_sealed=0, split_sealed_at=NULL
               WHERE id=?""",
            (sealed_at, s["id"]),
        )
        conn.execute(
            "UPDATE index_lines SET state='已提交', at=? WHERE segment_id=? AND state='未提交'",
            (now, s["id"]),
        )


def _split_reaching(conn, threshold: int, now: str) -> None:
    """「达标就拆」：所有机位里帧数已达新门槛的封口段一律拆回写入中。

    只碰 state='已封口' 的段，写入中的段不并、不封，空洞也不会凭空造出来。
    """
    rows = conn.execute(
        "SELECT * FROM segments WHERE state='已封口' AND frames >= ? ORDER BY id",
        (threshold,),
    ).fetchall()
    for s in rows:
        conn.execute(
            """UPDATE segments
               SET state='写入中', index_state='未提交', sealed_at=NULL,
                   split_from_sealed=1, split_sealed_at=?
               WHERE id=?""",
            (s["sealed_at"], s["id"]),
        )
        conn.execute(
            "UPDATE index_lines SET state='未提交', at=? WHERE segment_id=? AND state='已提交'",
            (now, s["id"]),
        )


def _apply_sealed_policy(conn, new_frames: int, new_policy: str, old_frames: int, old_policy: str) -> None:
    """按全机统一的听法处理已封口段；必须在改数事务里调用。"""
    now = now_iso()
    if new_policy == "达标就拆":
        # 改大门槛时不拆任何旧封口；只有改小或听法切换才拆。
        if new_frames < old_frames or new_policy != old_policy:
            _split_reaching(conn, new_frames, now)
    else:
        _restore_split(conn, now)


def save_rule(conn, frames_per_seg: int, full_policy: str, sealed_policy: str | None = None):
    row = rules(conn)
    old_frames = int(row["frames_per_seg"])
    old_policy = sealed_policy_of(conn)
    new_policy = sealed_policy or old_policy
    # 门槛数值先落，再动片段；任何一步失败整个事务回滚，数值与后挡那段的
    # 文件/索引状态一起回到改前。
    conn.execute(
        "UPDATE ring_rules SET frames_per_seg=?, full_policy=?, sealed_policy=? WHERE id=1",
        (frames_per_seg, full_policy, new_policy),
    )
    _apply_sealed_policy(conn, frames_per_seg, new_policy, old_frames, old_policy)
    return row_dict(rules(conn))


def camera(conn, camera_id: int):
    row = conn.execute("SELECT * FROM cameras WHERE id=?", (camera_id,)).fetchone()
    if not row:
        raise HTTPException(404, "机位不存在")
    return row


def card_for(conn, camera_id: int):
    row = conn.execute("SELECT * FROM media_cards WHERE camera_id=?", (camera_id,)).fetchone()
    if not row:
        raise HTTPException(404, "这台机位没有卡")
    return row


def open_segment(conn, camera_id: int):
    return conn.execute(
        "SELECT * FROM segments WHERE camera_id=? AND state='写入中' ORDER BY id DESC LIMIT 1",
        (camera_id,),
    ).fetchone()


def _next_seq(conn, camera_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq),0)+1 AS n FROM segments WHERE camera_id=?",
        (camera_id,),
    ).fetchone()
    return int(row["n"])


def alloc_slot(conn, camera_id: int) -> int:
    card = card_for(conn, camera_id)
    rule = rules(conn)
    occupied = conn.execute(
        "SELECT slot_no FROM segments WHERE camera_id=? AND state IN ('写入中','已封口')",
        (camera_id,),
    ).fetchall()
    used = {int(r["slot_no"]) for r in occupied}
    for n in range(int(card["slot_count"])):
        if n not in used:
            return n
    if rule["full_policy"] != "覆盖最旧":
        raise HTTPException(409, "卡满，按停录停下")
    oldest = conn.execute(
        "SELECT * FROM segments WHERE camera_id=? AND state='已封口' ORDER BY seq ASC LIMIT 1",
        (camera_id,),
    ).fetchone()
    if not oldest:
        raise HTTPException(409, "没有可覆盖的封口片段")
    conn.execute("UPDATE segments SET state='已覆盖', index_state='作废' WHERE id=?", (oldest["id"],))
    conn.execute(
        "UPDATE index_lines SET state='作废', at=? WHERE segment_id=? AND state='已提交'",
        (now_iso(), oldest["id"]),
    )
    return int(oldest["slot_no"])


def start_rec(conn, camera_id: int):
    camera(conn, camera_id)
    conn.execute("UPDATE cameras SET rec_state='录制中' WHERE id=?", (camera_id,))
    return row_dict(camera(conn, camera_id))


def stop_rec(conn, camera_id: int):
    camera(conn, camera_id)
    conn.execute("UPDATE cameras SET rec_state='停录' WHERE id=?", (camera_id,))
    return row_dict(camera(conn, camera_id))


def push_frame(conn, camera_id: int):
    cam = camera(conn, camera_id)
    if cam["rec_state"] != "录制中":
        raise HTTPException(409, "机位未在录制")
    rule = rules(conn)
    seg = open_segment(conn, camera_id)
    if not seg:
        slot = alloc_slot(conn, camera_id)
        target = int(rule["frames_per_seg"])
        cur = conn.execute(
            """INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state, opened_at, frames_target)
               VALUES (?,?,?,'写入中',0,'未提交',?,?)""",
            (camera_id, slot, _next_seq(conn, camera_id), now_iso(), target),
        )
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (?,?,?)",
            (cur.lastrowid, "未提交", now_iso()),
        )
        seg = conn.execute("SELECT * FROM segments WHERE id=?", (cur.lastrowid,)).fetchone()
    frames = int(seg["frames"]) + 1
    # 在写段按开写时定下的门槛封口；门槛后来改小或改大都不追溯它。
    target = int(seg["frames_target"]) if seg["frames_target"] is not None else int(rule["frames_per_seg"])
    if frames >= target:
        conn.execute(
            """UPDATE segments
               SET frames=?, state='已封口', index_state='已提交', sealed_at=?,
                   frames_target=?, split_from_sealed=0, split_sealed_at=NULL
               WHERE id=?""",
            (frames, now_iso(), target, seg["id"]),
        )
        conn.execute(
            "UPDATE index_lines SET state='已提交', at=? WHERE segment_id=? AND state='未提交'",
            (now_iso(), seg["id"]),
        )
    else:
        conn.execute("UPDATE segments SET frames=? WHERE id=?", (frames, seg["id"]))
    return row_dict(conn.execute("SELECT * FROM segments WHERE id=?", (seg["id"],)).fetchone())


def power_cut(conn, camera_id: int):
    camera(conn, camera_id)
    seg = open_segment(conn, camera_id)
    if seg:
        conn.execute("UPDATE segments SET state='空洞' WHERE id=?", (seg["id"],))
        conn.execute("UPDATE cameras SET rec_state='停录' WHERE id=?", (camera_id,))
        result = "在写片段变成空洞，索引仍未提交"
        seg_id = seg["id"]
    else:
        result = "没有在写片段"
        seg_id = None
    cur = conn.execute(
        "INSERT INTO power_cuts(camera_id, segment_id, result, at) VALUES (?,?,?,?)",
        (camera_id, seg_id, result, now_iso()),
    )
    return row_dict(conn.execute("SELECT * FROM power_cuts WHERE id=?", (cur.lastrowid,)).fetchone())


def ring_face(conn, camera_id: int):
    card = card_for(conn, camera_id)
    segs = conn.execute(
        """SELECT * FROM segments
           WHERE camera_id=? AND state IN ('写入中','已封口','空洞')
           ORDER BY id DESC""",
        (camera_id,),
    ).fetchall()
    by_slot = {}
    for s in segs:
        by_slot.setdefault(int(s["slot_no"]), s)
    slots = []
    for n in range(int(card["slot_count"])):
        s = by_slot.get(n)
        slots.append(
            {
                "slot_no": n,
                "state": s["state"] if s else "空",
                "seq": s["seq"] if s else None,
                "frames": s["frames"] if s else 0,
                "index_state": s["index_state"] if s else None,
                "segment_id": s["id"] if s else None,
                "frames_target": s["frames_target"] if s else None,
                "split_from_sealed": bool(s["split_from_sealed"]) if s else False,
            }
        )
    return {
        "camera": row_dict(camera(conn, camera_id)),
        "card": row_dict(card),
        "rules": row_dict(rules(conn)),
        "slots": slots,
    }
