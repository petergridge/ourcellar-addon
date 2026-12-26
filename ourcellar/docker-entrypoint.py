import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path("/data")
DB_PATH = DATA_DIR / "db.sqlite3"
OPTIONS_PATH = DATA_DIR / "options.json"
FIRST_RUN_MARKER = DATA_DIR / ".first_run"
DEFAULT_ALLOWED_HOSTS = "localhost,127.0.0.1,homeassistant,homeassistant.local"


def load_options():
    if not OPTIONS_PATH.exists():
        return {}
    with OPTIONS_PATH.open(encoding="utf-8") as options_file:
        return json.load(options_file)


def run_manage_command(*args):
    subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=APP_DIR,
        check=True,
    )


def create_initial_admin(username, password):
    if not username or not password:
        return

    sys.path.insert(0, str(APP_DIR))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "cellar_project.settings")
    import django

    django.setup()

    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    if not user_model.objects.filter(username=username).exists():
        user_model.objects.create_superuser(
            username=username,
            email="",
            password=password,
        )


def create_initial_cellar_and_rack(username):
    sys.path.insert(0, str(APP_DIR))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "cellar_project.settings")
    import django

    django.setup()

    from django.contrib.auth import get_user_model
    from cellar.bootstrap import create_default_cellar_and_rack, ensure_cellar_roles

    user_model = get_user_model()
    for user in user_model.objects.all():
        ensure_cellar_roles(user)

    owner = user_model.objects.filter(username=username).first() if username else None
    if owner is not None:
        create_default_cellar_and_rack(owner)


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    options = load_options()
    if not DB_PATH.exists():
        FIRST_RUN_MARKER.touch(exist_ok=True)
    is_first_run = FIRST_RUN_MARKER.exists()

    secret_path = DATA_DIR / "secret_key"
    if secret_path.exists():
        secret_key = secret_path.read_text(encoding="utf-8").strip()
    else:
        secret_key = secrets.token_urlsafe(48)
        secret_path.write_text(secret_key, encoding="utf-8")
        secret_path.chmod(0o600)

    os.environ["DJANGO_SECRET_KEY"] = secret_key
    os.environ["DJANGO_DEBUG"] = "0"
    os.environ["DJANGO_DB_PATH"] = str(DB_PATH)
    os.environ["DJANGO_MEDIA_ROOT"] = str(DATA_DIR / "media")
    os.environ["DJANGO_STATIC_ROOT"] = str(APP_DIR / "staticfiles")
    os.environ["DJANGO_ALLOWED_HOSTS"] = options.get(
        "allowed_hosts",
        os.environ.get("DJANGO_ALLOWED_HOSTS", DEFAULT_ALLOWED_HOSTS),
    )
    os.environ["HA_CELLAR_VISION_API_KEY"] = options.get(
        "vision_api_key",
        os.environ.get("HA_CELLAR_VISION_API_KEY", ""),
    )
    os.environ["HA_CELLAR_VISION_API_URL"] = options.get(
        "vision_api_url",
        os.environ.get(
            "HA_CELLAR_VISION_API_URL",
            "https://api.openai.com/v1/chat/completions",
        ),
    )
    os.environ["HA_CELLAR_VISION_MODEL"] = options.get(
        "vision_model",
        os.environ.get("HA_CELLAR_VISION_MODEL", "gpt-4.1-mini"),
    )
    os.environ["HA_CELLAR_RESEARCH_MODEL"] = options.get(
        "research_model",
        os.environ.get("HA_CELLAR_RESEARCH_MODEL", os.environ["HA_CELLAR_VISION_MODEL"]),
    )
    (DATA_DIR / "media").mkdir(exist_ok=True)

    run_manage_command("migrate", "--noinput")
    run_manage_command("createcachetable")

    if is_first_run:
        for fixture in (
            "help/function.json",
            "help/menu.json",
            "help/helppage.json",
            "help/role.json",
            "help/rolefunction.json",
            "help/menuitem.json",
            "help/extendrole.json",
        ):
            run_manage_command("loaddata", fixture)
        FIRST_RUN_MARKER.unlink()

    run_manage_command("collectstatic", "--noinput")
    admin_username = options.get(
        "admin_username",
        os.environ.get("DJANGO_ADMIN_USERNAME", ""),
    )
    admin_password = options.get(
        "admin_password",
        os.environ.get("DJANGO_ADMIN_PASSWORD", ""),
    )
    create_initial_admin(admin_username, admin_password)
    create_initial_cellar_and_rack(admin_username)

    os.execvp(
        "gunicorn",
        [
            "gunicorn",
            "--bind",
            "0.0.0.0:8000",
            "--workers",
            "2",
            "cellar_project.wsgi:application",
        ],
    )


if __name__ == "__main__":
    main()
