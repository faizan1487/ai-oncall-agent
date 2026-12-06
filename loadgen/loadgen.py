import os
import time
import urllib.error
import urllib.request

TARGET = os.getenv("TARGET_URL", "http://demo-api:8000/items")
RPS = float(os.getenv("RPS", "4"))

while True:
    try:
        urllib.request.urlopen(TARGET, timeout=5).read()
    except (urllib.error.URLError, OSError):
        pass
    time.sleep(1 / RPS)
