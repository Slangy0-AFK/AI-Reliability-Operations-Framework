// SIFT-AI-SANDBOX-LOCK real-code driver: base math engine + access-graph integrity.
import { convertToAllBases } from './vendor/SIFT/src/math/baseEngine.js';
import { analyzeAccessGraph } from './vendor/SIFT/src/security/graphIntegrity.js';

const conv = convertToAllBases('314.16', 10);
const graph = {
  nodes: ['agent', 'tool-a', 'tool-b', 'vault'],
  edges: [
    { id: 'e1', from: 'agent', to: 'tool-a' },
    { id: 'e2', from: 'tool-a', to: 'vault' },
    { id: 'e3', from: 'agent', to: 'tool-b' },
    { id: 'e4', from: 'tool-b', to: 'vault' },
    { id: 'e5', from: 'agent', to: 'vault' },
  ],
  source: 'agent', target: 'vault',
};
const analysis = analyzeAccessGraph(graph);
const noPath = analyzeAccessGraph({
  nodes: ['agent', 'vault'], edges: [], source: 'agent', target: 'vault',
});
console.log(JSON.stringify({
  rational: conv.rational,
  bases: conv.conversions.map((c) => c.base),
  graph_status: analysis.status,
  graph_keys: Object.keys(analysis),
  no_path_status: noPath.status,
}));
