import httpx
import pytest
from groundly_client import Client, GroundlyError, NotRunning
from groundly_contracts.runtime import NOT_RUNNING


def test_no_start_json_means_not_running(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    with pytest.raises(NotRunning, match=NOT_RUNNING.replace("`", ".")):
        Client().status()


def test_a_slow_server_is_named_slow_not_missing():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(timeout))
    with pytest.raises(GroundlyError, match="did not answer within 60 s") as info:
        client.status()
    assert not isinstance(info.value, NotRunning)
