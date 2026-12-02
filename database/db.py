import os
from pymongo import MongoClient
from dotenv import load_dotenv
load_dotenv()


database = MongoClient(os.getenv("MONGODB_URI"))[os.getenv("MONGODB_DB_NAME")]



