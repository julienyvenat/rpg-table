"""Real Hub/Table/Media imports and publication: no provider, browser shortcut or paid call."""
import io,wave,struct,zlib
from uuid import uuid4
import httpx
from tests.support.human_stack import human_world


def test_real_private_import_publish_music_and_withdrawal(tmp_path):
 with human_world(tmp_path) as world:
  client,base=world.client,world.base
  assert client.post(base+'/table',headers=world.gm).status_code==201
  def chunk(tag,data):return struct.pack('!I',len(data))+tag+data+struct.pack('!I',zlib.crc32(tag+data)&0xffffffff)
  png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',64,64,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+bytes([25,65,95])*64)*64))+chunk(b'IEND',b'')
  operation=str(uuid4())
  params={'operation_id':operation,'kind':'scene','title':'La clairière','credit':'Fixture locale'}
  uploaded=client.post(base+'/presentation/import',params=params,headers=world.gm|{'Content-Type':'image/png'},content=png)
  assert uploaded.status_code==200,uploaded.text
  ref=uploaded.json()['asset_ref']
  assert client.post(base+'/presentation/import',params=params,headers=world.gm|{'Content-Type':'image/png'},content=png).json()==uploaded.json()
  media_path='/api/v1/assets/'+ref.split('/')[-1]
  owner=world.stack.user_token('admin','media');player=world.stack.user_token('alice','media')
  assert world.stack.api('media','GET',media_path,owner).json()['revealed'] is False
  assert httpx.get(world.stack.urls['media']+media_path,headers={'Authorization':'Bearer '+player},trust_env=False).status_code==404
  assert client.get(base+'/presentation',headers=world.player).json()['image'] is None
  def command(version,channel,action,**extra):
   return client.post(base+'/presentation',headers=world.gm,json={'operation_id':str(uuid4()),'expected_version':version,'channel':channel,'action':action,**extra})
  shared=command(0,'image','show',asset_ref=ref);assert shared.status_code==200,shared.text
  projection=client.get(base+'/presentation',headers=world.player).json()
  assert projection['image']['label']=='La clairière' and projection['image']['asset_ref']==ref
  file=client.get(base+'/presentation/files/'+ref.split('/')[-1],headers=world.player)
  assert file.status_code==200 and file.headers['cache-control']=='no-store'
  assert file.content.startswith(b'\x89PNG') and struct.unpack('!II',file.content[16:24])==(64,64)
  audio=io.BytesIO()
  with wave.open(audio,'wb') as w:
   w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(b'\0\0'*8000)
  music=client.post(base+'/presentation/import',params={'operation_id':str(uuid4()),'kind':'music','title':'Ambiance'},headers=world.gm|{'Content-Type':'audio/wav'},content=audio.getvalue())
  assert music.status_code==200,music.text
  music_ref=music.json()['asset_ref']
  assert command(1,'music','play',asset_ref=music_ref).status_code==200
  audio_path=base+'/presentation/files/'+music_ref.split('/')[-1]
  assert client.get(audio_path,headers=world.player).status_code==403
  assert client.get(audio_path,headers=world.player|{'X-Voice-Consent':'true'}).content==audio.getvalue()
  asset=world.stack.api('media','GET',media_path,owner).json()
  withdrawn=world.stack.api('media','PATCH',media_path+'/visibility',owner,json={'operation_id':str(uuid4()),'expected_version':asset['visibility_version'],'revealed':False})
  assert withdrawn.status_code==200
  assert client.get(base+'/presentation',headers=world.player).json()['image'] is None
  assert client.get(base+'/presentation/files/'+ref.split('/')[-1],headers=world.player).status_code==404
