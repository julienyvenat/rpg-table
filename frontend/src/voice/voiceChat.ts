/** Chat vocal, lot 0 (CDC Chat vocal, CV-1, CV-2, CV-11) : audio en direct entre les écrans de la partie, en WebRTC.
 *  Maillage : une connexion par autre participant (8 au plus, la télé du salon comptée pour un), le son chiffré par le
 *  navigateur (DTLS-SRTP). La table ne fait que passer offres, réponses et candidats ICE (`voice.signal`), chacun à un
 *  seul écran ; le relais TURN de la plateforme sert aux connexions difficiles. Rien n'est enregistré. Micro refusé :
 *  on écoute la table sans parler, la partie continue. Contrat : docs/voice-chat.md. */
import type {VoiceFeed} from '../hooks/useGameWebSocket';

export type VoicePeer={peer_id:string;kind:'tv'|'gm'|'player';subject:string|null};
export type VoiceStatus='off'|'joining'|'on'|'full'|'failed';
export type MicState='unknown'|'on'|'denied'|'unavailable';
type Link={pc:RTCPeerConnection;audio:HTMLAudioElement;queued:RTCIceCandidateInit[]};
type Send=(type:string,payload:Record<string,unknown>)=>boolean;

export class VoiceChat{
  status:VoiceStatus='off';
  mic:MicState='unknown';
  peers:VoicePeer[]=[];
  self='';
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
  private release(){for(const track of this.stream?.getTracks()||[])track.stop();this.stream=null;}

  /** État de chaque connexion, pour l'écran : `connected` quand le son passe. */
  state(peer:string){return this.links.get(peer)?.pc.connectionState||'new';}

  private close(){for(const id of [...this.links.keys()])this.drop(id);this.peers=[];this.self='';}
  private drop(id:string){
    const link=this.links.get(id);if(!link)return;
    link.pc.close();link.audio.srcObject=null;link.audio.remove();this.links.delete(id);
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
    const audio=document.createElement('audio');
    audio.autoplay=true;audio.hidden=true;audio.dataset.voicePeer=id;document.body.append(audio);
    const link={pc,audio,queued:[] as RTCIceCandidateInit[]};this.links.set(id,link);
    pc.onicecandidate=event=>{if(event.candidate)this.send('voice.signal',{to:id,kind:'candidate',candidate:event.candidate.toJSON()});};
    pc.ontrack=event=>{audio.srcObject=event.streams[0]||new MediaStream([event.track]);void audio.play().catch(()=>{});};
    pc.onconnectionstatechange=()=>this.changed();
    return link;
  }

  private async offer(id:string){
    const {pc}=this.link(id),track=this.stream?.getAudioTracks()[0];
    if(track)pc.addTransceiver(track,{direction:'sendrecv',streams:[this.stream!]});
    else pc.addTransceiver('audio',{direction:'recvonly'});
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
