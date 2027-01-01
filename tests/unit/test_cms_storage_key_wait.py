from typing import Any

from botocore.exceptions import ClientError
import pytest

from leonaid.entrypoints import cms_storage


class Bucket:
    """Answers each listing with the next error code, then with success."""

    def __init__(self, *codes: str) -> None:
        self.codes = list(codes)
        self.calls = 0

    def list_objects_v2(self, **_: Any) -> dict[str, Any]:
        self.calls += 1
        if self.codes:
            raise ClientError({"Error": {"Code": self.codes.pop(0)}}, "ListObjectsV2")
        return {}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cms_storage.time, "sleep", lambda _: None)


def test_waits_while_rustfs_still_calls_the_new_key_unknown() -> None:
    bucket = Bucket("InvalidAccessKeyId", "InvalidAccessKeyId")
    cms_storage.wait_until_key_works(bucket, "emdash-media")
    assert bucket.calls == 3


def test_another_refusal_is_not_repeated() -> None:
    bucket = Bucket("AccessDenied")
    with pytest.raises(cms_storage.ProvisionError, match="cannot list its bucket"):
        cms_storage.wait_until_key_works(bucket, "emdash-media")
    assert bucket.calls == 1


def test_gives_up_after_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cms_storage, "KEY_WAIT_SECONDS", 0.0)
    with pytest.raises(cms_storage.ProvisionError, match="does not accept"):
        cms_storage.wait_until_key_works(Bucket("InvalidAccessKeyId"), "emdash-media")
