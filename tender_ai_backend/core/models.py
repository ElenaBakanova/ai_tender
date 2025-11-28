from django.db import models


class Lot(models.Model):
    """
    Лот/тендер из goszakup.
    """
    lot_number = models.CharField(max_length=50, db_index=True, unique=True)
    announcement_title = models.CharField(max_length=500, blank=True)
    announcement_url = models.URLField(max_length=1000, blank=True)
    lot_title = models.CharField(max_length=1000, blank=True)
    lot_url = models.URLField(max_length=1000, blank=True)
    quantity = models.CharField(max_length=100, blank=True)  # можно потом сделать Decimal
    amount_raw = models.CharField(max_length=100, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    purchase_method = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=255, blank=True)
    customer_name = models.CharField(
        max_length=500,
        blank=True,
        help_text="Наименование заказчика из блока <small>",
    )
    parsed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-parsed_at"]

    def __str__(self):
        return f"{self.lot_number} – {self.lot_title[:50]}"


class Supplier(models.Model):
    # из реестра
    participant_number = models.CharField(
        max_length=20,
        blank=True,
        db_index=True,
        help_text="№ участника из реестра поставщиков",
    )
    name = models.CharField(max_length=255)
    registry_url = models.URLField(
        max_length=1000,
        blank=True,
        help_text="Ссылка на карточку участника на goszakup",
    )

    bin = models.CharField("БИН (ИНН, УНП)", max_length=20, blank=True, db_index=True)
    iin = models.CharField("ИИН", max_length=20, blank=True, db_index=True)
    rnn = models.CharField("РНН", max_length=20, blank=True, db_index=True)

    # аналитические поля на будущее (можно оставить как было)
    region = models.CharField(max_length=255, blank=True)
    categories = models.TextField(
        blank=True,
        help_text="Основные категории (через запятую)",
    )
    contracts_count = models.PositiveIntegerField(default=0)
    total_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    risk_level = models.CharField(
        max_length=20,
        choices=[
            ("low", "низкий"),
            ("medium", "средний"),
            ("high", "высокий"),
        ],
        default="low",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.bin or self.iin or self.participant_number})"

class RiskContract(models.Model):
    """
    Контракт с рассчитанным risk_score для risk dashboard.
    Для MVP можно создавать записи вручную или отдельным скриптом.
    """
    lot_number = models.CharField(max_length=50, db_index=True)
    customer = models.CharField(max_length=500)
    supplier = models.CharField(max_length=500)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    risk_score = models.FloatField()
    flags = models.TextField(help_text="Флаги через запятую: 1 участник, нет снижения цены...")

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-risk_score"]

class Contract(models.Model):
    """
    Симулированный (или реальный) контракт по лоту.
    """

    lot = models.ForeignKey(
        Lot, on_delete=models.CASCADE, related_name="contracts"
    )
    supplier = models.ForeignKey(
        Supplier, on_delete=models.CASCADE, related_name="contracts"
    )

    final_amount = models.DecimalField(max_digits=18, decimal_places=2)
    signed_at = models.DateField(null=True, blank=True)

    participants_count = models.PositiveIntegerField(default=0)
    has_single_bidder = models.BooleanField(default=False)
    discount_percent = models.FloatField(
        null=True, blank=True,
        help_text="Сколько % от начальной суммы было 'сброшено'"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Contract {self.id} – {self.lot.lot_number} / {self.supplier.name}"

class QueryLog(models.Model):
    """
    Лог запросов от пользователей к AI-агенту.
    """
    question = models.TextField(
        "Вопрос пользователя",
    )
    plan = models.JSONField(
        "План, построенный LLM",
        null=True, blank=True,
    )
    answer = models.TextField(
        "Финальный ответ",
        blank=True,
    )
    session_key = models.CharField(
        "Ключ сессии анонимного пользователя",
        max_length=40,
        db_index=True,
        blank=True,
    )
    created_at = models.DateTimeField(
        "Время создания",
        auto_now_add=True,
        db_index=True,
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Запрос от {self.session_key or 'unknown'} в {self.created_at:%Y-%m-%d %H:%M}"
