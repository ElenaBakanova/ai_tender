# core/admin.py

from django.contrib import admin
from .models import Lot, Supplier, RiskContract, Contract, QueryLog


@admin.register(Lot)
class LotAdmin(admin.ModelAdmin):
    list_display = (
        "lot_number",
        "announcement_title",
        "lot_title",
        "customer_name",
        "amount",
        "quantity",
        "purchase_method",
        "status",
        "lot_url"
    )
    list_filter = (
        "status",
        "purchase_method",
        "parsed_at",
    )
    search_fields = (
        "lot_number",
        "announcement_title",
        "customer_name",
        "lot_title",
    )
    readonly_fields = ("parsed_at",)
    ordering = ("-parsed_at",)
    list_per_page = 50


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "bin",
        "region",
        "contracts_count",
        "total_amount",
        "risk_level",
    )
    list_filter = ("risk_level", "region")
    search_fields = ("name", "bin")
    ordering = ("-total_amount",)
    list_per_page = 50


@admin.register(RiskContract)
class RiskContractAdmin(admin.ModelAdmin):
    list_display = (
        "lot_number",
        "customer",
        "supplier",
        "amount",
        "risk_score",
        "created_at",
    )
    list_filter = ("created_at",)
    search_fields = ("lot_number", "customer", "supplier", "flags")
    readonly_fields = ("created_at",)
    ordering = ("-risk_score",)
    list_per_page = 50

@admin.register(Contract)
class ContractAdmin(admin.ModelAdmin):
    list_display = (
        "lot",
        "supplier",
        "final_amount",
        "participants_count",
        "discount_percent"

    )

@admin.register(QueryLog)
class QueryLogAdmin(admin.ModelAdmin):
    list_display = ("__str__", "question")
    list_filter = ("created_at",)
    search_fields = ("question", "answer", "session_key")