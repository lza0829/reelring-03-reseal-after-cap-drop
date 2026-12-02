import React from "react";

export default function Dial({ face }) {
  const slots = face?.slots || [];
  if (!face) return null;
  return (
    <div className="dial">
      <div className="dial-hub">
        {face.camera.name}
        <br />
        <span className={`tag tag-${face.camera.rec_state}`}>{face.camera.rec_state}</span>
      </div>
      {slots.map((s, i) => {
        const ang = (Math.PI * 2 * i) / slots.length - Math.PI / 2;
        const x = 130 + Math.cos(ang) * 108;
        const y = 130 + Math.sin(ang) * 108;
        return (
          <div key={s.slot_no} className={`slot-chip${s.split_from_sealed ? " slot-split" : ""}`} style={{ left: x, top: y }}>
            {s.slot_no} {s.state}
          </div>
        );
      })}
    </div>
  );
}
