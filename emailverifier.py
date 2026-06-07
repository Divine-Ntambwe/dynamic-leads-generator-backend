import requests
import os

class EmailVerifier:
    def __init__(self):
        pass
    def verify_email(self, email):
        email_verifier_api_key = os.environ.get("EMAIL_VERIFIER_API_KEY")
        try:
            response = requests.get(f"https://api.myemailverifier.com/api/validate_single.php?apikey={email_verifier_api_key}&email={email}")

            if response.status_code == 200:
                data = response.json()
                if data.get("Status") == "valid":
                    return True
                else:
                    return False
            else: 
                raise Exception(f"Email verification API returned status code {response.status_code}")
        except Exception as e:
            print(f"Error verifying email: {e}")
            return False
        
