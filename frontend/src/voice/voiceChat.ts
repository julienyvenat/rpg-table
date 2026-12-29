/** Chat vocal, lot 0 (CDC Chat vocal, CV-1, CV-2, CV-11) : audio en direct entre les écrans de la partie, en WebRTC.
 *  Maillage : une connexion par autre participant (8 au plus, la télé du salon comptée pour un), le son chiffré par le
 *  navigateur (DTLS-SRTP). La table ne fait que passer offres, réponses et candidats ICE (`voice.signal`), chacun à un
 *  seul écran ; le relais TURN de la plateforme sert aux connexions difficiles. Rien n'est enregistré. Micro refusé :
 *  on écoute la table sans parler, la partie continue. Lot 4 (CV-13) : connexion trop faible ou coupée, l'audio se coupe
 *  proprement (connexions fermées, micro rendu) et le joueur continue à l'écrit ; les autres le savent. Contrat : docs/voice-chat.md.
 *  Lot 2 (CV-8, CV-9) : chaque connexion joueur ↔ MJ porte une seconde piste, privée, négociée avec la première et muette ;
 *  maintenir « Parler au MJ » (ou, côté MJ, « parler à un joueur ») ouvre cette piste et coupe la piste publique vers tous.
 *  Rien ne passe par la table pendant l'échange : ni trame, ni indicateur. */
import type {VoiceFeed} from '../hooks/useGameWebSocket';
import {INTERVAL_MS,QualityMonitor} from './quality';
import type {LinkStats,Quality} from './quality';
import {mixer} from '../audio/mixer';

export type VoicePeer={peer_id:string;kind:'tv'|'gm'|'player';subject:string|null;quality?:Quality;muted?:boolean};
export type VoiceStatus='off'|'joining'|'on'|'full'|'failed';
export type MicState='unknown'|'on'|'denied'|'unavailable';
// `secret` : piste privée de la connexion joueur ↔ MJ (copie du micro, muette hors échange) et son lecteur.
type Link={pc:RTCPeerConnection;audio:HTMLAudioElement;queued:RTCIceCandidateInit[];secret:{track:MediaStreamTrack|null;audio:HTMLAudioElement}|null;meter?:Meter};
type Meter={source:MediaStreamAudioSourceNode;analyser:AnalyserNode;data:Uint8Array<ArrayBuffer>};
type Send=(type:string,payload:Record<string,unknown>)=>boolean;

// Réglages locaux de cet appareil (CV-4, CV-6) : jamais envoyés à la table.
const VOLUMES='rpg-table.voice.volumes',PUSH='rpg-table.voice.push-to-talk';
const PIECE_MS=60_000; // un morceau d'enregistrement de séance par minute (rpg-media : 90 s au plus)
const SPEAK_LEVEL=0.02,SPEAK_HOLD_MS=400,POLL_MS=100; // niveau efficace (0..1) au-delà duquel quelqu'un parle ; maintien contre les à-coups
const read=(key:string)=>{try{return JSON.parse(localStorage.getItem(key)||'null');}catch{return null;}};
const write=(key:string,value:unknown)=>{try{localStorage.setItem(key,JSON.stringify(value));}catch{/* stockage refusé : le réglage ne dure que cette page */}};
/** Clé stable d'une personne pour son volume : son compte (la télé : « tv »), jamais l'identifiant de pair, tiré à chaque entrée. */
const person=(peer:VoicePeer)=>peer.subject||peer.kind;

export class VoiceChat{
  status:VoiceStatus='off';
  mic:MicState='unknown';
  peers:VoicePeer[]=[];
  self='';
  /** Pairs à qui l'on parle en privé en ce moment (vide hors échange). */
  privateTo:string[]=[];
  /** Bouton maintenu : la piste publique reste coupée jusqu'au relâchement, même si l'interlocuteur part entre-temps. */
  holding=false;
  /** MJ IA : dernier extrait enregistré sur cet appareil, jamais envoyé ici (sa retranscription est le lot 3). */
  clip:Blob|null=null;
  private recorder:MediaRecorder|null=null;
  private session:{copy:MediaStreamTrack;recorder:MediaRecorder|null;timer:ReturnType<typeof setTimeout>|null}|null=null;
  /** Repli à l'écrit (CV-13) : `weak` (perte, gigue ou aller-retour) ou `lost` (ICE coupé) ; seule une reconnexion y met fin. */
  quality:Quality='ok';
  /** Micro coupé par la personne elle-même (CV-3) ; « appuyer pour parler » (CV-6) et la touche tenue. */
  selfMuted=false;
  pushToTalk=read(PUSH)===true;
  talking=false;
  /** Qui parle (identifiants de pair, soi compris), par détection de niveau (CV-7). */
  speaking=new Set<string>();
  private volumes:Record<string,number>=read(VOLUMES)||{};
  private audioContext:AudioContext|null=null;
  private own:Meter|undefined;
  private lastVoice=new Map<string,number>();
  private levelTimer:ReturnType<typeof setInterval>|null=null;
  private ducked=false;
  private ice:RTCIceServer[]=[];
  private links=new Map<string,Link>();
  private stream:MediaStream|null=null;
  private listeners=new Set<()=>void>();
  private judge=new QualityMonitor();
  private timer:ReturnType<typeof setInterval>|null=null;
  constructor(private feed:VoiceFeed,private send:Send){}

