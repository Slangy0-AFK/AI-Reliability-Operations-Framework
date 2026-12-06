# Integration guide and status

## Registering an adapter

An adapter is an ordinary object owned by the integrator. Register it explicitly; the framework does not import arbitrary packages or execute plugins.

```python
from ai_reliability.registry import AdapterRegistry

registry = AdapterRegistry()
registry.register("company.search", CompanySearchClient())
search = registry.get("company.search")
```

Use explicit contracts and capability checks in adapter code. Convert source records to dictionaries with provenance, then pass them through `RecordValidator`. Keep network retries, credentials, rate limits, privacy, and authorization in the adapter or host application. The registry is not a security sandbox.

## Available local readers

- `CSVConnector.read(path)` reads a UTF-8 CSV into row dictionaries.
- `JSONConnector.read(path)` reads a JSON object or list of objects; other shapes raise `ValueError`.
- `RecordValidator` supports required fields, Python-type checks, uniqueness/conflicting records by key, and timestamp freshness. Invalid records and reasons are returned in `ValidationReport.quarantined` and `.issues`.

## Related project adapters

These integration points are intentionally optional and no source code is copied:

| Project | Intended seam | Status |
|---|---|---|
| `Slangy0-AFK/zeta-scaling-toolkit` | Context efficiency/scaling measurement adapter | Pending capability/API verification |
| `Slangy0-AFK/Recall-` | Retrieval, adapter, governor, or orchestration adapter | Pending capability/API verification |
| `Slangy0-AFK/Self-Sustaining-energy-` | Measured energy/infrastructure usage adapter | Pending capability/API verification |

No compatibility or production readiness is claimed. A contributor should inspect each public API, write a narrow optional adapter, and test it against the standalone core.

## Mathematical research review

The repositories were reviewed from their public README/evidence pages on 2026-12-06. These are repository-authored claims, not independently reproduced results:

- **Zeta Scaling Toolkit** documents bounded-temperature cosine attention, grouped-query attention, a warmup/cosine/floor learning-rate scheduler, coordinate transforms, initialization helpers, and bounded sink+window KV caching. Its README calls the toolkit experimental and limits claims to specific model/configuration runs. It reports scheduler-only improvements on its small matched-seed char-LM setup; attention-only was worse at reported horizons. Its own documentation separates 100K stream-processing/checkpoint results from retrieval, reporting 0/8 and short retrieval misses, and warns that causation is unestablished. It also labels the historic 200K throughput result as not a governed retrieval result. Evidence: [Zeta README at e2c0a01](https://github.com/Slangy0-AFK/zeta-scaling-toolkit/blob/e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c/README.md) and [evidence checklist](https://github.com/Slangy0-AFK/zeta-scaling-toolkit/blob/e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c/ZETA_RESEARCH_EVIDENCE_CHECKLIST.md).
- **Recall-** currently describes itself as a retrieval research/evaluation framework built on Zeta; its README provides no distinct equations, assumptions, tests, or results. No method is justified for adaptation from that page alone. Evidence: [Recall README](https://github.com/Slangy0-AFK/Recall-/blob/main/README.md).
- **Self-Sustaining Energy** describes site-specific assessment, hourly dispatch, annual/hourly renewable matching, and level-based microgrid pathways. Its financial guide requires a common analysis basis, sourced/vendor/estimated assumptions, sensitivity cases, and no double-counted benefits. Facility and renewable/storage guides require metered and time-aligned site data, units, provenance, uncertainty, and separate annual/hourly and outage analysis. Its example dispatch uses synthetic solar data; the guide rejects using it for site conclusions without replacement and review. It is an engineering workflow, not an independently validated pricing, sizing, or performance model. Evidence: [project guide](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/blob/c21cd55ca67bca0a9f84ca40750dc5b5a638f38f/README-PROJECT.md), [facility assessment](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/blob/main/docs/02-facility-assessment.md), [renewable generation](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/blob/main/docs/04-renewable-generation.md), [energy storage](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/blob/main/docs/05-energy-storage.md), [controls](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/blob/main/docs/07-controls-automation.md), and [financial model](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/blob/main/docs/11-financial-model.md).

**Adaptation decision:** no research algorithm has been copied or enabled. The core instead adopts the general evidence discipline (explicit units, source, uncertainty, time, and bounded claims) as common measurement metadata; cost comparisons require caller-supplied rates and measured quantities. This is not an hourly energy dispatch, financial NPV, or facility adequacy implementation. The cosine scheduler is mathematically a standard training schedule but has no corresponding training responsibility in this operations library. Attention, long-context caching/retrieval, energy dispatch/sizing, and any Recall method are not safe to import as reliability claims here without independent, domain-appropriate validation. No historical experiment was rerun.

This review covers the repositories' top-level README pages, the cited Zeta evidence checklist, the Self-Sustaining Energy project guide, and relevant facility, renewable, storage, controls, and financial guides linked above. It does not constitute a source-code audit or independent replication.

## Other pending sources

Database, API, document, and event-stream integrations are not shipped. The core's adapter registry and validation report are the extension seams; operators need not install external projects to use local framework modules.
