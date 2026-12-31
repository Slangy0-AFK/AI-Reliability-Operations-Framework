// PromptGate combined-test driver: runs the REAL admission.ts from the local
// mathmesh-governor checkout against an in-memory stand-in for the hosted
// service object (entities + ledgers). The gate code is Doug's, unmodified.
const SHARED = process.env.PG_SHARED;
const { admitRequest } = await import(SHARED + '/admission.ts');

function entityStore(seed = []) {
  const rows = [...seed];
  return {
    _rows: rows,
    async filter(criteria = {}, _sort, limit) {
      const out = rows.filter(r => Object.entries(criteria).every(([k, v]) => r[k] === v));
      return limit ? out.slice(0, limit) : out;
    },
    async create(data) { const row = { id: 'row-' + (rows.length + 1), created_date: new Date().toISOString(), ...data }; rows.push(row); return row; },
    async update(id, data) { const row = rows.find(r => r.id === id); if (row) Object.assign(row, data); return row; },
    async get(id) { return rows.find(r => r.id === id); },
    async list(_sort, limit) { return limit ? rows.slice(-limit) : [...rows]; },
  };
}

function makeSvc(policyRow) {
  const stores = {
    HarnessControl: entityStore([policyRow]),
    AgentIdentity: entityStore([{ id: 'agent-1', agent_id: 'test-agent', status: 'active', active: true, role: 'writer' }]),
    AdmissionTicket: entityStore(),
    AuditLog: entityStore(),
    TokenSpend: entityStore(),
    EgressAllowlist: entityStore(),
  };
  return {
    entities: new Proxy(stores, { get: (t, k) => t[k] ?? (t[k] = entityStore()) }),
    tokenLedger: { windowSpend: async () => 0 },
    admissionLedger: { recent: async (agentId) => stores.AdmissionTicket._rows.filter(r => r.agent_id === agentId) },
    auditLedger: { withAppendLock: async (fn) => fn(stores.AuditLog) },
  };
}

const basePolicy = {
  singleton_key: 'GLOBAL', kill_all: false, kill_all_reason: '',
  require_agent_key: false, max_runs_per_window: 20, window_seconds: 60,
  max_tokens_per_window: 40000, token_window_seconds: 3600,
  max_tokens_per_request: 6000, enforce_token_budget: true,
};

const out = {};
try {
  const okSvc = makeSvc(basePolicy);
  out.allowed_case = await admitRequest(okSvc, { agentId: 'test-agent', action: 'Write_Database_Record' });
} catch (e) { out.allowed_case = { error: String(e && e.message || e) }; }
try {
  const killSvc = makeSvc({ ...basePolicy, kill_all: true, kill_all_reason: 'combined test stop' });
  out.killall_case = await admitRequest(killSvc, { agentId: 'test-agent', action: 'Write_Database_Record' });
} catch (e) { out.killall_case = { error: String(e && e.message || e) }; }
console.log(JSON.stringify(out));
