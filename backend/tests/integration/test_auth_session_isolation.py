from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import sessionmaker

from app.api.deps import (
    CurrentUser,
    DatabaseSession
)

from app.core.security import create_access_token
from app.db import session as session_module
from app.models import User, UserRole
from app.repositories.user_repository import (
    UserRepository
)

pytestmark = pytest.mark.integration

@pytest.fixture
def isolated_session_factory(
    test_engine,
    monkeypatch
):

    factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False
    )

    monkeypatch.setattr(
        session_module,
        "SessionLocal",
        factory
    )

    return factory


def test_sqlalchemy_autobegin_conflict(
    isolated_session_factory
):

    with isolated_session_factory() as db:
        assert db.in_transaction() is False
        db.execute(text("select 1"))
        assert db.in_transaction() is True
        with pytest.raises(InvalidRequestError):
            with db.begin():
                pass
        db.rollback()

def test_independent_sessions_allow_transaction(
    isolated_session_factory
):

    with isolated_session_factory() as auth_db:

        with isolated_session_factory() as business_db:

            auth_db.execute(text("select 1"))

            assert auth_db.in_transaction() is True

            assert business_db.in_transaction() is False

            with business_db.begin():

                result = business_db.scalar(
                    text("select 1")
                )

                assert result == 1

            assert business_db.in_transaction() is False

            assert auth_db.in_transaction() is True


def test_auth_rollback_does_not_end_business_transaction(
    isolated_session_factory
):

    with isolated_session_factory() as auth_db:

        with isolated_session_factory() as business_db:

            auth_db.execute(text("select 1"))

            with business_db.begin():

                business_db.execute(
                    text("select 1")
                )

                auth_db.rollback()

                assert auth_db.in_transaction() is False

                assert business_db.in_transaction() is True

                assert business_db.scalar(
                    text("select 1")
                ) == 1


def test_authenticated_request_has_clean_business_session(
    isolated_session_factory,
    monkeypatch
):

    test_app = FastAPI()

    user_id = uuid4()

    observed = {}

    def fake_get_by_id(self, requested_user_id):

        assert requested_user_id == user_id

        self.db.execute(text("select 1"))

        observed["auth_db"] = self.db

        observed["auth_transaction_started"] = (
            self.db.in_transaction()
        )

        return User(
            id=user_id,
            full_name="Session Test Customer",
            email="session-test@example.com",
            password_hash="test-only-password-hash",
            role=UserRole.CUSTOMER.value,
            is_active=True
        )

    monkeypatch.setattr(
        UserRepository,
        "get_by_id",
        fake_get_by_id
    )

    @test_app.get("/session-test")
    def session_test(
        current_user: CurrentUser,
        db: DatabaseSession
    ):

        assert db is not observed["auth_db"]

        assert db.in_transaction() is False

        with db.begin():

            result = db.scalar(
                text("select 1")
            )

        return {
            "user_id": str(current_user.id),
            "transaction_successful": result == 1
        }

    token = create_access_token(user_id)

    with TestClient(test_app) as client:

        response = client.get(
            "/session-test",
            headers={
                "Authorization": f"Bearer {token}"
            }
        )

    assert response.status_code == 200

    assert response.json() == {
        "user_id": str(user_id),
        "transaction_successful": True
    }

    assert observed[
        "auth_transaction_started"
    ] is True

    assert observed[
        "auth_db"
    ].in_transaction() is False