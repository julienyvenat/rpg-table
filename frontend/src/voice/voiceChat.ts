/** Chat vocal, lot 0 (CDC Chat vocal, CV-1, CV-2, CV-11) : audio en direct entre les écrans de la partie, en WebRTC.
 *  Maillage : une connexion par autre participant (8 au plus, la télé du salon comptée pour un), le son chiffré par le
 *  navigateur (DTLS-SRTP). La table ne fait que passer offres, réponses et candidats ICE (`voice.signal`), chacun à un
 *  seul écran ; le relais TURN de la plateforme sert aux connexions difficiles. Rien n'est enregistré. Micro refusé :
 *  on écoute la table sans parler, la partie continue. Contrat : docs/voice-chat.md.
 *  Lot 2 (CV-8, CV-9) : chaque connexion joueur ↔ MJ porte une seconde piste, privée, négociée avec la première et muette ;
 *  maintenir « Parler au MJ » (ou, côté MJ, « parler à un joueur ») ouvre cette piste et coupe la piste publique vers tous.
 *  Rien ne passe par la table pendant l'échange : ni trame, ni indicateur. */
import type {VoiceFeed} from '../hooks/useGameWebSocket';

export type VoicePeer={peer_id:string;kind:'tv'|'gm'|'player';subject:string|null};
export type VoiceStatus='off'|'joining'|'on'|'full'|'failed';
export type MicState='unknown'|'on'|'denied'|'unavailable';
// `secret` : piste privée de la connexion joueur ↔ MJ (copie du micro, muette hors échange) et son lecteur.
type Link={pc:RTCPeerConnection;audio:HTMLAudioElement;queued:RTCIceCandidateInit[];secret:{track:MediaStreamTrack|null;audio:HTMLAudioElement}|null};
type Send=(type:string,payload:Record<string,unknown>)=>boolean;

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
  private publicWas=true;
  private recorder:MediaRecorder|null=null;
  private ice:RTCIceServer[]=[];
  private links=new Map<string,Link>();
  private stream:MediaStream|null=null;
  private listeners=new Set<()=>void>();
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
    if(!this.send('voice.join',{}))this.status='failed';
    this.changed();
  }

  stop(){
    this.release();
    if(this.status==='off')return;
    if(this.status==='on'||this.status==='joining')this.send('voice.leave',{});
    this.status='off';this.close();this.mic='unknown';this.changed();
  }

  /** Rend le micro au navigateur (son voyant s'éteint) : en quittant, et dès que le chat vocal est plein ou en panne. */
  private release(){this.endPrivate();for(const track of this.stream?.getTracks()||[])track.stop();this.stream=null;}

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
    this.publicWas=track.enabled;track.enabled=false;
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
    this.publicWas=track.enabled;track.enabled=false;
    this.recorder.start();this.holding=true;this.changed();return true;
  }

  /** Relâcher : piste privée muette de nouveau, piste publique rétablie comme avant l'échange. Seul le relâchement du
   *  bouton (ou la sortie du chat vocal) l'appelle : un interlocuteur parti ne rouvre jamais la piste publique. */
  endPrivate(){
    if(!this.holding)return;
    for(const link of this.links.values())if(link.secret?.track)link.secret.track.enabled=false;
    this.stopRecording();
    const track=this.stream?.getAudioTracks()[0];if(track)track.enabled=this.publicWas;
    this.privateTo=[];this.holding=false;this.changed();
  }
  private stopRecording(){if(this.recorder){if(this.recorder.state!=='inactive')this.recorder.stop();this.recorder=null;}}
  get recording(){return this.recorder!==null;}

  /** État de chaque connexion, pour l'écran : `connected` quand le son passe. */
  state(peer:string){return this.links.get(peer)?.pc.connectionState||'new';}

  private close(){this.stopRecording();for(const id of [...this.links.keys()])this.drop(id);this.peers=[];this.self='';}
  private drop(id:string){
    const link=this.links.get(id);if(!link)return;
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
    if(type==='error'){this.status=detail==='voice_full'?'full':'failed';this.close();this.release();this.changed();return;}
    if(type==='voice.joined'){this.self=String(detail?.peer_id||'');this.ice=Array.isArray(detail?.ice_servers)?detail.ice_servers:[];this.status='on';this.sync(detail?.peers);return;}
    if(type==='voice.peers'){if(this.self)this.sync(detail?.peers);return;}
    if(type==='voice.signal')await this.signal(detail);
  }

  private sync(list:unknown){
    this.peers=(Array.isArray(list)?list:[]).filter((p):p is VoicePeer=>Boolean(p)&&typeof p.peer_id==='string');
    const present=new Set(this.peers.map(p=>p.peer_id));
    for(const id of [...this.links.keys()])if(!present.has(id))this.drop(id);
    // Un seul côté propose, celui dont l'identifiant est le plus petit : jamais deux offres croisées.
    for(const peer of this.peers)if(peer.peer_id!==this.self&&!this.links.has(peer.peer_id)&&this.self<peer.peer_id)void this.offer(peer.peer_id);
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
      audio.srcObject=event.streams[0]||new MediaStream([event.track]);void audio.play().catch(()=>{});
    };
    pc.onconnectionstatechange=()=>this.changed();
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
      await pc.setLocalDescription(await pc.createOffer());
      this.send('voice.signal',{to:id,kind:'offer',sdp:pc.localDescription!.sdp});
    }catch{this.drop(id);}
  }

  private async signal(signal:any){
    if(!signal||typeof signal.from!=='string'||signal.from===this.self)return;
    try{
      if(signal.kind==='offer'){
        const link=this.link(signal.from),pc=link.pc;
        await pc.setRemoteDescription({type:'offer',sdp:signal.sdp});
        const track=this.stream?.getAudioTracks()[0],transceiver=pc.getTransceivers()[0];
        if(track&&transceiver){transceiver.direction='sendrecv';await transceiver.sender.replaceTrack(track);transceiver.sender.setStreams?.(this.stream!);}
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
