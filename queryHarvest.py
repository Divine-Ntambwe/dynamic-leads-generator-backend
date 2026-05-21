from searchApi import SearchAPI
from database import Database
import math

class queryHarvest:
    def __init__(self: int = None):
        self.db = Database()
        self.search_api = SearchAPI()

    def harvest_query(self, query,job_details,job_id, max_urls_per_query=100):
       
        
        result = ""
        new_links = []
        num_of_additional_links = 0
        minimum_links = job_details.get('target_num',1)


        if minimum_links < 30:
            num_of_additional_links = 10 
        else:
            num_of_additional_links = math.ceil(minimum_links * 0.3)
        

        target_num = minimum_links + num_of_additional_links
        user_email = job_details.get('email',"")
        print(f"harvesting query: {query} for job id:{job_id} with target num:{target_num}")
        start = 1
      
        while len(new_links) < target_num and len(new_links) < max_urls_per_query and start < 100: #limit to first 100 results to avoid excessive scraping
            links = self.search_api.search_google(query, start)
            start+=10
            
            
            if not links:
                print(f"no links found for search query:{query} job id:{job_id}")
                result = f"no links found for search query:{query} job id:{job_id}"
                continue

            count = 0
            for link in links:
                if count >= target_num:
                    print("Reached target school count during harvesting")
                    break

                from utils import hash_url
                url_hash = hash_url(link)
                exists = self.db.url_exists( user_email,query, link)
                if not exists:
                    count+=1
                    new_links.append(link)
                    self.db.add_url(link, job_id, query)
                else:
                    print(f"{link} has already been scrapped")
            new_links = list(set(new_links)) #remove duplicates
            if len(new_links) >= max_urls_per_query:
                break

        if len(new_links) == 0:
            result = f"no new links found for search query:{query} job id:{job_id}"
            self.db.mark_job_completed(job_id,"failed")
        else:
            result = f"found {len(new_links)} new urls for search query:{query} job id:{job_id}"
            print

        return {"result": result, "urls": new_links, "job_id": job_id}