from pymongo import MongoClient
from dotenv import load_dotenv
load_dotenv()
import os

database = MongoClient(os.getenv("MONGODB_URI"))[os.getenv("MONGODB_DB_NAME")]["users"]

def show_users():
    datas = []

    for data in database.find():
        datas.append(data)


    print(datas)

usr = database.insert_one({"name": "srizon", "id": "101"})

show_users()

