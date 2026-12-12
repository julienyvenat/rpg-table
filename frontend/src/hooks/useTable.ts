/** Session bootstrap shared by the player, GM and TV screens: SSO identity, hub context, presence heartbeat and socket. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api,presenceRefused} from '../api';
import {useGameWebSocket} from './useGameWebSocket';
import type {Context,Event,Me,Party,Publication} from '../types';
import {op} from '../modes';

export const messages:Record<string,string>={unauthorized:'Reconnectez-vous pour continuer.',forbidden:'Cette action ne vous est pas autorisée.',conflict:'La table a changé. Réessayez depuis son nouvel état.',insufficient_data:'Les règles de ce personnage ne permettent pas encore ce calcul.',voice_disabled:'La voix est désactivée pour cette session.',presence_authorization_required:'Autorisez votre présence pour rejoindre la session.',connection_required:'La connexion se rétablit. Patientez un instant.',service_unavailable:'La connexion au serveur se rétablit. Votre action est conservée.',rate_limited:'Le serveur est occupé. Patientez un instant.',reconciliation_required:'Le résultat du tour doit être vérifié avant de continuer.',movement_exceeded:'Déplacement trop long pour ce tour.',move_blocked:'Aucun passage connu : un mur ou une porte fermée bloque le chemin, ou il passe par où votre personnage n’est pas encore allé (avancez pas à pas).',request_failed:'Cette action est momentanément indisponible.',ai_gm_suspended:'Le MJ IA est en pause : votre action attend sa reprise.',human_gm_control:'L’hôte a repris la main : votre action lui est adressée dans le récit.',ai_gm_handed_over:'Le MJ IA a passé la main : redites votre action au MJ qui reprend la partie.',human_gm_required:'Réservé au MJ humain.'};

export function useTable(view:'default'|'tv'='default'){
  const session=location.pathname.split('/')[2],base=`/api/v1/sessions/${session}`;
  const [lang,setLang]=useState<'en'|'fr'>('fr');
  const [me,setMe]=useState<Me|null>(null),[context,setContext]=useState<Context|null>(null),[error,setError]=useState(''),[expired,setExpired]=useState(false),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false);
  const [party,setParty]=useState<Party|null>(null),[publications,setPublications]=useState<Publication[]>([]);
  const expire=useCallback(()=>{setExpired(true);setError('unauthorized');},[]);
  useEffect(()=>{window.addEventListener('table-session-expired',expire);return()=>window.removeEventListener('table-session-expired',expire);},[expire]);
  // A policy close (1008) re-reads identity and context: only a refused grant drops the presence (NAS).
  const recoverPresence=useCallback(async()=>{
    try{const [user,current]=await Promise.all([api('/auth/me'),api(base+'/browser-context')]);setMe(user);setContext(current);setError(current.presence_ready?'connection_required':'presence_authorization_required');return current.presence_ready as boolean;}
    catch(err){setError((err as Error).message);if(presenceRefused(err))setContext(old=>old?{...old,presence_ready:false}:old);return !presenceRefused(err);}
  },[base]);
  const game=useGameWebSocket(session,Boolean(context?.presence_ready&&context.table_ready&&!expired&&(!context.tv||context.session_state==='running')),view==='tv'?expire:recoverPresence,lang,view,me?.subject);
  const refresh=useCallback(async()=>{const value=await api(base+'/browser-context');setContext(value);return value as Context;},[base]);
  useEffect(()=>{let active=true;Promise.all([api('/auth/me'),refresh()]).then(([value])=>{if(active)setMe(value);}).catch(err=>{if(active)setError(err.message);}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[refresh]);
  useEffect(()=>{if(!me)return;const timer=setTimeout(expire,Math.min(2**31-1,Math.max(0,me.expires_at*1000-Date.now()-1200)));/* setTimeout fires at once beyond 2^31-1 ms. */return()=>clearTimeout(timer);},[me,expire]);
  useEffect(()=>{if(!context||expired)return;const timer=setInterval(()=>{if(document.visibilityState!=='visible')return;if(context.presence_ready&&me)api(base+'/heartbeat',{method:'POST',body:'{}'},me.csrf_token).then(refresh).catch(err=>{setError(err.message);if(presenceRefused(err))setContext(old=>old?{...old,presence_ready:false}:old);});else refresh().catch(err=>setError(err.message));},30000);return()=>clearInterval(timer);},[context,base,me,expired,refresh]);
  useEffect(()=>{if(!context||context.table_ready&&(!context.tv||context.session_state==='running'))return;const timer=setInterval(()=>{refresh().catch(err=>setError(err.message));},5000);return()=>clearInterval(timer);},[context,refresh]);
  const ready=Boolean(context?.table_ready&&context.presence_ready);
  const suffix=view==='tv'?'?view=tv':'';
  const loadParty=useCallback(()=>api(base+'/party'+suffix).then(setParty).catch(()=>setParty(null)),[base,suffix]);
  const loadMedia=useCallback(()=>api(base+'/media'+suffix).then(value=>setPublications(value.items)).catch(err=>setError(err.message)),[base,suffix]);
  // Hit points live in characters: refresh on table changes and periodically, never on every chat line.
  useEffect(()=>{if(!ready)return;loadParty();loadMedia();const timer=setInterval(()=>{if(document.visibilityState==='visible')loadParty();},20000);return()=>clearInterval(timer);},[ready,loadParty,loadMedia]);
  const last=game.events.at(-1);
  useEffect(()=>{if(!last)return;if(last.type==='media.published')loadMedia();if(['state.updated','agent.effect.applied','action.completed'].includes(last.type))loadParty();},[last,loadMedia,loadParty]);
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
  return {session,base,lang,setLang,me,context,error,setError,expired,loading,busy,setBusy,game,refresh,party,loadParty,publications,mutate,ready};
}
export type Table=ReturnType<typeof useTable>;
