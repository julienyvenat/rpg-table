/** Adapted from AIGM's hook: opaque cookie, protocol v1, authority snapshots and bounded replay. */
import {useEffect,useRef,useState,useCallback} from 'react';
import type {Event,Snapshot} from '../types';
import type {HealthStatus} from '../components/HealthLight';
import {stateReceived} from '../timings';
import {noteError,noteEvent} from '../bugReport';
import {applyTheme} from '../theme';
/** Display fields postdate older servers (and test doubles): a snapshot always carries them. */
export function withDisplayDefaults(state:any):Snapshot{
  const fog=Array.isArray(state?.fog)?{enabled:false,revealed:[],hidden:state.fog}:{enabled:false,revealed:[],hidden:[],...(state?.fog||{})};
  return {mode:'narration',elements:[],scene:{title:''},...state,fog};
}
/** Live zone frames (`zone.preview`): kept out of the event list and React state, handed straight to the maps. */
export class ZoneFeed{
  frames=new Map<string,any>();
  target=new EventTarget();
  push(payload:any){
    if(!payload||typeof payload.placement_id!=='string')return;
    if(payload.state==='clear')this.frames.delete(payload.placement_id);else this.frames.set(payload.placement_id,payload);
    if(this.frames.size>50)this.frames.delete(this.frames.keys().next().value!);
    this.target.dispatchEvent(new CustomEvent('frame',{detail:payload}));
  }
  /** Replays the frames received before the map opened, then follows the room. */
  subscribe(listener:(payload:any)=>void){
    for(const frame of this.frames.values())listener(frame);
    const handler=(event:globalThis.Event)=>listener((event as CustomEvent).detail);
    this.target.addEventListener('frame',handler);
    return()=>this.target.removeEventListener('frame',handler);
  }
  reset(){this.frames.clear();this.target.dispatchEvent(new CustomEvent('frame',{detail:{placement_id:'*',state:'reset'}}));}
}
/** Rulers shown to the room (CDC Mesure des distances, MD-9): `measure.shared` / `measure.cleared`, out of the event
 *  list. `replace` takes the table's list again after a reconnection (a ruler may have gone meanwhile). */
export type MeasureChange={kind:'shared';measure:any}|{kind:'cleared';id:string};
export class MeasureFeed{
  items=new Map<string,any>();
  target=new EventTarget();
  emit(change:MeasureChange){this.target.dispatchEvent(new CustomEvent('change',{detail:change}));}
  show(measure:any){
    if(!measure||typeof measure.measure_id!=='string')return;
    this.items.delete(measure.measure_id);this.items.set(measure.measure_id,measure);
    this.emit({kind:'shared',measure});
    if(this.items.size>50)this.clear(this.items.keys().next().value!);  // an evicted ruler leaves the maps too
  }
  clear(id:unknown){if(typeof id!=='string')return;this.items.delete(id);this.emit({kind:'cleared',id});}
  /** `known`: the rulers held when the list was asked for; one shared meanwhile is newer than the list and stays. */
  replace(measures:any[],known:Set<string>=new Set(this.items.keys())){
    const ids=new Set(measures.map(m=>m?.measure_id));
    for(const id of [...this.items.keys()])if(!ids.has(id)&&known.has(id))this.clear(id);
    for(const measure of measures)this.show(measure);
  }
  subscribe(listener:(change:MeasureChange)=>void){
    for(const measure of this.items.values())listener({kind:'shared',measure});
    const handler=(event:globalThis.Event)=>listener((event as CustomEvent).detail);
    this.target.addEventListener('change',handler);
    return()=>this.target.removeEventListener('change',handler);
  }
  reset(){this.replace([]);}
}
/** Pointers and drawings of the room (CDC Dessin et pointeur, lot 0), out of the event list: pinned drawings from the
 *  snapshot (read again at each reconnection), then `pointer.shown`, `drawing.*` and `drawings.cleared` as they come. */
