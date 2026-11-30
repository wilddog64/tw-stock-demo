import json
from pathlib import Path
import pytest
import urllib.request

FIX=Path(__file__).parent/"fixtures"
@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*a,**k): raise AssertionError("network access forbidden in tests")
    monkeypatch.setattr(urllib.request,"urlopen",blocked)

@pytest.fixture
def fixture_data():
    def load(name): return json.loads((FIX/name).read_text(encoding="utf-8"))
    return load
