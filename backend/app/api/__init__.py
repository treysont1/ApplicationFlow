from flask import Blueprint

from app.api.analytics import analytics_blueprint
from app.api.applications import applications_blueprint
from app.api.auth import auth_blueprint
from app.api.classifications import classifications_blueprint
from app.api.health import health_blueprint
from app.api.sync import sync_blueprint

api_blueprint = Blueprint("api", __name__, url_prefix="/api")
api_blueprint.register_blueprint(analytics_blueprint)
api_blueprint.register_blueprint(applications_blueprint)
api_blueprint.register_blueprint(auth_blueprint)
api_blueprint.register_blueprint(classifications_blueprint)
api_blueprint.register_blueprint(health_blueprint)
api_blueprint.register_blueprint(sync_blueprint)
