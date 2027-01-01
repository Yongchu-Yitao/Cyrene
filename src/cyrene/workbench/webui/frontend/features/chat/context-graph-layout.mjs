import ELK from 'elkjs/lib/elk-api.js';

const ELK_IDLE_TERMINATE_MS = 15000;
let engine = null;
let idleTimer = 0;
let activeLayouts = 0;

function scheduleIdleTerminate() {
  if (idleTimer) clearTimeout(idleTimer);
  if (activeLayouts > 0 || !engine) return;
  idleTimer = setTimeout(() => {
    idleTimer = 0;
    if (activeLayouts > 0 || !engine) return;
    const current = engine;
    engine = null;
    try {
      if (typeof current.terminateWorker === 'function') current.terminateWorker();
    } catch (_) {}
  }, ELK_IDLE_TERMINATE_MS);
}

export async function layoutContextGraph(nodes, edges) {
  if (idleTimer) {
    clearTimeout(idleTimer);
    idleTimer = 0;
  }
  if (!engine) engine = new ELK({ workerFactory: () => new Worker(new URL('../elk-worker.min.js', import.meta.url)) });
  activeLayouts += 1;
  try {
    const result = await engine.layout({ id: 'root', layoutOptions: {
      'elk.algorithm': 'layered', 'elk.direction': 'RIGHT',
      'elk.spacing.nodeNode': '35', 'elk.layered.spacing.nodeNodeBetweenLayers': '75',
      'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
    }, children: nodes.map(n => ({ id: n.id, width: 240, height: 110 })),
    edges: edges.map(e => ({ id: e.id, sources: [e.source], targets: [e.target] })) });
    return Object.fromEntries(result.children.map(n => [n.id, { x: n.x, y: n.y }]));
  } finally {
    activeLayouts = Math.max(0, activeLayouts - 1);
    scheduleIdleTerminate();
  }
}
