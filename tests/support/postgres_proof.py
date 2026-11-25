"""Disposable local proof; credentials stay in a private environment file."""
from pathlib import Path
import os,secrets,shlex,shutil,subprocess,tempfile,time
from sqlalchemy.engine import URL

root=Path(__file__).resolve().parents[2]
private=Path(tempfile.mkdtemp(prefix='rpg-table-pg-proof-'))
private.chmod(0o700)
image=os.environ.get('TABLE_TEST_POSTGRES_IMAGE','postgres:17')
name='rpg-table-test-pg-'+secrets.token_hex(6)
dbname='rpg_table_test_'+secrets.token_hex(6)
password=secrets.token_urlsafe(32)
envfile=private/'postgres.env'
envfile.write_text('POSTGRES_PASSWORD='+password+'\nPOSTGRES_DB='+dbname+'\n')
envfile.chmod(0o600)

def docker(*args,check=True):
    return subprocess.run(['sg','docker','-c',shlex.join(['docker',*args])],capture_output=True,text=True,check=check)

created=False
try:
    docker('run','--detach','--rm','--name',name,'--env-file',str(envfile),
        '--publish','127.0.0.1::5432',image)
    created=True
    ready=False
    for attempt in range(60):
        if docker('exec',name,'pg_isready','-h','127.0.0.1','-U','postgres','-d',dbname,check=False).returncode==0:
            ready=True;break
        time.sleep(0.5)
    if not ready:raise RuntimeError('Disposable PostgreSQL did not become ready')
    docker('exec',name,'psql','-U','postgres','-d',dbname,'-c',
        'COMMENT ON DATABASE "'+dbname+'" IS \'rpg-table disposable PostgreSQL integration tests\'')
    print(docker('exec',name,'postgres','--version').stdout.strip(),flush=True)
    print('Image:',docker('image','inspect',image,'--format','{{.Id}}').stdout.strip(),flush=True)
    address=docker('port',name,'5432/tcp').stdout.strip()
    if not address.startswith('127.0.0.1:'):raise RuntimeError('Unexpected non-loopback PostgreSQL exposure')
    port=int(address.rsplit(':',1)[1])
    url=URL.create('postgresql+psycopg',username='postgres',password=password,host='127.0.0.1',port=port,database=dbname)
    environment=os.environ.copy()
    environment['TABLE_TEST_POSTGRES_URL']=url.render_as_string(hide_password=False)
    result=subprocess.run([str(root/'.venv/bin/python'),'-m','pytest','-q','tests/test_postgres.py','--tb=short'],cwd=root,env=environment)
    print('Disposable PostgreSQL proof exit:',result.returncode)
    raise SystemExit(result.returncode)
finally:
    removed=docker('rm','--force','--volumes',name,check=False) if created else None
    shutil.rmtree(private)
    print('Private PostgreSQL container and its anonymous volumes removed:',
          removed.returncode==0 if removed else 'not created')
