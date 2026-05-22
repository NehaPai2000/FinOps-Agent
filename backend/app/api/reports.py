from typing import Dict, List
from fastapi import APIRouter, HTTPException, Query
from azure.core.exceptions import HttpResponseError
from backend.app.models.report_models import MonthlyReportRequest, MonthlyReportResponse
from backend.app.services.report_service import ReportService
from backend.app.services.resource_graph_service import ResourceGraphService

router = APIRouter(prefix='/api/reports', tags=['reports'])


@router.post('/monthly', response_model=MonthlyReportResponse)
def monthly_report(request: MonthlyReportRequest):
    try:
        return ReportService().generate_monthly_report(request)
    except HttpResponseError as exc:
        status_code = getattr(exc, 'status_code', None)
        if status_code == 429:
            raise HTTPException(
                status_code=429,
                detail='Azure API is throttling requests (429). Please retry in 30-60 seconds or reduce the month range/subscriptions.',
            ) from exc
        raise HTTPException(status_code=502, detail=f'Azure API error: {exc}') from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'Report generation failed: {exc}') from exc


@router.get('/resource-groups', response_model=List[str])
def resource_groups(
    subscription_ids: List[str] = Query(..., min_length=1),
    contains: str = Query('ucp'),
):
    return ResourceGraphService().list_resource_groups(subscription_ids=subscription_ids, name_contains=contains)


@router.get('/subscriptions', response_model=List[Dict[str, str]])
def subscriptions():
    return ResourceGraphService.list_subscriptions()


