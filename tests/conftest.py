import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["LOCAL_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["AI_PROVIDER"] = "standin"
os.environ["DISABLE_WORKER"] = "1"
os.environ["AI_RETRY_DELAY_SECONDS"] = "0"   # no real sleeping in tests
os.environ.pop("RENDER", None)
os.environ.pop("USE_REMOTE_DB", None)
for k in ["MO", "KIT", "BARAK", "OSAMA", "DS"]:
    os.environ[f"PASSWORD_{k}"] = f"pw-{k.lower()}"
os.environ["PASSWORD_E2E"] = ""          # never pick up the real .env value; tests opt in explicitly

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.ai import jobs  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(db.engine)
    with TestClient(app, follow_redirects=False) as c:
        yield c


def login(c, key="mo"):
    r = c.post("/login", data={"email": f"{key}@nestmed.demo", "password": f"pw-{key}"})
    assert r.status_code == 303, r.text
    return c


def role(c, r):
    c.post("/role", data={"role": r})


@pytest.fixture()
def drain():
    return jobs.drain

