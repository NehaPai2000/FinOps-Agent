from typing import List
import pandas as pd
from backend.app.models.report_models import Anomaly


class AnomalyService:
    def __init__(self, z_threshold: float = 2.0, min_days: int = 7):
        self.z_threshold = z_threshold
        self.min_days = min_days

    def detect(self, daily_df: pd.DataFrame) -> List[Anomaly]:
        if daily_df.empty:
            return []
        df = daily_df.copy()
        df.columns = [c.lower() for c in df.columns]

        # Expected columns from Azure Cost Query are usually: pretaxcost, usagedate, resourceid, currency
        cost_col = self._first_existing(df, ['pretaxcost', 'cost', 'totalcost'])
        date_col = self._first_existing(df, ['usagedate', 'date'])
        resource_col = self._first_existing(df, ['resourceid', 'resource_id'])
        if not all([cost_col, date_col, resource_col]):
            return []

        df[cost_col] = pd.to_numeric(df[cost_col], errors='coerce').fillna(0.0)
        df[date_col] = pd.to_datetime(df[date_col].astype(str), errors='coerce')
        df = df.dropna(subset=[date_col])

        anomalies: List[Anomaly] = []
        for resource_id, group in df.groupby(resource_col):
            group = group.sort_values(date_col).copy()
            if len(group) < self.min_days:
                continue
            group['rolling_avg'] = group[cost_col].rolling(self.min_days, min_periods=3).mean().shift(1)
            group['rolling_std'] = group[cost_col].rolling(self.min_days, min_periods=3).std().shift(1)
            group['z'] = (group[cost_col] - group['rolling_avg']) / group['rolling_std'].replace(0, pd.NA)
            hits = group[group['z'] >= self.z_threshold]
            for _, row in hits.tail(5).iterrows():
                anomalies.append(Anomaly(
                    resource_id=str(resource_id),
                    date=row[date_col].strftime('%Y-%m-%d'),
                    cost=float(row[cost_col]),
                    baseline=float(row['rolling_avg']) if pd.notna(row['rolling_avg']) else 0.0,
                    z_score=float(row['z']) if pd.notna(row['z']) else 0.0,
                    reason=f"Cost exceeded rolling {self.min_days}-day baseline by z-score >= {self.z_threshold}",
                ))
        return anomalies

    @staticmethod
    def _first_existing(df: pd.DataFrame, candidates: list[str]):
        for c in candidates:
            if c in df.columns:
                return c
        return None
