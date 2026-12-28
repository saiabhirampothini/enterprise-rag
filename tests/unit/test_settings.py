from enterprise_rag.config.settings import Settings


def test_settings_support_local_and_aws_profiles(monkeypatch) -> None:
    monkeypatch.setenv("ENTERPRISE_RAG_ENVIRONMENT", "aws")
    monkeypatch.setenv("ENTERPRISE_RAG_AWS_REGION", "us-east-1")

    settings = Settings(_env_file=None)

    assert settings.environment == "aws"
    assert settings.aws_region == "us-east-1"
