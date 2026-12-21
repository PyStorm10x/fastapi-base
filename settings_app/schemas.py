from pydantic import BaseModel, ConfigDict, Field


class MaxBotSettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    max_bot_id: str | None = None
    is_active: bool = False
    has_token: bool = False


class MaxBotSettingsWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    bot_token: str = Field(min_length=1)
    # Ограничения MAX API: secret — 5–256 символов [A-Za-z0-9_-].
    webhook_secret: str = Field(
        min_length=5,
        max_length=256,
        pattern=r"^[A-Za-z0-9_-]+$",
    )


class MaxBotSettingsSaved(BaseModel):
    ok: bool = True


class TemplateInfo(BaseModel):
    name: str
    title_ru: str
    json_schema: dict


class TemplateRead(BaseModel):
    current: str
    available: list[TemplateInfo]


class TemplateWrite(BaseModel):
    template: str = Field(min_length=1)
