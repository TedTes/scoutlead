from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models import SmsSettingsModel


SETTINGS_ID = "outbound"


def sms_sending_paused(session: Session, *, for_send: bool = False) -> bool:
    statement = select(SmsSettingsModel.sending_paused).where(SmsSettingsModel.id == SETTINGS_ID)
    if for_send:
        _ensure_sms_settings(session)
        statement = statement.with_for_update(read=True)
    return bool(session.scalar(statement))


def set_sms_sending_paused(session: Session, paused: bool) -> bool:
    _ensure_sms_settings(session)
    settings = session.scalar(
        select(SmsSettingsModel).where(SmsSettingsModel.id == SETTINGS_ID)
        .with_for_update().execution_options(populate_existing=True)
    )
    previous = settings.sending_paused
    settings.sending_paused = paused
    return previous


def _ensure_sms_settings(session: Session) -> None:
    if session.get(SmsSettingsModel, SETTINGS_ID) is not None:
        return
    try:
        with session.begin_nested():
            session.add(SmsSettingsModel(id=SETTINGS_ID))
            session.flush()
    except IntegrityError:
        # Another transaction initialized the singleton after our read.
        if session.get(SmsSettingsModel, SETTINGS_ID) is None:
            raise
