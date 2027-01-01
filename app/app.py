"""Tiny HTTP service used to demonstrate an automated container deployment."""

import os

from flask import Flask, jsonify


def create_app() -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index():
        return jsonify(
            service="docker-cicd-ecs",
            message="Demo service for a CI/CD pipeline to Amazon ECS.",
            version=os.getenv("APP_VERSION", "local"),
        )

    @app.get("/health")
    def health():
        return jsonify(status="ok"), 200

    return app


app = create_app()
