from searchApi import SearchAPI
from database import Database
import math
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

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
        elif minimum_links <= 70:
            num_of_additional_links = math.ceil(minimum_links * 0.3)
        elif minimum_links > 70 and minimum_links <= 100:
            num_of_additional_links = 0

        target_num = minimum_links + num_of_additional_links
        user_email = job_details.get('email',"")
        print(f"harvesting query: {query} for job id:{job_id} with target num:{target_num}")
        start = 1
        links_lock = Lock()
      
        while len(new_links) < target_num and start <= 100: #limit to 100 pages to avoid excessive scraping
            links = self.search_api.search_engines(query, start)
            start+=1
            
            if not links:
                print(f"no links found for search query:{query} job id:{job_id}")
                result = f"no links found for search query:{query} job id:{job_id}"
                continue

            def clean_links(link):
                with links_lock:
                    if len(new_links) >= target_num:
                        print("Reached target school count during harvesting")
                        return
                
                exists = self.db.url_exists(user_email, query, link)
                if not exists:
                    with links_lock:
                        if len(new_links) < target_num:
                            new_links.append(link)
                            self.db.add_url(link, job_id, query)
                else:
                    print(f"{link} has already been scrapped")

                    
            with ThreadPoolExecutor(max_workers=10) as executor:
                futures = [executor.submit(clean_links, link) for link in links]
                # Wait for all threads to complete before continuing
                for future in futures:
                    future.result()
            
            new_links = list(set(new_links)) #remove duplicates
            if len(new_links) >= max_urls_per_query:
                break

        if len(new_links) == 0:
            result = f"no new links found for search query:{query} job id:{job_id}"
            self.db.mark_job_completed(job_id,"failed")
        else:
            result = f"found {len(new_links)} new urls for search query:{query} job id:{job_id}"

        return {"result": result, "urls": new_links, "job_id": job_id}