import asyncio
import json
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.db.async_session import AsyncSessionLocal, async_engine
from app.schemas.catalog import CatalogDocument
from app.services.catalog import import_catalog
from app.services.errors import ServiceError


CATALOG_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "queries.json"
)

CITY_SUFFIXES = {
    "_saratov": "saratov",
    "_engels": "engels",
}


def load_document() -> CatalogDocument:
    if not CATALOG_PATH.is_file():
        raise ValueError(f"JSON-файл не найден: {CATALOG_PATH}")

    data = json.loads(
        CATALOG_PATH.read_text(encoding="utf-8-sig")
    )

    # Проверяем структуру до обработки городов.
    document = CatalogDocument.model_validate(data)
    normalized = document.model_dump(exclude_unset=True)

    unresolved = []
    city_counts = {}

    for query in normalized["queries"]:
        city_id = query.get("city_id")

        if city_id is None:
            city_id = next(
                (
                    city
                    for suffix, city in CITY_SUFFIXES.items()
                    if query["id"].endswith(suffix)
                ),
                None,
            )

        if city_id is None:
            unresolved.append(query["id"])
            continue

        query["city_id"] = city_id
        city_counts[city_id] = city_counts.get(city_id, 0) + 1

    if unresolved:
        raise ValueError(
            "Не удалось определить город для фраз: "
            + ", ".join(unresolved)
            + ". Укажи у них city_id в JSON "
            "или используй ID с окончанием _saratov / _engels. "
            "Данные в БД не изменены."
        )

    document = CatalogDocument.model_validate(normalized)

    print(f"Файл: {CATALOG_PATH}")
    print(f"Категорий: {len(document.categories)}")
    print(f"Фраз: {len(document.queries)}")

    for city_id, count in sorted(city_counts.items()):
        print(f"  {city_id}: {count} фраз")

    return document


async def main() -> None:
    try:
        document = load_document()

        async with AsyncSessionLocal() as session:
            try:
                report = await import_catalog(
                    payload=document,
                    mode="upsert",
                    session=session,
                )
            except Exception:
                await session.rollback()
                raise

        print("\nИмпорт успешно завершён:")
        for name, value in report.model_dump().items():
            print(f"  {name}: {value}")

    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (
        OSError,
        ValueError,
        ValidationError,
        ServiceError,
        SQLAlchemyError,
    ) as exc:
        message = getattr(exc, "detail", None) or str(exc)
        print(f"\nОшибка импорта: {message}")
        raise SystemExit(1)