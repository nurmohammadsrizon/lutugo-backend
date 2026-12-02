import os

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()


class MongoDatabase:
    client: MongoClient | None = None
    db = None


mongodb = MongoDatabase()


def connect_to_mongo() -> None:
    """Connect to MongoDB using environment configuration.

    Reads MONGODB_URI and MONGODB_DB_NAME from the environment (or .env).
    Called automatically when the FastAPI application starts.
    """
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    db_name = os.getenv("MONGODB_DB_NAME", "lutugo")

    mongodb.client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    mongodb.client.admin.command("ping")
    mongodb.db = mongodb.client[db_name]
    print(f"Connected to MongoDB: {db_name}")


def close_mongo_connection() -> None:
    """Close the MongoDB connection.

    Called automatically when the FastAPI application shuts down.
    """
    if mongodb.client is not None:
        mongodb.client.close()
        mongodb.client = None
        mongodb.db = None
        print("MongoDB connection closed")
