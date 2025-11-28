import json
from collections import Counter
from typing import Any, Dict, List

from django.db.models import Sum, Count, Avg, Q

from core.models import Supplier, Lot, Contract
from core.llm import call_gemini
# если сделаешь ленивый парсер одного лота – подключишь его здесь
# from core.scraper import fetch_lot_details_from_site
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from typing import Any, Dict, List, Optional




def fetch_lot_details_from_site(lot_url: str) -> Dict[str, str]:
    """
    Парсит страницу лота на goszakup.gov.kz и вытаскивает данные из основной таблицы.

    Возвращает словарь вида:
    {
        "Наименование лота": "...",
        "Количество": "...",
        "Единица измерения": "...",
        "Сумма, тенге": "...",
        ... и т.д.
    }
    """

    if not lot_url:
        return {}

    # На всякий случай, если передали относительный путь
    if lot_url.startswith("/"):
        lot_url = "https://goszakup.gov.kz" + lot_url

    try:
        resp = requests.get(
            lot_url,
            timeout=10,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/119.0 Safari/537.36"
                )
            },
        )
    except requests.RequestException:
        return {}

    if resp.status_code != 200:
        return {}

    html = resp.text
    soup = BeautifulSoup(html, "html.parser")

    # Пытаемся найти «красивую» таблицу с классами bootstrap
    table = (
        soup.select_one("table.table.table-bordered")
        or soup.select_one("table.table")
        or soup.find("table")
    )

    if not table:
        return {}

    details: Dict[str, str] = {}

    for row in table.find_all("tr"):
        cells = row.find_all(["th", "td"])
        if len(cells) < 2:
            continue

        raw_key = cells[0].get_text(strip=True)
        raw_value = cells[1].get_text(" ", strip=True)

        if not raw_key:
            continue

        key = raw_key.replace("\xa0", " ").strip().rstrip(":")
        value = raw_value.replace("\xa0", " ").strip()

        if not key:
            continue

        details[key] = value

    return details


SCHEMA_DESCRIPTION = """
У тебя есть база данных тендеров и поставщиков.

Таблицы и важные поля:

1) Supplier (поставщики)
   - id
   - name (название компании)
   - bin (БИН)
   - region (регион)
   - risk_level (low/medium/high)
   - contracts_count (количество контрактов)
   - total_amount (сумма контрактов)

2) Lot (лоты)
   - id
   - lot_number (номер лота)
   - lot_title (предмет закупки)
   - amount (начальная сумма)
   - customer_name (заказчик)
   - lot_url (ссылка на страницу лота)
   - announcement_title (расширенное описание/название закупки, если есть)

3) Contract (контракты)
   - id
   - lot_id
   - supplier_id
   - final_amount (сумма контракта)
   - signed_at (дата)
   - participants_count (количество участников)
   - has_single_bidder (True, если был один участник)
   - discount_percent (скидка от начальной цены в %)

ТЫ НЕ ИМЕЕШЬ ПРЯМОГО ДОСТУПА к базе. 
Твоя задача — СФОРМИРОВАТЬ ПЛАН, что нужно достать из БД.
План должен быть в виде JSON строго одного из типов:

1) supplier_profile:
   вопросы про одного поставщика.

2) supplier_ranking:
   топ поставщиков по сумме/количеству по ВСЕЙ базе.

3) tenders_by_customer:
   поиск лотов по заказчику.

4) general_stats:
   общая статистика (контрактов, сумм, рисков).

5) lots_by_subject:
   поиск лотов по предмету закупки (по ключевым словам).

6) supplier_by_subject:
   поиск и ранжирование поставщиков по лотам определённой тематики.

7) lot_details:
   подробная информация по одному конкретному лоту
   (если в вопросе явно есть слово "лот" + номер).

8) lot_ranking:
   поиск самых дорогих / дешёвых лотов по всей базе (без тематики).

Если вопрос непонятен или не про тендеры/поставщиков, верни:

   { "query_type": "unknown" }
"""


