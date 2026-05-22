from datetime import datetime
from dateutil.relativedelta import relativedelta
from typing import Dict, List
import random
import time

import pandas as pd
from azure.core.exceptions import HttpResponseError
from azure.mgmt.costmanagement import CostManagementClient
from azure.mgmt.costmanagement.models import QueryDefinition, QueryDataset, QueryAggregation, QueryGrouping, QueryTimePeriod
from backend.app.core.azure_auth import get_credential


class CostManagementService:
    def __init__(self):
        self.client = CostManagementClient(get_credential())

    @staticmethod
    def _retryable_status(status_code: int | None) -> bool:
        return status_code in {429, 500, 502, 503, 504}

    @staticmethod
    def _retry_after_seconds(exc: HttpResponseError) -> float | None:
        response = getattr(exc, 'response', None)
        headers = getattr(response, 'headers', None)
        if not headers:
            return None
        value = headers.get('Retry-After')
        if not value:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _execute_with_retry(self, fn, max_attempts: int = 5):
        for attempt in range(1, max_attempts + 1):
            try:
                return fn()
            except HttpResponseError as exc:
                status_code = getattr(exc, 'status_code', None)
                if not self._retryable_status(status_code) or attempt == max_attempts:
                    raise

                retry_after = self._retry_after_seconds(exc)
                if retry_after is not None:
                    delay = retry_after
                else:
                    delay = min(20.0, (2 ** (attempt - 1)) + random.uniform(0.0, 0.5))
                time.sleep(delay)

    @staticmethod
    def month_bounds(month: str):
        start = datetime.strptime(month, '%Y-%m')
        end = start + relativedelta(months=1)
        return start, end

    def query_monthly_resource_cost(self, subscription_id: str, month: str) -> pd.DataFrame:
        start, end = self.month_bounds(month)
        scope = f'/subscriptions/{subscription_id}'
        parameters = QueryDefinition(
            type='ActualCost',
            timeframe='Custom',
            time_period=QueryTimePeriod(from_property=start, to=end),
            dataset=QueryDataset(
                granularity='None',
                aggregation={'totalCost': QueryAggregation(name='PreTaxCost', function='Sum')},
                grouping=[
                    QueryGrouping(type='Dimension', name='ResourceId'),
                    QueryGrouping(type='Dimension', name='ServiceName'),
                ],
            ),
        )
        return self._query_to_dataframe(scope, parameters, subscription_id)

    def query_monthly_resource_group_cost(self, subscription_id: str, month: str) -> pd.DataFrame:
        start, end = self.month_bounds(month)
        scope = f'/subscriptions/{subscription_id}'
        parameters = QueryDefinition(
            type='ActualCost',
            timeframe='Custom',
            time_period=QueryTimePeriod(from_property=start, to=end),
            dataset=QueryDataset(
                granularity='None',
                aggregation={'totalCost': QueryAggregation(name='PreTaxCost', function='Sum')},
                grouping=[
                    QueryGrouping(type='Dimension', name='ResourceGroupName'),
                    QueryGrouping(type='Dimension', name='ServiceName'),
                ],
            ),
        )
        return self._query_to_dataframe(scope, parameters, subscription_id)

    def query_daily_resource_cost(self, subscription_id: str, month: str) -> pd.DataFrame:
        start, end = self.month_bounds(month)
        scope = f'/subscriptions/{subscription_id}'
        parameters = QueryDefinition(
            type='ActualCost',
            timeframe='Custom',
            time_period=QueryTimePeriod(from_property=start, to=end),
            dataset=QueryDataset(
                granularity='Daily',
                aggregation={'totalCost': QueryAggregation(name='PreTaxCost', function='Sum')},
                grouping=[QueryGrouping(type='Dimension', name='ResourceId')],
            ),
        )
        return self._query_to_dataframe(scope, parameters, subscription_id)

    def _query_to_dataframe(self, scope: str, parameters: QueryDefinition, subscription_id: str) -> pd.DataFrame:
        result = self._execute_with_retry(lambda: self.client.query.usage(scope=scope, parameters=parameters))
        columns = [c.name for c in result.columns]
        rows = result.rows or []
        df = pd.DataFrame(rows, columns=columns)
        df['SubscriptionId'] = subscription_id
        return df

    def query_all_monthly(self, subscription_ids: List[str], month: str) -> pd.DataFrame:
        frames = []
        errors = []
        for sid in subscription_ids:
            try:
                frames.append(self.query_monthly_resource_cost(sid, month))
            except Exception as exc:
                errors.append(exc)
        if frames:
            return pd.concat(frames, ignore_index=True)
        if errors:
            raise errors[0]
        return pd.DataFrame()

    def query_all_daily(self, subscription_ids: List[str], month: str) -> pd.DataFrame:
        frames = []
        errors = []
        for sid in subscription_ids:
            try:
                frames.append(self.query_daily_resource_cost(sid, month))
            except Exception as exc:
                errors.append(exc)
        if frames:
            return pd.concat(frames, ignore_index=True)
        if errors:
            raise errors[0]
        return pd.DataFrame()

    def query_all_monthly_by_rg(self, subscription_ids: List[str], month: str) -> pd.DataFrame:
        frames = []
        errors = []
        for sid in subscription_ids:
            try:
                frames.append(self.query_monthly_resource_group_cost(sid, month))
            except Exception as exc:
                errors.append(exc)
        if frames:
            return pd.concat(frames, ignore_index=True)
        if errors:
            raise errors[0]
        return pd.DataFrame()

