from datetime import datetime
from typing import Any, Dict, List, Optional

from dateutil.relativedelta import relativedelta
from pydantic import BaseModel, Field, model_validator


class MonthlyReportRequest(BaseModel):
    subscription_ids: List[str] = Field(..., min_length=1)
    resource_groups: List[str] = Field(default_factory=list)
    month: Optional[str] = Field(default=None, description='Deprecated alias for end_month/backward compatibility')
    start_month: Optional[str] = Field(default=None, description='Inclusive range start, format YYYY-MM')
    end_month: Optional[str] = Field(default=None, description='Inclusive range end, format YYYY-MM')
    compare_months: int = Field(default=3, ge=0, le=12, description='Number of previous months to compare against')
    include_llm: bool = True
    include_advisor: bool = True

    @model_validator(mode='after')
    def resolve_month_range(self):
        fmt = '%Y-%m'

        if self.start_month and not self.end_month:
            self.end_month = self.start_month
        if self.end_month and not self.start_month:
            self.start_month = self.end_month

        if not self.start_month or not self.end_month:
            if not self.month:
                raise ValueError('Either start_month/end_month or month must be provided.')
            end_dt = datetime.strptime(self.month, fmt)
            start_dt = end_dt - relativedelta(months=self.compare_months)
            self.start_month = start_dt.strftime(fmt)
            self.end_month = end_dt.strftime(fmt)

        start_dt = datetime.strptime(self.start_month, fmt)
        end_dt = datetime.strptime(self.end_month, fmt)
        if start_dt > end_dt:
            raise ValueError('start_month must be earlier than or equal to end_month.')

        month_span = (end_dt.year - start_dt.year) * 12 + (end_dt.month - start_dt.month)
        if month_span > 23:
            raise ValueError('Month range cannot exceed 24 months.')

        self.month = self.end_month
        self.compare_months = month_span
        return self


class ResourceCostRow(BaseModel):
    resource_id: str
    resource_name: str = ''
    resource_group: str = ''
    subscription_id: str = ''
    resource_type: str = ''
    location: str = ''
    service_name: str = ''
    currency: str = ''
    total_cost: float = 0.0
    owner: str = 'Unallocated'
    tags: Dict[str, Any] = Field(default_factory=dict)


class Anomaly(BaseModel):
    resource_id: str
    date: str
    cost: float
    baseline: float
    z_score: float
    reason: str


class Recommendation(BaseModel):
    resource_id: str
    title: str
    priority: str = 'Medium'
    category: str = 'Cost'
    source: str = 'Agent'
    impact: Optional[str] = None
    action: Optional[str] = None
    estimated_savings_pct: Optional[float] = None   # rough % of current cost
    effort: str = 'Medium'                          # Low / Medium / High


class MonthlyTrendPoint(BaseModel):
    month: str
    total_cost: float
    currency: str = ''


class NamedMonthlyCostPoint(BaseModel):
    month: str
    name: str
    cost: float


class CostDelta(BaseModel):
    current: float
    previous: float
    absolute_change: float
    percent_change: Optional[float] = None


class NamedCostDelta(BaseModel):
    name: str
    current_cost: float
    previous_cost: float
    absolute_change: float
    percent_change: Optional[float] = None


class ForecastSummary(BaseModel):
    forecast_month: str
    predicted_total_cost: float
    basis: str
    recent_average: float
    trend_slope: float
    delta_vs_latest: Optional[CostDelta] = None
    note: str = ''


class ComparisonSummary(BaseModel):
    start_month: str
    end_month: str
    lookback_months: int
    total_trend: List[MonthlyTrendPoint] = Field(default_factory=list)
    owner_trend: List[NamedMonthlyCostPoint] = Field(default_factory=list)
    delta_vs_previous_month: Optional[CostDelta] = None
    forecast_next_month: Optional[ForecastSummary] = None
    top_owner_movers: List[NamedCostDelta] = Field(default_factory=list)
    top_service_movers: List[NamedCostDelta] = Field(default_factory=list)
    analysis: List[str] = Field(default_factory=list)


class MonthlyReportResponse(BaseModel):
    month: str
    start_month: str
    end_month: str
    total_cost: float
    currency: str = ''
    by_owner: List[Dict[str, Any]]
    by_service: List[Dict[str, Any]]
    resources: List[ResourceCostRow]
    anomalies: List[Anomaly]
    recommendations: List[Recommendation]
    comparison: Optional[ComparisonSummary] = None
    llm_summary: Optional[str] = None
