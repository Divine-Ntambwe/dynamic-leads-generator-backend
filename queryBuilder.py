class queryBuilder:

    def generate_queries(self,data):
        details = data
        extra = data.get("extra_details",{})
        print("extra",extra)
        queries = []
          
        full_loc = extra.get('location', '')
        loc = full_loc[:full_loc.find(",")]
        ind = extra.get('industry', '')
        pos = extra.get('job_position', '')
        title = extra.get('job_title', '')
        size = extra.get('employee_range')
        terms = extra.get('custom_keywords')
        lead_type= details.get('lead_type','')
        
        # for the industry in the specific location if looking for business leads
        if lead_type == "business":
            if ind and loc and size:
                scale_term = "large" if size > 500 else "small" if size < 50 else ""
                if scale_term:
                    queries.append(f"{scale_term} {ind} companies in {loc} -job -hiring")

            elif ind and loc:
                queries.append(f"{ind} companies in {loc} -job -hiring")


        if lead_type == "people":
            if title and pos and loc and ind:
                # queries.append(f'people {ind} company {title} of {pos} in {loc} contact directory -job -hiring' )
                queries.append(f'site:za.linkedin.com people - {ind} company {title} of {pos} in {loc} contact directory -job -hiring' )
            elif pos and loc and ind:
                # queries.append(f'people {ind} company {pos} in {loc} contact directory -job -hiring')
                queries.append(f'site:za.linkedin.com people - {pos} in {ind} company in {loc} contact directory -job -hiring')
            elif loc and ind and title:
                # queries.append(f'people {ind} company {title} in {loc} contact directory -job -hiring')
                queries.append(f'site:za.linkedin.com people - {title} in {ind} company in {loc} contact directory -job -hiring')
            elif loc and pos:
                # queries.append(f'people {pos} in {loc} contact directory -job -hiring')
                queries.append(f'site:za.linkedin.com people - {pos} in {loc} contact directory -job -hiring')
            elif ind and pos:
                # queries.append(f'people {pos} in {ind} company contact directory -job -hiring')
                queries.append(f'site:za.linkedin.com people - {pos} in {ind} company contact directory -job -hiring')
            elif ind and title:
                # queries.append(f'people {title} in {ind} company contact directory -job -hiring')
                queries.append(f'site:za.linkedin.com people - {title} of {ind} company contact directory -job -hiring')
            elif loc and title:
                # queries.append(f'people {title} in {loc} contact directory -job -hiring')
                queries.append(f'site:za.linkedin.com people - {title} in {loc} contact directory -job -hiring')

        if lead_type == "custom" and terms and loc:
            queries.append(f"{terms} in {loc}")
        elif lead_type == "custom" and terms:
            queries.append(f"{terms}")
        return set(q for q in queries if q.strip())