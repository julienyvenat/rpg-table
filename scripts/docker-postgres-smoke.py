#!/usr/bin/env python3
"""Exercise the shipped image against a private, disposable PostgreSQL network."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
from uuid import uuid4


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--image',default='rpg-table:final-local')
    args=parser.parse_args()
    prefix='table-final-pg-'+uuid4().hex[:12]
    database='rpg_table_test_'+uuid4().hex[:12]
    password=secrets.token_urlsafe(32)
    network,volume,pg,app=(prefix+'-'+suffix for suffix in ('network','volume','db','app'))
    def docker(*arguments,check=True):
        return subprocess.run(['docker',*arguments],capture_output=True,text=True,check=check).stdout.strip()
    def ready(container):
        end=time.monotonic()+90
        while time.monotonic()<end:
            check=subprocess.run(['docker','exec',container,'python','-c',
                "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2).read()"],
                capture_output=True)
            if check.returncode==0:return
            time.sleep(.2)
        raise RuntimeError('Image PostgreSQL startup failed')
    with tempfile.TemporaryDirectory(prefix='table-final-pg-private-') as folder:
        private=Path(folder);private.chmod(0o700)
        pg_env=private/'postgres.env'
        pg_env.write_text('POSTGRES_PASSWORD='+password+'\nPOSTGRES_DB='+database+'\n');pg_env.chmod(0o600)
        app_env=private/'app.env'
        app_env.write_text('TABLE_DATABASE_URL=postgresql+psycopg://postgres:'+password+'@postgres:5432/'+database+'\n')
        app_env.chmod(0o600)
        try:
            docker('network','create','--internal',network)
            docker('volume','create',volume)
            docker('run','--detach','--name',pg,'--network',network,'--network-alias','postgres',
                '--env-file',str(pg_env),'postgres:17')
            end=time.monotonic()+60
            while time.monotonic()<end:
                status=subprocess.run(['docker','exec',pg,'pg_isready','-h','127.0.0.1','-U','postgres','-d',database],
                    capture_output=True)
                if status.returncode==0:break
                time.sleep(.3)
            else:raise RuntimeError('Disposable PostgreSQL did not initialize')
            docker('run','--detach','--name',app,'--network',network,'--read-only','--cap-drop','ALL',
                '--security-opt','no-new-privileges:true','--tmpfs','/tmp:rw,nosuid,noexec,size=64m',
                '--mount','type=volume,src='+volume+',dst=/var/lib/table',
                '--env-file',str(app_env),args.image)
            assert not docker('port',app,check=False)
            ready(app)
            probe='''import json,os
from pathlib import Path
from uuid import UUID
import psycopg
from sqlalchemy import text
from sqlmodel import Session,select
from rpg_table.store import Store,JournalDelivery
from rpg_table.dice import RollCommand
store=Store(os.environ['TABLE_DATABASE_URL'])
assert store.engine.dialect.name=='postgresql'
with store.engine.connect() as connection:
    assert connection.execute(text('SELECT version FROM table_schema_version')).scalar()==6
session='00000000-0000-4000-8000-000000000013'
campaign='campaign/00000000-0000-4000-8000-000000000013'
store.create(session,campaign)
command=RollCommand(operation_id=UUID('00000000-0000-4000-8000-000000000014'),expression='1d6+2')
event,created=store.roll(session,campaign,'image-smoke',command)
with Session(store.engine) as db:
    assert len(db.exec(select(JournalDelivery)).all())==1
assert store.snapshot(session,campaign)['last_seq']==1
assert os.getuid()!=0
assert (Path('/var/lib/table')/'browser.sqlite').stat().st_mode & 0o777==0o600
print(json.dumps({'event_id':event['event_id'],'total':event['payload']['total'],'created':created}))
store.engine.dispose()
'''
            first=json.loads(docker('exec',app,'python','-c',probe))
            assert first['created'] is True
            docker('restart',app)
            ready(app)
            second=json.loads(docker('exec',app,'python','-c',probe))
            assert second['created'] is False
            assert second['event_id']==first['event_id'] and second['total']==first['total']
            assert int(docker('exec',app,'python','-c',
                "import urllib.request;print(len(urllib.request.urlopen('http://127.0.0.1:8000/static/play/app.js',timeout=5).read()))"))>1000
            print('PASS: shipped psycopg driver, PostgreSQL schema6, authoritative write/outbox, stable retry after restart, private browser store, React HTTP asset')
            print('IMAGE:',docker('inspect',app,'--format','{{.Image}}'))
            print('POSTGRES:',docker('exec',pg,'postgres','--version'))
        finally:
            # Each name is random and owned by this invocation; no global cleanup.
            docker('rm','--force','--volumes',app,check=False)
            docker('rm','--force','--volumes',pg,check=False)
            docker('volume','rm',volume,check=False)
            docker('network','rm',network,check=False)
            assert not docker('ps','--all','--quiet','--filter','name='+prefix)
            for kind,name in (('volume',volume),('network',network)):
                assert subprocess.run(['docker',kind,'inspect',name],capture_output=True).returncode != 0
            print('PASS: disposable PostgreSQL/image containers, volume and network cleaned')


if __name__=='__main__':main()
