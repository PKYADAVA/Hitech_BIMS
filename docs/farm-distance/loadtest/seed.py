"""Fill the scratch load-test database: 40 farms, N logins with ready sessions.
Run:  manage.py shell --settings=fd_settings < seed.py   (FD_DB=fd_perf)"""
import json, os, random
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from broiler.models import Branch, BroilerFarm, Farmer, Region, Supervisor

N = int(os.environ.get("PERF_USERS", "30"))
random.seed(7)
region, _ = Region.objects.get_or_create(description="Perf")
branch, _ = Branch.objects.get_or_create(branch_name="Perf Branch", defaults={"region": region, "prefix": "PRF"})
sup, _ = Supervisor.objects.get_or_create(branch=branch, name="Perf sup")
farmer, _ = Farmer.objects.get_or_create(farmer_name="Perf Farmer")
if BroilerFarm.objects.filter(farm_name__startswith="Perf Farm").count() < 40:
    for i in range(40):
        BroilerFarm.objects.create(branch=branch, supervisor=sup, farmer=farmer, region=region, line="L1",
            farm_name=f"Perf Farm {i:02d}", farm_capacity=5000,
            farm_latitude=round(26.0 + random.random() * 1.2, 6), farm_longitude=round(82.0 + random.random() * 1.2, 6))
User = get_user_model()
out = []
for i in range(N):
    name = f"perf_u{i:02d}"
    user, _ = User.objects.get_or_create(username=name, defaults={"email": f"{name}@x.com", "is_superuser": True, "is_staff": True})
    if not user.is_superuser:
        user.is_superuser = user.is_staff = True; user.save()
    s = SessionStore()
    s["_auth_user_id"] = str(user.pk)
    s["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
    from django.contrib.auth import HASH_SESSION_KEY
    s[HASH_SESSION_KEY] = user.get_session_auth_hash()
    s.create()
    out.append({"user": name, "session": s.session_key})
farms = list(BroilerFarm.objects.filter(farm_name__startswith="Perf Farm").values_list("id", "farm_latitude", "farm_longitude"))
open(os.environ["PERF_OUT"], "w").write(json.dumps({"users": out, "farms": [[a, float(b), float(c)] for a, b, c in farms]}))
print("seeded", len(out), "users", len(farms), "farms")
