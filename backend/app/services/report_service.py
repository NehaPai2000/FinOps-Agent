from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd
from dateutil.relativedelta import relativedelta
from backend.app.core.config import get_settings
from backend.app.models.report_models import ComparisonSummary, CostDelta, ForecastSummary, MonthlyReportRequest, MonthlyReportResponse, MonthlyTrendPoint, NamedCostDelta, NamedMonthlyCostPoint, Recommendation, ResourceCostRow
from backend.app.services.resource_graph_service import ResourceGraphService
from backend.app.services.cost_management_service import CostManagementService
from backend.app.services.tag_allocator import TagAllocator
from backend.app.services.anomaly_service import AnomalyService
from backend.app.services.advisor_service import AdvisorService
from backend.app.services.llm_service import LLMService


class ReportService:
    def __init__(self):
        self.settings = get_settings()
        self.resource_graph = ResourceGraphService()
        self.cost = CostManagementService()
        self.allocator = TagAllocator(self.settings.tag_rules_path)
        self.anomaly = AnomalyService(self.settings.anomaly_z_threshold, self.settings.anomaly_min_days)
        self.advisor = AdvisorService()
        self.llm = LLMService(self.settings)

    def generate_monthly_report(self, req: MonthlyReportRequest) -> MonthlyReportResponse:
        inventory = self.resource_graph.list_resources(req.subscription_ids, req.resource_groups)
        months = self._month_range(req.start_month, req.end_month)
        month_rows = {
            month: self._load_month_rows(req.subscription_ids, req.resource_groups, month, inventory)
            for month in months
        }
        resource_rows = self._combine_rows_across_months([month_rows[month] for month in months])
        daily_df = self._load_daily_range(req.subscription_ids, months)
        anomalies = self.anomaly.detect(daily_df)
        advisor_recs: List[Recommendation] = []
        system_messages: List[str] = []
        if req.include_advisor:
            try:
                advisor_recs = self.advisor.list_cost_recommendations(req.subscription_ids)
            except Exception as exc:
                system_messages.append(f'Azure Advisor recommendations skipped: {exc}')
        agent_recs = self._rule_recommendations(resource_rows)
        recommendations = advisor_recs + agent_recs

        total_cost = round(sum(r.total_cost for r in resource_rows), 4)
        currency = next((r.currency for r in resource_rows if r.currency), '')
        by_owner = self._aggregate(resource_rows, 'owner')
        by_service = self._aggregate(resource_rows, 'service_name')
        comparison = self._build_comparison_summary(month_rows, req.start_month, req.end_month)

        llm_summary = None
        if req.include_llm:
            by_resource_type = self._aggregate(resource_rows, 'resource_type')
            llm_summary = self.llm.generate_summary({
                'month': req.month,
                'start_month': req.start_month,
                'end_month': req.end_month,
                'total_cost': total_cost,
                'currency': currency,
                'by_owner': by_owner,
                'by_service': by_service,
                'by_resource_type': by_resource_type[:15],
                'top_resources': [r.model_dump() for r in sorted(resource_rows, key=lambda x: x.total_cost, reverse=True)[:20]],
                'anomalies': [a.model_dump() for a in anomalies],
                'advisor_recommendations': [r.model_dump() for r in advisor_recs],
                'comparison': comparison.model_dump() if comparison else None,
                'rule_recommendations': [r.model_dump() for r in agent_recs[:20]],
            })
            if system_messages:
                llm_summary = '\n\n'.join(system_messages + ([llm_summary] if llm_summary else []))
        elif system_messages:
            llm_summary = '\n'.join(system_messages)

        return MonthlyReportResponse(
            month=req.month,
            start_month=req.start_month,
            end_month=req.end_month,
            total_cost=total_cost,
            currency=currency,
            by_owner=by_owner,
            by_service=by_service,
            resources=sorted(resource_rows, key=lambda x: x.total_cost, reverse=True),
            anomalies=anomalies,
            recommendations=recommendations,
            comparison=comparison,
            llm_summary=llm_summary,
        )

    def _load_daily_range(self, subscription_ids: List[str], months: List[str]) -> pd.DataFrame:
        frames = [self.cost.query_all_daily(subscription_ids, month) for month in months]
        frames = [frame for frame in frames if not frame.empty]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def _load_month_rows(self, subscription_ids: List[str], resource_groups: List[str], month: str, inventory: Dict[str, Dict]) -> List[ResourceCostRow]:
        monthly_df = self.cost.query_all_monthly(subscription_ids, month)
        rows = self._merge_cost_inventory(monthly_df, inventory, resource_groups)
        if rows:
            return rows

        monthly_by_rg_df = self.cost.query_all_monthly_by_rg(subscription_ids, month)
        rg_owner_map = self._build_rg_owner_map(inventory, self.allocator)
        return self._merge_rg_cost(monthly_by_rg_df, resource_groups, rg_owner_map=rg_owner_map)

    @staticmethod
    def _comparison_months(selected_month: str, compare_months: int) -> List[str]:
        base = datetime.strptime(selected_month, '%Y-%m')
        months = [base - relativedelta(months=offset) for offset in range(compare_months, -1, -1)]
        return [m.strftime('%Y-%m') for m in months]

    @staticmethod
    def _month_range(start_month: str, end_month: str) -> List[str]:
        current = datetime.strptime(start_month, '%Y-%m')
        end = datetime.strptime(end_month, '%Y-%m')
        months: List[str] = []
        while current <= end:
            months.append(current.strftime('%Y-%m'))
            current += relativedelta(months=1)
        return months

    @classmethod
    def _build_comparison_summary(cls, month_rows: Dict[str, List[ResourceCostRow]], start_month: str, end_month: str) -> Optional[ComparisonSummary]:
        if not month_rows:
            return None

        months = sorted(month_rows.keys())
        trend = [
            MonthlyTrendPoint(
                month=month,
                total_cost=round(sum(r.total_cost for r in month_rows[month]), 4),
                currency=next((r.currency for r in month_rows[month] if r.currency), ''),
            )
            for month in months
        ]

        delta_vs_previous_month = None
        if len(trend) >= 2:
            delta_vs_previous_month = cls._cost_delta(trend[-1].total_cost, trend[-2].total_cost)

        current_rows = month_rows[months[-1]]
        previous_rows = month_rows[months[-2]] if len(months) >= 2 else []
        owner_trend = cls._named_trend(month_rows, 'owner')
        current_owners = cls._aggregate_totals(current_rows, 'owner')
        previous_owners = cls._aggregate_totals(previous_rows, 'owner')
        top_owner_movers = cls._top_movers(current_owners, previous_owners)
        current_services = cls._aggregate_totals(current_rows, 'service_name')
        previous_services = cls._aggregate_totals(previous_rows, 'service_name')
        top_service_movers = cls._top_movers(current_services, previous_services)
        forecast_next_month = cls._forecast_next_month(trend)

        analysis = cls._comparison_analysis(trend, top_service_movers, top_owner_movers, forecast_next_month)

        return ComparisonSummary(
            start_month=start_month,
            end_month=end_month,
            lookback_months=max(len(months) - 1, 0),
            total_trend=trend,
            owner_trend=owner_trend,
            delta_vs_previous_month=delta_vs_previous_month,
            forecast_next_month=forecast_next_month,
            top_owner_movers=top_owner_movers,
            top_service_movers=top_service_movers,
            analysis=analysis,
        )

    @staticmethod
    def _combine_rows_across_months(monthly_rows: List[List[ResourceCostRow]]) -> List[ResourceCostRow]:
        combined: Dict[tuple[str, str, str], Dict] = {}
        for rows in monthly_rows:
            for row in rows:
                key = (row.resource_id, row.service_name, row.owner)
                existing = combined.get(key)
                if not existing:
                    combined[key] = row.model_dump()
                    continue
                existing['total_cost'] = round(float(existing.get('total_cost', 0.0)) + row.total_cost, 4)
                existing['currency'] = existing.get('currency') or row.currency
                existing['resource_name'] = existing.get('resource_name') or row.resource_name
                existing['resource_group'] = existing.get('resource_group') or row.resource_group
                existing['subscription_id'] = existing.get('subscription_id') or row.subscription_id
                existing['resource_type'] = existing.get('resource_type') or row.resource_type
                existing['location'] = existing.get('location') or row.location
                existing['tags'] = existing.get('tags') or row.tags
        return [ResourceCostRow(**payload) for payload in combined.values()]

    def _merge_cost_inventory(self, cost_df: pd.DataFrame, inventory: Dict[str, Dict], resource_groups: List[str]) -> List[ResourceCostRow]:
        if cost_df.empty:
            return []
        df = cost_df.copy()
        column_map = {c.lower(): c for c in df.columns}
        cost_col = (
            column_map.get('pretaxcost')
            or column_map.get('cost')
            or column_map.get('totalcost')
            or column_map.get('costinbillingcurrency')
            or column_map.get('costinusd')
            or column_map.get('amortizedcost')
            or next((column_map[k] for k in column_map if 'cost' in k), None)
        )
        resource_col = column_map.get('resourceid') or column_map.get('resource_id')
        service_col = column_map.get('servicename')
        currency_col = column_map.get('currency')
        sub_col = column_map.get('subscriptionid')

        if not cost_col:
            return []

        selected_rgs = {x.lower() for x in resource_groups} if resource_groups else set()
        rows: List[ResourceCostRow] = []
        for _, row in df.iterrows():
            raw_resource_id = str(row.get(resource_col, '') or '').strip()
            resource_key = raw_resource_id.lower()
            inv = inventory.get(resource_key, {}) if resource_key else {}

            rg = str(inv.get('resourceGroup', self._extract_rg(resource_key if resource_key else '')) or '')
            if selected_rgs and rg.lower() not in selected_rgs:
                continue

            service_name = str(row.get(service_col, '') or '')
            subscription_id = str(inv.get('subscriptionId', row.get(sub_col, '')) or '')
            resource_id = raw_resource_id or f'unattributed://{subscription_id or "unknown"}/{service_name or "unknown"}'
            resource_name = inv.get('name', resource_id.split('/')[-1] if raw_resource_id else 'Unattributed charges')
            tags = inv.get('tags') or {}
            owner = self.allocator.allocate_owner(tags)
            rows.append(ResourceCostRow(
                resource_id=resource_id,
                resource_name=resource_name,
                resource_group=rg,
                subscription_id=subscription_id,
                resource_type=inv.get('type', ''),
                location=inv.get('location', ''),
                service_name=service_name,
                currency=str(row.get(currency_col, '') or ''),
                total_cost=float(row.get(cost_col, 0.0) or 0.0),
                owner=owner,
                tags=tags,
            ))
        return rows

    @staticmethod
    def _extract_rg(resource_id: str) -> str:
        parts = resource_id.split('/')
        try:
            return parts[parts.index('resourceGroups') + 1]
        except ValueError:
            try:
                return parts[parts.index('resourcegroups') + 1]
            except Exception:
                return ''

    @staticmethod
    def _aggregate(rows: List[ResourceCostRow], field: str):
        totals: Dict[str, float] = {}
        for r in rows:
            key = getattr(r, field) or 'Unknown'
            totals[key] = totals.get(key, 0.0) + r.total_cost
        return [{'name': k, 'cost': round(v, 4)} for k, v in sorted(totals.items(), key=lambda x: x[1], reverse=True)]

    @staticmethod
    def _aggregate_totals(rows: List[ResourceCostRow], field: str) -> Dict[str, float]:
        totals: Dict[str, float] = {}
        for r in rows:
            key = (getattr(r, field) or 'Unknown').strip() or 'Unknown'
            totals[key] = totals.get(key, 0.0) + r.total_cost
        return {k: round(v, 4) for k, v in totals.items()}

    @classmethod
    def _named_trend(cls, month_rows: Dict[str, List[ResourceCostRow]], field: str, top_n: int = 8) -> List[NamedMonthlyCostPoint]:
        overall: Dict[str, float] = {}
        per_month: Dict[str, Dict[str, float]] = {}
        for month, rows in month_rows.items():
            totals = cls._aggregate_totals(rows, field)
            per_month[month] = totals
            for name, cost in totals.items():
                overall[name] = overall.get(name, 0.0) + cost

        top_names = [name for name, _ in sorted(overall.items(), key=lambda item: item[1], reverse=True)[:top_n]]
        trend_points: List[NamedMonthlyCostPoint] = []
        for month in sorted(month_rows.keys()):
            month_totals = per_month.get(month, {})
            for name in top_names:
                trend_points.append(NamedMonthlyCostPoint(month=month, name=name, cost=round(month_totals.get(name, 0.0), 4)))
        return trend_points

    @staticmethod
    def _cost_delta(current: float, previous: float) -> CostDelta:
        absolute_change = round(current - previous, 4)
        percent_change = None if previous == 0 else round((absolute_change / previous) * 100, 2)
        return CostDelta(
            current=round(current, 4),
            previous=round(previous, 4),
            absolute_change=absolute_change,
            percent_change=percent_change,
        )

    @classmethod
    def _top_movers(cls, current_totals: Dict[str, float], previous_totals: Dict[str, float], limit: int = 8) -> List[NamedCostDelta]:
        movers: List[NamedCostDelta] = []
        for name in set(current_totals) | set(previous_totals):
            current = round(current_totals.get(name, 0.0), 4)
            previous = round(previous_totals.get(name, 0.0), 4)
            if current == 0 and previous == 0:
                continue
            delta = cls._cost_delta(current, previous)
            movers.append(NamedCostDelta(
                name=name,
                current_cost=current,
                previous_cost=previous,
                absolute_change=delta.absolute_change,
                percent_change=delta.percent_change,
            ))
        movers.sort(key=lambda x: (abs(x.absolute_change), x.current_cost), reverse=True)
        return movers[:limit]

    @staticmethod
    def _forecast_next_month(trend: List[MonthlyTrendPoint]) -> Optional[ForecastSummary]:
        if not trend:
            return None

        latest_month = datetime.strptime(trend[-1].month, '%Y-%m')
        forecast_month = (latest_month + relativedelta(months=1)).strftime('%Y-%m')
        values = [point.total_cost for point in trend]
        recent_values = values[-3:]
        recent_average = round(sum(recent_values) / len(recent_values), 4)

        if len(values) == 1:
            predicted_total_cost = round(values[-1], 4)
            trend_slope = 0.0
            basis = 'single_month_repeat'
            note = 'Only one month of history is available, so the latest month is repeated.'
        else:
            x_values = list(range(len(values)))
            x_mean = sum(x_values) / len(x_values)
            y_mean = sum(values) / len(values)
            denominator = sum((x - x_mean) ** 2 for x in x_values)
            slope = 0.0 if denominator == 0 else sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, values)) / denominator
            intercept = y_mean - slope * x_mean
            predicted_total_cost = round(max(intercept + slope * len(values), 0.0), 4)
            trend_slope = round(slope, 4)
            basis = 'linear_trend'
            note = 'Forecast uses a simple linear trend over the selected month range.'

        latest_total = values[-1]
        return ForecastSummary(
            forecast_month=forecast_month,
            predicted_total_cost=predicted_total_cost,
            basis=basis,
            recent_average=recent_average,
            trend_slope=trend_slope,
            delta_vs_latest=ReportService._cost_delta(predicted_total_cost, latest_total),
            note=note,
        )

    @staticmethod
    def _comparison_analysis(trend: List[MonthlyTrendPoint], movers: List[NamedCostDelta], owner_movers: List[NamedCostDelta], forecast: Optional[ForecastSummary]) -> List[str]:
        if not trend:
            return ['No comparison data available.']

        analysis: List[str] = []
        current = trend[-1]
        if len(trend) == 1:
            analysis.append(f'{current.month} total cost is {current.total_cost:,.2f}. Add previous months to enable trend comparison.')
            return analysis

        previous = trend[-2]
        delta = current.total_cost - previous.total_cost
        if previous.total_cost == 0:
            if current.total_cost > 0:
                analysis.append(f'Cost appeared in {current.month} after no visible spend in {previous.month}.')
            else:
                analysis.append(f'No visible cost was returned for either {previous.month} or {current.month}.')
        else:
            direction = 'up' if delta > 0 else 'down' if delta < 0 else 'flat'
            analysis.append(
                f'Total cost is {direction} by {abs(delta):,.2f} ({abs(delta / previous.total_cost) * 100:,.2f}%) versus {previous.month}.'
            )

        non_zero_months = [point for point in trend if point.total_cost > 0]
        if len(non_zero_months) >= 2:
            span_delta = non_zero_months[-1].total_cost - non_zero_months[0].total_cost
            span_direction = 'increased' if span_delta > 0 else 'decreased' if span_delta < 0 else 'stayed flat'
            analysis.append(
                f'Across the {len(trend)}-month view, cost has {span_direction} by {abs(span_delta):,.2f} from {trend[0].month} to {trend[-1].month}.'
            )

        increases = [m for m in movers if m.absolute_change > 0]
        decreases = [m for m in movers if m.absolute_change < 0]
        if increases:
            top_increase = increases[0]
            analysis.append(f'Largest service increase: {top_increase.name} (+{top_increase.absolute_change:,.2f}).')
        if decreases:
            top_decrease = decreases[0]
            analysis.append(f'Largest service decrease: {top_decrease.name} ({top_decrease.absolute_change:,.2f}).')
        if not movers:
            analysis.append('No service-level movement was detected between the latest two months.')

        owner_increases = [m for m in owner_movers if m.absolute_change > 0]
        owner_decreases = [m for m in owner_movers if m.absolute_change < 0]
        if owner_increases:
            top_owner_increase = owner_increases[0]
            analysis.append(f'Largest owner increase: {top_owner_increase.name} (+{top_owner_increase.absolute_change:,.2f}).')
        if owner_decreases:
            top_owner_decrease = owner_decreases[0]
            analysis.append(f'Largest owner decrease: {top_owner_decrease.name} ({top_owner_decrease.absolute_change:,.2f}).')

        if forecast:
            forecast_delta = forecast.delta_vs_latest.absolute_change if forecast.delta_vs_latest else 0.0
            direction = 'higher' if forecast_delta > 0 else 'lower' if forecast_delta < 0 else 'similar'
            analysis.append(
                f'Forecast for {forecast.forecast_month} is {forecast.predicted_total_cost:,.2f}, which is {direction} than the latest month by {abs(forecast_delta):,.2f}.'
            )

        return analysis

    @staticmethod
    def _rule_recommendations(rows: List[ResourceCostRow]) -> List[Recommendation]:
        recs: List[Recommendation] = []
        for r in rows:
            rt = r.resource_type.lower()
            cost = r.total_cost

            # ── Virtual Machines ────────────────────────────────────────────
            if 'microsoft.compute/virtualmachines' in rt:
                if cost > 0:
                    recs.append(Recommendation(
                        resource_id=r.resource_id,
                        title=f'[VM] Consider Spot or Azure Spot VM for {r.resource_name}',
                        priority='High',
                        action='If this VM runs non-critical or fault-tolerant workloads (CI/CD agents, batch, dev/test), switch to Azure Spot VM for up to 90% savings. Ensure the workload handles eviction gracefully.',
                        estimated_savings_pct=60.0,
                        effort='Medium',
                    ))
                    recs.append(Recommendation(
                        resource_id=r.resource_id,
                        title=f'[VM] Evaluate Reserved Instance or Savings Plan for {r.resource_name}',
                        priority='High',
                        action='If this VM runs 24×7 for predictable workloads, a 1-year Reserved Instance saves ~40% or a 3-year saves ~60% vs pay-as-you-go. Check utilisation before committing.',
                        estimated_savings_pct=40.0,
                        effort='Low',
                    ))
                    recs.append(Recommendation(
                        resource_id=r.resource_id,
                        title=f'[VM] Right-size {r.resource_name} based on CPU/memory utilisation',
                        priority='Medium',
                        action='Review Azure Monitor CPU/memory metrics over 30 days. If average CPU < 20%, downsize by one SKU tier (e.g. Standard_D4s_v3 → Standard_D2s_v3). Use Burst SKUs (Bsv2/Basv2) for spiky workloads.',
                        estimated_savings_pct=30.0,
                        effort='Medium',
                    ))

            # ── VM Scale Sets ────────────────────────────────────────────────
            elif 'microsoft.compute/virtualmachinescalesets' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[VMSS] Enable Spot instances in node pool for {r.resource_name}',
                    priority='High',
                    action='Add a Spot-priority node pool for non-critical workloads. Configure scale-in/out policies and max-surge so evictions do not affect production traffic.',
                    estimated_savings_pct=60.0,
                    effort='Medium',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[VMSS] Review autoscale policy for {r.resource_name}',
                    priority='Medium',
                    action='Ensure VMSS has an autoscale rule based on CPU or custom metrics. Set minimum instances to zero during off-hours if workload allows. Avoid over-provisioning fixed instance counts.',
                    estimated_savings_pct=20.0,
                    effort='Low',
                ))

            # ── AKS ─────────────────────────────────────────────────────────
            elif 'microsoft.containerservice/managedclusters' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[AKS] Add Spot node pool to {r.resource_name}',
                    priority='High',
                    action='Create a dedicated Spot node pool and use node affinity / tolerations to schedule non-critical workloads (batch, CI, dev namespaces) onto it. Saves up to 90% on node compute cost.',
                    estimated_savings_pct=50.0,
                    effort='Medium',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[AKS] Enable cluster autoscaler and review node SKU for {r.resource_name}',
                    priority='High',
                    action='Enable cluster autoscaler with minimum=1 per pool. Review if node SKU matches workload memory profile. Use burstable SKUs for low-traffic node pools.',
                    estimated_savings_pct=25.0,
                    effort='Medium',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[AKS] Set resource requests/limits on all pods in {r.resource_name}',
                    priority='Medium',
                    action='Missing or over-specified CPU/memory requests prevent bin-packing and waste node capacity. Run kubectl resource-capacity or Goldilocks to identify right-sizing targets per pod.',
                    estimated_savings_pct=20.0,
                    effort='Medium',
                ))

            # ── Container Apps ───────────────────────────────────────────────
            elif 'microsoft.app/containerapps' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[ContainerApps] Review min replicas and scale rules for {r.resource_name}',
                    priority='Medium',
                    action='Set minReplicas=0 for non-always-on apps. Define HTTP or custom KEDA scale rules so the app scales to zero overnight and weekends. Validate cold-start time is acceptable.',
                    estimated_savings_pct=40.0,
                    effort='Low',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[ContainerApps] Right-size CPU and memory allocation for {r.resource_name}',
                    priority='Medium',
                    action='Check CPU/memory consumption in Azure Monitor. Reduce over-allocated resources — billing is per vCPU-second and GiB-second. Halve allocation if average utilisation is below 40%.',
                    estimated_savings_pct=30.0,
                    effort='Low',
                ))

            # ── SQL Databases ────────────────────────────────────────────────
            elif 'microsoft.sql/servers/databases' in rt or 'microsoft.sql/managedinstances' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[SQL] Migrate DTU to vCore model and evaluate Serverless for {r.resource_name}',
                    priority='High',
                    action='vCore model unlocks Azure Hybrid Benefit (save ~30% with existing SQL licences) and Serverless tier (auto-pause after idle period). Serverless can save 70%+ on dev/test databases.',
                    estimated_savings_pct=35.0,
                    effort='Medium',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[SQL] Consider Elastic Pool for {r.resource_name}',
                    priority='Medium',
                    action='If you have multiple databases with variable peak usage, an Elastic Pool can cut per-database compute cost significantly by sharing resources.',
                    estimated_savings_pct=25.0,
                    effort='Medium',
                ))

            # ── Redis Cache ──────────────────────────────────────────────────
            elif 'microsoft.cache/redis' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Redis] Right-size or tier-downgrade {r.resource_name}',
                    priority='Medium',
                    action='Check memory usage percentage in Azure Monitor. If consistently below 50%, downgrade one tier (e.g. C2 → C1 or P2 → P1). Also review eviction policy and TTL to reduce unnecessary memory footprint.',
                    estimated_savings_pct=25.0,
                    effort='Low',
                ))

            # ── Managed Disks ────────────────────────────────────────────────
            elif 'microsoft.compute/disks' in rt and cost > 0:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Disk] Check if {r.resource_name} is unattached or can be downsized',
                    priority='High',
                    action='Run: az disk list --query "[?diskState==\'Unattached\']". Unattached Premium SSDs often account for 5-15% of compute spend. Snapshot and delete idle disks. Downgrade Premium SSD to Standard SSD if IOPS requirements allow.',
                    estimated_savings_pct=50.0,
                    effort='Low',
                ))

            # ── Storage Accounts ─────────────────────────────────────────────
            elif 'microsoft.storage/storageaccounts' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Storage] Configure lifecycle management policy for {r.resource_name}',
                    priority='Medium',
                    action='Add a lifecycle policy to move blobs: Hot → Cool after 30 days, Cool → Archive after 90 days. Delete old snapshots and versions. This commonly reduces storage cost by 40-70% without impacting active workloads.',
                    estimated_savings_pct=50.0,
                    effort='Low',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Storage] Review redundancy level for {r.resource_name}',
                    priority='Low',
                    action='Check if GRS/RA-GRS is necessary. Switching from GRS to LRS roughly halves storage costs for workloads with alternative DR strategies.',
                    estimated_savings_pct=30.0,
                    effort='Low',
                ))

            # ── Log Analytics ────────────────────────────────────────────────
            elif 'microsoft.operationalinsights/workspaces' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[LogAnalytics] Audit high-volume tables and retention in {r.resource_name}',
                    priority='High',
                    action='Run: Usage | summarize totalGB=sum(Quantity)/1024 by DataType | sort by totalGB desc. Filter or sample verbose tables (AzureDiagnostics, ContainerLog). Reduce interactive retention below 90 days and archive to Basic tier.',
                    estimated_savings_pct=40.0,
                    effort='Medium',
                ))
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[LogAnalytics] Switch to Commitment Tier if ingestion > 100 GB/day for {r.resource_name}',
                    priority='High',
                    action='Commitment Tiers offer up to 30% discount vs Pay-as-you-go once ingestion exceeds 100 GB/day. Review current ingestion and tier accordingly.',
                    estimated_savings_pct=30.0,
                    effort='Low',
                ))

            # ── App Service Plans ────────────────────────────────────────────
            elif 'microsoft.web/serverfarms' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[AppService] Right-size App Service Plan {r.resource_name}',
                    priority='Medium',
                    action='Check CPU and memory utilisation metrics. Scale down one tier if average CPU < 25%. Consider moving dev/test apps to Basic or Free tier. Consolidate multiple small apps onto fewer plans.',
                    estimated_savings_pct=30.0,
                    effort='Low',
                ))

            # ── Application Gateway ──────────────────────────────────────────
            elif 'microsoft.network/applicationgateways' in rt:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[AppGateway] Review SKU and capacity units for {r.resource_name}',
                    priority='Medium',
                    action='Switch to v2 SKU if on v1 for autoscaling support. Set minCapacity to 0 for non-production gateways. Review WAF rule sets for unused policies.',
                    estimated_savings_pct=20.0,
                    effort='Medium',
                ))

            # ── Idle Load Balancers ──────────────────────────────────────────
            elif 'microsoft.network/loadbalancers' in rt and cost > 0:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Network] Verify {r.resource_name} is not idle',
                    priority='Medium',
                    action='Load balancers with no backend pool members or zero processed bytes still incur charges. Review rules and backend pools. Delete idle load balancers after validating with the app team.',
                    estimated_savings_pct=100.0,
                    effort='Low',
                ))

            # ── Public IPs ───────────────────────────────────────────────────
            elif 'microsoft.network/publicipaddresses' in rt and cost > 0:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Network] Check for unattached Public IP {r.resource_name}',
                    priority='Medium',
                    action='Unattached Public IP addresses incur charges. Run: az network public-ip list --query "[?ipConfiguration==null]". Release unused IPs.',
                    estimated_savings_pct=100.0,
                    effort='Low',
                ))

        # ── Cross-cutting: high-cost resources with no obvious type match ──
        for r in sorted(rows, key=lambda x: x.total_cost, reverse=True)[:10]:
            rt = r.resource_type.lower()
            known_types = [
                'microsoft.compute/virtualmachines', 'microsoft.compute/virtualmachinescalesets',
                'microsoft.containerservice', 'microsoft.app/containerapps',
                'microsoft.sql', 'microsoft.cache/redis', 'microsoft.compute/disks',
                'microsoft.storage/storageaccounts', 'microsoft.operationalinsights',
                'microsoft.web/serverfarms', 'microsoft.network',
            ]
            if not any(k in rt for k in known_types) and r.total_cost > 0:
                recs.append(Recommendation(
                    resource_id=r.resource_id,
                    title=f'[Review] High-cost resource {r.resource_name} ({r.service_name})',
                    priority='Medium',
                    action=f'This resource of type {r.resource_type} has significant spend. Review usage, reservation options, and whether it is actively used or can be scheduled/stopped when idle.',
                    effort='Medium',
                ))

        return recs

    @staticmethod
    def _build_rg_owner_map(inventory: Dict[str, Dict], allocator) -> Dict[str, str]:
        """Build a per-RG owner map from resource graph inventory using tag allocation."""
        rg_owner_votes: Dict[str, Dict[str, float]] = {}
        for resource in inventory.values():
            rg = str(resource.get('resourceGroup', '') or '').lower()
            if not rg:
                continue
            tags = resource.get('tags') or {}
            owner = allocator.allocate_owner(tags)
            if rg not in rg_owner_votes:
                rg_owner_votes[rg] = {}
            rg_owner_votes[rg][owner] = rg_owner_votes[rg].get(owner, 0) + 1

        return {
            rg: max(votes, key=lambda k: votes[k])
            for rg, votes in rg_owner_votes.items()
        }

    @staticmethod
    def _merge_rg_cost(cost_df: pd.DataFrame, resource_groups: Optional[List[str]] = None, rg_owner_map: Optional[Dict[str, str]] = None) -> List[ResourceCostRow]:
        if cost_df.empty:
            return []

        df = cost_df.copy()
        column_map = {c.lower(): c for c in df.columns}
        cost_col = (
            column_map.get('pretaxcost')
            or column_map.get('cost')
            or column_map.get('totalcost')
            or column_map.get('costinbillingcurrency')
            or next((column_map[k] for k in column_map if 'cost' in k), None)
        )
        rg_col = column_map.get('resourcegroupname') or column_map.get('resourcegroup')
        service_col = column_map.get('servicename')
        currency_col = column_map.get('currency')
        sub_col = column_map.get('subscriptionid')
        if not all([cost_col, rg_col]):
            return []

        selected_rgs = {x.lower() for x in resource_groups} if resource_groups else set()
        rows: List[ResourceCostRow] = []
        for _, row in df.iterrows():
            rg = str(row.get(rg_col, '') or '').strip()
            if not rg or (selected_rgs and rg.lower() not in selected_rgs):
                continue

            sid = str(row.get(sub_col, '') or '').strip()
            service_name = str(row.get(service_col, '') or '').strip()
            pseudo_id = f'unattributed://{sid or "unknown"}/{rg}/{service_name or "unknown"}'
            owner = (rg_owner_map or {}).get(rg.lower(), 'Unallocated')
            rows.append(ResourceCostRow(
                resource_id=pseudo_id,
                resource_name=f'{rg} (aggregated)',
                resource_group=rg,
                subscription_id=sid,
                resource_type='microsoft.resources/resourcegroups',
                location='',
                service_name=service_name,
                currency=str(row.get(currency_col, '') or ''),
                total_cost=float(row.get(cost_col, 0.0) or 0.0),
                owner=owner,
                tags={},
            ))
        return rows

