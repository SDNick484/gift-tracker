"""What ha-deploy's release mode needs from this repo: /healthz reporting the deployed commit, and deploy/
(manifest, build script, init script) staying in step with the installer."""
import os
import re
import shutil
import subprocess
import tomllib

import pytest

import app as tracker
from test_installer_static import build, payload_names

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
A, B = "0123456789abcdef0123456789abcdef01234567", "f" * 40


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_healthz_reports_the_first_line_of_commit_read_on_every_request(client, tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, "BASE", str(tmp_path))
    r = client.get("/healthz")
    assert r.status_code == 200 and r.mimetype == "application/json"
    assert r.get_json() == {"ok": True, "status": "ok", "commit": None}   # no COMMIT file
    (tmp_path / "COMMIT").write_text(f"{A}\nexample/gift-tracker\n")
    assert client.get("/healthz").get_json() == {"ok": True, "status": "ok", "commit": A}
    (tmp_path / "COMMIT").write_text(f"{B}\nexample/gift-tracker\n")       # a deploy: no restart needed
    assert client.get("/healthz").get_json()["commit"] == B


@pytest.mark.parametrize("bad", ["", "\n", "abc1234\n", A[:39] + "\n", A + "0\n", A.upper() + "\n", "g" * 40 + "\n",
                                 f"example/gift-tracker\n{A}\n", "\xff\xfe\n"])
def test_healthz_commit_is_null_for_anything_but_a_full_lowercase_sha(client, tmp_path, monkeypatch, bad):
    monkeypatch.setattr(tracker, "BASE", str(tmp_path))
    (tmp_path / "COMMIT").write_bytes(bad.encode("latin-1"))
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "status": "ok", "commit": None}


def test_manifest_matches_the_installer():
    m = tomllib.loads(read("deploy", "app.toml"))
    assert m["schema"] == 1 and m["service_user"] == "tracker" and m["services"] == ["tracker"]
    assert m["data_dirs"] == ["/var/lib/tracker"] and m["build"] == ["sh", "deploy/build.sh"]
    assert m["init_scripts"] == {"tracker": "deploy/tracker.initd"}
    assert "cron" not in m and "migrate" not in m   # the backup is root-run; the app migrates at start
    apk = re.search(r"^apk add --no-cache (.+?) >", read("installer", "setup-head.sh"), re.M).group(1).split()
    assert m["apk_packages"] == apk
    for path in m["ignore_paths"]:
        assert os.path.exists(os.path.join(ROOT, path)), path
    # nothing a release runs may be ignored
    shipped = [f for f in os.listdir(ROOT) if f.endswith(".py")] + [
        "static", "ops", "requirements-mcp.txt", "deploy/app.toml", "deploy/build.sh", "deploy/tracker.initd"]
    assert not [s for s in shipped for i in m["ignore_paths"] if s == i or s.startswith(i + "/") or i.startswith(s + "/")]


def test_build_script_ships_what_the_installer_ships(tmp_path):
    """deploy/build.sh fills HADEPLOY_OUT with the installer's payload, less COMMIT (the deployer writes it) and
    the init script (the deployer copies it from the commit)."""
    out = tmp_path / "out"
    out.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HADEPLOY_OUT": str(out), "HADEPLOY_SHA": A}
    subprocess.run(["sh", "deploy/build.sh"], cwd=ROOT, env=env, check=True)
    built = {os.path.relpath(os.path.join(d, f), out) for d, _, files in os.walk(out) for f in files}
    built = {b for b in built if "__pycache__" not in b}
    assert "COMMIT" not in built and not [b for b in built if b.startswith(".ha-deploy")]

    build()
    payload = {n.removeprefix("tracker/") for n in payload_names(os.path.join(ROOT, "dist", "setup-tracker.sh"))}
    payload = {n for n in payload if os.path.isfile(os.path.join(ROOT, n)) and "__pycache__" not in n}
    assert built == payload - {"COMMIT", "deploy/tracker.initd"}
    # the MCP service runs mcp_http.py from the release, and its venv is built from the release's pins
    assert {"app.py", "mcp_http.py", "mcp_server.py", "mcp_remote.py", "requirements-mcp.txt", "static/index.html",
            "ops/tracker-backup"} <= built

    r = subprocess.run(["sh", "deploy/build.sh"], cwd=ROOT, env={"PATH": os.environ["PATH"]}, capture_output=True)
    assert r.returncode != 0   # refuses to run without HADEPLOY_OUT


def test_installer_ships_the_tracked_init_script_and_leaves_an_adopted_install_alone():
    build()
    assert "tracker/deploy/tracker.initd" in payload_names(os.path.join(ROOT, "dist", "setup-tracker.sh"))
    head = read("installer", "setup-head.sh")
    assert "INITD_SRC=$APP/deploy/tracker.initd\n" in head
    assert 'if [ -e "$APP_DIR/current" ] || [ -L "$APP_DIR/current" ]; then RELEASE=1; APP=$APP_DIR/current; fi' in head
    # in release mode: no stop, no unpack, no app init script, no app restart; the MCP service is restarted instead
    for guarded in ('if [ "$RELEASE" = 0 ]; then\n  rc-service "$MCP_NAME" stop', 'if [ "$RELEASE" = 0 ]; then\n# initd-begin',
                    'if [ "$RELEASE" = 1 ]; then\n  echo "==> $APP_DIR/current exists',
                    'if [ "$RELEASE" = 1 ]; then\n  echo "==> Not restarting',
                    'if [ "$RELEASE" = 1 ]; then rc-service "$MCP_NAME" restart'):
        assert guarded in head, guarded
    assert head.count("openrc-run") == 1   # only the MCP service's script is still written from a template


def test_the_manifest_leaves_the_mcp_service_to_the_installer():
    m = tomllib.loads(read("deploy", "app.toml"))
    assert m["services"] == ["tracker"] and list(m["init_scripts"]) == ["tracker"]
    head = read("installer", "setup-head.sh")
    assert "depend() { need net @NAME@; after firewall; }" in head   # so a deploy's restart of tracker restarts it
    assert ('  if [ -e /opt/@NAME@/current ]; then\n    command_args="/opt/@NAME@/current/mcp_http.py"\n  else\n'
            '    command_args="/opt/@NAME@/mcp_http.py"\n  fi\n') in head


def test_init_script_runs_from_current_when_it_exists():
    initd = read("deploy", "tracker.initd")
    assert initd.startswith("#!/sbin/openrc-run\n") and "0.0.0.0" not in initd
    assert ("  if [ -e /opt/tracker/current ]; then\n    app_dir=/opt/tracker/current\n  else\n"
            "    app_dir=/opt/tracker\n  fi\n") in initd
    assert "--bind 127.0.0.1:${TRACKER_PORT} --chdir ${app_dir} " in initd


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")
@pytest.mark.parametrize("name", ["build.sh", "rehearse.sh", "tracker.initd"])
def test_shell_files_parse(name):
    r = subprocess.run(["sh", "-n", os.path.join(ROOT, "deploy", name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
