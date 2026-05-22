from typing import Dict, List
import requests
from azure.mgmt.resourcegraph import ResourceGraphClient
from azure.mgmt.resourcegraph.models import QueryRequest
from backend.app.core.azure_auth import get_credential


class ResourceGraphService:
    def __init__(self):
        self.client = ResourceGraphClient(get_credential())

    def list_resources(self, subscription_ids: List[str], resource_groups: List[str] | None = None) -> Dict[str, Dict]:
        rg_filter = ''
        if resource_groups:
            quoted = ','.join([f"'{rg.lower()}'" for rg in resource_groups])
            rg_filter = f"| where tolower(resourceGroup) in ({quoted})"

        query = f"""
        Resources
        {rg_filter}
        | project id, name, type, resourceGroup, subscriptionId, location, tags, sku=tostring(sku.name)
        """
        request = QueryRequest(subscriptions=subscription_ids, query=query)
        result = self.client.resources(request)
        rows = result.data or []
        return {str(r.get('id', '')).lower(): r for r in rows if r.get('id')}

    def list_resource_groups(self, subscription_ids: List[str], name_contains: str | None = None) -> List[str]:
        where = ''
        if name_contains:
            where = f"| where tolower(name) contains '{name_contains.lower()}'"

        query = f"""
        ResourceContainers
        | where type =~ 'microsoft.resources/subscriptions/resourcegroups'
        {where}
        | project name
        """

        request = QueryRequest(subscriptions=subscription_ids, query=query)
        result = self.client.resources(request)
        rows = result.data or []

        names = {
            str(r.get('name', '')).strip()
            for r in rows
            if isinstance(r, dict) and str(r.get('name', '')).strip()
        }
        return sorted(names, key=str.lower)

    @staticmethod
    def list_subscriptions() -> List[Dict[str, str]]:
        token = get_credential().get_token('https://management.azure.com/.default').token
        response = requests.get(
            'https://management.azure.com/subscriptions',
            params={'api-version': '2020-01-01'},
            headers={'Authorization': f'Bearer {token}'},
            timeout=30,
        )
        response.raise_for_status()
        values = response.json().get('value', [])

        subscriptions = []
        for item in values:
            sid = str(item.get('subscriptionId', '')).strip()
            if not sid:
                continue
            subscriptions.append({
                'id': sid,
                'name': str(item.get('displayName', sid)).strip() or sid,
            })
        return sorted(subscriptions, key=lambda x: x['name'].lower())

