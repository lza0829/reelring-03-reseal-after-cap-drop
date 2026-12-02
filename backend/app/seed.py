from __future__ import annotations
from app.db import connect, init_schema


def seed_if_empty() -> None:
    conn = connect()
    try:
        init_schema(conn)
        n = conn.execute("SELECT COUNT(*) AS c FROM cameras").fetchone()["c"]
        if n:
            conn.commit()
            return
        conn.execute(
            "INSERT INTO ring_rules(id, frames_per_seg, full_policy, sealed_policy) "
            "VALUES (1, 4, '覆盖最旧', '只约束新段')"
        )
        conn.execute("INSERT INTO cameras(name, mount, rec_state) VALUES ('前挡','前风挡','停录')")
        conn.execute("INSERT INTO cameras(name, mount, rec_state) VALUES ('后挡','后风挡','停录')")
        conn.execute("INSERT INTO media_cards(camera_id, label, slot_count) VALUES (1, '前卡', 6)")
        conn.execute("INSERT INTO media_cards(camera_id, label, slot_count) VALUES (2, '后卡', 4)")

        # 前挡槽 0、槽 1：各一段 4 帧、已封口、索引已提交。
        conn.execute(
            """INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state,
                                    opened_at, sealed_at, frames_target)
               VALUES (1,0,1,'已封口',4,'已提交','2026-12-01T01:00:00Z','2026-12-01T01:04:00Z',4)"""
        )
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (1,'已提交','2026-12-01T01:04:00Z')"
        )
        conn.execute(
            """INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state,
                                    opened_at, sealed_at, frames_target)
               VALUES (1,1,2,'已封口',4,'已提交','2026-12-01T01:04:00Z','2026-12-01T01:08:00Z',4)"""
        )
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (2,'已提交','2026-12-01T01:08:00Z')"
        )
        # 前挡槽 2：只写了 1 帧，还在写，索引未提交——没封口。
        conn.execute(
            """INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state,
                                    opened_at, frames_target)
               VALUES (1,2,3,'写入中',1,'未提交','2026-12-01T01:08:00Z',4)"""
        )
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (3,'未提交','2026-12-01T01:08:00Z')"
        )
        # 后挡槽 0：一段 4 帧、已封口、索引已提交。
        conn.execute(
            """INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state,
                                    opened_at, sealed_at, frames_target)
               VALUES (2,0,1,'已封口',4,'已提交','2026-12-01T01:02:00Z','2026-12-01T01:06:00Z',4)"""
        )
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (4,'已提交','2026-12-01T01:06:00Z')"
        )
        conn.commit()
    finally:
        conn.close()
