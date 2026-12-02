import asyncio

from app.core.config import get_settings
from app.db import mongo
from app.db.seeds import seed_locations as write_locations


async def seed_locations() -> None:
    await mongo.init_database(get_settings())
    if mongo.mongo_client is None:
        raise RuntimeError("MongoDB client was not initialized")
    database = mongo.mongo_client[get_settings().mongodb_db_name]
    count = await write_locations(database)
    print(f"Seeded {count} verified location records")


async def main() -> None:
    try:
        await seed_locations()
    finally:
        await mongo.close_mongo()


if __name__ == "__main__":
    asyncio.run(main())
