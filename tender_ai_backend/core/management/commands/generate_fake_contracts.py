# core/management/commands/generate_fake_contracts.py

import random
import datetime

from django.core.management.base import BaseCommand
from django.db.models import Sum, Count, Avg, Q

from core.models import Lot, Supplier, Contract


class Command(BaseCommand):
    help = "Создаёт фейковые контракты по лотам и пересчитывает метрики поставщиков"

    def add_arguments(self, parser):
        parser.add_argument(
            "--max-contracts",
            type=int,
            default=1,
            help="Максимум контрактов на один лот (по умолчанию 1)",
        )
        parser.add_argument(
            "--coverage",
            type=float,
            default=0.5,
            help="Какая доля лотов получает контракт (0..1, по умолчанию 0.5)",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Удалить ВСЕ существующие контракты перед генерацией",
        )

    def handle(self, *args, **options):
        max_contracts = options["max_contracts"]
        coverage = options["coverage"]
        reset = options["reset"]

        if reset:
            self.stdout.write("Удаляю все существующие контракты...")
            deleted, _ = Contract.objects.all().delete()
            self.stdout.write(f"Удалено контрактов: {deleted}")

        lots = list(Lot.objects.all())
        suppliers = list(Supplier.objects.all())

        if not lots:
            self.stdout.write(self.style.WARNING("Нет лотов в БД. Сначала запусти парсер лотов."))
            return

        if not suppliers:
            self.stdout.write(self.style.WARNING("Нет поставщиков в БД. Сначала запусти парсер suppliers."))
            return

        self.stdout.write(
            f"Всего лотов: {len(lots)}, поставщиков: {len(suppliers)}"
        )
        self.stdout.write(
            f"Генерируем контракты: coverage={coverage}, max_contracts={max_contracts}"
        )

        created_contracts = 0

        for lot in lots:
            # часть лотов оставим без контракта
            if random.random() > coverage:
                continue

            # сколько контрактов будет у этого лота (чаще всего 1)
            n_contracts = random.randint(1, max_contracts)

            for _ in range(n_contracts):
                supplier = random.choice(suppliers)

                base_amount = float(lot.amount or 0) or random.uniform(100_000, 5_000_000)
                # скидка 0–15 %
                discount_percent = round(random.uniform(0, 15), 2)
                final_amount = round(base_amount * (1 - discount_percent / 100), 2)

                participants_count = random.randint(1, 5)
                has_single_bidder = participants_count == 1

                # случайная дата подписания за последний год
                today = datetime.date.today()
                delta_days = random.randint(0, 365)
                signed_at = today - datetime.timedelta(days=delta_days)

                Contract.objects.create(
                    lot=lot,
                    supplier=supplier,
                    final_amount=final_amount,
                    signed_at=signed_at,
                    participants_count=participants_count,
                    has_single_bidder=has_single_bidder,
                    discount_percent=discount_percent,
                )
                created_contracts += 1

        self.stdout.write(self.style.SUCCESS(f"Создано контрактов: {created_contracts}"))

        # Пересчёт метрик поставщиков
        self.recalculate_suppliers()

    def recalculate_suppliers(self):
        self.stdout.write("Пересчёт метрик поставщиков...")

        suppliers = Supplier.objects.all()

        for supplier in suppliers:
            qs = supplier.contracts.all()
            if not qs.exists():
                supplier.contracts_count = 0
                supplier.total_amount = 0
                supplier.risk_level = "low"
                supplier.save()
                continue

            agg = qs.aggregate(
                contracts_count=Count("id"),
                total_amount=Sum("final_amount"),
                avg_discount=Avg("discount_percent"),
                single_bidder_count=Count("id", filter=Q(has_single_bidder=True)),
            )

            contracts_count = agg["contracts_count"] or 0
            total_amount = agg["total_amount"] or 0
            avg_discount = agg["avg_discount"] or 0
            single_share = (
                (agg["single_bidder_count"] or 0) / contracts_count
                if contracts_count
                else 0
            )

            # простая rule-based логика риска
            if contracts_count < 3:
                risk_level = "low"
            else:
                if single_share > 0.7 and (avg_discount or 0) < 2:
                    risk_level = "high"
                elif single_share > 0.4:
                    risk_level = "medium"
                else:
                    risk_level = "low"

            supplier.contracts_count = contracts_count
            supplier.total_amount = total_amount
            supplier.risk_level = risk_level
            supplier.save()

        self.stdout.write(self.style.SUCCESS("Метрики поставщиков пересчитаны."))
