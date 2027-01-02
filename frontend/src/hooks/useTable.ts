/** Session bootstrap shared by the player, GM and TV screens: SSO identity, hub context, presence heartbeat and socket. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api,presenceRefused} from '../api';
import {useGameWebSocket} from './useGameWebSocket';
import type {Context,Event,Me,Party,PendingImage,Publication} from '../types';
import {op} from '../modes';

export function useTable(view:'default'|'tv'='default'){
  const session=location.pathname.split('/')[2],base=`/api/v1/sessions/${session}`;
  // `?lang=en` : écrans en anglais (français par défaut).
  const [lang,setLang]=useState<'en'|'fr'>(()=>new URLSearchParams(location.search).get('lang')==='en'?'en':'fr');
  const [me,setMe]=useState<Me|null>(null),[context,setContext]=useState<Context|null>(null),[error,setError]=useState(''),[expired,setExpired]=useState(false),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false);
  const [party,setParty]=useState<Party|null>(null),[publications,setPublications]=useState<Publication[]>([]),[pending,setPending]=useState<PendingImage[]>([]);
  const expire=useCallback(()=>{setExpired(true);setError('unauthorized');},[]);
  // YVE-544 : partie terminée (table finie, séance close au hub, ou fin reçue en direct) : l'écran de fin, plus de
  // socket, de présence ni de reconnexion.
  const [finished,setFinished]=useState(false);
  const ended=finished||Boolean(context&&(context.session_state==='closed'||context.table_ended));
  const over=useRef(ended);
  over.current=ended;
  const end=useCallback(()=>setFinished(true),[]);
  useEffect(()=>{window.addEventListener('table-session-ended',end);return()=>window.removeEventListener('table-session-ended',end);},[end]);
  useEffect(()=>{window.addEventListener('table-session-expired',expire);return()=>window.removeEventListener('table-session-expired',expire);},[expire]);
  // A policy close (1008) re-reads identity and context: only a refused grant drops the presence (NAS).
  const recoverPresence=useCallback(async()=>{
    try{const [user,current]=await Promise.all([api('/auth/me'),api(base+'/browser-context?lang='+lang)]);setMe(user);setContext(current);if(current.session_state==='closed'||current.table_ended)return false;setError(current.presence_ready?'connection_required':'presence_authorization_required');return current.presence_ready as boolean;}
    catch(err){setError((err as Error).message);if(presenceRefused(err))setContext(old=>old?{...old,presence_ready:false}:old);return !presenceRefused(err);}
  },[base,lang]);
  // YVE-539 : le MJ et la télé restent à la table onglet caché (socket et présence) ; un joueur, le temps du délai de grâce.
  const stay=Boolean(context&&!context.observer&&(context.tv||context.role==='gm'));
  const game=useGameWebSocket(session,Boolean(!ended&&context?.presence_ready&&context.table_ready&&!expired&&(!(context.tv||context.observer)||context.session_state==='running')),view==='tv'?expire:recoverPresence,lang,view,me?.subject,stay);
  const connected=useRef(false),stale=useRef(false);
  connected.current=game.connected;
  useEffect(()=>{if(game.events.some(event=>event.payload?.change?.type==='session.end'))setFinished(true);},[game.events]);
  const refresh=useCallback(async()=>{const value=await api(base+'/browser-context?lang='+lang);setContext(value);return value as Context;},[base,lang]);
  // Fin reçue en direct : le contexte est relu une fois (chat des observateurs lisible, OB-9), plus de relecture ensuite.
  // Pas la télé : détachée à la fin, sa relecture la renverrait sur /tv au lieu de l'écran de fin.
  useEffect(()=>{if(finished&&view!=='tv')refresh().catch(()=>{});},[finished,view,refresh]);
  useEffect(()=>{let active=true;Promise.all([api('/auth/me'),refresh()]).then(([value])=>{if(active)setMe(value);}).catch(err=>{if(active)setError(err.message);}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[refresh]);
  useEffect(()=>{if(!me)return;const timer=setTimeout(expire,Math.min(2**31-1,Math.max(0,me.expires_at*1000-Date.now()-1200)));/* setTimeout fires at once beyond 2^31-1 ms. */return()=>clearTimeout(timer);},[me,expire]);
  useEffect(()=>{if(!context||expired)return;const timer=setInterval(()=>{if(over.current||document.visibilityState!=='visible'&&!connected.current)return;if(context.presence_ready&&me&&!context.observer)api(base+'/heartbeat',{method:'POST',body:'{}'},me.csrf_token).then(()=>{stale.current=false;return refresh();}).catch(err=>{
      // YVE-539 : 403, jeton CSRF périmé (reconnexion dans un autre onglet du même navigateur) : on relit l'identité et le
      // contexte, comme après une fermeture 1008, au lieu de montrer un `forbidden`. Une fois : un 403 avec le jeton relu
      // (origine refusée, par exemple) reprend le chemin d'une présence refusée.
      if((err as {status?:number}).status===403&&!stale.current){stale.current=true;void recoverPresence();return;}
      setError(err.message);if(presenceRefused(err))setContext(old=>old?{...old,presence_ready:false}:old);});else refresh().catch(err=>setError(err.message));},30000);return()=>clearInterval(timer);},[context,base,me,expired,refresh,recoverPresence]);
  useEffect(()=>{if(!context||ended||context.table_ready&&(!(context.tv||context.observer)||context.session_state==='running'))return;const timer=setInterval(()=>{refresh().catch(err=>setError(err.message));},5000);return()=>clearInterval(timer);},[context,ended,refresh]);
  const ready=Boolean(context?.table_ready&&context.presence_ready);
  const suffix=view==='tv'?'?view=tv':'';
  const loadParty=useCallback(()=>api(base+'/party'+suffix).then(setParty).catch(()=>setParty(null)),[base,suffix]);
  const loadMedia=useCallback(()=>api(base+'/media'+suffix).then(value=>{setPublications(value.items);setPending(Array.isArray(value.pending)?value.pending:[]);}).catch(err=>setError(err.message)),[base,suffix]);
  // Hit points live in characters: refresh on table changes and periodically, never on every chat line.
  useEffect(()=>{if(!ready)return;loadParty();loadMedia();const timer=setInterval(()=>{if(document.visibilityState==='visible')loadParty();},20000);return()=>clearInterval(timer);},[ready,loadParty,loadMedia]);
  // YVE-539 : au retour sur l'onglet, ou après une reconnexion, l'écran relit seul ce qui a pu changer entre-temps
  // (contexte, groupe, médias ; `table-resync` pour les listes des panneaux, comme les personnages du MJ).
  const resync=useCallback(()=>{refresh().catch(()=>{});if(ready){loadParty();loadMedia();}window.dispatchEvent(new Event('table-resync'));},[refresh,ready,loadParty,loadMedia]);
  useEffect(()=>{const back=()=>{if(document.visibilityState==='visible')resync();};document.addEventListener('visibilitychange',back);return()=>document.removeEventListener('visibilitychange',back);},[resync]);
  const dropped=useRef<boolean|null>(null);  // null : jamais connecté ; true : coupé depuis la dernière connexion
  useEffect(()=>{if(game.connected){if(dropped.current)resync();dropped.current=false;}else if(dropped.current===false)dropped.current=true;},[game.connected,resync]);
  const last=game.events.at(-1);
  // Carte du monde, lot 4 : un lieu entendu ou visité ; chaque carte ouverte relit sa propre projection (signal vide).
  const worldSeen=useRef(new WeakSet<object>());
  useEffect(()=>{let changed=false;for(const event of game.events){if(event.type!=='world_map.changed'||worldSeen.current.has(event))continue;worldSeen.current.add(event);changed=true;}
    if(changed)window.dispatchEvent(new Event('world-map-changed'));},[game.events]);
  useEffect(()=>{if(!last)return;if(['media.published','media.pending','media.dropped'].includes(last.type))loadMedia();if(['state.updated','agent.effect.applied','action.completed'].includes(last.type))loadParty();},[last,loadMedia,loadParty]);
  // GM: media generated after a completed AI turn may land late; ask the table to fetch those events again (NAS).
  const lateMediaPolls=useRef(new Map<string,number>()),lateEvents=useRef<Event[]>([]);
  lateEvents.current=game.events;
  useEffect(()=>{
    if(!me||context?.role!=='gm'||!context.presence_ready||expired||view==='tv')return;
    const poll=()=>{
      const ids=[...new Set(lateEvents.current.filter(event=>event.type==='action.completed').slice(-3).map(event=>event.payload.action_id).filter((value):value is string=>typeof value==='string'))];
      for(const ref of ids){const count=lateMediaPolls.current.get(ref)||0;if(count>=24)continue;lateMediaPolls.current.set(ref,count+1);if(lateMediaPolls.current.size>128)lateMediaPolls.current.delete(lateMediaPolls.current.keys().next().value!);
        api(base+'/actions/'+ref.replace('action/','')+'/events/refresh',{method:'POST'},me.csrf_token).catch(()=>{});}
    };
    const timer=setInterval(poll,5000);return()=>clearInterval(timer);
  },[me,context?.role,context?.presence_ready,expired,base,view]);
  const mutate=useCallback(async(path:string,body:Record<string,unknown>,method='POST')=>{if(!me)return null;setBusy(true);setError('');try{return await api(base+path,{method,body:JSON.stringify({operation_id:op(),...body})},me.csrf_token);}catch(err){setError((err as Error).message);return null;}finally{setBusy(false);}},[me,base]);
  return {session,base,lang,setLang,me,context,ended,end,error,setError,expired,loading,busy,setBusy,game,refresh,party,loadParty,publications,pending,loadMedia,mutate,ready};
}
export type Table=ReturnType<typeof useTable>;
