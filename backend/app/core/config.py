from functools import lru_cache
from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    environment: str = 'local'
    tag_rules_path: str = 'config/tag_allocation_rules.yaml'

    llm_provider: str = 'azure_openai'
    azure_openai_endpoint: Optional[str] = None
    azure_openai_api_key: Optional[str] = None
    azure_openai_deployment: Optional[str] = None
    azure_openai_api_version: str = '2024-10-21'
    openai_api_key: Optional[str] = None
    openai_model: str = 'gpt-4o-mini'

    anomaly_z_threshold: float = 2.0
    anomaly_min_days: int = 7

    default_subscription_ids: Optional[str] = None
    default_resource_groups: Optional[str] = None

    @property
    def default_subscriptions_list(self) -> List[str]:
        return [x.strip() for x in (self.default_subscription_ids or '').split(',') if x.strip()]

    @property
    def default_resource_groups_list(self) -> List[str]:
        return [x.strip() for x in (self.default_resource_groups or '').split(',') if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
