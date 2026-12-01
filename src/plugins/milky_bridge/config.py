from pydantic import BaseModel, Field, SecretStr


class MilkyClientConfig(BaseModel):
    host: str = "localhost"
    port: int = Field(default=8080, ge=1, le=65535)
    access_token: SecretStr | None = None
    secure: bool = False


class Config(BaseModel):
    milky_clients: list[MilkyClientConfig] = Field(default_factory=list)
