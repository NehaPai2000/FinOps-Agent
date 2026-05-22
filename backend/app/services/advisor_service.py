from typing import List
from azure.mgmt.advisor import AdvisorManagementClient
from backend.app.core.azure_auth import get_credential
from backend.app.models.report_models import Recommendation


class AdvisorService:
    def list_cost_recommendations(self, subscription_ids: List[str]) -> List[Recommendation]:
        recs: List[Recommendation] = []
        for sid in subscription_ids:
            client = AdvisorManagementClient(get_credential(), sid)
            for item in client.recommendations.list(filter="Category eq 'Cost'"):
                impacted = getattr(item, 'impacted_value', '') or ''
                recs.append(Recommendation(
                    resource_id=str(getattr(item, 'id', '') or impacted),
                    title=str(getattr(item, 'short_description', {}).get('problem', '') if isinstance(getattr(item, 'short_description', None), dict) else getattr(item, 'name', 'Azure Advisor cost recommendation')),
                    priority=str(getattr(item, 'impact', 'Medium') or 'Medium'),
                    category='Cost',
                    source='Azure Advisor',
                    impact=str(getattr(item, 'impact', '') or ''),
                    action=str(getattr(item, 'short_description', {}).get('solution', '') if isinstance(getattr(item, 'short_description', None), dict) else ''),
                ))
        return recs
