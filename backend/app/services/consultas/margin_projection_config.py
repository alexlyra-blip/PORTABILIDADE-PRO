"""Projected INSS salary parameters, isolated from current credit rules."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sqlalchemy_models import SystemSetting
from app.schemas.margin_projection import MarginProjectionConfig


SETTING_KEY = "inss_margin_projection_2027"


async def _get_setting(db: AsyncSession):
    result = await db.execute(select(SystemSetting).where(SystemSetting.setting_key == SETTING_KEY))
    return result.scalar_one_or_none()


async def get_projection_config(db: AsyncSession) -> MarginProjectionConfig:
    setting = await _get_setting(db)
    if setting is None:
        return MarginProjectionConfig()
    # Invalid stored settings must not silently change the projection.
    return MarginProjectionConfig.model_validate_json(setting.setting_value)


async def save_projection_config(db: AsyncSession, config: MarginProjectionConfig) -> MarginProjectionConfig:
    setting = await _get_setting(db)
    if setting is None:
        setting = SystemSetting(setting_key=SETTING_KEY, setting_value=config.model_dump_json())
        db.add(setting)
    else:
        setting.setting_value = config.model_dump_json()
    await db.commit()
    return config
