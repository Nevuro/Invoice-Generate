"""Test setup: a throwaway database per test, and the secret the app insists on."""
import os
import sys
import tempfile

os.environ.setdefault('SECRET_KEY', 'test-secret-key-not-for-production')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import app as app_module  # noqa: E402
import database  # noqa: E402


@pytest.fixture()
def db_path(monkeypatch):
    """Point the app at a fresh file and create the schema in it."""
    path = os.path.join(tempfile.mkdtemp(prefix='invoice-tests-'), 'test.db')
    monkeypatch.setattr(database, 'DB_NAME', path)
    database.init_db()
    return path


@pytest.fixture()
def client(db_path):
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()
