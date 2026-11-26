"""Opt-in: the read tools and the agent API against the real backend, run locally on a throw-away database.

    AGENT_TEST_BACKEND_DIR=../Project/Backend/LGPSM-backend AGENT_TEST_MONGO_URI=mongodb://127.0.0.1:27017 pytest tests/contract

The backend folder must have its dist/ built and its node packages installed. Its .env is not read.
"""

import json
import os
import secrets
import subprocess
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.api.deps import get_agent_service
from app.core.config import get_settings
from app.graph.graph import build_agent_graph
from app.main import app
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.services.agent_service import AgentService
from app.services.thread_service import ThreadService
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.billing import get_price
from app.tools.custom.categories import search_categories
from app.tools.custom.features import get_event_features
from app.tools.custom.user import find_organizers, get_current_user, get_organizer
from tests.persistence.fakes import FakeCollection

BACKEND = os.environ.get("AGENT_TEST_BACKEND_DIR")
MONGO = os.environ.get("AGENT_TEST_MONGO_URI")
pytestmark = pytest.mark.skipif(not (BACKEND and MONGO), reason="AGENT_TEST_BACKEND_DIR and AGENT_TEST_MONGO_URI are not set")


@pytest.fixture(scope="module")
def backend() -> Iterator[dict]:
    environment = {
        "PATH": os.environ["PATH"], "NODE_ENV": "test",
        "ATLAS_URL": f"{MONGO.rstrip('/')}/lgpsm_contract_{uuid4().hex[:10]}",
        "JWT_SECRET": secrets.token_hex(24), "JWT_REFRESH_SECRET": secrets.token_hex(24),
    }
    fixture = Path(__file__).with_name("backend_fixture.js")
    # started from this folder, where there is no .env
    process = subprocess.Popen(["node", str(fixture), str(Path(BACKEND).resolve())], cwd=fixture.parent, env=environment, stdout=subprocess.PIPE, text=True)
    try:
        for line in process.stdout:
            if line.startswith('{"ready"'):
                yield json.loads(line)
                break
        else:
            pytest.fail("The backend did not start (see its messages above).")
    finally:
        process.terminate()
        process.wait(timeout=30)


def client_for(backend: dict, who: str) -> BackendClient:
    return BackendClient(backend["tokens"][who], base_url=backend["url"])


def test_identity(backend: dict) -> None:
    user = get_current_user(client_for(backend, "organizer"))

    assert (user.user_id, user.role, user.full_name) == (backend["organizerId"], "ORGANIZER", "Asha Organizer")
    with pytest.raises(BackendError) as error:
        get_current_user(BackendClient("not-a-token", base_url=backend["url"]))
    assert error.value.code == "UNAUTHORIZED"


def test_categories_and_switches(backend: dict) -> None:
    categories = {c.name: c for c in search_categories(client_for(backend, "organizer"))}

    assert set(categories) == {"Corporate", "Social"}
    assert [s.name for s in categories["Corporate"].subcategories] == ["Conference"]
    assert get_event_features(client_for(backend, "organizer")).known


def test_prices(backend: dict) -> None:
    admin, organizer = client_for(backend, "admin"), client_for(backend, "organizer")

    own = get_price(admin, get_current_user(admin), backend["organizerId"])
    seen_by_organizer = get_price(organizer, get_current_user(organizer), backend["organizerId"])

    assert (own.rate_per_invitee, own.gst_percent, own.rate_source, own.gst_source) == (Decimal("2.5"), Decimal(18), "organizer_rate", "backend")
    # GET /api/v1/billing/rate: the organizer's own figures
    assert seen_by_organizer == own


def test_organizer_lookup(backend: dict) -> None:
    admin = client_for(backend, "admin")

    assert [o.label for o in find_organizers(admin, "Asha")] == ["Soil Trust"]
    assert get_organizer(admin, backend["organizerId"]).label == "Soil Trust"
    assert get_organizer(admin, "650000000000000000000077") is None


def test_the_agent_api_end_to_end(backend: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", backend["url"])
    service = AgentService(
        graph=build_agent_graph(checkpointer=MemorySaver()), thread_service=ThreadService(ThreadRepository(FakeCollection())),
        message_repository=MessageRepository(FakeCollection()), run_repository=RunRepository(FakeCollection(), FakeCollection()),
    )
    app.dependency_overrides[get_agent_service] = lambda: service
    api = TestClient(app)
    request = "Create a Conference called Soil Summit in Pune on 2031-03-02 for 80 guests, hosted by Soil Trust, contact 9876543210"

    def send(message: str, who: str):
        return api.post("/api/agent/threads", json={"message": message}, headers={"Authorization": f"Bearer {backend['tokens'][who]}"})

    try:
        own = send(request, "organizer").json()
        for_them = send(request + ", for organizer Asha", "admin").json()

        assert own["status"] == for_them["status"] == "plan_ready"
        assert own["plan"]["category"]["category_id"] == backend["corporateId"]
        assert for_them["plan"]["organizer"] == {"organizer_id": backend["organizerId"], "name": "Soil Trust"}
        for plan in (own["plan"], for_them["plan"]):
            assert (plan["billing"]["rate_per_invitee"], plan["billing"]["rate_source"], plan["billing"]["total"]) == ("2.5", "organizer_rate", "236.00")

        refused = send("show me my invoices", "organizer").json()
        assert (refused["status"], refused["restricted"]) == ("not_permitted", ["payments"])
        assert send(request, "staff").status_code == 403
    finally:
        app.dependency_overrides.clear()
