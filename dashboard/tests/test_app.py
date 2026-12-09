"""Tests for the dashboard. A fake Docker client stands in for the real one,
so these run anywhere (including GitHub Actions) without Docker."""

from types import SimpleNamespace

import docker
import pytest

import app as dashboard


class FakeContainer:
    def __init__(self, name, status="running", tags=("pihole/pihole:latest",)):
        self.name = name
        self.status = status
        self.image = SimpleNamespace(tags=list(tags))
        self.calls = []

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def restart(self):
        self.calls.append("restart")


class FakeContainers:
    def __init__(self, containers):
        self._by_name = {c.name: c for c in containers}

    def list(self, all=False):
        return list(self._by_name.values())

    def get(self, name):
        try:
            return self._by_name[name]
        except KeyError:
            raise docker.errors.NotFound(f"No such container: {name}")


@pytest.fixture
def containers():
    return {
        "pihole": FakeContainer("pihole", status="running"),
        "old-thing": FakeContainer("old-thing", status="exited", tags=()),
    }


@pytest.fixture
def client(monkeypatch, containers):
    fake_docker = SimpleNamespace(containers=FakeContainers(containers.values()))
    monkeypatch.setattr(dashboard, "get_docker_client", lambda: fake_docker)
    dashboard.app.config["TESTING"] = True
    return dashboard.app.test_client()


def test_home_lists_containers_and_metrics(client):
    response = client.get("/")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "pihole" in page
    assert "pihole/pihole:latest" in page
    assert "old-thing" in page
    assert "Unknown image" in page  # container with no image tags
    for label in ("CPU", "Memory", "Disk", "Uptime"):
        assert label in page


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_container_actions_call_docker_and_redirect(client, containers, action):
    response = client.post(f"/container/pihole/{action}")

    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    assert containers["pihole"].calls == [action]


def test_every_button_in_the_page_points_at_a_real_route(client):
    # Regression test: the Start button used to post to /container/...
    # while the route was /containers/..., so clicking it gave a 404.
    page = client.get("/").get_data(as_text=True)

    for action in ("start", "stop", "restart"):
        for name in ("pihole", "old-thing"):
            form_action = f'action="/container/{name}/{action}"'
            if form_action in page:
                assert client.post(f"/container/{name}/{action}").status_code == 302

    assert 'action="/container/old-thing/start"' in page
    assert 'action="/container/pihole/stop"' in page


def test_unknown_container_returns_404(client):
    response = client.post("/container/does-not-exist/start")

    assert response.status_code == 404


@pytest.mark.parametrize(
    "seconds, expected",
    [(59, "0m"), (125, "2m"), (3 * 3600 + 5 * 60, "3h 5m"), (2 * 86400 + 4 * 3600, "2d 4h")],
)
def test_format_uptime(seconds, expected):
    assert dashboard.format_uptime(seconds) == expected