def safe_int(value: Any, default: int) -> int:
    """Безопасное приведение к int: если нельзя — вернуть default."""
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (ValueError, TypeError):
        return default


def plan_query(user_question: str) -> Dict[str, Any]:
    """
    Просим LLM разобрать вопрос в JSON-план.
    """
    print("PLAN_USER_QUESTION:", user_question)

    prompt = (
        SCHEMA_DESCRIPTION
        + "\n\nВопрос пользователя (на русском):\n"
        + user_question
        + "\n\n"
        + "Выбери ОДИН тип запроса и верни ТОЛЬКО JSON-план.\n"
        + "Если используешь lots_by_subject или supplier_by_subject, заполни поле `keywords` "
          "как список из 3–7 коротких ключевых слов и синонимов.\n"
        + "Если в вопросе есть число (например, 'дай 10 поставщиков'), извлеки его в поле `limit`.\n"
        + "Если пользователь спрашивает ПРО КОНКРЕТНЫЙ лот (есть слово 'лот' и номер типа 81207151-ЗЦП1), "
          "используй тип `lot_details` и положи номер в поле `lot_number`.\n"
        + "Если вопрос про самый дорогой/дешёвый лот или топ N лотов (без тематики), используй тип `lot_ranking`.\n"
    )

    raw = call_gemini(prompt)
    print("PLAN_RAW:", raw)

    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw.replace("json", "", 1).strip()

    try:
        plan = json.loads(raw)
    except json.JSONDecodeError:
        plan = {"query_type": "unknown", "raw": raw}

    print("PLAN_PARSED:", plan)
    return plan


