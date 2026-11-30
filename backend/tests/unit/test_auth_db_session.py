from unittest.mock import Mock

import pytest

from app.db import session as session_module


pytestmark = pytest.mark.unit


@pytest.fixture
def session_factory(monkeypatch):

    factory = Mock(
        side_effect=lambda: Mock()
    )

    monkeypatch.setattr(
        session_module,
        "SessionLocal",
        factory
    )

    return factory


def test_auth_session_is_created(session_factory):

    dependency = session_module.get_auth_db()

    db = next(dependency)

    session_factory.assert_called_once_with()

    assert db is not None

    dependency.close()


def test_auth_session_closed_after_success(
    session_factory
):

    dependency = session_module.get_auth_db()

    db = next(dependency)

    with pytest.raises(StopIteration):

        next(dependency)

    db.close.assert_called_once_with()

    db.rollback.assert_not_called()

    db.commit.assert_not_called()


def test_auth_session_rolls_back_on_exception(
    session_factory
):

    dependency = session_module.get_auth_db()

    db = next(dependency)

    with pytest.raises(
        RuntimeError,
        match="Simulated failure"
    ):

        dependency.throw(
            RuntimeError("Simulated failure")
        )

    db.rollback.assert_called_once_with()

    db.close.assert_called_once_with()

    db.commit.assert_not_called()


def test_auth_session_closed_on_generator_close(
    session_factory
):

    dependency = session_module.get_auth_db()

    db = next(dependency)

    dependency.close()

    db.close.assert_called_once_with()


def test_auth_and_business_sessions_are_distinct(
    session_factory
):

    auth_dependency = session_module.get_auth_db()

    business_dependency = session_module.get_db()

    try:

        auth_db = next(auth_dependency)

        business_db = next(business_dependency)

        assert auth_db is not business_db

        assert session_factory.call_count == 2

    finally:

        auth_dependency.close()

        business_dependency.close()


def test_auth_sessions_are_not_reused(
    session_factory
):

    first_dependency = session_module.get_auth_db()

    second_dependency = session_module.get_auth_db()

    try:

        first_db = next(first_dependency)

        second_db = next(second_dependency)

        assert first_db is not second_db

        assert session_factory.call_count == 2

    finally:

        first_dependency.close()

        second_dependency.close()