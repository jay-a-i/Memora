import time
from datetime import datetime, timezone

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)

Time_1 = _utcnow()
print(f"Time 1: {Time_1}")
time.sleep(10)
Time_2 = _utcnow()
print(f"Time 2: {Time_2}")

diff = Time_2 - Time_1

print(f"Difference: {diff}")
print(Time_1 < Time_2)
print(Time_1 > Time_2)