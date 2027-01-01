import { BaseEdge, EdgeLabelRenderer, Position, getSmoothStepPath, useStore } from '@xyflow/react';
import { findSharedTrunkAnchorY, resolveEdgeLabelPosition } from './context-graph-edge-layout.mjs';

// Render edge labels through EdgeLabelRenderer so every label sits in the HTML
// overlay above all edge SVG paths (preventing sibling lines from crossing over
// earlier edges' labels) and position labels on each branch's own trunk segment.
export function ContextEdge({
  id,
  source,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition = Position.Right,
  targetPosition = Position.Left,
  label,
  style,
  markerStart,
  markerEnd,
  interactionWidth,
}) {
  const [path, defaultLabelX, defaultLabelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  const anchorY = useStore(store => {
    if (!label) return null;
    return findSharedTrunkAnchorY({
      id,
      source,
      sourceX,
      sourceY,
      targetX,
      targetY,
      edges: store.edges,
      nodeLookup: store.nodeLookup,
    });
  });
  const labelPosition = label
    ? resolveEdgeLabelPosition({ sourceX, targetX, targetY, defaultLabelX, defaultLabelY, anchorY })
    : null;
  return <>
    <BaseEdge
      id={id}
      path={path}
      style={style}
      markerStart={markerStart}
      markerEnd={markerEnd}
      interactionWidth={interactionWidth}
    />
    {label && labelPosition && (
      <EdgeLabelRenderer>
        <div
          className="wbc-graph-edge-label nodrag nopan"
          style={{ transform: `translate(-50%, -50%) translate(${labelPosition.x}px, ${labelPosition.y}px)` }}
        >
          {label}
        </div>
      </EdgeLabelRenderer>
    )}
  </>;
}

export const contextEdgeTypes = { context: ContextEdge };
