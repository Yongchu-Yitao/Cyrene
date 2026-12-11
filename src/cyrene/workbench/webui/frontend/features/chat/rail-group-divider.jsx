import React, { useLayoutEffect, useRef, useState } from "react"

export function WbcRailGroupDivider({ label }) {
  const handle = useRef(null);
  const drag = useRef(null);
  const [percent, setPercent] = useState(50);

  function measure() {
    const recent = handle.current.previousElementSibling.getBoundingClientRect().height;
    const groups = handle.current.nextElementSibling.getBoundingClientRect().height;
    return { groups, available: recent + groups };
  }

  useLayoutEffect(() => {
    function updateValue() {
      const { groups, available } = measure();
      if (available) setPercent(Math.round(100 * groups / available));
    }
    updateValue();
    const observer = new ResizeObserver(updateValue);
    observer.observe(handle.current.previousElementSibling);
    observer.observe(handle.current.nextElementSibling);
    return () => observer.disconnect();
  }, []);

  function resize(height, available) {
    if (!available) return;
    const minimum = Math.min(64, available / 2);
    const ratio = Math.max(minimum, Math.min(available - minimum, height)) / available;
    const region = handle.current.nextElementSibling;
    region.style.setProperty("--wbc-group-share", ratio);
    region.dataset.resized = "true";
  }

  function start(event) {
    if (event.button !== 0 || !event.isPrimary) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { ...measure(), y: event.clientY };
  }

  function move(event) {
    if (!drag.current || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
    resize(drag.current.groups + drag.current.y - event.clientY, drag.current.available);
  }

  function keyDown(event) {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    const { groups, available } = measure();
    resize(groups + (event.key === "ArrowUp" ? 16 : -16), available);
  }

  return <div ref={handle} className="wbc-rail-group-divider" role="separator" tabIndex={0}
    aria-label={label} aria-orientation="horizontal" aria-valuenow={percent}
    onPointerDown={start} onPointerMove={move} onLostPointerCapture={() => { drag.current = null; }}
    onKeyDown={keyDown} />;
}