export type DrawingChange={kind:'pointer';pointer:any}|{kind:'stroke';drawing:any}|{kind:'show';drawing:any}|{kind:'clear';id:string};
export class DrawingFeed{
  // Finished drawings still on the screens: pinned ones, and ephemeral ones until their end (`until`, ms).
  items=new Map<string,{drawing:any;until:number}>();
  color:string|null=null;
  target=new EventTarget();
  emit(change:DrawingChange){this.target.dispatchEvent(new CustomEvent('change',{detail:change}));}
  push(type:string,payload:any){
    if(type==='drawings.cleared'){this.clear('*');return;}
    if(type==='pointer.shown'){this.emit({kind:'pointer',pointer:payload});return;}
    if(!payload||typeof payload.drawing_id!=='string')return;
    if(type==='drawing.deleted'){this.clear(payload.drawing_id);return;}
    if(type==='drawing.stroke'){this.emit({kind:'stroke',drawing:payload});return;}
    this.show(payload);
  }
  show(drawing:any){
    const ttl=drawing.pinned?Infinity:Number(drawing.expires_in_ms)||8000;
    this.items.delete(drawing.drawing_id);this.items.set(drawing.drawing_id,{drawing,until:Date.now()+ttl});
    if(this.items.size>200)this.items.delete(this.items.keys().next().value!);
    this.emit({kind:'show',drawing});
  }
  clear(id:string){if(id==='*')this.items.clear();else this.items.delete(id);this.emit({kind:'clear',id});}
  /** The pinned drawings of a (new) snapshot: those that left meanwhile leave the screens too. */
  replace(pinned:any[]){
    for(const [id,item] of [...this.items])if(item.drawing.pinned&&!pinned.some(d=>d?.drawing_id===id))this.clear(id);
    for(const drawing of pinned)if(drawing&&typeof drawing.drawing_id==='string')this.show(drawing);
  }
  /** Replays what is still on the screens (an ephemeral drawing for the time it has left), then follows the room. */
  subscribe(listener:(change:DrawingChange)=>void){
    const now=Date.now();
    for(const {drawing,until} of this.items.values())if(until>now)listener({kind:'show',drawing:drawing.pinned?drawing:{...drawing,expires_in_ms:until-now}});
    const handler=(event:globalThis.Event)=>listener((event as CustomEvent).detail);
    this.target.addEventListener('change',handler);
    return()=>this.target.removeEventListener('change',handler);
  }
  /** Finished drawings still on the screens, newest first: « Épingler » takes the first one shared. */
  shown(){const now=Date.now();return [...this.items.values()].filter(i=>i.until>now).map(i=>i.drawing).reverse();}
  reset(){this.items.clear();this.color=null;this.emit({kind:'clear',id:'*'});}
}
/** Chat vocal (lot 0) : trames `voice.*` de la table, hors de la liste d'événements et de l'état React, et réponses
 *  (ack, erreur) aux commandes du chat vocal, qui ne touchent jamais l'erreur de la partie. `ready` : WebSocket (re)prise. */
export class VoiceFeed{
  target=new EventTarget();
  requests=new Set<string>();
  emit(type:string,detail:unknown){this.target.dispatchEvent(new CustomEvent('voice',{detail:{type,detail}}));}
  track(id:string){this.requests.add(id);if(this.requests.size>500)this.requests.delete(this.requests.values().next().value!);}
  owns(id:unknown){return typeof id==='string'&&this.requests.delete(id);}
  subscribe(listener:(type:string,detail:any)=>void){
    const handler=(event:globalThis.Event)=>{const {type,detail}=(event as CustomEvent).detail;listener(type,detail);};
    this.target.addEventListener('voice',handler);
    return()=>this.target.removeEventListener('voice',handler);
  }
}
/** YVE-543 : refus des commandes dont le bouton affiche lui-même la raison (en français, avec le nom en cause), au lieu
 *  du message général en haut de l'écran. */
export const LOCAL_REFUSALS=new Set(['combat.start','combat.next','combat.end','token.delete']);
export type Refusal={type:string;code:string;details:any[];payload:Record<string,any>};
/** Onglet caché (YVE-539) : un joueur garde sa place ce délai, puis la connexion se ferme pour économiser sa batterie. */
export const HIDDEN_GRACE_MS=120000;
/** onExpire (1008 close, or 4401 when the host detaches a TV) resolves whether the socket may reconnect: a transient outage keeps the presence.
 *  stay : écran qui reste à la table onglet caché (MJ, télé) ; les autres la quittent après HIDDEN_GRACE_MS caché. */
