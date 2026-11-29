from datetime import date, datetime
from typing import Annotated

from pydantic import BeforeValidator


def parse_transport_date(value):
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        if "/" in value:
            return datetime.strptime(value, "%d/%m/%Y").date()
    return value


TransportDate = Annotated[date, BeforeValidator(parse_transport_date)]
OptionalTransportDate = Annotated[date | None, BeforeValidator(parse_transport_date)]
