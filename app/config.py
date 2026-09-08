from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str
    openai_api_key: str | None = None
    openai_model: str = "gpt-5.6"
    aws_account_id: str = "351885858125"
    aws_region: str = "us-east-1"
    aws_ami_id: str = "ami-02b64aa047cb5edf5"
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_session_token: str | None = None
    github_token: str | None = None
    github_owner: str = "ramjiram04"
    github_repository: str = "terraform-deployment"
    github_base_branch: str = "main"
    github_mcp_url: str = "https://api.githubcopilot.com/mcp/"
    jenkins_url: str = "http://3.89.141.187:8080"
    jenkins_job: str = "Terraform-Pipeline"
    jenkins_username: str | None = None
    jenkins_api_token: str | None = None
    api_base_url: str = "http://localhost:8000"
    request_timeout_seconds: float = Field(default=30, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
