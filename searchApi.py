# -------------------------------
# Search API setup (SerpAPI)
# -------------------------------
from urllib import response
import os
import requests
from dotenv import load_dotenv
from database import Database
import http.client
import json
load_dotenv()

class SearchAPI:
    def __init__(self):
        self.db = Database()


    # SERPAPI_KEY = "c954f755cdd0317ea32b4c1bcffd9abe4cc4fb01ecbadf3379cbf9700050a98e"
    
    SERPERAPI_KEY = os.getenv("SERPERAPI_KEY")
    
    
    def search_engines(self, query,start=1):
        try:
            conn = http.client.HTTPSConnection("google.serper.dev")
            payload = json.dumps([
            {
                "q": query,
                "page": start
            }
            ])

            headers = {
            'X-API-KEY': self.SERPERAPI_KEY,
            'Content-Type': 'application/json'
            }

            conn.request("POST", "/search", payload, headers)
            res = conn.getresponse()
            data = res.read()
            results = json.loads(data.decode("utf-8"))[0].get("organic", [])
            print("RESULTS", results)
            urls = []
            for result in results:
                link = result.get("link")
                if link and not any(x in link.lower() for x in [
                     "instagram.com"
                    "google.com", "youtube.com", "twitter.com"
                ]):
                    urls.append(link)
            return urls
        except Exception as e:
            print(f"Error during search: {e}")        