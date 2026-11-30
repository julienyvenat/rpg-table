"""Schema 9 reconciles the two branches that each shipped a version 7.

NAS production: v7 = chat channel details (``chatdetails``), fog stored as a list of hidden areas.
Lots 1-5: v7 = private ``chatevent.recipient``, v8 = ``tablepreparation``.
"""
from uuid import uuid4

from sqlalchemy import inspect, text

from rpg_table.migrations import LATEST
from rpg_table.store import Store


def version(store):
    with store.engine.connect() as connection:
        return connection.execute(text('SELECT version FROM table_schema_version')).scalar()


def test_nas_production_database_at_7_upgrades_without_losing_chat_or_fog(tmp_path):
    location = 'sqlite:///' + str(tmp_path / 'nas.sqlite')
    store = Store(location)
    session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
    store.create(session, campaign)
    operation = str(uuid4())
    event, _ = store.chat(session, campaign, 'user/alice', operation, 'Hors-jeu', channel='ooc')
    hidden = [{'x': 1, 'y': 1, 'w': 2, 'h': 2}]
    with store.engine.begin() as connection:
        # Rebuild what the NAS build left behind: no lots columns/tables, fog as a bare list.
        connection.execute(text('ALTER TABLE chatevent DROP COLUMN recipient'))
        connection.execute(text('DROP TABLE tablepreparation'))
        connection.execute(text("INSERT INTO persistentstate (session_id, data) VALUES (:s, :d)"),
            {'s': session, 'd': '{"map":{"width":10,"height":10,"cell_size":40,"asset_ref":null,"distance_per_cell":5,"unit":"ft"},'
                '"tokens":[],"phase":"narrative","combat":null,"fog":[{"x":1,"y":1,"w":2,"h":2}]}'})
        connection.execute(text('UPDATE table_schema_version SET version=7'))
    store.engine.dispose()
    upgraded = Store(location)
    assert version(upgraded) == LATEST
    names = set(inspect(upgraded.engine).get_table_names())
    assert {'chatdetails', 'tablepreparation'} <= names
    assert 'recipient' in {c['name'] for c in inspect(upgraded.engine).get_columns('chatevent')}
    items = upgraded.chat_history(session, 'ooc')['items']
    assert [item['event_id'] for item in items] == [event['event_id']]
    assert upgraded.chat(session, campaign, 'user/alice', operation, 'Hors-jeu', channel='ooc')[1] is False
    fog = upgraded.snapshot(session, campaign, role='gm')['fog']
    assert fog == {'enabled': False, 'revealed': [], 'hidden': hidden}
    upgraded.engine.dispose()


def test_lots_database_at_8_gains_nas_chat_channels(tmp_path):
    location = 'sqlite:///' + str(tmp_path / 'lots.sqlite')
    store = Store(location)
    session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
    store.create(session, campaign)
    whisper, _ = store.chat(session, campaign, 'user/gm', str(uuid4()), 'Psst', to='user/alice')
    with store.engine.begin() as connection:
        connection.execute(text('DROP TABLE chatdetails'))
        connection.execute(text('UPDATE table_schema_version SET version=8'))
    store.engine.dispose()
    upgraded = Store(location)
    assert version(upgraded) == LATEST
    assert 'chatdetails' in set(inspect(upgraded.engine).get_table_names())
    # Legacy private line: adventure channel, still visible only to its author, recipient and GMs.
    assert upgraded.chat_history(session, 'adventure', role='player', subject='user/bob')['items'] == []
    mine = upgraded.chat_history(session, 'adventure', role='player', subject='user/alice')['items']
    assert [item['payload']['to'] for item in mine] == ['user/alice'] and mine[0]['event_id'] == whisper['event_id']
    assert len(upgraded.chat_history(session, 'adventure', role='gm')['items']) == 1
    upgraded.engine.dispose()


def test_zones_table_of_lots_0_to_3_gains_the_durable_column(tmp_path):
    """Schema 15 (CDC Zones d'effet, lots 4 et 5): a zone row written before keeps its data and gains `durable`."""
    location = 'sqlite:///' + str(tmp_path / 'zones.sqlite')
    store = Store(location)
    with store.engine.begin() as connection:
        connection.execute(text('ALTER TABLE zoneplacement DROP COLUMN durable'))
        connection.execute(text("INSERT INTO zoneplacement (id, session_id, placement_id, actor_sub, operation_id, status, template, "
                                "\"check\", created_at) VALUES ('z', 's', 'p', 'user/a', 'o', 'applied', '{}', '{}', 'now')"))
        connection.execute(text('UPDATE table_schema_version SET version=14'))
    store.engine.dispose()
    upgraded = Store(location)
    assert version(upgraded) == 15
    assert 'durable' in {c['name'] for c in inspect(upgraded.engine).get_columns('zoneplacement')}
    with upgraded.engine.connect() as connection:
        assert connection.execute(text("SELECT status, durable FROM zoneplacement WHERE id='z'")).one() == ('applied', None)
    upgraded.engine.dispose()
