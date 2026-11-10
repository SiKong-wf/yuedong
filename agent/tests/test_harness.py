from app.config import settings


def test_harness(test_user_id: int) -> None:
    assert test_user_id == 999999


async def test_async_harness() -> None:
    assert True


def test_app_importable() -> None:
    assert settings is not None
