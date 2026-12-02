import React, { useEffect, useState } from "react";
import { api } from "../api";
import Dial from "../components/Dial";

export default function Rules() {
  const [frames, setFrames] = useState(4);
  const [savedFrames, setSavedFrames] = useState(4);
  const [policy, setPolicy] = useState("覆盖最旧");
  const [sealedPolicy, setSealedPolicy] = useState("只约束新段");
  const [err, setErr] = useState("");
  const [ok, setOk] = useState("");
  const [segs, setSegs] = useState([]);
  const [dial, setDial] = useState(null);

  // 环规上的数、后挡片段册、前挡圆盘一起刷新，不能只改输入框。
  const refreshAll = async () => {
    const [r, segmentRows, face] = await Promise.all([
      api("/环规"),
      api("/片段"),
      api("/环面?camera_id=1"),
    ]);
    setFrames(r.frames_per_seg);
    setSavedFrames(r.frames_per_seg);
    setPolicy(r.full_policy);
    setSealedPolicy(r.sealed_policy || "只约束新段");
    setSegs(segmentRows);
    setDial(face);
  };

  useEffect(() => {
    refreshAll().catch((e) => setErr(e.message));
  }, []);

  const save = async () => {
    setErr("");
    setOk("");
    try {
      const r = await api("/环规", {
        method: "POST",
        body: JSON.stringify({
          frames_per_seg: Number(frames),
          full_policy: policy,
          sealed_policy: sealedPolicy,
        }),
      });
      setOk(`已记下：每段 ${r.frames_per_seg} 帧，卡满 ${r.full_policy}，已封口 ${r.sealed_policy}`);
      await refreshAll();
    } catch (e) {
      setErr(e.message);
      // 改数失败时环规上的数字要回到改前（后挡那段也会回滚）。
      setFrames(savedFrames);
      try {
        await refreshAll();
      } catch {
        /* 保留当前错误信息 */
      }
    }
  };

  const backSeg = segs.filter((s) => s.camera_name === "后挡");
  const frontSlots = dial?.slots || [];

  return (
    <section className="sheet">
      <h2>环规</h2>
      <div className="form-line">
        <label>每段帧数 <input type="number" min="2" max="30" value={frames} onChange={(e) => setFrames(e.target.value)} /></label>
        <label>
          卡满
          <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
            <option value="覆盖最旧">覆盖最旧</option>
            <option value="停录">停录</option>
          </select>
        </label>
        <label>
          已封口段
          <select value={sealedPolicy} onChange={(e) => setSealedPolicy(e.target.value)}>
            <option value="只约束新段">只约束新段</option>
            <option value="达标就拆">达标就拆</option>
          </select>
        </label>
        <button onClick={save}>保存</button>
      </div>
      {err && <p className="err">{err}</p>}
      {ok && <p>{ok}</p>}

      <h3>后挡片段</h3>
      <table>
        <thead>
          <tr><th>序号</th><th>槽</th><th>帧</th><th>文件</th><th>索引</th></tr>
        </thead>
        <tbody>
          {backSeg.map((s) => (
            <tr key={s.id}>
              <td className="mono">{s.seq}</td>
              <td className="mono">{s.slot_no}</td>
              <td>{s.frames}</td>
              <td><span className={`tag tag-${s.state}`}>{s.state}</span></td>
              <td><span className={`tag tag-${s.index_state}`}>{s.index_state}</span></td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>前挡圆盘</h3>
      {dial && (
        <div className="dial-wrap">
          <Dial face={dial} />
          <table>
            <thead>
              <tr><th>槽</th><th>片段</th><th>帧</th><th>文件</th><th>索引</th></tr>
            </thead>
            <tbody>
              {frontSlots.map((s) => (
                <tr key={s.slot_no}>
                  <td className="mono">{s.slot_no}</td>
                  <td className="mono">{s.seq ?? "—"}</td>
                  <td>{s.frames}</td>
                  <td><span className={`tag tag-${s.state}`}>{s.state}</span></td>
                  <td>{s.index_state ? <span className={`tag tag-${s.index_state}`}>{s.index_state}</span> : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
