import React from "react";

export default function Range({
  label,
  value,
  min,
  max,
  step,
  text,
  onChange,
}) {
  return (
    <label className="tool-range">
      <span>
        {label} <b>{text}</b>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        style={{ "--v": `${((value - min) / (max - min)) * 100}%` }}
        onChange={(e) => onChange(+e.target.value)}
      />
    </label>
  );
}