  /** Suit les trames de la table ; le retour quitte le chat vocal et cesse de les suivre. */
  attach(){const off=this.feed.subscribe((type,detail)=>{void this.receive(type,detail);});return()=>{this.stop();off();};}
  onChange(listener:()=>void){this.listeners.add(listener);return()=>{this.listeners.delete(listener);};}
  private changed(){for(const listener of this.listeners)listener();}

  /** Rejoindre : le navigateur demande le micro (consentement) ; refusé ou absent, on rejoint quand même pour écouter. */
  async start(){
    if(this.status==='joining'||this.status==='on')return;
    this.status='joining';this.changed();
    if(!this.stream){
      try{this.stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true},video:false});this.mic='on';}
      catch(error){this.mic=(error as DOMException)?.name==='NotAllowedError'?'denied':'unavailable';}
    }
    if(this.status!=='joining'){this.release();return;}  // quitté pendant la demande de micro : on le rend tout de suite
    if(this.send('voice.join',{}))this.monitor();else this.status='failed';
    this.changed();
  }

  stop(){
    this.release();
    if(this.status==='off')return;
    if(this.status==='on'||this.status==='joining')this.send('voice.leave',{});
    this.status='off';this.close();this.quality='ok';this.mic='unknown';this.talking=false;this.unmonitor();this.changed();
  }

  /** Reconnexion manuelle (CV-13) : on quitte puis on rejoint, micro redemandé ; l'état repart à « ok ». */
  async reconnect(){this.stop();await this.start();}

  /** Connexion trop faible ou coupée : l'audio s'arrête proprement (connexions fermées, micro rendu, voyant éteint), le
   *  joueur reste dans le chat vocal pour le dire aux autres, et continue à l'écrit. Jamais de blocage de la partie. */
  private fallback(state:'weak'|'lost'){
    if(this.status!=='on'||this.quality!=='ok')return;
    this.quality=state;this.unwatch();this.unmonitor();this.stopRecording();this.closeLinks();this.release();
    this.send('voice.quality',{state});this.changed();
  }

  private watch(){if(!this.timer)this.timer=setInterval(()=>{void this.measure();},INTERVAL_MS);}
  private unwatch(){if(this.timer)clearInterval(this.timer);this.timer=null;this.judge=new QualityMonitor();}
  private async measure(){
    if(this.status!=='on'||this.quality!=='ok')return;
    const rows:Record<string,LinkStats>={};
    for(const [id,{pc}] of this.links){
      const row:LinkStats={state:pc.connectionState,received:0,lost:0,jitter:null,rtt:null};
      try{
        (await pc.getStats()).forEach((stat:any)=>{
          // Une connexion joueur ↔ MJ porte aussi la piste privée (lot 2) : on additionne les pistes reçues.
          if(stat.type==='inbound-rtp'&&stat.kind==='audio'){row.received+=stat.packetsReceived||0;row.lost+=stat.packetsLost||0;if(typeof stat.jitter==='number')row.jitter=Math.max(row.jitter??0,stat.jitter);}
          if(stat.type==='candidate-pair'&&stat.nominated&&stat.state==='succeeded'&&typeof stat.currentRoundTripTime==='number')row.rtt=stat.currentRoundTripTime;
        });
      }catch{/* statistiques indisponibles : cette connexion n'est pas jugée */}
      rows[id]=row;
    }
    if(this.status!=='on'||this.quality!=='ok')return;
    const verdict=this.judge.round(rows,Date.now());
    if(verdict!=='ok')this.fallback(verdict);

  }

  /** Le MJ a coupé ce micro (CV-3) : plus rien n'est envoyé, et la personne ne peut pas le rouvrir. */
  get mutedByGm(){return Boolean(this.peers.find(p=>p.peer_id===this.self)?.muted);}
  /** Une piste ne part que micro ouvert, non coupé par le MJ, et — en « appuyer pour parler » — touche tenue. */
  get sending(){return this.mic==='on'&&!this.selfMuted&&!this.mutedByGm&&(!this.pushToTalk||this.talking);}
  setMuted(value:boolean){this.selfMuted=value;this.route();this.changed();}
  setPushToTalk(value:boolean){this.pushToTalk=value;this.talking=false;write(PUSH,value);this.route();this.changed();}
  hold(value:boolean){if(this.talking===value)return;this.talking=value;this.route();this.changed();}
  volumeOf(peer:VoicePeer){return this.volumes[person(peer)]??1;}
  setVolume(peer:VoicePeer,value:number){
    this.volumes={...this.volumes,[person(peer)]:Math.max(0,Math.min(1,value))};write(VOLUMES,this.volumes);
    this.hear();this.changed();
  }
  /** Le MJ coupe ou rend le micro d'un joueur ; la table refuse tout autre écran. */
  mute(peer:VoicePeer,value:boolean){this.send('voice.mute',{peer_id:peer.peer_id,muted:value});}

  /** Ouvre ou ferme la piste envoyée à chaque pair : fermée, aucun paquet ne part (ce n'est pas du silence envoyé). */
  private route(){
    const track=this.stream?.getAudioTracks()[0];if(!track)return;
    track.enabled=this.sending&&!this.holding;  // pendant un échange privé, la piste publique reste coupée
    if(this.session)this.session.copy.enabled=track.enabled;  // l'enregistrement de séance n'entend que ce que la table entend
    for(const link of this.links.values())void this.carry(link);
  }
  private async carry(link:Link){
    const track=this.stream?.getAudioTracks()[0],sender=link.pc.getTransceivers()[0]?.sender;
    if(track&&sender)await sender.replaceTrack(this.sending?track:null).catch(()=>{});
  }
  /** Volume par personne et personne coupée par le MJ, sur cet appareil. */
  private hear(){
    for(const [id,link] of this.links){
      const peer=this.peers.find(p=>p.peer_id===id);
      link.audio.muted=Boolean(peer?.muted);link.audio.volume=peer?this.volumeOf(peer):1;
    }
  }

  private monitor(){
    if(this.levelTimer)return;
    try{
      const Context=window.AudioContext||(window as any).webkitAudioContext;
      this.audioContext=Context?new Context():null;void this.audioContext?.resume().catch(()=>{});
      if(this.audioContext&&this.stream)this.own=this.meter(this.stream);
    }catch{this.audioContext=null;}
    this.levelTimer=setInterval(()=>this.sample(),POLL_MS);
  }
  private unmonitor(){
    if(this.levelTimer)clearInterval(this.levelTimer);this.levelTimer=null;
    this.own?.source.disconnect();this.own=undefined;
    void this.audioContext?.close().catch(()=>{});this.audioContext=null;
    this.speaking=new Set();this.lastVoice.clear();this.duck();
  }
  private meter(stream:MediaStream):Meter|undefined{
    const context=this.audioContext;if(!context||!stream.getAudioTracks().length)return;
    try{
      const source=context.createMediaStreamSource(stream),analyser=context.createAnalyser();analyser.fftSize=1024;source.connect(analyser);
      return {source,analyser,data:new Uint8Array(analyser.fftSize)};
    }catch{return;}
  }
  private loud(meter:Meter|undefined){
    if(!meter)return false;
    meter.analyser.getByteTimeDomainData(meter.data);
    let sum=0;for(const value of meter.data){const x=(value-128)/128;sum+=x*x;}
    return Math.sqrt(sum/meter.data.length)>SPEAK_LEVEL;
  }
  /** Détection de niveau : qui parle, sans rien lire du contenu (CV-7). Une personne coupée n'est jamais « en train de parler ». */
  private sample(){
    const now=performance.now(),next=new Set<string>();
    const note=(id:string,heard:boolean)=>{if(heard)this.lastVoice.set(id,now);if(now-(this.lastVoice.get(id)??-1e9)<SPEAK_HOLD_MS)next.add(id);};
    if(this.self)note(this.self,this.sending&&this.loud(this.own));
    for(const [id,link] of this.links)note(id,!link.audio.muted&&this.loud(link.meter));
    const same=next.size===this.speaking.size&&[...next].every(id=>this.speaking.has(id));
    if(same)return;
    this.speaking=next;this.duck();this.changed();
  }
  /** CV-5, comme PA-7 : la musique de cet appareil baisse tant que quelqu'un parle, puis remonte. */
  private duck(){
    const want=this.speaking.size>0;
    if(want===this.ducked)return;
    this.ducked=want;
    if(want)mixer.voiceStart();else mixer.voiceEnd();
  }

  /** Rend le micro au navigateur (son voyant s'éteint) : en quittant, et dès que le chat vocal est plein ou en panne. */
  private release(){this.stopSession();this.endPrivate();for(const track of this.stream?.getTracks()||[])track.stop();this.stream=null;}

  private kindOf(id:string){return this.peers.find(p=>p.peer_id===id)?.kind;}
  /** Une piste privée seulement entre un joueur et un MJ, jamais avec la télé ni entre joueurs. */
  private privateWith(id:string){const mine=this.kindOf(this.self),theirs=this.kindOf(id);return mine==='player'&&theirs==='gm'||mine==='gm'&&theirs==='player';}
  /** Pairs joignables en privé, piste négociée : les MJ pour un joueur, les joueurs pour le MJ. */
  privatePeers(){return this.peers.filter(p=>p.peer_id!==this.self&&this.links.get(p.peer_id)?.secret?.track&&this.privateWith(p.peer_id));}

  /** Maintenir le bouton : la piste publique est coupée vers tous (silence, pas un volume baissé) et seule la piste privée
   *  de chaque pair visé reçoit le micro. Aucune trame ne part : les autres écrans et la télé ne voient rien changer. */
  talkPrivately(to:string[]){
    const track=this.stream?.getAudioTracks()[0];
    if(!track||this.status!=='on'||this.holding)return false;
    const secrets=to.map(id=>this.links.get(id)?.secret?.track).filter((t):t is MediaStreamTrack=>Boolean(t));
    if(!secrets.length)return false;
    track.enabled=false;if(this.session)this.session.copy.enabled=false;  // un échange privé n'est jamais enregistré
    for(const secret of secrets)secret.enabled=true;
    this.privateTo=[...to];this.holding=true;this.changed();return true;
  }

  /** MJ IA : le même geste enregistre l'extrait sur cet appareil (piste publique coupée de même), sans rien envoyer. */
  recordForAi(){
    const track=this.stream?.getAudioTracks()[0];
    if(!track||this.status!=='on'||this.holding||typeof MediaRecorder==='undefined')return false;
    const copy=track.clone(),chunks:Blob[]=[];copy.enabled=true;
    try{this.recorder=new MediaRecorder(new MediaStream([copy]));}catch{copy.stop();return false;}
    this.recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
    this.recorder.onstop=()=>{copy.stop();this.clip=chunks.length?new Blob(chunks,{type:chunks[0].type}):null;this.changed();};
    track.enabled=false;if(this.session)this.session.copy.enabled=false;
    this.recorder.start();this.holding=true;this.changed();return true;
  }

  /** Relâcher : piste privée muette de nouveau, piste publique rétablie comme avant l'échange. Seul le relâchement du
   *  bouton (ou la sortie du chat vocal) l'appelle : un interlocuteur parti ne rouvre jamais la piste publique. */
  endPrivate(){
    if(!this.holding)return;
    for(const link of this.links.values())if(link.secret?.track)link.secret.track.enabled=false;
    this.stopRecording();
    this.privateTo=[];this.holding=false;this.route();this.changed();
  }
  private stopRecording(){if(this.recorder){if(this.recorder.state!=='inactive')this.recorder.stop();this.recorder=null;}}
  get recording(){return this.recorder!==null;}
  /** Lot 3 (CV-12) : l'extrait n'est remis qu'une fois, puis oublié par l'appareil. */
  takeClip(){const clip=this.clip;this.clip=null;return clip;}

  /** Saisie vocale, lot 5 (SV-12) : enregistrement de la séance, accepté par tous les joueurs. Une copie du micro, ouverte
   *  seulement quand la table l'entend (ni micro coupé, ni échange privé, ni touche relâchée en « appuyer pour parler »),
   *  remise par morceaux d'une minute, chacun lisible seul ; l'appareil n'en garde rien. */
  recordSession(onPiece:(piece:Blob,startedAt:string)=>void){
    const track=this.stream?.getAudioTracks()[0];
    if(this.session||!track||this.status!=='on'||typeof MediaRecorder==='undefined')return false;
    const copy=track.clone();copy.enabled=track.enabled;
    const stream=new MediaStream([copy]);
    const session={copy,recorder:null as MediaRecorder|null,timer:null as ReturnType<typeof setTimeout>|null};
    const next=()=>{
      const chunks:Blob[]=[],startedAt=new Date().toISOString();
      let recorder:MediaRecorder;
      try{recorder=new MediaRecorder(stream,{audioBitsPerSecond:32000});}catch{this.stopSession();return;}
      recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
      // Arrêtée (refus, fin, micro perdu) : le morceau en cours est jeté, rien ne part après.
      recorder.onstop=()=>{if(chunks.length&&this.session===session)onPiece(new Blob(chunks,{type:chunks[0].type}),startedAt);};
      recorder.start();session.recorder=recorder;
      session.timer=setTimeout(()=>{recorder.stop();if(this.session===session)next();},PIECE_MS);
    };
    this.session=session;next();this.changed();return true;
  }
  stopSession(){
    const session=this.session;if(!session)return;
    this.session=null;
    if(session.timer)clearTimeout(session.timer);
    if(session.recorder&&session.recorder.state!=='inactive')session.recorder.stop();
    session.copy.stop();this.changed();
  }
  get sessionRecording(){return this.session!==null;}

  /** État de chaque connexion, pour l'écran : `connected` quand le son passe. */
  state(peer:string){return this.links.get(peer)?.pc.connectionState||'new';}

  private closeLinks(){for(const id of [...this.links.keys()])this.drop(id);}
  private close(){this.stopSession();this.stopRecording();this.unwatch();this.closeLinks();this.peers=[];this.self='';}
  private drop(id:string){
    const link=this.links.get(id);if(!link)return;
    link.meter?.source.disconnect();this.lastVoice.delete(id);
    link.pc.close();link.audio.srcObject=null;link.audio.remove();this.links.delete(id);
    if(link.secret){link.secret.track?.stop();link.secret.audio.srcObject=null;link.secret.audio.remove();}
    this.privateTo=this.privateTo.filter(peer=>peer!==id);
  }

  private async receive(type:string,detail:any){
    if(type==='ready'){
      // WebSocket reprise : la table a oublié cet écran ; on rentre de nouveau, avec de nouveaux identifiants.
      if(this.status==='on'||this.status==='joining'){this.close();this.status='joining';if(!this.send('voice.join',{}))this.status='failed';this.changed();}
      return;
    }
    if(this.status==='off')return;
    if(type==='error'){this.status=detail==='voice_full'?'full':'failed';this.close();this.quality='ok';this.release();this.unmonitor();this.changed();return;}
    if(type==='voice.joined'){this.self=String(detail?.peer_id||'');this.ice=Array.isArray(detail?.ice_servers)?detail.ice_servers:[];this.status='on';
      if(this.quality!=='ok')this.send('voice.quality',{state:this.quality});  // reprise de la WebSocket pendant un repli : la table l'a oublié
      else this.watch();
      this.sync(detail?.peers);return;}
    if(type==='voice.peers'){if(this.self)this.sync(detail?.peers);return;}
    if(type==='voice.signal')await this.signal(detail);
  }

  private sync(list:unknown){
    this.peers=(Array.isArray(list)?list:[]).filter((p):p is VoicePeer=>Boolean(p)&&typeof p.peer_id==='string');
    const present=new Set(this.peers.map(p=>p.peer_id));
    for(const id of [...this.links.keys()])if(!present.has(id))this.drop(id);
    // Un seul côté propose, celui dont l'identifiant est le plus petit : jamais deux offres croisées.
    // Pas de connexion vers un écran en repli à l'écrit, ni depuis un écran qui l'est lui-même.
    for(const peer of this.peers)if(peer.quality&&peer.quality!=='ok')this.drop(peer.peer_id);
    if(this.quality==='ok')for(const peer of this.peers)if(peer.peer_id!==this.self&&!this.links.has(peer.peer_id)&&(peer.quality||'ok')==='ok'&&this.self<peer.peer_id)void this.offer(peer.peer_id);
    this.hear();this.route();
    this.changed();
  }

  private link(id:string){
    const known=this.links.get(id);if(known)return known;
    const pc=new RTCPeerConnection({iceServers:this.ice});
    const audio=this.player(id,false);
    const link:Link={pc,audio,queued:[],secret:null};this.links.set(id,link);
    pc.onicecandidate=event=>{if(event.candidate)this.send('voice.signal',{to:id,kind:'candidate',candidate:event.candidate.toJSON()});};
    pc.ontrack=event=>{
      // La seconde piste est la piste privée : jouée à part, et seulement sur une connexion joueur ↔ MJ.
      if(event.transceiver===pc.getTransceivers()[1]){
        if(!this.privateWith(id))return;
        const secret=link.secret||(link.secret={track:null,audio:this.player(id,true)});
        secret.audio.srcObject=new MediaStream([event.track]);void secret.audio.play().catch(()=>{});return;
      }
      const stream=event.streams[0]||new MediaStream([event.track]);audio.srcObject=stream;void audio.play().catch(()=>{});
      link.meter?.source.disconnect();link.meter=this.meter(stream);
    };
    pc.onconnectionstatechange=()=>{this.changed();if(pc.connectionState==='failed')void this.measure();};
    this.hear();
    return link;
  }

  private player(id:string,secret:boolean){
    const audio=document.createElement('audio');
    audio.autoplay=true;audio.hidden=true;if(secret)audio.dataset.voicePrivate=id;else audio.dataset.voicePeer=id;document.body.append(audio);
    return audio;
  }

  /** Copie muette du micro pour la piste privée d'une connexion : ouverte seulement pendant l'échange. */
  private secretTrack(id:string,link:Link){
    const track=this.stream?.getAudioTracks()[0];if(!track)return null;
    link.secret?.track?.stop();  // une nouvelle offre sur la même connexion : l'ancienne copie est rendue
    const copy=track.clone();copy.enabled=false;
    link.secret={track:copy,audio:link.secret?.audio||this.player(id,true)};
    return copy;
  }

  private async offer(id:string){
    const link=this.link(id),{pc}=link,track=this.stream?.getAudioTracks()[0];
    if(track)pc.addTransceiver(track,{direction:'sendrecv',streams:[this.stream!]});
    else pc.addTransceiver('audio',{direction:'recvonly'});
    if(this.privateWith(id)){
      const copy=this.secretTrack(id,link);
      if(copy)pc.addTransceiver(copy,{direction:'sendrecv',streams:[new MediaStream([copy])]});
      else pc.addTransceiver('audio',{direction:'recvonly'});
    }
    try{
      await this.carry(link);
      await pc.setLocalDescription(await pc.createOffer());
      this.send('voice.signal',{to:id,kind:'offer',sdp:pc.localDescription!.sdp});
    }catch{this.drop(id);}
  }

  private async signal(signal:any){
    if(!signal||typeof signal.from!=='string'||signal.from===this.self||this.quality!=='ok')return;
    try{
      if(signal.kind==='offer'){
        const link=this.link(signal.from),pc=link.pc;
        await pc.setRemoteDescription({type:'offer',sdp:signal.sdp});
        const track=this.stream?.getAudioTracks()[0],transceiver=pc.getTransceivers()[0];
        if(track&&transceiver){transceiver.direction='sendrecv';await this.carry(link);transceiver.sender.setStreams?.(this.stream!);}
        const secret=pc.getTransceivers()[1],copy=secret&&this.privateWith(signal.from)?this.secretTrack(signal.from,link):null;
        if(secret&&copy){secret.direction='sendrecv';await secret.sender.replaceTrack(copy);secret.sender.setStreams?.(new MediaStream([copy]));}
        await pc.setLocalDescription(await pc.createAnswer());
        this.send('voice.signal',{to:signal.from,kind:'answer',sdp:pc.localDescription!.sdp});
        await this.flush(link);
      }else if(signal.kind==='answer'){
        const link=this.links.get(signal.from);if(!link)return;
        await link.pc.setRemoteDescription({type:'answer',sdp:signal.sdp});
        await this.flush(link);
      }else if(signal.kind==='candidate'&&signal.candidate){
        // Un candidat peut précéder l'offre : gardé jusqu'à la description distante.
        const link=this.link(signal.from);
        if(link.pc.remoteDescription)await link.pc.addIceCandidate(signal.candidate);else link.queued.push(signal.candidate);
      }
    }catch{/* trame refusée par le navigateur : ni le chat vocal ni la partie ne s'arrêtent */}
  }

  private async flush(link:Link){for(const candidate of link.queued.splice(0))await link.pc.addIceCandidate(candidate).catch(()=>{});}
}