def execute_plan(plan: Dict[str, Any]) -> Dict[str, Any]:
    """
    Выполняем план: делаем ORM-запросы и возвращаем компактные данные
    для LLM (не всю БД).
    """
    qtype = plan.get("query_type")
    print("EXECUTE_PLAN_TYPE:", qtype)

    # 1) Профиль поставщика
    if qtype == "supplier_profile":
        name = plan.get("supplier_name") or ""
        bin_value = plan.get("bin")

        supplier_qs = Supplier.objects.all()
        if bin_value:
            supplier_qs = supplier_qs.filter(bin__icontains=bin_value)
        if name:
            supplier_qs = supplier_qs.filter(name__icontains=name)

        supplier = supplier_qs.first()
        if not supplier:
            return {"type": "supplier_profile", "found": False}

        contracts_qs = supplier.contracts.select_related("lot").order_by("-signed_at")

        agg = contracts_qs.aggregate(
            total_amount=Sum("final_amount"),
            avg_discount=Avg("discount_percent"),
            total_contracts=Count("id"),
            single_count=Count("id", filter=Q(has_single_bidder=True)),
        )

        raw_contracts = list(
            contracts_qs[:30].values(
                "id",
                "signed_at",
                "final_amount",
                "participants_count",
                "has_single_bidder",
                "discount_percent",
                "lot__lot_number",
                "lot__lot_title",
                "lot__customer_name",
            )
        )

        contracts_sample: List[Dict[str, Any]] = []
        for c in raw_contracts:
            c = dict(c)
            sa = c.get("signed_at")
            if sa is not None:
                c["signed_at"] = sa.isoformat()

            fa = c.get("final_amount")
            if fa is not None:
                c["final_amount"] = float(fa)

            dp = c.get("discount_percent")
            if dp is not None:
                c["discount_percent"] = float(dp)

            contracts_sample.append(c)

        return {
            "type": "supplier_profile",
            "found": True,
            "supplier": {
                "id": supplier.id,
                "name": supplier.name,
                "bin": supplier.bin,
                "region": supplier.region,
                "risk_level": supplier.risk_level,
                "contracts_count": supplier.contracts_count,
                "total_amount": float(supplier.total_amount or 0),
            },
            "metrics": {
                "total_contracts": agg["total_contracts"] or 0,
                "total_amount": float(agg["total_amount"] or 0),
                "avg_discount": float(agg["avg_discount"] or 0),
                "single_bidder_share": (
                    (agg["single_count"] or 0) / (agg["total_contracts"] or 1)
                ),
            },
            "contracts_sample": contracts_sample,
        }

    # 2) Рэнкинг поставщиков по всей базе
    if qtype == "supplier_ranking":
        limit = safe_int(plan.get("limit"), 10)
        order_by = plan.get("order_by") or "total_amount"
        if order_by not in ("total_amount", "contracts_count"):
            order_by = "total_amount"

        suppliers = (
            Supplier.objects.all()
            .order_by(f"-{order_by}")[:limit]
            .values(
                "id",
                "name",
                "bin",
                "region",
                "risk_level",
                "contracts_count",
                "total_amount",
            )
        )

        return {
            "type": "supplier_ranking",
            "order_by": order_by,
            "limit": limit,
            "suppliers": [
                {
                    **s,
                    "total_amount": float(s["total_amount"] or 0),
                }
                for s in suppliers
            ],
        }

    # 3) Лоты по заказчику
    if qtype == "tenders_by_customer":
        customer_name = plan.get("customer_name") or ""
        limit = safe_int(plan.get("limit"), 20)

        lots = (
            Lot.objects.filter(customer_name__icontains=customer_name)
            .order_by("-amount")[:limit]
            .values("id", "lot_number", "lot_title", "amount", "customer_name", "lot_url")
        )

        return {
            "type": "tenders_by_customer",
            "customer_name": customer_name,
            "lots": [
                {
                    **l,
                    "amount": float(l["amount"] or 0),
                }
                for l in lots
            ],
        }

    # 4) Общая статистика
    if qtype == "general_stats":
        total_contracts = Contract.objects.count()
        total_amount = Contract.objects.aggregate(s=Sum("total_amount"))["s"] or 0
        total_suppliers = Supplier.objects.count()
        high_risk = Supplier.objects.filter(risk_level="высокий").count()

        return {
            "type": "general_stats",
            "total_contracts": total_contracts,
            "total_amount": float(total_amount),
            "total_suppliers": total_suppliers,
            "high_risk_suppliers": high_risk,
        }

    # 5) Лоты по предмету (овощи, автомобили и т.п.)
    if qtype == "lots_by_subject":
        keywords = plan.get("keywords") or []
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(",") if k.strip()]

        if not keywords:
            kw = (plan.get("keyword") or "").strip()
            keywords = [kw] if kw else []

        if not keywords:
            return {
                "type": "lots_by_subject",
                "found": False,
            }

        q = Q()
        clean_terms: List[str] = []

        for term in keywords:
            base = (term or "").strip()
            if not base:
                continue

            clean_terms.append(base)

            # разные варианты регистра, чтобы поймать и "сыр", и "Сыр"
            variants = {base, base.lower(), base.capitalize()}

            term_q = Q()
            for v in variants:
                term_q |= (
                    Q(lot_title__contains=v)
                )

            q |= term_q


        if not q:
            return {
                "type": "lots_by_subject",
                "found": False,
                "keywords": clean_terms,
            }

        limit = safe_int(plan.get("limit"), 20)
        lots_qs = Lot.objects.filter(q).order_by("-id")[:limit]
        print("limit:",limit)
        lots = list(
            lots_qs.values(
                "id",
                "lot_number",
                "lot_title",
                "amount",
                "customer_name",
                "lot_url",
            )
        )

        return {
            "type": "lots_by_subject",
            "found": len(lots) > 0,
            "keywords": clean_terms,
            "lots": [
                {
                    **l,
                    "amount": float(l["amount"] or 0),
                }
                for l in lots
            ],
        }

    # 6) Поставщики по тематике лотов
    if qtype == "supplier_by_subject":
        keywords = plan.get("keywords") or []
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(",") if k.strip()]

        if not keywords:
            kw = (plan.get("keyword") or "").strip()
            keywords = [kw] if kw else []

        if not keywords:
            return {
                "type": "supplier_by_subject",
                "found": False,
            }

        q = Q()
        clean_terms: List[str] = []
        for term in keywords:
            term = (term or "").strip()
            if not term:
                continue
            clean_terms.append(term)
            q |= (
                Q(lot__lot_title__icontains=term)
                | Q(lot__customer_name__icontains=term)

            )

        if not q:
            return {
                "type": "supplier_by_subject",
                "found": False,
                "keywords": clean_terms,
            }

        limit = safe_int(plan.get("limit"), 5)
        order_by = plan.get("order_by") or "total_amount"
        if order_by not in ("total_amount", "contracts_count"):
            order_by = "total_amount"

        contracts_qs = Contract.objects.filter(q).select_related("supplier", "lot")

        agg = (
            contracts_qs.values(
                "supplier_id",
                "supplier__name",
                "supplier__bin",
                "supplier__region",
                "supplier__risk_level",
            )
            .annotate(
                contracts_count=Count("id", distinct=True),
                total_amount=Sum("final_amount"),
            )
        )

        if order_by == "contracts_count":
            agg = agg.order_by("-contracts_count", "-total_amount")
        else:
            agg = agg.order_by("-total_amount", "-contracts_count")

        top_rows = list(agg[:limit])
        if not top_rows:
            return {
                "type": "supplier_by_subject",
                "found": False,
                "keywords": clean_terms,
            }

        supplier_ids = [row["supplier_id"] for row in top_rows]

        sample_contracts = (
            contracts_qs.filter(supplier_id__in=supplier_ids)
            .select_related("lot")
            .values(
                "supplier_id",
                "lot__lot_number",
                "lot__lot_title",
                "lot__customer_name",
            )
        )

        lots_by_supplier: Dict[int, List[str]] = {}
        lower_keywords = [t.lower() for t in clean_terms]

        for c in sample_contracts:
            sid = c["supplier_id"]
            title = (c["lot__lot_title"] or "").strip()
            number = (c["lot__lot_number"] or "").strip()
            customer = (c["lot__customer_name"] or "").strip()

            text_for_match = (title + " " + customer).lower()
            if not any(k in text_for_match for k in lower_keywords):
                continue
            if not title and not number and not customer:
                continue

            label_parts: List[str] = []
            if number:
                label_parts.append(number)
            if title:
                label_parts.append(title)
            if customer:
                label_parts.append(f"заказчик: {customer}")

            label = " — ".join(label_parts)
            lst = lots_by_supplier.setdefault(sid, [])
            if label not in lst and len(lst) < 3:
                lst.append(label)

        suppliers_data: List[Dict[str, Any]] = []
        for row in top_rows:
            sid = row["supplier_id"]
            lot_titles = lots_by_supplier.get(sid, [])
            suppliers_data.append(
                {
                    "id": sid,
                    "name": row["supplier__name"],
                    "bin": row["supplier__bin"],
                    "region": row["supplier__region"],
                    "risk_level": row["supplier__risk_level"],
                    "contracts_count": row["contracts_count"] or 0,
                    "total_amount": float(row["total_amount"] or 0),
                    "lot_titles": lot_titles,
                }
            )

        if not suppliers_data:
            return {
                "type": "supplier_by_subject",
                "found": False,
                "keywords": clean_terms,
            }

        return {
            "type": "supplier_by_subject",
            "found": True,
            "keywords": clean_terms,
            "order_by": order_by,
            "suppliers": suppliers_data,
        }

    # 7) Детали по одному лоту
    if qtype == "lot_details":
        lot_number = (plan.get("lot_number") or "").strip()
        lot_url = (plan.get("lot_url") or "").strip() or None

        if not lot_number and not lot_url:
            return {
                "type": "lot_details",
                "found": False,
                "reason": "no_lot_number",
            }

        lot = None
        if lot_number:
            lot = (
                Lot.objects.filter(lot_number__icontains=lot_number)
                .order_by("-id")
                .first()
            )

        base_data: Dict[str, Any] = {}
        if lot:
            base_data = {
                "id": lot.id,
                "lot_number": lot.lot_number,
                "lot_title": lot.lot_title,
                "amount": float(lot.amount or 0),
                "customer_name": lot.customer_name,
                "lot_url": lot.lot_url,
            }
            if not lot_url:
                lot_url = lot.lot_url

        scraped: Dict[str, Any] = {}
        try:
            if lot_url:
                scraped = fetch_lot_details_from_site(lot_url) or {}
            elif lot_number:
                scraped = fetch_lot_details_from_site(lot_number) or {}
        except Exception as e:
            print("LOT_SCRAPE_ERROR:", e)

        lot_data = {**base_data, **scraped}

        if not lot_data:
            return {
                "type": "lot_details",
                "found": False,
                "lot_number": lot_number,
            }

        return {
            "type": "lot_details",
            "found": True,
            "lot": lot_data,
        }

    # 8) Рэнкинг лотов (самые дорогие / дешёвые)
    if qtype == "lot_ranking":
        limit = safe_int(plan.get("limit"), 5)
        if limit <= 0:
            limit = 5

        order = (plan.get("order") or "desc").lower()
        if order not in ("asc", "desc"):
            order = "desc"

        lots_qs = Lot.objects.exclude(amount__isnull=True)
        lots_qs = lots_qs.order_by("amount" if order == "asc" else "-amount")

        lots = list(
            lots_qs[:limit].values(
                "id",
                "lot_number",
                "lot_title",
                "amount",
                "customer_name",
                "lot_url",
            )
        )

        return {
            "type": "lot_ranking",
            "order": order,
            "limit": limit,
            "lots": [
                {
                    **l,
                    "amount": float(l["amount"] or 0),
                }
                for l in lots
            ],
        }

    # если ничего не подошло
    return {"type": "unknown"}

