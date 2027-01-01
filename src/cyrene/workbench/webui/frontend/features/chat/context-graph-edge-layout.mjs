const DEFAULT_NODE_HEIGHT = 110;
const MIN_TRUNK_DX = 40;
const MIN_TRUNK_DY = 12;
const SHARED_TRUNK_TOLERANCE_X = 16;

// Resolve a node's left target handle coordinates, falling back to layout bounds
// when an offscreen sibling has not yet been measured by React Flow.
export function targetHandlePoint(node) {
  const pos = node?.internals?.positionAbsolute || node?.position;
  if (!pos || !Number.isFinite(pos.x) || !Number.isFinite(pos.y)) return null;
  const handle = node.internals?.handleBounds?.target?.[0];
  if (handle && Number.isFinite(handle.x) && Number.isFinite(handle.y)) {
    const handleHeight = Number.isFinite(handle.height) ? handle.height : 0;
    return { x: pos.x + handle.x, y: pos.y + handle.y + handleHeight / 2 };
  }
  const height = Number.isFinite(node.measured?.height) ? node.measured.height : DEFAULT_NODE_HEIGHT;
  return { x: pos.x, y: pos.y + height / 2 };
}

function pickCloserAnchorY(current, candidate, sourceY, targetY) {
  if (targetY > sourceY) {
    if (candidate <= sourceY + 1 || candidate >= targetY - 1) return current;
    return current === null ? candidate : Math.max(current, candidate);
  }
  if (candidate >= sourceY - 1 || candidate <= targetY + 1) return current;
  return current === null ? candidate : Math.min(current, candidate);
}

// When multiple sibling edges share the same smoothstep vertical trunk, anchor
// each label to the exclusive segment between the nearest intervening sibling
// bend and its own target so labels stay near their branch and never collide.
export function findSharedTrunkAnchorY({ id, source, sourceX, sourceY, targetX, targetY, edges, nodeLookup }) {
  if (!edges?.length || !nodeLookup) return null;
  if (targetX - sourceX < MIN_TRUNK_DX || Math.abs(targetY - sourceY) < MIN_TRUNK_DY) return null;
  let anchorY = null;
  for (const edge of edges) {
    if (!edge || edge.hidden || edge.source !== source || edge.id === id) continue;
    const point = targetHandlePoint(nodeLookup.get(edge.target));
    if (!point || Math.abs(point.x - targetX) > SHARED_TRUNK_TOLERANCE_X) continue;
    anchorY = pickCloserAnchorY(anchorY, point.y, sourceY, targetY);
  }
  return anchorY;
}

export function resolveEdgeLabelPosition({ sourceX, targetX, targetY, defaultLabelX, defaultLabelY, anchorY }) {
  if (anchorY === null || anchorY === undefined || targetX - sourceX < MIN_TRUNK_DX) {
    return { x: defaultLabelX, y: defaultLabelY };
  }
  return { x: (sourceX + targetX) / 2, y: (anchorY + targetY) / 2 };
}
