from typing import Any, Dict, List
from openai import AzureOpenAI, OpenAI
from backend.app.core.config import Settings


class LLMService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def generate_summary(self, report_context: Dict[str, Any]) -> str | None:
        provider = (self.settings.llm_provider or 'disabled').lower()
        if provider == 'disabled':
            return None
        prompt = self._build_prompt(report_context)
        try:
            if provider == 'azure_openai':
                if not all([self.settings.azure_openai_endpoint, self.settings.azure_openai_api_key, self.settings.azure_openai_deployment]):
                    return 'LLM summary skipped: Azure OpenAI settings are incomplete.'
                client = AzureOpenAI(
                    azure_endpoint=self.settings.azure_openai_endpoint,
                    api_key=self.settings.azure_openai_api_key,
                    api_version=self.settings.azure_openai_api_version,
                )
                model = self.settings.azure_openai_deployment
            else:
                if not self.settings.openai_api_key:
                    return 'LLM summary skipped: OPENAI_API_KEY is not configured.'
                client = OpenAI(api_key=self.settings.openai_api_key)
                model = self.settings.openai_model

            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        'role': 'system',
                        'content': (
                            'You are a senior Azure FinOps engineer with deep expertise in cost optimisation. '
                            'Your job is to give highly specific, actionable cost-saving recommendations grounded in the actual data provided. '
                            'Always cite resource names, types, or service names from the data. '
                            'Prioritise recommendations by estimated savings potential. '
                            'Never recommend deleting resources without explicit risk notes. '
                            'Format your output clearly with headers and bullet points.'
                        ),
                    },
                    {'role': 'user', 'content': prompt},
                ],
                temperature=0.2,
                max_tokens=2000,
            )
            return resp.choices[0].message.content
        except Exception as exc:
            return f'LLM summary failed: {exc}'

    @staticmethod
    def _build_prompt(ctx: Dict[str, Any]) -> str:
        top_resources = ctx.get('top_resources', [])[:20]
        by_resource_type = ctx.get('by_resource_type', [])[:15]
        rule_recs = ctx.get('rule_recommendations', [])[:20]
        advisor_recs = ctx.get('advisor_recommendations', [])[:10]
        anomalies = ctx.get('anomalies', [])[:10]
        comparison = ctx.get('comparison') or {}

        # Summarise resource types from data
        rt_summary = '\n'.join(
            f"  - {r['name']}: {r['cost']:,.2f} {ctx.get('currency', '')}"
            for r in by_resource_type if r.get('name') and r.get('cost', 0) > 0
        ) or '  (no resource type breakdown available)'

        # Top 10 resources list
        resources_summary = '\n'.join(
            f"  - {r.get('resource_name')} | type: {r.get('resource_type', 'unknown')} | owner: {r.get('owner')} | cost: {r.get('total_cost', 0):,.2f} {ctx.get('currency', '')}"
            for r in top_resources
        ) or '  (no resource data)'

        # Rule-based findings
        agent_findings = '\n'.join(
            f"  [{r.get('priority')}] {r.get('title')} — savings est. {r.get('estimated_savings_pct') or '?'}% | {r.get('action', '')[:120]}"
            for r in rule_recs
        ) or '  (none)'

        return f"""You are reviewing an Azure cost report for a cloud platform team. Analyse the data below and produce a structured, specific, and actionable FinOps report.

=== REPORT SCOPE ===
Period: {ctx.get('start_month') or ctx.get('month')} to {ctx.get('end_month') or ctx.get('month')}
Total cost: {ctx.get('total_cost'):,.2f} {ctx.get('currency', '')}
Cost by owner: {ctx.get('by_owner')}
Cost by service: {ctx.get('by_service', [])[:10]}

=== RESOURCE TYPE BREAKDOWN ===
{rt_summary}

=== TOP 20 RESOURCES BY COST ===
{resources_summary}

=== ANOMALIES ===
{anomalies or 'None detected'}

=== RULE-BASED AGENT FINDINGS ===
{agent_findings}

=== AZURE ADVISOR RECOMMENDATIONS ===
{advisor_recs or 'None available'}

=== TREND & FORECAST ===
Month-over-month delta: {(comparison.get('delta_vs_previous_month') or {}).get('absolute_change', 'N/A')} {ctx.get('currency', '')}
Forecast next month: {(comparison.get('forecast_next_month') or {}).get('predicted_total_cost', 'N/A')} {ctx.get('currency', '')}
Automated analysis: {(comparison.get('analysis') or [])}

=== YOUR TASK ===
Produce a FinOps recommendation report with the following sections:

## 1. Executive Summary
One paragraph. State total spend, biggest cost driver, whether spend is trending up/down, and forecast concern.

## 2. Top Cost Drivers
List the top 3-5 services/resource types by spend and explain why each is high.

## 3. Specific Optimisation Recommendations
For each high-cost or inefficient resource TYPE found in this report, give concrete recommendations. Use this framework:

**[Resource Type] — Recommendation Title**
- Resource(s) affected: (name from the data above)
- Current estimated cost impact: (reference the data)
- Recommended action: (exact steps, Azure CLI commands, or Portal paths)
- Estimated savings: (%)
- Effort: Low / Medium / High
- Risk: (what to validate before acting)

Cover at least these where relevant:
- Spot VMs / Spot node pools for AKS: which workloads are candidates
- Reserved Instances or Savings Plans: commit vs PAYG analysis
- Right-sizing: which VMs/containers/databases appear over-provisioned
- Idle or unattached resources: disks, public IPs, load balancers
- Storage lifecycle policies: tiering, archiving, snapshot cleanup
- Log Analytics: verbose tables, retention, commitment tier
- SQL / Redis: serverless, elastic pools, tier downgrades
- Container Apps / AKS pod sizing: minReplicas=0, requests/limits

## 4. Owner-Level Actions
Per billing owner in the data, list one or two priority actions they should take.

## 5. Immediate Next Actions (prioritised)
Numbered list of the top 5 actions ranked by savings potential × implementation ease.
"""
