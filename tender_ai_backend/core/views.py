from django.db.models import Sum, Count, Q
from rest_framework import viewsets, generics
from rest_framework.response import Response
from rest_framework.decorators import api_view
from django.utils import timezone
from .models import Lot, Supplier, RiskContract, Contract, QueryLog
from .serializers import LotSerializer, SupplierSerializer, RiskContractSerializer
from django.db.models.functions import TruncMonth
from rest_framework import status

from core.agent import build_answer
import datetime

@api_view(["GET"])
def get_user_recommendations(request):
    """
    GET /api/recommendations/
    Возвращает персональные рекомендации лотов для пользователя
    на основе его истории запросов.
    """
    session_key = request.session.session_key
    if not session_key:
        request.session.save()
        return Response([], status=status.HTTP_200_OK)

    # 1. Находим все ключевые слова из прошлых запросов пользователя
    user_logs = QueryLog.objects.filter(session_key=session_key).order_by("-created_at")[:20]
    print(user_logs)
    all_keywords = set()
    for log in user_logs:
        plan = log.plan or {}
        query_type = plan.get("query_type")
        if query_type in ("lots_by_subject", "supplier_by_subject"):
            keywords = plan.get("keywords", [])
            print(keywords)

            if isinstance(keywords, list):
                for kw in keywords:
                    all_keywords.add(kw.strip())

    if not all_keywords:
        return Response([], status=status.HTTP_200_OK)

    # 2. Составляем поисковый запрос по всем ключевым словам
    search_query = Q()
    print(all_keywords)
    for kw in all_keywords:
        search_query |= Q(lot_title__icontains=kw) | Q(announcement_title__icontains=kw)

    # 3. Ищем актуальные лоты, исключая те, что уже в работе или завершены (пример)
    # Предполагаем, что статус "Опубликован" означает активный лот
    recommended_lots = (
        Lot.objects.filter(search_query)
        .filter(status__icontains="Опубликован")
        .order_by("-parsed_at")[:10]
    )

    serializer = LotSerializer(recommended_lots, many=True)
    return Response(serializer.data)


@api_view(["POST"])
def agent_query(request):
    """
    POST /api/agent/query
    body: { "question": "..." }
    """
    question = request.data.get("question", "").strip()
    if not question:
        return Response(
            {"detail": "Пустой запрос"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    result = build_answer(question)

    # Убедимся, что для анонимного пользователя создана сессия
    if not request.session.session_key:
        request.session.save()

    QueryLog.objects.create(
        question=question,
        plan=result.get("plan"),
        answer=result.get("answer", ""),
        session_key=request.session.session_key,
    )

    return Response(result)


class LotViewSet(viewsets.ReadOnlyModelViewSet):
    """
    /api/lots/  - список лотов для страницы Tenders
    """
    queryset = Lot.objects.all()
    serializer_class = LotSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        status_param = self.request.query_params.get("status")
        search = self.request.query_params.get("search")
        if status_param:
            qs = qs.filter(status__icontains=status_param)
        if search:
            qs = qs.filter(
                lot_title__icontains=search
            ) | qs.filter(announcement_title__icontains=search)
        return qs


class SupplierViewSet(viewsets.ReadOnlyModelViewSet):
    """
    /api/suppliers/  - список поставщиков для страницы Suppliers
    """
    queryset = Supplier.objects.all()
    serializer_class = SupplierSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(name__icontains=search) | qs.filter(bin__icontains=search)
        return qs


class RiskContractViewSet(viewsets.ReadOnlyModelViewSet):
    """
    /api/risk/contracts/  - список рискованных контрактов для risk dashboard
    """
    queryset = RiskContract.objects.all()
    serializer_class = RiskContractSerializer


@api_view(["GET"])
def monthly_stats(request):
    today = timezone.now().date()
    year_ago = today - datetime.timedelta(days=365)

    qs = Contract.objects.filter(signed_at__gte=year_ago)

    agg = (
        qs.annotate(month=TruncMonth("signed_at"))
        .values("month")
        .annotate(total_amount=Sum("final_amount"))
        .order_by("month")
    )

    data = [
        {
            "month": row["month"].strftime("%Y-%m"),
            "total_amount": float(row["total_amount"] or 0),
        }
        for row in agg
    ]
    return Response(data)

@api_view(["GET"])
def analytics_summary(request):
    today = timezone.now().date()
    year_ago = today - datetime.timedelta(days=365)

    contracts_qs = Contract.objects.filter(signed_at__gte=year_ago)

    total_contracts = contracts_qs.count()
    total_lots = (
        contracts_qs.values("lot_id").distinct().count()
        if total_contracts
        else 0
    )
    total_amount = (
        contracts_qs.aggregate(sum_amount=Sum("final_amount"))["sum_amount"]
        or 0
    )

    # риск по поставщикам как делали раньше
    total_suppliers = Supplier.objects.count()
    high_risk_suppliers = Supplier.objects.filter(risk_level="high").count()
    high_risk_share = (
        high_risk_suppliers / total_suppliers if total_suppliers else 0
    )

    return Response(
        {
            "total_lots": total_lots,
            "total_contracts": total_contracts,
            "total_amount": float(total_amount),
            "total_suppliers": total_suppliers,
            "high_risk_suppliers": high_risk_suppliers,
            "high_risk_share": high_risk_share,
        }
    )

@api_view(["GET"])
def risk_stats(request):
    """
    /api/risk/stats/ – количество контрактов по уровням риска (demo).
    Если ты захочешь считать по RiskContract.risk_score – добавь группировку.
    """
    total_low = RiskContract.objects.filter(risk_score__lt=0.5).count()
    total_medium = RiskContract.objects.filter(
        risk_score__gte=0.5, risk_score__lt=0.8
    ).count()
    total_high = RiskContract.objects.filter(risk_score__gte=0.8).count()

    data = [
        {"bucket": "Низкий", "count": total_low},
        {"bucket": "Средний", "count": total_medium},
        {"bucket": "Высокий", "count": total_high},
    ]
    return Response(data)