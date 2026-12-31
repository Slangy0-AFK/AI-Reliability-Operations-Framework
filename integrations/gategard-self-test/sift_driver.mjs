// SIFT-AI-SANDBOX-LOCK real-code driver (files staged by self_test.py into work/sift).
import { convertToAllBases } from './work/sift/baseEngine.js';
import { analyzeAccessGraph } from './work/sift/graphIntegrity.js';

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
  no_path_status: noPath.status,
}));
