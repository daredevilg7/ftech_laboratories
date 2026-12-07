"""Local presentation gateway. No database and no financial business logic."""
import os
import re
import uuid

import httpx
from flask import Blueprint, Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from common.core import DEMO_TOKEN
from services.web.database_files import register_file_viewer

ROUTES = {
    "accounts": (("GET", r"/health"), ("GET", r"/api/v1/accounts"),
                 ("POST", r"/api/v1/accounts"), ("GET", r"/api/v1/accounts/[1-9][0-9]*"),
                 ("PATCH", r"/api/v1/accounts/[1-9][0-9]*"),
                 ("DELETE", r"/api/v1/accounts/[1-9][0-9]*")),
    "ledger": (("GET", r"/health"), ("POST", r"/internal/v1/opening-balances"),
               ("POST", r"/internal/v1/transfer-postings"),
               ("GET", r"/internal/v1/transfer-postings/[1-9][0-9]*"),
               ("GET", r"/api/v1/accounts/[1-9][0-9]*/(?:balance|entries)")),
    "transfers": (("GET", r"/health"), ("POST", r"/api/v1/transfers"),
                  ("GET", r"/api/v1/transfers/[1-9][0-9]*(?:/audit)?")),
}
for _service in ROUTES:
    ROUTES[_service] += (("GET", r"/internal/v1/database/tables"),
                        ("GET", r"/internal/v1/database/tables/[A-Za-z_][A-Za-z0-9_]*"),
                        ("GET", r"/internal/v1/database/snapshot"))


def create_app(config=None):
    app = Flask(__name__, static_url_path="/assets")
    app.config.update(
        MAX_CONTENT_LENGTH=16 * 1024,
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        ACCOUNTS_SERVICE_URL=os.getenv("ACCOUNTS_SERVICE_URL", "http://127.0.0.1:8001"),
        LEDGER_SERVICE_URL=os.getenv("LEDGER_SERVICE_URL", "http://127.0.0.1:8002"),
        TRANSFERS_SERVICE_URL=os.getenv("TRANSFERS_SERVICE_URL", "http://127.0.0.1:8003"),
        INTERNAL_API_TOKEN=os.getenv("INTERNAL_API_TOKEN", DEMO_TOKEN),
    )
    app.config.update(config or {})
    client = httpx.Client(timeout=25, trust_env=False, transport=app.config.get("HTTP_TRANSPORT"))
    app.extensions["http"] = client
    register_file_viewer(app)
    api = Blueprint("web", __name__)

    @app.before_request
    def guard():
        supplied = request.headers.get("X-Correlation-ID", "")
        g.correlation_id = supplied if re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", supplied) else str(uuid.uuid4())
        if request.path.startswith("/bridge/") or request.path.startswith("/database/files"):
            request.max_content_length = 32 * 1024 * 1024 if request.path.startswith("/database/files") else 16 * 1024
            # A foreign site cannot issue this custom header without CORS preflight.
            if request.headers.get("X-Lab-UI") != "1":
                return jsonify(error={"code": "UI_HEADER_REQUIRED", "message": "Используйте локальную панель"}), 403
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                return jsonify(error={"code": "ORIGIN_REJECTED", "message": "Запрос с другого сайта запрещён"}), 403

    @app.after_request
    def headers(response):
        response.headers.setdefault("X-Correlation-ID", getattr(g, "correlation_id", ""))
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @api.get("/")
    def home():
        return app.send_static_file("index.html")

    @api.get("/database")
    def database_page():
        return app.send_static_file("database.html")

    @api.get("/health")
    def health():
        return {"status": "ok", "service": "web"}

    @api.route("/bridge/<service>/<path:tail>", methods=["GET", "POST", "PATCH", "DELETE"])
    def bridge(service, tail):
        path = "/" + tail
        if not any(request.method == method and re.fullmatch(pattern, path)
                   for method, pattern in ROUTES.get(service, ())):
            return jsonify(error={"code": "ROUTE_NOT_ALLOWED", "message": "Метод не входит в API лабораторной"}), 404
        data = None
        if request.method in ("POST", "PATCH"):
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify(error={"code": "INVALID_JSON", "message": "Ожидается JSON-объект"}), 400
        headers = {"X-Correlation-ID": g.correlation_id}
        if request.headers.get("Idempotency-Key"):
            headers["Idempotency-Key"] = request.headers["Idempotency-Key"]
        if path.startswith("/internal/"):
            headers["X-Internal-Token"] = app.config["INTERNAL_API_TOKEN"]
        base = app.config[f"{service.upper()}_SERVICE_URL"].rstrip("/")
        try:
            params = {key: request.args[key] for key in ("limit", "offset") if key in request.args}
            result = client.request(request.method, base + path, json=data, headers=headers, params=params)
            if path == "/internal/v1/database/snapshot" and result.status_code == 200:
                response = app.response_class(result.content, mimetype="application/vnd.sqlite3")
                response.headers["Content-Disposition"] = f'attachment; filename="{service}.db"'
                return response
            payload = result.json()
            if not isinstance(payload, dict):
                raise ValueError("Invalid object")
        except httpx.TimeoutException:
            return jsonify(error={"code": "GATEWAY_TIMEOUT", "message": "Панель не получила ответ. Проверьте исходный перевод; не меняйте ключ повтора."}), 504
        except (httpx.HTTPError, ValueError):
            return jsonify(error={"code": "SERVICE_UNAVAILABLE", "message": f"Сервис {service} недоступен или вернул некорректный ответ"}), 503
        response = jsonify(payload)
        response.status_code = result.status_code
        response.headers["X-Correlation-ID"] = result.headers.get("X-Correlation-ID", g.correlation_id)
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error={"code": f"HTTP_{error.code}", "message": error.name}), error.code

    app.register_blueprint(api)
    return app
