from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("CHARTWISE_SECRET", "test-secret-not-for-production")

from chartwise.agent import Nora  # noqa: E402
from chartwise.security import User  # noqa: E402
from chartwise.seed import build  # noqa: E402
from chartwise.store import Store  # noqa: E402

# Dr. Raman has the first half of this small panel (P001, P002); Dr. Ellery has P003 and P013.
PATIENTS = {"P001", "P002", "P003", "P013"}


@pytest.fixture(scope="session")
def store(tmp_path_factory: pytest.TempPathFactory) -> Store:
    return build("dev", tmp_path_factory.mktemp("db") / "t.sqlite", progress=False, only=PATIENTS)


@pytest.fixture()
def nora(store: Store) -> Nora:
    return Nora(store)


@pytest.fixture()
def raman() -> User:
    return User("dr.raman", "Dr. Priya Raman", "clinician")
