from functools import lru_cache

from flask import Flask, abort, render_template, redirect
import docker
import psutil
import time

app = Flask(__name__)


@lru_cache(maxsize=1)
def get_docker_client():
    # Connect on first use instead of at import time, so the app (and its
    # tests) can be imported on a machine without Docker running.
    return docker.from_env()


def get_container_or_404(container_name):
    try:
        return get_docker_client().containers.get(container_name)
    except docker.errors.NotFound:
        abort(404, f"No container named {container_name!r}")


def format_uptime(seconds):
    days, remainder = divmod(int(seconds), 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, _ = divmod(remainder, 60)

    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def get_container_image(container):
    try:
        if container.image.tags:
            return container.image.tags[0]
        return "Unknown image"
    except docker.errors.ImageNotFound:
        return "Unknown image"


@app.post("/container/<container_name>/start")
def start_container(container_name):
    get_container_or_404(container_name).start()

    return redirect("/")


@app.post("/container/<container_name>/stop")
def stop_container(container_name):
    get_container_or_404(container_name).stop()

    return redirect("/")


@app.post("/container/<container_name>/restart")
def restart_container(container_name):
    get_container_or_404(container_name).restart()

    return redirect("/")


@app.route("/")
def home():
    containers = get_docker_client().containers.list(all=True)

    container_data = []

    for container in containers:
        container_data.append({
            "name": container.name,
            "image": get_container_image(container),
            "status": container.status,
        })

    system = {
        "cpu": psutil.cpu_percent(interval=0.5),
        "memory": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage("/").percent,
        "uptime": format_uptime(time.time() - psutil.boot_time()),
    }

    return render_template(
        "index.html",
        containers=container_data,
        system=system,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
