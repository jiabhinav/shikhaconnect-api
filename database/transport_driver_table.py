from sqlalchemy import inspect

from database.advisory_lock import acquire_transaction_lock


def migrate_optional_transport_driver_fields(connection):
    if connection.dialect.name != "postgresql":
        return

    def required_columns():
        return {
            column["name"] for column in inspect(connection).get_columns("transport_drivers")
            if not column["nullable"]
        } & {"email", "imei_number", "device_id"}

    if required_columns():
        acquire_transaction_lock(connection, 731904218)
        for column in sorted(required_columns()):
            connection.exec_driver_sql(f"ALTER TABLE transport_drivers ALTER COLUMN {column} DROP NOT NULL")
