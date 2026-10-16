"""Versioned additive migrations; v1 adopts the original room/chat schema."""
from sqlalchemy import Column, Integer, MetaData, Table, inspect, select

SCHEMA = MetaData()
VERSION = Table('table_schema_version', SCHEMA, Column('id', Integer, primary_key=True), Column('version', Integer, nullable=False))
LATEST = 4


def upgrade(engine, initial_tables, state_tables, roll_table):
    with engine.begin() as connection:
        if engine.dialect.name == 'sqlite':
            connection.exec_driver_sql('BEGIN IMMEDIATE')
        elif engine.dialect.name == 'postgresql':
            connection.exec_driver_sql('SELECT pg_advisory_xact_lock(718241)')
        VERSION.create(connection, checkfirst=True)
        version = connection.execute(select(VERSION.c.version).where(VERSION.c.id == 1)).scalar()
        if version is not None and version > LATEST:
            raise RuntimeError('Database schema is newer than this application')
        if version is None:
            # Existing v02 data is preserved by checkfirst; a fresh DB has the same v1 schema.
            inspector = inspect(connection)
            for table in initial_tables:
                if inspector.has_table(table.name):
                    columns = inspector.get_columns(table.name)
                    if ({c['name'] for c in columns} != {c.name for c in table.columns}
                            or any(c['type']._type_affinity != table.columns[c['name']].type._type_affinity for c in columns)
                            or set(inspector.get_pk_constraint(table.name)['constrained_columns']) != {c.name for c in table.primary_key.columns}):
                        raise RuntimeError('Unrecognized legacy schema; explicit migration required')
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.insert().values(id=1, version=1))
            version = 1
        if version < 2:
            for table in state_tables[:2]:
                table.create(connection)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=2))
        if version < 3:
            state_tables[2].create(connection, checkfirst=True)
            # Adopt identities from states written under schema2, without losing any token.
            state_rows = connection.execute(select(state_tables[0].c.session_id, state_tables[0].c.data)).all()
            for session_id, state in state_rows:
                for token in state.get('tokens', []):
                    connection.execute(state_tables[2].insert().values(id=token['id'], session_id=session_id, source_ref=token['source_ref']))
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=3))
        if version < 4:
            roll_table.create(connection)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=4))
