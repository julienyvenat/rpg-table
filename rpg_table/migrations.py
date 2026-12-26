"""Versioned additive migrations; v1 adopts the original room/chat schema."""
from sqlalchemy import Column, Integer, MetaData, Table, inspect, select

SCHEMA = MetaData()
VERSION = Table('table_schema_version', SCHEMA, Column('id', Integer, primary_key=True), Column('version', Integer, nullable=False))
LATEST = 15
# Columns added after their table's creation version; absent in legacy schemas until migrated.
ADDED = {'chatevent': {'recipient'}, 'chatdetails': {'spoken'}, 'hiddenroll': {'group_id', 'sheet_check', 'secret'}, 'zoneplacement': {'durable'}}


def add_missing_columns(connection, tables):
    """Idempotent ALTER: only the ADDED columns a database does not have yet."""
    inspector = inspect(connection)
    for table in tables:
        present = {c['name'] for c in inspector.get_columns(table.name)}
        for name in sorted(ADDED.get(table.name, set()) - present):
            kind = table.columns[name].type.compile(dialect=connection.dialect)
            connection.exec_driver_sql(f'ALTER TABLE {table.name} ADD COLUMN {name} {kind}')


def upgrade(engine, initial_tables, state_tables, roll_table, activity_tables=(), preparation_tables=(), chat_tables=(), lifecycle_tables=(), rules_tables=(), hidden_roll_tables=(), console_tables=(), zone_tables=(), scene_tables=(), claude_tables=(), vision_tables=(), loot_tables=(), range_tables=(), drawing_tables=(), dice_tables=(), travel_tables=(), observer_tables=()):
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
                    added = ADDED.get(table.name, set())
                    if ({c['name'] for c in columns} - added != {c.name for c in table.columns} - added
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
        if version < 5:
            # Version04 had no authoritative combat state. Preserve map/tokens and
            # explicitly retire its advisory phase before real initiative is used.
            from copy import deepcopy
            state_table, room_table = state_tables[0], initial_tables[0]
            for session_id, previous in connection.execute(select(state_table.c.session_id, state_table.c.data)).all():
                state = deepcopy(previous)
                state['combat'] = None
                if state.get('phase') == 'combat':
                    state['phase'] = 'narrative'
                    connection.execute(room_table.update().where(room_table.c.id == session_id).values(version=room_table.c.version + 1))
                connection.execute(state_table.update().where(state_table.c.session_id == session_id).values(data=state))
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=5))
        if version < 6:
            for table in activity_tables:
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=6))
        # Two branches each shipped their own version 7: the lots 1-5 (v7 private chat
        # recipient, v8 table preparation) and the NAS production build (v7 chat channel
        # details). A NAS database is therefore at 7 without the recipient column nor the
        # preparation tables; a lots database is at 8 without the chat details. Steps 7 and 8
        # are idempotent (checkfirst / missing columns only) and step 9 re-applies every
        # schema change of both branches, so 7 (NAS), 8 (lots) and fresh databases converge.
        if version < 7:
            add_missing_columns(connection, initial_tables)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=7))
        if version < 8:
            # Lot 3 : préparation idempotente de la table et code d'appairage de la TV.
            for table in preparation_tables:
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=8))
        if version < 9:
            add_missing_columns(connection, initial_tables)
            for table in (*preparation_tables, *chat_tables):
                table.create(connection, checkfirst=True)
            # NAS fog of war stored the hidden rectangles as a list; the display fog is an object.
            from rpg_table.state import normalize_fog
            state_table = state_tables[0]
            for session_id, data in connection.execute(select(state_table.c.session_id, state_table.c.data)).all():
                if isinstance(data, dict) and isinstance(data.get('fog'), list):
                    connection.execute(state_table.update().where(state_table.c.session_id == session_id)
                        .values(data=dict(data, fog=normalize_fog(data['fog']))))
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=9))
        if version < 10:
            # Pause/resume/end: additive tables; a session without a row is 'running'.
            for table in lifecycle_tables:
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=10))
        if version < 11:
            # Rules engine (lot 9): resolutions and GM referrals; additive tables.
            for table in rules_tables:
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=11))
        if version < 12:
            # Hidden rolls (CDC Jets cachés, lots 1-3): additive tables.
            for table in hidden_roll_tables:
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=12))
        if version < 13:
            # Console de l'hôte (H-4 à H-7) : contrôle du MJ IA, relève, réglages et reçus ; tables additives.
            for table in console_tables:
                table.create(connection, checkfirst=True)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=13))
        if version < 14:
            # Group rolls (CDC Jets cachés, lot 4): members point to their group row.
            add_missing_columns(connection, hidden_roll_tables[:1])
            connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_hiddenroll_group_id ON hiddenroll (group_id)')
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=14))
        # Zones d'effet (lots 0 à 3) : table additive, créée si absente à chaque démarrage. Elle ne prend pas de
        # numéro de version, pour ne pas entrer en conflit avec les migrations des branches menées en parallèle.
        for table in zone_tables:
            table.create(connection, checkfirst=True)
        # Préparation du scénario (lots 4 et 6) : scène en cours et textes d'attente lus ; paroles des PNJ (CDC
        # Identité des PNJ, lot 5) ; même règle additive.
        for table in scene_tables:
            table.create(connection, checkfirst=True)
        # Claude comme MJ IA (YVE-71) : boucle d'attente de Claude et actions qui lui sont remises ; même règle additive.
        for table in claude_tables:
            table.create(connection, checkfirst=True)
        # Murs, portes, vision (lots 3 et 4) : murs et lumières des cartes, mémoire d'exploration ; même règle additive.
        for table in vision_tables:
            table.create(connection, checkfirst=True)
        # Butin, lot 1 : partages du butin (réclamations, dés, décision) ; même règle additive.
        for table in loot_tables:
            table.create(connection, checkfirst=True)
        # Mesure des distances, lot 2 : demandes d'exception de portée ; même règle additive.
        for table in range_tables:
            table.create(connection, checkfirst=True)
        # Dessin et pointeur partagé, lot 0 : couleurs des participants et dessins épinglés ; même règle additive.
        for table in drawing_tables:
            table.create(connection, checkfirst=True)
        # Jets en un clic, lot 1 : mode de dés de la campagne et de chaque joueur ; même règle additive.
        for table in dice_tables:
            table.create(connection, checkfirst=True)
        # Carte du monde, lot 2 : voyage de chaque campagne et ses opérations ; même règle additive.
        for table in travel_tables:
            table.create(connection, checkfirst=True)
        # Rôle observateur, lot 2 : chat des observateurs, hors du chat de la table ; même règle additive.
        for table in observer_tables:
            table.create(connection, checkfirst=True)
        # Jets en un clic, lot 3 : jet de la fiche demandé et demande secrète ; colonnes additives, même règle.
        add_missing_columns(connection, hidden_roll_tables[:1])
        # Chat vocal, lot 3 : marque « dit à la voix » d'un message privé ; colonne additive, même règle.
        add_missing_columns(connection, chat_tables)
        if version < 15:
            # Zones durables et cachées (lots 4 et 5) : colonne `durable` de la table des zones.
            add_missing_columns(connection, zone_tables)
            connection.execute(VERSION.update().where(VERSION.c.id == 1).values(version=15))
