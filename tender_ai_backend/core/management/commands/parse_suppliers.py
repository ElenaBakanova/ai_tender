# core/management/commands/parse_suppliers.py

import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

from django.core.management.base import BaseCommand
from core.models import Supplier

BASE_URL = "https://goszakup.gov.kz/ru/registry/supplierreg"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/130.0.0.0 Safari/537.36"
}


def get_with_retry(url, max_retries=3, **kwargs):
    """GET с повторами при 5xx."""
    for attempt in range(1, max_retries + 1):
        resp = requests.get(url, headers=HEADERS, timeout=30, **kwargs)
        if resp.status_code < 500:
            return resp
        print(f"[WARN] {url} -> {resp.status_code}, попытка {attempt}/{max_retries}")
        time.sleep(2)
    resp.raise_for_status()
    return resp


def parse_supplier_row(row):
    """
    Парсим одну строку <tr> из таблицы search-result на реестре поставщиков.
    Ожидаем колонки:
    0: № участника
    1: Наименование участника (с ссылкой)
    2: БИН (ИНН, УНП)
    3: ИИН
    4: РНН
    """
    cells = row.find_all("td")
    if len(cells) < 2:
        return None

    # 0. № участника
    participant_number = cells[0].get_text(strip=True)

    # 1. Наименование участника + ссылка
    name_a = cells[1].find("a", href=True)
    name = name_a.get_text(strip=True) if name_a else cells[1].get_text(strip=True)
    registry_url = urljoin(BASE_URL, name_a["href"]) if name_a else ""

    # 2. БИН (ИНН, УНП)
    bin_value = cells[2].get_text(strip=True) if len(cells) > 2 else ""

    # 3. ИИН
    iin = cells[3].get_text(strip=True) if len(cells) > 3 else ""

    # 4. РНН
    rnn = cells[4].get_text(strip=True) if len(cells) > 4 else ""

    return {
        "participant_number": participant_number,
        "name": name,
        "registry_url": registry_url,
        "bin": bin_value,
        "iin": iin,
        "rnn": rnn,
    }


def fetch_suppliers_page(page: int = 1, count: int = 50):
    """
    Парсим одну страницу реестра поставщиков:
    /registry/supplierreg?page={page}&count_record={count}
    """
    params = {
        "page": page,
        "count_record": count,
    }

    resp = get_with_retry(BASE_URL, params=params)
    soup = BeautifulSoup(resp.text, "lxml")

    table = soup.find("table", id="search-result")
    if table is None:
        print(f"[WARN] На странице {page} нет таблицы search-result")
        return []

    tbody = table.find("tbody") or table
    rows = tbody.find_all("tr")

    suppliers = []
    for row in rows:
        data = parse_supplier_row(row)
        if data:
            suppliers.append(data)

    print(f"[INFO] Страница {page}: найдено поставщиков {len(suppliers)}")
    return suppliers


class Command(BaseCommand):
    help = "Парсит реестр поставщиков goszakup и сохраняет в модель Supplier"

    def add_arguments(self, parser):
        parser.add_argument(
            "--max-pages",
            type=int,
            default=5,
            help="Сколько страниц реестра парсить (начиная с 1)",
        )
        parser.add_argument(
            "--count",
            type=int,
            default=50,
            help="Сколько записей на странице (count_record)",
        )

    def handle(self, *args, **options):
        max_pages = options["max_pages"]
        count = options["count"]

        self.stdout.write(
            f"Парсим реестр поставщиков: страницы 1..{max_pages} (по {count} записей)..."
        )

        created = 0
        updated = 0

        for page in range(1, max_pages + 1):
            suppliers = fetch_suppliers_page(page=page, count=count)
            if not suppliers:
                self.stdout.write(f"[INFO] Страница {page} пустая, останавливаемся.")
                break

            for item in suppliers:
                # Ключ для upsert: сначала пробуем BIN, если его нет — ИИН, иначе № участника
                lookup = {}
                if item["bin"]:
                    lookup["bin"] = item["bin"]
                elif item["iin"]:
                    lookup["iin"] = item["iin"]
                else:
                    lookup["participant_number"] = item["participant_number"]

                obj, is_created = Supplier.objects.update_or_create(
                    **lookup,
                    defaults=item,
                )
                if is_created:
                    created += 1
                else:
                    updated += 1

            time.sleep(1)

        self.stdout.write(
            self.style.SUCCESS(f"Готово. Поставщики: создано {created}, обновлено {updated}")
        )