def build_answer(user_question: str) -> Dict[str, Any]:
    """
    Полный цикл: план -> запрос в БД -> аналитический ответ модели.
    """
    plan = plan_query(user_question)
    data = execute_plan(plan)

    qtype = data.get("type")
    print("BUILD_ANSWER_TYPE:", qtype)

    # если агент вообще не понял, что делать
    if qtype == "unknown":
        return {
            "answer": "Я не смог распознать запрос. Попробуй сформулировать его про тендеры, лоты или поставщиков.",
            "plan": plan,
            "data": data,
        }

    # --- Профиль поставщика ---
    if qtype == "supplier_profile":
        if not data.get("found"):
            return {
                "answer": "Поставщик по заданным параметрам не найден в базе.",
                "plan": plan,
                "data": data,
            }

        supplier = data.get("supplier", {}) or {}
        metrics = data.get("metrics", {}) or {}
        contracts = data.get("contracts_sample", []) or []

        name = supplier.get("name") or "—"
        bin_value = supplier.get("bin") or "—"
        region = supplier.get("region") or "—"
        risk_level = supplier.get("risk_level") or "unknown"
        total_amount = float(supplier.get("total_amount") or 0)
        total_contracts = int(supplier.get("contracts_count") or 0)

        avg_discount = float(metrics.get("avg_discount") or 0)
        single_share = float(metrics.get("single_bidder_share") or 0.0) * 100

        risk_map = {
            "low": "Низкий",
            "medium": "Средний",
            "high": "Высокий",
        }
        risk_label = risk_map.get(risk_level, risk_level)

        def fmt_money(x: float) -> str:
            return f"{x:,.2f}".replace(",", " ").rstrip("0").rstrip(".")

        lines: List[str] = []

        # шапка
        lines.append(f"**{name}**")
        lines.append("")
        lines.append("**Общая информация:**")
        lines.append(f"- **Наименование:** {name}")
        lines.append(f"- **БИН:** `{bin_value}`")
        lines.append(f"- **Регион:** {region if region else '—'}")
        lines.append(f"- **Уровень риска:** {risk_label}")
        lines.append(f"- **Всего контрактов:** {total_contracts}")
        lines.append(f"- **Общая сумма контрактов:** {fmt_money(total_amount)} ₸")
        lines.append("")

        # ключевые показатели
        lines.append("**Ключевые показатели участия:**")
        lines.append(f"- **Средний дисконт:** {avg_discount:.2f}%")
        lines.append(
            f"- **Доля контрактов с единственным участником:** {single_share:.1f}%"
        )
        lines.append("")

        # примеры контрактов
        if contracts:
            lines.append("**Примеры контрактов:**")
            for idx, c in enumerate(contracts[:5], start=1):
                lot_number = c.get("lot__lot_number") or "—"
                lot_title = c.get("lot__lot_title") or "Без названия"
                customer = (
                    c.get("lot__lot_customer_name")
                    or c.get("lot__customer_name")
                    or "—"
                )
                signed_at = c.get("signed_at") or ""
                fa = float(c.get("final_amount") or 0)

                lines.append(
                    f"{idx}. **№{lot_number}** — {lot_title} — "
                    f"{fmt_money(fa)} ₸ — {customer}"
                    + (f" — {signed_at}" if signed_at else "")
                )
            lines.append("")

        # небольшой комментарий от LLM (2–3 пункта)
        try:
            compact_json = json.dumps(data, ensure_ascii=False)
            system_msg = (
                "Ты помощник по госзакупкам. Тебе уже сформировали профиль поставщика "
                "с основной статистикой и примерами контрактов.\n"
                "Нужно добавить только небольшой аналитический блок.\n\n"
                "Верни текст строго в формате:\n"
                "Краткий комментарий:\n"
                "- ...\n"
                "- ...\n"
                "(2–3 маркованных пункта, без повторения цифр из статистики)."
            )
            user_msg = (
                f"Вопрос пользователя:\n{user_question}\n\n"
                "Вот данные по поставщику (JSON):\n"
                f"{compact_json}"
            )
            comment = call_gemini(system_msg + "\n\n" + user_msg).strip()
        except Exception:
            comment = ""

        if comment:
            lines.append(comment)

        answer_text = "\n".join(lines)
        return {
            "answer": answer_text,
            "plan": plan,
            "data": data,
        }

    # --- Поставщики по тематике лотов ---
    if qtype == "supplier_by_subject":
        suppliers = data.get("suppliers", [])
        keywords = data.get("keywords") or plan.get("keywords") or []
        keywords_text = ", ".join(keywords) if keywords else user_question

        if not suppliers:
            return {
                "answer": f"Поставщики по запросу «{keywords_text}» не найдены.",
                "plan": plan,
                "data": data,
            }

        lines: List[str] = [
            f"Рекомендованные поставщики по запросу «{keywords_text}»:",
            "",
        ]

        for i, s in enumerate(suppliers, start=1):
            name = s.get("name") or "—"
            bin_value = s.get("bin") or "—"
            region = s.get("region") or "—"
            risk = s.get("risk_level") or "—"
            total_amount = s.get("total_amount") or 0
            contracts_count = s.get("contracts_count") or 0
            lot_titles = s.get("lot_titles") or []

            lines.append(
                f"{i}. {name}\n"
                f"   БИН: {bin_value}\n"
                f"   Регион: {region}\n"
                f"   Сумма контрактов по теме: {total_amount:,.0f} ₸\n"
                f"   Контрактов по теме: {contracts_count}\n"
                f"   Уровень риска: {risk}"
            )

            if lot_titles:
                lines.append("   Лоты по теме:")
                for lt in lot_titles:
                    lines.append(f"   - {lt}")

            lines.append("")

        compact_json = json.dumps(
            {"keywords": keywords, "suppliers": suppliers},
            ensure_ascii=False,
        )

        system_msg = (
            "Ты помощник по госзакупкам.\n"
            "Список поставщиков, который тебе передали в JSON, УЖЕ отфильтрован "
            "по нужной тематике лотов (например, автомобили). "
            "Не пиши, что невозможно определить специализацию.\n\n"
            "Нужно СФОРМИРОВАТЬ ТОЛЬКО блок 'Краткий комментарий:' с 2–3 "
            "маркованными пунктами. Не повторяй список поставщиков."
        )

        user_msg = (
            f"Вопрос пользователя:\n{user_question}\n\n"
            "Вот агрегированные данные по поставщикам (JSON):\n"
            f"{compact_json}\n\n"
            "Верни только текст вида:\n"
            "Краткий комментарий:\n"
            "- ...\n"
            "- ...\n"
            "(без каких-либо других префиксов/пояснений)."
        )

        try:
            comment = call_gemini(system_msg + "\n\n" + user_msg)
        except Exception:
            comment = ""

        answer = "\n".join(lines)
        if comment:
            answer += "\n" + comment.strip()

        return {
            "answer": answer,
            "plan": plan,
            "data": data,
        }

    # --- Лоты по предмету ---
    if qtype == "lots_by_subject":
        lots = data.get("lots", [])
        keywords = data.get("keywords") or plan.get("keywords") or []
        keywords_text = ", ".join(keywords) if keywords else user_question

        if not lots:
            return {
                "answer": f"Лоты по запросу «{keywords_text}» не найдены.",
                "plan": plan,
                "data": data,
            }

        def fmt_money(x: float) -> str:
            return f"{x:,.2f}".replace(",", " ").rstrip("0").rstrip(".")

        amounts = [float(l.get("amount") or 0) for l in lots]
        min_amount = min(amounts)
        max_amount = max(amounts)
        total_amount = sum(amounts)

        customers = [l.get("customer_name") or "—" for l in lots]
        top_customers = [name for name, _ in Counter(customers).most_common(3)]

        lines: List[str] = []
        lines.append(
            f"Найдено {len(lots)} лотов по запросу «{keywords_text}»."
        )
        lines.append("")
        lines.append("Краткий анализ:")
        lines.append(
            f"- Диапазон сумм: {fmt_money(min_amount)} ₸ – {fmt_money(max_amount)} ₸."
        )
        lines.append(
            f"- Общая сумма по найденным лотам: {fmt_money(total_amount)} ₸."
        )
        if top_customers:
            lines.append(
                "- Наиболее частые заказчики: " + "; ".join(top_customers)
            )

        answer_text = "\n".join(lines)

        return {
            "answer": answer_text,
            "plan": plan,
            "data": data,
        }

    # --- Детали одного лота ---
    if qtype == "lot_details":
        if not data.get("found"):
            lot_number = data.get("lot_number") or "этот лот"
            return {
                "answer": f"Не удалось найти подробную информацию про {lot_number}. "
                          f"Попробуй указать точный номер лота или ссылку.",
                "plan": plan,
                "data": data,
            }

        lot = data.get("lot", {}) or {}

        def fmt_money(x: float) -> str:
            return f"{x:,.2f}".replace(",", " ").rstrip("0").rstrip(".")

        lot_number = lot.get("lot_number") or "—"
        title = lot.get("lot_title") or "Без названия"
        amount = float(lot.get("amount") or 0)
        customer = lot.get("customer_name") or "—"
        url = lot.get("lot_url") or "—"

        quantity = lot.get("quantity")
        unit = lot.get("unit")
        delivery_place = lot.get("delivery_place")
        delivery_terms = lot.get("delivery_terms")
        funding = lot.get("funding_source")
        requirements = lot.get("requirements")

        lines: List[str] = []
        lines.append(f"**Лот {lot_number}**")
        lines.append("")
        lines.append(f"**Предмет закупки:** {title}")
        lines.append(f"**Заказчик:** {customer}")
        lines.append(f"**Сумма:** {fmt_money(amount)} ₸")

        if quantity or unit:
            lines.append(
                f"**Количество:** {quantity or '—'} {unit or ''}".strip()
            )
        if delivery_place:
            lines.append(f"**Место поставки:** {delivery_place}")
        if delivery_terms:
            lines.append(f"**Сроки/условия поставки:** {delivery_terms}")
        if funding:
            lines.append(f"**Источник финансирования:** {funding}")
        if requirements:
            lines.append(f"**Основные требования к поставщику:** {requirements}")
        if url and url != "—":
            lines.append(f"**Ссылка на лот:** {url}")

        # небольшой комментарий
        try:
            compact_json = json.dumps(lot, ensure_ascii=False)
            system_msg = (
                "Ты помощник по госзакупкам. Тебе дали структуру с данными по одному лоту.\n"
                "Нужно коротко прокомментировать лот: на что обратить внимание, "
                "есть ли необычные моменты (сроки, сумма, требования).\n\n"
                "Верни текст строго в формате:\n"
                "Краткий комментарий:\n"
                "- ...\n"
                "- ...\n"
                "(2–3 маркованных пункта)."
            )
            user_msg = (
                f"Вопрос пользователя:\n{user_question}\n\n"
                f"Данные по лоту (JSON):\n{compact_json}"
            )
            comment = call_gemini(system_msg + "\n\n" + user_msg).strip()
        except Exception:
            comment = ""

        if comment:
            lines.append("")
            lines.append(comment)

        answer_text = "\n".join(lines)
        return {
            "answer": answer_text,
            "plan": plan,
            "data": data,
        }
    if qtype == "lot_ranking":
        lots = data.get("lots", []) or []
        order = (data.get("order") or "desc").lower()
        limit = data.get("limit") or len(lots) or 0

        def fmt_money(x: float) -> str:
            return f"{x:,.2f}".replace(",", " ").rstrip("0").rstrip(".")

        if not lots:
            return {
                "answer": "Не удалось найти лоты в базе для расчёта рэнкинга.",
                "plan": plan,
                "data": data,
            }

        lines: list[str] = []

        if limit == 1:
            # формулировка для одного лота
            prefix = "Самый дорогой лот" if order == "desc" else "Самый дешёвый лот"
            l = lots[0]
            number = l.get("lot_number") or "—"
            title = l.get("lot_title") or "Без названия"
            amount = float(l.get("amount") or 0)
            customer = l.get("customer_name") or "—"
            url = l.get("lot_url") or ""

            header = f"{prefix}: №{number} — «{title}»"
            lines.append(header)
            lines.append("")
            lines.append(f"- Сумма: {fmt_money(amount)} ₸")
            lines.append(f"- Заказчик: {customer}")
            if url:
                lines.append(f"- Ссылка: {url}")
        else:
            # формулировка для топа
            if order == "desc":
                lines.append(f"Топ {len(lots)} самых дорогих лотов:")
            else:
                lines.append(f"Топ {len(lots)} самых дешёвых лотов:")
            lines.append("")

            for idx, l in enumerate(lots, start=1):
                number = l.get("lot_number") or "—"
                title = l.get("lot_title") or "Без названия"
                amount = float(l.get("amount") or 0)
                customer = l.get("customer_name") or "—"
                url = l.get("lot_url") or ""

                line = (
                    f"{idx}. №{number} — «{title}» — {fmt_money(amount)} ₸ — {customer}"
                )
                if url:
                    line += f" — {url}"
                lines.append(line)

        answer_text = "\n".join(lines)
        return {
            "answer": answer_text,
            "plan": plan,
            "data": data,
        }
    # --- fallback для остальных типов ---
    compact_json = json.dumps(data, ensure_ascii=False)

    system_msg = (
        "Ты помощник-аналитик по тендерам и госзакупкам. "
        "Отвечай по существу, структурированно, без лишней воды. "
        "Не упоминай внутренние поля JSON (type, found, lots и т.п.)."
    )

    user_msg = (
        f"Вопрос пользователя:\n{user_question}\n\n"
        "Вот данные из базы (JSON). Проанализируй их и ответь на вопрос.\n\n"
        f"{compact_json}"
    )

    prompt = system_msg + "\n\n" + user_msg
    answer_text = call_gemini(prompt)

    return {
        "answer": answer_text,
        "plan": plan,
        "data": data,
    }
