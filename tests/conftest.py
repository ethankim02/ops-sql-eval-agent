from pathlib import Path

import pytest

from opssql import execute, loader

FIXTURE = Path(__file__).parent / "fixtures" / "olist_sample"


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "sample.duckdb"
    loader.build_db(FIXTURE, path)
    return path


@pytest.fixture(scope="session")
def con(db_path):
    c = execute.connect(db_path)
    yield c
    c.close()
