from pydantic import BaseModel, ConfigDict, Field


class MaxBotSettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    max_bot_id: str | None = None
    is_active: bool = False
    has_token: bool = False


class MaxBotSettingsWrite(BaseModel):
    bot_token: str = Field(min_length=1)
    webhook_secret: str = Field(min_length=1)


class MaxBotSettingsSaved(BaseModel):
    ok: bool = True
