from flask import Blueprint, Response, jsonify

health_blueprint = Blueprint("health", __name__)


@health_blueprint.get("/health")
def health_check() -> Response:
    return jsonify(status="ok")
