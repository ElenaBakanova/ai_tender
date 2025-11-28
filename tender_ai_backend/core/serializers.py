from rest_framework import serializers
from .models import Lot, Supplier, RiskContract


class LotSerializer(serializers.ModelSerializer):
    class Meta:
        model = Lot
        fields = "__all__"


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = "__all__"


class RiskContractSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskContract
        fields = "__all__"
