import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { targetHandlePoint, findSharedTrunkAnchorY, resolveEdgeLabelPosition } from './context-graph-edge-layout.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));

function makeNode(id, x, y, { measured = true, height = 110 } = {}) {
  if (!measured) return { id, position: { x, y } };
  return {
    id,
    position: { x, y },
    measured: { width: 240, height },
    internals: {
      positionAbsolute: { x, y },
      handleBounds: {
        target: [{ x: 0, y: height / 2 - 3, width: 6, height: 6, position: 'left' }],
      },
    },
  };
}

test('targetHandlePoint reads measured handle bounds and falls back to layout bounds when unmeasured', () => {
  assert.deepEqual(targetHandlePoint(makeNode('n1', 315, 200)), { x: 315, y: 255 });
  assert.deepEqual(targetHandlePoint(makeNode('n2', 315, 200, { measured: false })), { x: 315, y: 255 });
  assert.equal(targetHandlePoint(null), null);
});

test('multi-branch retries anchor each label to its own exclusive trunk segment', () => {
  const nodes = [
    makeNode('root', 0, 105),
    makeNode('u1', 315, 60),
    makeNode('u2', 315, 325),
    makeNode('u3', 315, 590),
  ];
  const nodeLookup = new Map(nodes.map(n => [n.id, n]));
  const edges = [
    { id: 'e1', source: 'root', target: 'u1' },
    { id: 'e2', source: 'root', target: 'u2' },
    { id: 'e3', source: 'root', target: 'u3' },
  ];

  // Middle retry (u2): no sibling between sourceY=160 and targetY=380 -> keeps default midpoint 270
  const anchor2 = findSharedTrunkAnchorY({
    id: 'e2', source: 'root', sourceX: 240, sourceY: 160, targetX: 315, targetY: 380, edges, nodeLookup,
  });
  assert.equal(anchor2, null);
  assert.deepEqual(
    resolveEdgeLabelPosition({ sourceX: 240, targetX: 315, targetY: 380, defaultLabelX: 277.5, defaultLabelY: 270, anchorY: anchor2 }),
    { x: 277.5, y: 270 },
  );

  // Bottom retry (u3): anchored to u2's target handle (380) -> midpoint between 380 and 645 is 512.5
  const anchor3 = findSharedTrunkAnchorY({
    id: 'e3', source: 'root', sourceX: 240, sourceY: 160, targetX: 315, targetY: 645, edges, nodeLookup,
  });
  assert.equal(anchor3, 380);
  assert.deepEqual(
    resolveEdgeLabelPosition({ sourceX: 240, targetX: 315, targetY: 645, defaultLabelX: 277.5, defaultLabelY: 402.5, anchorY: anchor3 }),
    { x: 277.5, y: 512.5 },
  );
});

test('upward and downward fan-outs keep every label separated and ignore hidden or other-column siblings', () => {
  const nodes = [
    makeNode('src', 0, 495),
    makeNode('up2', 315, 130),
    makeNode('up1', 315, 275),
    makeNode('down1', 315, 620),
    makeNode('down2', 315, 765),
    makeNode('far', 640, 690),
    makeNode('hidden', 315, 690),
  ];
  const nodeLookup = new Map(nodes.map(n => [n.id, n]));
  const edges = [
    { id: 'eu2', source: 'src', target: 'up2' },
    { id: 'eu1', source: 'src', target: 'up1' },
    { id: 'ed1', source: 'src', target: 'down1' },
    { id: 'ed2', source: 'src', target: 'down2' },
    { id: 'efar', source: 'src', target: 'far' },
    { id: 'ehid', source: 'src', target: 'hidden', hidden: true },
  ];

  // Upward outer branch (up2 at y=185) anchors to up1 (y=330)
  const upAnchor = findSharedTrunkAnchorY({
    id: 'eu2', source: 'src', sourceX: 240, sourceY: 550, targetX: 315, targetY: 185, edges, nodeLookup,
  });
  assert.equal(upAnchor, 330);
  assert.deepEqual(
    resolveEdgeLabelPosition({ sourceX: 240, targetX: 315, targetY: 185, defaultLabelX: 277.5, defaultLabelY: 367.5, anchorY: upAnchor }),
    { x: 277.5, y: 257.5 },
  );

  // Downward outer branch (down2 at y=820) anchors to down1 (y=675), ignoring far-column and hidden siblings
  const downAnchor = findSharedTrunkAnchorY({
    id: 'ed2', source: 'src', sourceX: 240, sourceY: 550, targetX: 315, targetY: 820, edges, nodeLookup,
  });
  assert.equal(downAnchor, 675);
  assert.deepEqual(
    resolveEdgeLabelPosition({ sourceX: 240, targetX: 315, targetY: 820, defaultLabelX: 277.5, defaultLabelY: 685, anchorY: downAnchor }),
    { x: 277.5, y: 747.5 },
  );
});

test('backward dragged edges fall back to default smoothstep label coordinates', () => {
  const nodeLookup = new Map([['u2', makeNode('u2', 100, 200)]]);
  const edges = [{ id: 'e2', source: 'root', target: 'u2' }, { id: 'e3', source: 'root', target: 'u3' }];
  const anchor = findSharedTrunkAnchorY({
    id: 'e3', source: 'root', sourceX: 240, sourceY: 160, targetX: 100, targetY: 380, edges, nodeLookup,
  });
  assert.equal(anchor, null);
  assert.deepEqual(
    resolveEdgeLabelPosition({ sourceX: 240, targetX: 100, targetY: 380, defaultLabelX: 170, defaultLabelY: 270, anchorY: 255 }),
    { x: 170, y: 270 },
  );
});

test('ContextEdge renders labels via EdgeLabelRenderer above SVG edge paths', () => {
  const edgeSource = fs.readFileSync(path.join(HERE, 'context-graph-edge.jsx'), 'utf8');
  const graphSource = fs.readFileSync(path.join(HERE, 'context-graph.jsx'), 'utf8');
  assert.match(edgeSource, /EdgeLabelRenderer/);
  assert.match(edgeSource, /wbc-graph-edge-label/);
  assert.doesNotMatch(edgeSource, /<BaseEdge[\s\S]*?\blabel=/);
  assert.match(graphSource, /edgeTypes=\{contextEdgeTypes\}/);
  assert.match(graphSource, /type:\s*'context'/);
});
