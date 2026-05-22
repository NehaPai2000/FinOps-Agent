# Azure FinOps Agent

An Azure cost intelligence agent that scans subscriptions/resource groups, fetches monthly resource-level costs, allocates spend by tags/business owner, detects anomalies, and uses Azure OpenAI/OpenAI-compatible LLMs to generate cost optimisation recommendations.

## Features

- Cross-subscription Azure inventory using Azure Resource Graph
- Monthly and daily cost reports using Azure Cost Management Query API
- Resource-level cost allocation based on configurable tag rules
- Built-in `UCP_TagName` parsing for Cliq / Croma / TDL billing ownership
- Cost anomaly detection using rolling baseline and z-score logic
- Azure Advisor cost recommendation integration
- True start/end month range reporting
- Month-over-month cost comparison with trend and owner analysis
- Next-month cost forecasting
- LLM-generated optimisation summaries and RCA-style explanations
- FastAPI backend
- Streamlit dashboard with charts, downloadable CSVs, and report generation
- Docker Compose for local development
- GitHub Actions CI workflow

## Architecture

```text
Streamlit UI
   ↓
FastAPI backend
   ↓
Azure Identity
   ↓
Resource Graph ── inventory
Cost Management ─ monthly/daily cost
Advisor ───────── cost recommendations
Azure Monitor ─── optional metrics extension point
   ↓
Tag allocator + anomaly detector + LLM recommender
   ↓
Cost report, charts, recommendations
```

## Quick start

### 1. Create virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
```

For local testing with Azure CLI login:

```bash
az login
az account set --subscription "<subscription-id-or-name>"
```

Required Azure permissions:

- Reader on target subscriptions/resource groups
- Cost Management Reader or Billing Reader depending on scope
- Advisor Reader for recommendations

### 3. Run backend

```bash
uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000
```

### 4. Run UI

```bash
streamlit run ui/streamlit_app.py
```

Open Streamlit and enter subscription IDs/resource groups.

The UI also lets you select a true start/end month range, compare owners and services across the range, and view an automated next-month forecast.

## Billing/tag allocation

The allocation rules live in:

```text
config/tag_allocation_rules.yaml
```

Current logic derives owner from the `UCP_TagName` tag.

Expected tag format:

```text
UCP--<pillar>--<owner-segment>--<workload>
```

Examples:

```text
UCP--Compute--Cliq--Catalog
UCP--Compute--Croma--Inventory
UCP--Storage--Platform--Pricing
```

Owner mapping from the third segment:

- `Cliq` → `Cliq`
- `Croma` → `Croma`
- `Platform` → `TDL`
- anything else / missing tag → `Unallocated`

Config example:

```yaml
default_owner: "Unallocated"

ucp_tag_name:
  tag_key: "UCP_TagName"
  delimiter: "--"
  owner_segment_index: 2
  owner_map:
    cliq: "Cliq"
    croma: "Croma"
    platform: "TDL"
```

## API examples

### Generate monthly report

```bash
curl -X POST http://localhost:8000/api/reports/monthly \
  -H 'Content-Type: application/json' \
  -d '{
    "subscription_ids": ["<subscription-id>"],
    "resource_groups": [],
    "start_month": "2026-02",
    "end_month": "2026-04",
    "include_llm": true
  }'
```

### Health

```bash
curl http://localhost:8000/health
```

## Notes

- Azure Cost Management data can have latency.
- Cost APIs often require subscription scope or billing scope access.
- Resource-level cost is grouped by `ResourceId`; some shared/marketplace charges may not map cleanly to a resource.
- The LLM does not delete/resize resources. It only recommends actions.
