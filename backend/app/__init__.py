from flask import Flask

from app.api import api_blueprint
from app.config import Config
from app.database import create_database_engine, create_session_factory


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    database_url = app.config.get("DATABASE_URL")
    if database_url:
        engine = create_database_engine(database_url)
        app.extensions["database_engine"] = engine
        app.extensions["db_session_factory"] = create_session_factory(engine)
    app.register_blueprint(api_blueprint)
    return app