export function useGameWebSocket(session:string,enabled:boolean,onExpire:()=>boolean|void|Promise<boolean|void>,lang:'en'|'fr'='fr',view:'default'|'tv'='default',subject?:string,stay=false){
  const [online,setOnline]=useState<string[]>([]);
  // Remplaçant de l'hôte (messages d'erreur guidés, lot 3) : sujet qui tient ses boutons pendant son absence.
  const [standIn,setStandIn]=useState<string|null>(null);
  const [health,setHealth]=useState<HealthStatus|null>(null);
  const identity=useRef('');
  const [connected,setConnected]=useState(false),[snapshot,setSnapshot]=useState<Snapshot|null>(null),[events,setEvents]=useState<Event[]>([]),[error,setError]=useState(''),[refusal,setRefusal]=useState<Refusal|null>(null);
  const zones=useRef(new ZoneFeed());
  const measures=useRef(new MeasureFeed());
  const drawings=useRef(new DrawingFeed());
  const voice=useRef(new VoiceFeed());
  const socket=useRef<WebSocket|null>(null),sequence=useRef(0),pending=useRef(new Map<string,any>()),seen=useRef(new Set<string>()),expire=useRef(onExpire);
  expire.current=onExpire;
  const staying=useRef(stay);
  staying.current=stay;
  useEffect(()=>{
    const key=session+':'+(subject||'');
    if(identity.current!==key){identity.current=key;sequence.current=0;pending.current.clear();seen.current.clear();setEvents([]);setSnapshot(null);setOnline([]);setStandIn(null);setHealth(null);setError('');setRefusal(null);zones.current.reset();measures.current.reset();drawings.current.reset();}
    if(!enabled)return;
    let stopped=false,retry:ReturnType<typeof setTimeout>|undefined,heartbeat:ReturnType<typeof setInterval>|undefined;
    // Écran parti après son délai de grâce, onglet caché : il revient quand on le rouvre.
    let parked=false,grace:ReturnType<typeof setTimeout>|undefined;
    let backoff=1000;
    const connect=()=>{
      if(stopped||parked)return;
      const ws=new WebSocket(`${location.protocol==='https:'?'wss:':'ws:'}//${location.host}/api/v1/sessions/${session}/ws`,'rpg-table.v1');socket.current=ws;
      // Page santé lot 1 : l'aller-retour ping→pong mesuré ici part dans le ping suivant (latency_ms).
      let ping={id:'',at:0},latency:number|undefined;
      ws.onopen=()=>{backoff=1000;setConnected(true);setError('');ws.send(JSON.stringify({v:1,type:'resume',request_id:crypto.randomUUID(),payload:{after_seq:sequence.current,lang,view}}));heartbeat=setInterval(()=>{if(ws.readyState===WebSocket.OPEN){ping={id:crypto.randomUUID(),at:performance.now()};ws.send(JSON.stringify({v:1,type:'ping',request_id:ping.id,payload:latency===undefined?{}:{latency_ms:latency}}));}},25000);};
      ws.onmessage=message=>{
        if(stopped||socket.current!==ws)return;
        try{
          const event:Event=JSON.parse(message.data);
          if(event.type==='error')noteError(`${event.payload?.error?.code||'request_failed'} ${event.request_id||''}`.trim());else if(event.type!=='pong')noteEvent(String(event.type));
          if(event.v!==1)return;
          if(event.type==='state.snapshot'){stateReceived();drawings.current.replace(Array.isArray(event.payload?.drawings)?event.payload.drawings:[]);setSnapshot(withDisplayDefaults(event.payload));return;}
          if(event.type==='session.theme'){applyTheme(event.payload);return;}
          if(event.type==='session.ready'){drawings.current.color=typeof event.payload?.drawing_color==='string'?event.payload.drawing_color:null;for(const command of pending.current.values())ws.send(JSON.stringify(command));voice.current.emit('ready',null);return;}
          if(voice.current.owns(event.request_id)){if(event.type==='error')voice.current.emit('error',event.payload?.error?.code||'request_failed');return;}
          if(event.type.startsWith('voice.')){voice.current.emit(event.type,event.payload);return;}
          // Transcription de la séance (saisie vocale, lot 5) : même canal, éphémère ; chaque écran relit son état.
          if(event.type==='recording.updated'){voice.current.emit(event.type,event.payload);return;}
          if(event.type==='ack'){const sent=pending.current.get(event.request_id||'');pending.current.delete(event.request_id||'');if(sent&&LOCAL_REFUSALS.has(sent.type))setRefusal(null);return;}
          if(event.type==='error'){const sent=pending.current.get(event.request_id||'');pending.current.delete(event.request_id||'');const code=event.payload?.error?.code||'request_failed';
            if(sent&&LOCAL_REFUSALS.has(sent.type)){const details=event.payload?.error?.details;setRefusal({type:sent.type,code,details:Array.isArray(details)?details:[],payload:sent.payload});return;}
            setError(code);return;}
          if(event.type==='presence.updated'){setOnline(Array.isArray(event.payload.subjects)?event.payload.subjects.filter((v:unknown)=>typeof v==='string'):[]);setStandIn(typeof event.payload.stand_in==='string'?event.payload.stand_in:null);return;}
          if(event.type==='pong'){if(event.request_id&&event.request_id===ping.id){latency=Math.min(60000,Math.round(performance.now()-ping.at));ping.id='';}return;}
          if(event.type==='zone.preview'){zones.current.push(event.payload);return;}
          if(event.type==='pointer.shown'||event.type.startsWith('drawing.')||event.type==='drawings.cleared'){drawings.current.push(event.type,event.payload);return;}
          if(event.type==='measure.shared'){measures.current.show(event.payload);return;}
          if(event.type==='measure.cleared'){measures.current.clear(event.payload?.measure_id);return;}
          if(event.type==='health.status'){setHealth(event.payload);return;}
          // JU-15 : un jet corrigé reprend sa place (même `roll_id`) avec ses nouveaux dés, en direct comme au rejeu de la reprise.
          const corrected=event.type==='roll.corrected'||(event.type==='roll.result'&&event.payload?.corrections?.length>0);
          if(event.event_id){const key=corrected?event.event_id+':'+(event.payload?.corrections?.length||0):event.event_id;if(seen.current.has(key))return;seen.current.add(key);if(seen.current.size>2000)seen.current.delete(seen.current.values().next().value!);}
          sequence.current=Math.max(sequence.current,event.seq||0);
          // The history replayed after the snapshot holds older states: they never take the screen back.
          if(event.type==='state.updated'){stateReceived();const next=withDisplayDefaults({...event.payload.state,version:event.payload.version,last_seq:event.seq||0});setSnapshot(old=>old&&old.version>next.version?old:next);}
          // CM-13 : une narration retirée par l'hôte disparaît des écrans (et n'est plus lue) ; l'événement reste au journal.
          // GF-15 : l'hôte a annulé le dernier tour ; le jeu qui a suivi l'instantané (récit, jets, effets) est barré, le journal
          // le garde. Le chat des joueurs n'est pas du jeu annulé.
          if(event.type==='turn.undone'){const since=Number(event.payload?.since_seq)||0,played=(e:Event)=>/^(roll\.|agent\.|action\.|hidden_roll\.|narration\.)/.test(e.type);setEvents(old=>[...old.map(e=>(e.seq||0)>since&&played(e)?{...e,payload:{...e.payload,undone:true}}:e),event].slice(-250));return;}
          if(event.type==='narration.retracted'){const target=event.payload?.event_id;setEvents(old=>[...old.map(e=>e.event_id===target?{...e,payload:{...e.payload,retracted:true}}:e),event].slice(-250));return;}
          if(corrected){const roll={...event,type:'roll.result'};sequence.current=Math.max(sequence.current,event.seq||0);setEvents(old=>old.some(e=>e.payload?.roll_id===roll.payload.roll_id)?old.map(e=>e.payload?.roll_id===roll.payload.roll_id?{...e,payload:roll.payload}:e):[...old,roll].slice(-250));return;}
          setEvents(old=>[...old,event].slice(-250));
        }catch{setError('invalid_message');}
      };
      ws.onerror=()=>{};
      ws.onclose=event=>{if(stopped||socket.current!==ws)return;setConnected(false);setHealth(null);if(heartbeat)clearInterval(heartbeat);if(parked)return;const schedule=()=>{if(stopped)return;retry=setTimeout(connect,backoff);backoff=Math.min(backoff*2,2500);/* ME-13 : chaque nouvel essai part en moins de 3 s */};if(event.code===4410){window.dispatchEvent(new Event('table-session-ended'));return;}/* YVE-544 : télé détachée en fin de partie */if(event.code===1008||event.code===4401){void Promise.resolve(expire.current()).then(allowed=>{if(allowed)schedule();}).catch(schedule);return;}schedule();};
    };
    // YVE-539 : changer d'onglet ne quitte plus la table (l'hôte n'est pas annoncé parti, la télé suit le MJ) ; seul un
    // écran qui ne reste pas (téléphone d'un joueur) part après son délai de grâce, et revient en se rouvrant.
    const visibility=()=>{
      if(grace){clearTimeout(grace);grace=undefined;}
      if(document.visibilityState==='visible'){parked=false;if(!socket.current||socket.current.readyState>WebSocket.OPEN){if(retry)clearTimeout(retry);backoff=1000;connect();}}
      else if(!staying.current)grace=setTimeout(()=>{grace=undefined;if(document.visibilityState==='visible'||staying.current)return;parked=true;if(retry)clearTimeout(retry);socket.current?.close();},HIDDEN_GRACE_MS);
    };
    // Messages guidés, lot 2 (ME-13) : dès que le réseau revient, on reconnecte sans attendre la fin du délai.
    const online=()=>{if(stopped||parked)return;if(!socket.current||socket.current.readyState>WebSocket.OPEN){if(retry)clearTimeout(retry);backoff=1000;connect();}};
    document.addEventListener('visibilitychange',visibility);window.addEventListener('online',online);connect();if(document.visibilityState!=='visible')visibility();
    return()=>{applyTheme(null);document.removeEventListener('visibilitychange',visibility);window.removeEventListener('online',online);stopped=true;if(retry)clearTimeout(retry);if(grace)clearTimeout(grace);if(heartbeat)clearInterval(heartbeat);socket.current?.close();socket.current=null;setConnected(false);};
  },[session,enabled,lang,view,subject]);
  const send=useCallback((type:string,payload:Record<string,unknown>)=>{const ws=socket.current;if(!ws||ws.readyState!==WebSocket.OPEN){setError('connection_required');return false;}if(pending.current.size>=100){setError('connection_required');return false;}const command={v:1,type,request_id:crypto.randomUUID(),payload};pending.current.set(command.request_id,command);if(LOCAL_REFUSALS.has(type))setRefusal(null);ws.send(JSON.stringify(command));return true;},[]);
  // Fire-and-forget frames (live zone templates): never queued for replay, never acknowledged by the table.
  const transient=useCallback((type:string,payload:Record<string,unknown>)=>{const ws=socket.current;if(!ws||ws.readyState!==WebSocket.OPEN||ws.bufferedAmount>65536)return false;ws.send(JSON.stringify({v:1,type,request_id:crypto.randomUUID(),payload}));return true;},[]);
  // Chat vocal : commandes hors de la file de reprise (une reprise rejoint de nouveau), réponses gardées pour le chat vocal.
  const voiceSend=useCallback((type:string,payload:Record<string,unknown>)=>{const ws=socket.current;if(!ws||ws.readyState!==WebSocket.OPEN)return false;const id=crypto.randomUUID();voice.current.track(id);ws.send(JSON.stringify({v:1,type,request_id:id,payload}));return true;},[]);
  return {connected,snapshot,events,online,standIn,error,setError,refusal,setRefusal,send,setSnapshot,transient,zones:zones.current,measures:measures.current,drawings:drawings.current,health,voice:voice.current,voiceSend};
}
