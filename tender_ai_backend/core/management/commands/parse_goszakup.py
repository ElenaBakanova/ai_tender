import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

from django.core.management.base import BaseCommand
from core.models import Lot

BASE_URL = "https://goszakup.gov.kz/ru/search/lots"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    )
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


def parse_lot_row(row):
    """Парсим одну строку <tr> из таблицы с лотами."""
    cells = row.find_all("td")
    if len(cells) < 5:
        return None

    # 0. № лота
    lot_number_tag = cells[0].find("strong")
    lot_number = (
        lot_number_tag.get_text(strip=True)
        if lot_number_tag
        else cells[0].get_text(strip=True)
    )

    # 1. Объявление (название + заказчик в <small>)
    ann_a = cells[1].find("a", href=True)
    announcement_title = (
        ann_a.get_text(strip=True) if ann_a else cells[1].get_text(strip=True)
    )
    announcement_url = urljoin(BASE_URL, ann_a["href"]) if ann_a else None

    # Заказчик из <small class="hidden-xs">
    customer_name = None
    small = cells[1].find("small", class_="hidden-xs")
    if small:
        small_text = small.get_text(" ", strip=True)
        if "Заказчик:" in small_text:
            small_text = small_text.split("Заказчик:", 1)[1]
        customer_name = small_text.strip().strip('"“”«» ')

    # 2. Лот — первая НЕ javascript-ссылка
    lot_a = None
    for a in cells[2].find_all("a", href=True):
        if not a["href"].startswith("javascript"):
            lot_a = a
            break

    lot_title = (
        lot_a.get_text(strip=True)
        if lot_a
        else cells[2].get_text(" ", strip=True)
    )
    lot_url = urljoin(BASE_URL, lot_a["href"]) if lot_a else None

    # 3. Кол-во
    quantity = cells[3].get_text(strip=True)

    # 4. Сумма
    amount_tag = cells[4].find("strong")
    amount_raw = (
        amount_tag.get_text(strip=True)
        if amount_tag
        else cells[4].get_text(strip=True)
    )
    amount_clean = (
        amount_raw.replace("\xa0", "")
        .replace(" ", "")
        .replace(",", ".")
    )
    try:
        amount = float(amount_clean)
    except ValueError:
        amount = None

    # 5. Способ закупки
    purchase_method = cells[5].get_text(strip=True) if len(cells) > 5 else None
    # 6. Статус
    status = cells[6].get_text(strip=True) if len(cells) > 6 else None

    return {
        "lot_number": lot_number,
        "announcement_title": announcement_title,
        "announcement_url": announcement_url,
        "customer_name": customer_name,
        "lot_title": lot_title,
        "lot_url": lot_url,
        "quantity": quantity,
        "amount_raw": amount_raw,
        "amount": amount,
        "purchase_method": purchase_method,
        "status": status,
    }


def fetch_lots_page(page: int = 1, count: int = 50):
    """
    Парсит одну страницу /search/lots?page={page}&count_record={count}
    и возвращает список словарей.
    """
    params = {
        "page": page,
        "count_record": count,
    }

    resp = get_with_retry(BASE_URL, params=params)
    soup = BeautifulSoup(resp.text, "lxml")

    table = soup.find("table", id="search-result")
    if table is None:
        print(f"[WARN] На странице {page} таблица search-result не найдена")
        return []

    tbody = table.find("tbody") or table
    rows = tbody.find_all("tr")

    lots = []
    for row in rows:
        data = parse_lot_row(row)
        if data:
            lots.append(data)

    print(f"[INFO] Страница {page}: найдено {len(lots)} лотов")
    return lots


class Command(BaseCommand):
    help = "Парсит goszakup /search/lots (несколько страниц) и сохраняет лоты в БД"

    def add_arguments(self, parser):
        parser.add_argument(
            "--max-pages",
            type=int,
            default=5,
            help="Сколько страниц парсить (начиная с 1)",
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
            f"Парсим goszakup, страницы 1..{max_pages} (по {count} записей)..."
        )

        created = 0
        skipped = 0

        for page in range(1, max_pages + 1):
            lots = fetch_lots_page(page=page, count=count)
            if not lots:
                self.stdout.write(f"[INFO] Страница {page} пустая, останавливаемся.")
                break

            for item in lots:
                # создаём только новые, старые НЕ обновляем
                obj, is_created = Lot.objects.get_or_create(
                    lot_number=item["lot_number"],
                    defaults=item,
                )
                if is_created:
                    created += 1
                else:
                    skipped += 1

            time.sleep(1)

        self.stdout.write(
            self.style.SUCCESS(
                f"Готово. Создано: {created}, уже были (пропущены): {skipped}"
            )
        )
