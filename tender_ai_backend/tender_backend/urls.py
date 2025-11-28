from django.contrib import admin
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from core.views import (
    LotViewSet,
    SupplierViewSet,
    RiskContractViewSet,
    monthly_stats,
    risk_stats,
    analytics_summary,
    agent_query,
    get_user_recommendations,
)

router = DefaultRouter()
router.register(r"lots", LotViewSet, basename="lot")
router.register(r"suppliers", SupplierViewSet, basename="supplier")
router.register(r"risk/contracts", RiskContractViewSet, basename="risk-contract")

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include(router.urls)),
    path("api/analytics/monthly/", monthly_stats),
    path("api/risk/stats/", risk_stats),
    path("api/analytics/summary/", analytics_summary, name="analytics-summary"),
    path("api/agent/query/", agent_query, name="agent-query"),
    path("api/recommendations/", get_user_recommendations, name="recommendations"),
]
