from multiprocessing import connection

import asyncpg
import ssl
import os
from dotenv import load_dotenv
import json
import psycopg2
from psycopg2.extras import Json
# from psycopg2.extras import Jsonb

load_dotenv()

ssl_ctx = ssl.create_default_context()
ssl_ctx.check_hostname = False
ssl_ctx.verify_mode = ssl.CERT_NONE

class Database:
    DATABASE_URL = os.getenv("DATABASE_URL")

    def __init__(self):
        pass

    def add_url(self, url, job_id, query):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO visited_urls (url,visited_at,job_id,scrapped,query)
                        VALUES (%s,CURRENT_TIMESTAMP,%s,%s,%s)
                        RETURNING id
                        """,
                        (url, job_id, False, query),
                    )
                    result = cur.fetchone()
                    conn.commit()
                    if result is not None:
                        return result[0]
                    else:
                        return 0
        except Exception as e:
            print(f"Error adding URL: {e}")
            return 0

    def url_exists(self, user_email, query_str, url, job_id=None):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    # takes the job_id of a url that exists with the same query and url
                    sql = """
                    SELECT job_id FROM visited_urls 
                    WHERE 
                        scrapped = TRUE
                        AND query = %s 
                        AND url = %s
                    LIMIT 1;
                    """
                    cur.execute(sql, (query_str, url))
                    result = cur.fetchone()
                    if result is None:
                        return False
                    else:
                        job_id = result[0]

                    # if they url was found it checks if the job id belongs to the user
                    cur.execute("""
                        SELECT * FROM jobs WHERE id = %s
                    """, (job_id,))
                    final_result = cur.fetchone()
                    return final_result is not None
        except Exception as e:
            print(f"Error checking if URL exists: {e}")
            return False

    def mark_url_visited(self, url, job_id):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE visited_urls SET scrapped= %s WHERE url = %s AND job_id=%s",
                        (True, url, job_id),
                    )
                    conn.commit()
        except Exception as e:
            print(f"Error marking URL as visited: {e}")

    def school_exists(self, fingerprint):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM schools WHERE fingerprint=%s", (fingerprint,))
                    return cur.fetchone() is not None
        except Exception as e:
            print(f"Error checking if school exists: {e}")
            return False

    def bulk_insert_leads(self, leads):
        try:
            print("Inserting leads...")
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    required_fields = ['job_id', 'job_name', 'lead_type', 'email', 'phone', 'website', 'organization_name', 'job_position', 'notes']

                    for lead in leads:
                        if lead is not None:
                            if lead.get('organization_name') is None and lead.get('name') is not None:
                                lead['organization_name'] = lead.get('name')
                            for field in required_fields:
                                if field not in lead:
                                    lead[field] = None

                    if leads:
                        cur.executemany(
                            """
                            INSERT INTO leads (job_id, job_name, lead_type, email, phone, url, organization_name, job_position, notes)
                            VALUES (%(job_id)s, %(job_name)s, %(lead_type)s, %(email)s, %(phone)s, %(website)s, %(organization_name)s, %(job_position)s, %(notes)s)
                            """,
                            leads,
                        )
                        conn.commit()

            return len(leads)
        except Exception as e:
            print(f"Error bulk inserting leads: {e}")
            return 0

    
    def get_leads_count(self, job_id):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM leads WHERE job_id = %s", (job_id,))
                    return cur.fetchone()[0]
        except Exception as e:
            print(f"Error getting leads count: {e}")
            return 0
    
    def get_rerun_leads_count(self, job_id, job_time):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM leads WHERE job_id = %s AND created_at < %s ", (job_id, job_time))
                    return cur.fetchone()[0]
        except Exception as e:
            print(f"Error getting rerun leads count: {e}")
            return 0

    def get_query_progress(self, query):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT last_start_position, completed FROM query_progress WHERE query = %s", (query,)
                    )
                    result = cur.fetchone()
                    print("result", result)
                    return result if result else (0, False)
        except Exception as e:
            print(f"Error getting query progress: {e}")
            return (0, False)

    def create_job(self, job_details):
        try:
            print("Creating job with details:", job_details)
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO jobs (user_email, name, lead_type, status, triggered_at, updated_at, target_leads,job_details)
                        VALUES (%s, %s, %s,%s,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,%s,%s)
                        RETURNING id
                        """,
                        (
                            job_details.get('email'),
                            job_details.get('job_name'),
                            job_details.get('lead_type'),
                            "running",
                            job_details.get('target_num'),
                            Json(job_details.get('extra_details',"")),
                        ),
                    )
                    result = cur.fetchone()
                    conn.commit()
                    return result[0] if result else 0
        except Exception as e:
            print(f"Error creating job: {e}")
            return 0
    
    def re_run_job(self, job_id, user_email):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                            SELECT user_email,name,lead_type,target_leads FROM jobs WHERE id = %s AND user_email = %s
                                """, (job_id, user_email))
                    result = cur.fetchone()
                    if result is None:
                        return None
                    else:
                        job_details = {
                            "email":result[0],
                            "job_name":result[1],
                            "lead_type":result[2],
                            "target_num": result[3]
                        }
                        cur.execute("""
                            SELECT query, completed FROM visited_urls WHERE job_id = %s LIMIT 1
                                    """, (job_id,))
                        query_result = cur.fetchall()
                
                        if len(query_result) == 0:
                            return None
                        else:
                            cur.execute(
                                """
                UPDATE jobs SET status = 'running' WHERE user_email = %s and id=%s
                """, (user_email,job_id)
                            )
                            conn.commit()
                            print([query_result[0][0],job_details])
                            return [query_result[0][0],job_details]
        except Exception as e:
            print(f"Error re-running job: {e}")
            return None
                    
    def update_query_progress(self, job_id, start_position, completed=False):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE query_progress SET last_start_position = %s, completed = %s, updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s
                        """,
                        (start_position, completed, job_id),
                    )
                    conn.commit()
        except Exception as e:
            print(f"Error updating query progress: {e}")

    def mark_job_completed(self, job_id, status, final_count=0):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE jobs SET status = %s, updated_at = CURRENT_TIMESTAMP, leads = %s
                        WHERE id = %s
                        """,
                        (status, final_count, job_id),
                    )
                    conn.commit()
        except Exception as e:
            print(f"Error marking job as completed: {e}")

    def update_job(self, job_id, status):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE jobs SET status = %s, updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s
                        """,
                        (status, job_id)
                    )
                    conn.commit()
        except Exception as e:
            print(f"Error updating job: {e}")

    def increment_job_leads(self, job_id):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE jobs SET leads = leads + 1 WHERE id = %s",
                        (job_id,)
                    )
                    conn.commit()
        except Exception as e:
            print(f"Error incrementing job leads: {e}")
   
    def look_for_unfinished(self):
        try:
            with psycopg2.connect(self.DATABASE_URL) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM query_progress")
                    pass
        except Exception as e:
            print(f"Error looking for unfinished jobs: {e}")

    # def new_email(self):
    #     try:
    #         with psycopg2.connect(self.DATABASE_URL) as conn:
    #             with conn.cursor() as cur:
    #                 cur.execute("SELECT id,email FROM leads WHERE email IS NOT NULL")
    #                 emails_arr = cur.fetchall()
    #                 for i in emails_arr:
    #                     (id,emails) = i
    #                     print(id)
    #                     if emails is not None:
    #                         obj = []
    #                         for email in emails:
    #                             obj.append({"email": email, "verified":True})
    #                         print(obj)
    #                         cur.execute("UPDATE leads SET emails = %s WHERE id = %s", (Jsonb(obj),id))
    #                     break
    #                 conn.commit()
    #     except Exception as e:
    #         print(f"Error looking for unfinished jobs: {e}")


# Database().new_email()

# --- Helper to create tables on startup ---
async def init_db(pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                name TEXT,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS visited_urls (
                id SERIAL PRIMARY KEY,
                url TEXT,
                url_hash TEXT UNIQUE NOT NULL
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS schools (
                id SERIAL PRIMARY KEY,
                name TEXT,
                email TEXT,
                phone TEXT,
                website TEXT,
                fingerprint TEXT UNIQUE NOT NULL
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS query_progress (
                query TEXT PRIMARY KEY,
                last_start_position INT DEFAULT 0,
                completed BOOLEAN DEFAULT FALSE,
                updated_at TIMESTAMP
            )
        """)
