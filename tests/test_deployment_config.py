import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker Compose is not installed")
def test_aws_compose_is_isolated_and_only_https_is_public() -> None:
    root = Path(__file__).resolve().parent.parent
    env = {
        **os.environ,
        "POSTGRES_PASSWORD": "example-password",
        "JWT_SECRET": "example-signing-key-long-enough-for-validation",
        "PUBLIC_API_URL": "https://example.invalid",
        "CINEMA_DOMAIN": "cinema.example.invalid",
        "MAIL_DOMAIN": "mail.example.invalid",
        "MAIL_AUTH_USER": "viewer",
        "MAIL_AUTH_HASH": "example-not-a-real-hash",
        "MINIO_ROOT_USER": "portfolio-test-user",
        "MINIO_ROOT_PASSWORD": "portfolio-test-password",
    }
    result = subprocess.run(
        ["docker", "compose", "-f", "compose.aws.yaml", "config", "--format", "json"],
        cwd=root, env=env, check=True, capture_output=True, text=True,
    )
    config = json.loads(result.stdout)
    assert config["name"] == "cinema-portfolio"
    assert not config["services"]["db"].get("ports")
    assert not config["services"]["redis"].get("ports")
    assert not config["services"]["minio"].get("ports")
    for service in ("api", "mail"):
        assert all(port["host_ip"] == "127.0.0.1" for port in config["services"][service]["ports"])
    assert any(str(port["published"]) == "443" for port in config["services"]["proxy"]["ports"])
    assert config["volumes"]["postgres_data"]["name"] == "cinema-portfolio_postgres_data"
    assert config["volumes"]["avatar_data"]["name"] == "cinema-portfolio_avatar_data"
    assert config["networks"]["avatar_storage"]["internal"] is True
    assert all(service["logging"]["driver"] == "local" for service in config["services"].values())


def test_aws_role_is_limited_to_main_branch_and_one_instance() -> None:
    root = Path(__file__).resolve().parent.parent
    template = json.loads((root / "deploy" / "aws-bootstrap.json").read_text(encoding="utf-8"))
    role = template["Resources"]["PortfolioDeployRole"]["Properties"]
    trust = role["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]["StringEquals"]
    assert trust["token.actions.githubusercontent.com:sub"] == (
        "repo:makar111111@180652698/online-cinema@1479381519:ref:refs/heads/main"
    )
    assert trust["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    statements = role["Policies"][0]["PolicyDocument"]["Statement"]
    send = next(statement for statement in statements if statement["Action"] == "ssm:SendCommand")
    resources = [value["Fn::Sub"] for value in send["Resource"]]
    assert len(resources) == 2 and all("*" not in value for value in resources)
    assert any("instance/${InstanceId}" in value for value in resources)
    assert any("document/OnlineCinemaPortfolioDeploy" in value for value in resources)
