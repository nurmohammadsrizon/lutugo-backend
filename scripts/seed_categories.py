import asyncio

from app.core.config import get_settings
from app.db import mongo
from app.db.seeds import CATEGORIES
from app.db.seeds import seed_categories as write_categories


async def main() -> None:
    try:
        await mongo.init_database(get_settings())
        if mongo.mongo_client is None:
            raise RuntimeError("MongoDB client was not initialized")
        database = mongo.mongo_client[get_settings().mongodb_db_name]
        await write_categories(database)
        print(f"Seeded {len(CATEGORIES)} category records")
    finally:
        await mongo.close_mongo()


if __name__ == "__main__":
    asyncio.run(main())
